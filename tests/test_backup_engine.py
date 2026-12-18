import hashlib
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.databases.models import DatabaseBackup, TenantDatabase
from apps.databases.services import (
    _execute_backup,
    create_backup,
    expire_old_backups,
    restore_backup,
    recover_stale_backups,
    schedule_due_backups,
)
from apps.schools.models import TenantStatus, BackupFrequency
from apps.settings_app.models import PlatformSettings
from apps.audit.models import AuditLog
from core.infrastructure.runner import ProvisionerError


@pytest.fixture
def registered_database(school):
    school.db_name = f"librya_{school.slug}_db"
    school.db_user = f"librya_{school.slug}_user"
    school.tenant_status = TenantStatus.ACTIVE
    school.save(update_fields=["db_name", "db_user", "tenant_status"])
    return TenantDatabase.objects.create(
        school=school, db_name=school.db_name, db_user=school.db_user,
    )


def _mark_verified(database, *, finished_at=None, expires_at=None, restore=False):
    when = finished_at or timezone.now()
    return DatabaseBackup.objects.create(
        database=database, status=DatabaseBackup.Status.COMPLETED,
        backup_type=DatabaseBackup.Type.MANUAL,
        artifact_id=__import__("uuid").uuid4(), file_path="private-internal-path",
        file_size_bytes=32, size_mb="0.00", sha256=hashlib.sha256(b"dump").hexdigest(),
        verified_at=when, finished_at=when, expires_at=expires_at,
        restore_in_progress=restore,
    )


def test_scheduler_is_idempotent_and_tracks_next_period(registered_database):
    now = timezone.now()
    assert schedule_due_backups(now=now) == 1
    assert schedule_due_backups(now=now + timedelta(minutes=10)) == 0
    backup = DatabaseBackup.objects.get(database=registered_database)
    assert backup.status == DatabaseBackup.Status.PENDING
    assert backup.backup_type == DatabaseBackup.Type.SCHEDULED
    assert AuditLog.objects.filter(action="backup.scheduled", object_id=str(backup.pk)).exists()
    registered_database.refresh_from_db()
    assert registered_database.next_backup_at is not None


def test_scheduler_skips_archived_and_disabled_tenants(registered_database):
    registered_database.school.tenant_status = TenantStatus.ARCHIVED
    registered_database.school.save(update_fields=["tenant_status"])
    assert schedule_due_backups() == 0
    assert not DatabaseBackup.objects.exists()


def test_duplicate_manual_backup_is_rejected(registered_database):
    create_backup(registered_database)
    with pytest.raises(ValueError, match="already queued or running"):
        create_backup(registered_database)
    assert DatabaseBackup.objects.filter(database=registered_database).count() == 1


def test_database_constraint_prevents_two_active_backups(registered_database):
    DatabaseBackup.objects.create(database=registered_database, status=DatabaseBackup.Status.PENDING)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            DatabaseBackup.objects.create(database=registered_database, status=DatabaseBackup.Status.RUNNING)


def test_weekly_policy_schedules_at_local_monday_boundary(registered_database):
    registered_database.school.backup_frequency = BackupFrequency.WEEKLY
    registered_database.school.save(update_fields=["backup_frequency"])
    now = timezone.now()
    assert schedule_due_backups(now=now) == 1
    backup = DatabaseBackup.objects.get(database=registered_database)
    assert timezone.localtime(backup.scheduled_for).weekday() == 0


def test_suspended_tenants_remain_backed_up_by_default(registered_database):
    registered_database.school.tenant_status = TenantStatus.SUSPENDED
    registered_database.school.save(update_fields=["tenant_status"])
    assert schedule_due_backups() == 1


def test_platform_can_explicitly_exclude_suspended_tenants(registered_database):
    registered_database.school.tenant_status = TenantStatus.SUSPENDED
    registered_database.school.save(update_fields=["tenant_status"])
    PlatformSettings.objects.create(backup_suspended_schools=False)
    assert schedule_due_backups() == 0


def test_backup_requires_independent_helper_artifact_verification(registered_database):
    backup = create_backup(registered_database)
    checksum = hashlib.sha256(b"verified dump").hexdigest()

    def helper(operation, params, timeout=None):
        if operation == "tenant_db_backup":
            return {
                "verified": True, "backup_id": str(backup.artifact_id),
                "database": registered_database.db_name,
                "slug": registered_database.school.slug,
                "file_size_bytes": 13, "sha256": checksum,
            }
        return {
            "verified": True, "backup_id": str(backup.artifact_id),
            "database": registered_database.db_name,
            "slug": registered_database.school.slug,
            "file_size_bytes": 13, "sha256": checksum,
            "path": "/var/backups/private/tenant.dump",
        }

    with patch("apps.databases.services.call_provisioner", side_effect=helper):
        result = _execute_backup(backup.pk)
    assert result.status == DatabaseBackup.Status.COMPLETED
    assert result.is_verified
    assert result.file_size_bytes == 13
    assert result.sha256 == checksum
    assert result.restore_tested_at is None
    assert AuditLog.objects.filter(action="backup.started", object_id=str(backup.pk)).exists()
    assert AuditLog.objects.filter(action="backup.completed", object_id=str(backup.pk)).exists()


@pytest.mark.parametrize("bad_response", [
    {"verified": False},
    {"verified": True, "file_size_bytes": 0, "sha256": "0" * 64},
    {"verified": True, "file_size_bytes": 10, "sha256": "bad"},
])
def test_missing_empty_or_invalid_artifact_fails_closed(registered_database, bad_response):
    backup = create_backup(registered_database)
    checksum = hashlib.sha256(b"valid dump").hexdigest()
    def helper(operation, params, timeout=None):
        if operation == "tenant_db_backup":
            return {"verified": True, "backup_id": str(backup.artifact_id),
                    "database": registered_database.db_name,
                    "slug": registered_database.school.slug,
                    "file_size_bytes": 10, "sha256": checksum}
        return {"backup_id": str(backup.artifact_id),
                "database": registered_database.db_name,
                "slug": registered_database.school.slug,
                **bad_response}
    with patch("apps.databases.services.call_provisioner", side_effect=helper):
        result = _execute_backup(backup.pk)
    assert result.status == DatabaseBackup.Status.FAILED
    assert not result.is_verified


def test_helper_failure_is_recorded_and_retry_is_possible(registered_database):
    backup = create_backup(registered_database)
    with patch("apps.databases.services.call_provisioner", side_effect=ProvisionerError("helper timeout")):
        result = _execute_backup(backup.pk)
    assert result.status == DatabaseBackup.Status.FAILED
    assert "helper timeout" in result.error
    assert result.attempts == 1
    assert result.next_retry_at is not None


def test_interrupted_backup_is_recovered_and_audited(registered_database, settings):
    settings.PROVISIONER_BACKUP_TIMEOUT = 100
    backup = DatabaseBackup.objects.create(
        database=registered_database, status=DatabaseBackup.Status.RUNNING,
        started_at=timezone.now() - timedelta(minutes=20), attempts=1,
    )
    assert recover_stale_backups() == 1
    backup.refresh_from_db()
    assert backup.status == DatabaseBackup.Status.FAILED
    assert backup.next_retry_at is not None
    assert AuditLog.objects.filter(action="backup.recovered", object_id=str(backup.pk)).exists()


def test_retention_never_deletes_latest_verified_backup(registered_database):
    old = _mark_verified(
        registered_database, finished_at=timezone.now() - timedelta(days=60),
        expires_at=timezone.now() - timedelta(days=1),
    )
    latest = _mark_verified(registered_database, finished_at=timezone.now())
    with patch("apps.databases.services.call_provisioner", side_effect=lambda operation, params, timeout=None: {
        "deleted": True, "backup_id": params["backup_id"],
        "database": params["db_name"], "slug": params["slug"],
    }) as helper:
        assert expire_old_backups() == 1
    old.refresh_from_db()
    latest.refresh_from_db()
    assert old.status == DatabaseBackup.Status.EXPIRED
    assert old.deletion_attempted_at is not None
    assert latest.status == DatabaseBackup.Status.COMPLETED
    helper.assert_called_once()


def test_retention_protects_backup_under_restore(registered_database):
    old = _mark_verified(
        registered_database, finished_at=timezone.now() - timedelta(days=60),
        expires_at=timezone.now() - timedelta(days=1), restore=True,
    )
    _mark_verified(registered_database, finished_at=timezone.now())
    with patch("apps.databases.services.call_provisioner") as helper:
        assert expire_old_backups() == 0
    old.refresh_from_db()
    assert old.status == DatabaseBackup.Status.COMPLETED
    helper.assert_not_called()


def test_retention_failure_keeps_backup_metadata_and_records_attempt(registered_database):
    old = _mark_verified(
        registered_database, finished_at=timezone.now() - timedelta(days=60),
        expires_at=timezone.now() - timedelta(days=1),
    )
    _mark_verified(registered_database, finished_at=timezone.now())
    with patch("apps.databases.services.call_provisioner", side_effect=ProvisionerError("identity mismatch")):
        assert expire_old_backups() == 0
    old.refresh_from_db()
    assert old.status == DatabaseBackup.Status.COMPLETED
    assert old.deletion_attempted_at is not None
    assert old.deletion_error


def test_restore_rejects_backup_from_another_tenant(registered_database):
    from apps.schools.models import School
    other_school = School.objects.create(
        name="Other School", slug="otherschool", email="other@example.com",
        subdomain="otherschool.librya.co.ke", db_name="librya_otherschool_db",
        db_user="librya_otherschool_user", tenant_status=TenantStatus.ACTIVE,
    )
    other = TenantDatabase.objects.create(
        school=other_school, db_name=other_school.db_name, db_user=other_school.db_user,
    )
    backup = _mark_verified(registered_database)
    with pytest.raises(ValueError):
        restore_backup(other, backup)


def test_manual_backup_view_requires_superuser(client, plain_user, registered_database):
    client.force_login(plain_user)
    response = client.post(reverse("databases:backup", args=[registered_database.pk]))
    assert response.status_code == 403
    assert not DatabaseBackup.objects.exists()


def test_backup_history_does_not_render_filesystem_path(client_logged, registered_database):
    backup = _mark_verified(registered_database)
    backup.error = "old error from /var/backups/librya/testschool/secret.dump"
    backup.save(update_fields=["error"])
    response = client_logged.get(reverse("databases:detail", args=[registered_database.pk]))
    assert response.status_code == 200
    assert b"/var/backups/librya/testschool/secret.dump" not in response.content
