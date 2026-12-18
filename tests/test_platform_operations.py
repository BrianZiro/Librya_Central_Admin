from datetime import timedelta
from unittest.mock import patch

import pytest
from django.urls import reverse
from django.utils import timezone
from django.core.management import call_command

from apps.audit.models import AuditLog
from apps.notifications.models import Notification
from apps.notifications.services import notify_admins, send_pending_notifications
from apps.settings_app.models import PlatformSettings
from apps.support.models import SupportCase


def test_support_case_and_internal_note_are_audited(client_logged, school):
    response = client_logged.post(reverse("support:create"), {
        "school": school.pk, "title": "Cannot log in", "description": "Login fails",
        "category": "access", "priority": "high", "assigned_to": "",
    })
    assert response.status_code == 302
    case = SupportCase.objects.get(title="Cannot log in")
    response = client_logged.post(reverse("support:detail", args=[case.pk]), {
        "action": "note", "body": "Checked the tenant health endpoint.",
    })
    assert response.status_code == 302
    assert case.notes.count() == 1
    assert AuditLog.objects.filter(action="support.case.created", object_id=str(case.pk)).exists()
    assert AuditLog.objects.filter(action="support.case.note", object_id=str(case.pk)).exists()


def test_support_endpoints_reject_non_superuser(client, plain_user, school):
    client.force_login(plain_user)
    response = client.get(reverse("support:list"))
    assert response.status_code == 403


def test_reports_aggregate_real_records_and_export_safe_columns(client_logged, school):
    case = SupportCase.objects.create(
        school=school, title="Report fixture", description="Fixture",
        created_by=None,
    )
    response = client_logged.get(reverse("reports:index"))
    assert response.status_code == 200
    assert response.context["school_counts"][school.tenant_status] >= 1
    csv_response = client_logged.get(reverse("reports:index") + "?export=schools")
    assert csv_response.status_code == 200
    assert b"db_password" not in csv_response.content
    assert case.school.slug.encode() in csv_response.content


def test_reports_school_filter_handles_invalid_ids_and_filters_alerts(client_logged, school):
    from apps.monitoring.models import MonitoringResult

    MonitoringResult.objects.create(
        school=school, component="database", status="unhealthy", details={},
        checked_at=timezone.now(),
    )
    response = client_logged.get(reverse("reports:index"), {"school": str(school.pk)})
    assert response.status_code == 200
    assert len(response.context["alerts"]) == 1
    invalid = client_logged.get(reverse("reports:index"), {"school": "not-a-school-id"})
    assert invalid.status_code == 200


def test_school_csv_export_neutralizes_formula_cells(client_logged, school):
    school.name = "=HYPERLINK(\"https://bad.invalid\")"
    school.save(update_fields=["name"])
    response = client_logged.get(reverse("reports:index") + "?export=schools")
    assert response.status_code == 200
    assert b"'=HYPERLINK" in response.content


def test_monitoring_creates_alert_only_for_failure_and_state_change(school):
    from apps.monitoring.models import MonitoringResult
    from apps.monitoring.services import _record_result

    with patch("apps.notifications.services.notify_admins") as notify:
        _record_result(school=school, component="database", status="healthy", details={})
        notify.assert_not_called()
        _record_result(school=school, component="database", status="unhealthy", details={})
        assert notify.call_count == 1
        _record_result(school=school, component="database", status="unhealthy", details={})
        assert notify.call_count == 1
        _record_result(school=school, component="database", status="healthy", details={})
        assert notify.call_count == 2
    assert MonitoringResult.objects.filter(school=school, component="database").count() == 4


def test_platform_monitoring_distinguishes_helper_from_unknown_idle_worker(db):
    from apps.monitoring.services import _helper, _worker

    with patch("core.infrastructure.runner.call_provisioner", return_value={"pong": True}):
        assert _helper()["status"] == "healthy"
    assert _worker()["status"] == "unknown"


def test_demo_approaching_expiry_queues_deduplicated_notification(school, superuser):
    school.is_demo = True
    school.tenant_status = "active"
    school.demo_expires_at = timezone.now() + timedelta(days=2)
    school.save(update_fields=["is_demo", "tenant_status", "demo_expires_at"])
    call_command("close_expired_demos")
    key = f"demo-expiring:{school.pk}:{school.demo_expires_at.isoformat()}"
    assert Notification.objects.filter(event_key=key).count() == 1
    call_command("close_expired_demos")
    assert Notification.objects.filter(event_key=key).count() == 1


def test_admin_user_management_uses_django_admin(client_logged):
    response = client_logged.get(reverse("admin:auth_user_changelist"))
    assert response.status_code == 200


def test_non_superuser_cannot_enter_admin_user_management(client, plain_user):
    client.force_login(plain_user)
    response = client.get(reverse("admin:auth_user_changelist"))
    assert response.status_code == 403


def test_notifications_deduplicate_operational_event(superuser):
    first = notify_admins(
        title="Backup failed", message="Review backup history", level="error",
        event_key="backup:event-1:failed",
    )
    second = notify_admins(
        title="Backup failed", message="Review backup history", level="error",
        event_key="backup:event-1:failed",
    )
    assert len(first) == len(second) == 1
    assert Notification.objects.filter(event_key="backup:event-1:failed").count() == 1


def test_notifications_queue_and_retry_email_delivery(superuser):
    PlatformSettings.objects.update_or_create(
        pk=1, defaults={"email_notifications_enabled": True},
    )
    notify_admins(title="Service down", message="Review health", event_key="monitor:one")
    with patch("apps.notifications.services.send_mail", return_value=1) as sender:
        assert send_pending_notifications() == 1
    note = Notification.objects.get(event_key="monitor:one")
    assert note.email_status == Notification.EmailStatus.SENT
    assert note.email_sent_at is not None
    sender.assert_called_once()


def test_notification_email_failure_is_recorded_and_retried(superuser):
    PlatformSettings.objects.update_or_create(
        pk=1, defaults={"email_notifications_enabled": True},
    )
    notify_admins(title="Provisioning failed", message="Review job", event_key="provision:failed")
    with patch("apps.notifications.services.send_mail", side_effect=RuntimeError("SMTP unavailable")):
        assert send_pending_notifications() == 0
    note = Notification.objects.get(event_key="provision:failed")
    assert note.email_status == Notification.EmailStatus.FAILED
    assert note.email_attempts == 1
    assert note.next_attempt_at > timezone.now()
