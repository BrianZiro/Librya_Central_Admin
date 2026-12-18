import pytest
from unittest.mock import patch
from apps.provisioning.models import JobStatus
from apps.provisioning.services import execute_job
from apps.schools.lifecycle import reactivate_school, suspend_school
from apps.services.models import TenantService
from apps.databases.models import TenantDatabase
from apps.subscriptions.models import Subscription, SubscriptionPlan


@patch("apps.provisioning.services.call_provisioner")
def test_active_only_after_health(mock_prov, school, superuser):
    from apps.provisioning.models import ProvisioningJob
    def fake(op, params=None, timeout=None):
        if op == "allocate_port":
            return {"port": 8123}
        if op == "create_tenant_database":
            return {"verified": True}
        if op == "create_tenant_role":
            return {"verified": True}
        if op == "tenant_db_connectivity":
            return {"connected": True}
        if op == "systemctl_tenant_action":
            return {"ok": True, "active": True}
        if op == "tenant_health_check":
            return {"healthy": False, "detail": "timeout"}
        return {}
    mock_prov.side_effect = fake

    job = ProvisioningJob.objects.create(
        school=school, initiator=superuser,
        status=JobStatus.CLAIMED, worker_id="w-A",
        admin_email="", admin_full_name="",
    )
    execute_job(str(job.pk), "w-A")
    job.refresh_from_db()
    school.refresh_from_db()
    assert job.status == JobStatus.FAILED
    assert school.tenant_status == "failed"


@pytest.mark.django_db
def test_school_reactivation_requires_paid_subscription(school, superuser):
    school.tenant_status = "suspended"
    school.save(update_fields=["tenant_status", "updated_at"])

    with pytest.raises(ValueError, match="subscription"):
        reactivate_school(school=school, admin_user=superuser)

    school.refresh_from_db()
    assert school.tenant_status == "suspended"


@pytest.mark.django_db
def test_school_suspension_stops_service_before_status_change(school, superuser):
    school.service_name = f"librya-{school.slug}"
    school.app_port = 8123
    school.save(update_fields=["service_name", "app_port", "updated_at"])
    service = TenantService.objects.create(
        school=school, service_name=school.service_name, port=school.app_port,
    )
    with patch("apps.schools.lifecycle.perform_action", return_value={"ok": True}) as action:
        suspend_school(school=school, admin_user=superuser)

    school.refresh_from_db()
    assert school.tenant_status == "suspended"
    assert action.call_args.args == (service, "stop")


@pytest.mark.django_db
def test_school_reactivation_requires_all_entitlements_and_health(school, superuser):
    from datetime import timedelta
    from django.utils import timezone

    school.tenant_status = "suspended"
    school.db_name = f"librya_{school.slug}_db"
    school.db_user = f"librya_{school.slug}_user"
    school.service_name = f"librya-{school.slug}"
    school.app_port = 8123
    school.subdomain = f"{school.slug}.librya.co.ke"
    school.save()
    TenantDatabase.objects.create(
        school=school, db_name=school.db_name, db_user=school.db_user,
    )
    service = TenantService.objects.create(
        school=school, service_name=school.service_name, port=school.app_port,
    )
    plan = SubscriptionPlan.objects.create(
        name="Test plan", monthly_price=10, annual_price=100,
    )
    Subscription.objects.create(
        school=school, plan=plan,
        start_date=timezone.localdate(),
        expiry_date=timezone.localdate() + timedelta(days=30),
        status=Subscription.Status.ACTIVE,
        payment_status=Subscription.PaymentStatus.PAID,
    )

    with patch("apps.schools.lifecycle.check_connectivity", return_value={"ok": True}), \
            patch("apps.schools.lifecycle.check_hostname", return_value={"configured": True}), \
            patch("apps.schools.lifecycle.perform_action", return_value={"ok": True}) as action, \
            patch("apps.schools.lifecycle.check_health", return_value={"healthy": True}):
        reactivate_school(school=school, admin_user=superuser)

    school.refresh_from_db()
    assert school.tenant_status == "active"
    assert action.call_args.args == (service, "start")
