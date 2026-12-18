import logging
import logging
import re
import uuid
from datetime import datetime, time as datetime_time, timedelta
from decimal import Decimal
from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from apps.schools.models import TenantStatus, BackupFrequency
from apps.settings_app.models import PlatformSettings
from core.infrastructure.runner import call_provisioner, ProvisionerError
from core.redaction import safe_error
from core.services.audit import audit
from .models import DatabaseBackup, TenantDatabase

logger = logging.getLogger("apps.databases")

PILOT_DB = "librya_db"
CHECKSUM_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_BACKUP_ATTEMPTS = 3


def _backup_policy():
    policy = PlatformSettings.objects.filter(pk=1).first()
    return {
        "frequency": policy.default_backup_frequency if policy else "daily",
        "scheduled_retention": policy.scheduled_backup_retention_days if policy else 30,
        "manual_retention": policy.manual_backup_retention_days if policy else 90,
        "include_suspended": policy.backup_suspended_schools if policy else True,
    }


def _period_start(now, frequency):
    local_now = timezone.localtime(now)
    day = local_now.date()
    if frequency == "weekly":
        day -= timedelta(days=day.weekday())
    return timezone.make_aware(datetime.combine(day, datetime_time.min), timezone.get_current_timezone())


def _next_period(period, frequency):
    return period + timedelta(days=7 if frequency == "weekly" else 1)


def _safe_backup_error(exc, limit=1000):
    message = safe_error(exc, limit)
    return re.sub(r"(?:[A-Za-z]:)?/(?:[^\s/:]+/)+[^\s/:]*", "[backup path]", message)


def _validate_registered_database(db):
    from core.infrastructure.validators import validate_tenant_db_for_slug, tenant_db_names
    school = db.school
    if db.db_name == PILOT_DB or school.db_name == PILOT_DB:
        raise ValueError("Protected pilot database is not managed by this backup subsystem.")
    if school.tenant_status not in {TenantStatus.ACTIVE, TenantStatus.SUSPENDED}:
        raise ValueError("Tenant is not in a backup-eligible state.")
    validate_tenant_db_for_slug(db.db_name, school.slug)
    expected_db, expected_user = tenant_db_names(school.slug)
    if db.db_name != expected_db or school.db_name != expected_db:
        raise ValueError("Database is not registered to this tenant.")
    if db.db_user != expected_user or school.db_user != expected_user:
        raise ValueError("Database user is not registered to this tenant.")
    return school


def check_connectivity(db: TenantDatabase) -> dict:
    """
    Cheap liveness check. Cache 30 s to avoid hammering the helper
    on every page load (M1).
    """
    if db.db_name == PILOT_DB:
        return {"ok": False, "error": "Refusing to check pilot database."}

    key = f"dbconn:{db.pk}"
    cached = cache.get(key)
    if cached is not None:
        return cached

    try:
        result = call_provisioner("tenant_db_connectivity", {
            "db_name": db.db_name, "slug": db.school.slug,
            "db_user": db.db_user, "db_password": db.school.db_password,
        }, timeout=10)
        out = {"ok": bool(result.get("connected"))}
        cache.set(key, out, 30)
        return out
    except ProvisionerError as exc:
        out = {"ok": False, "error": safe_error(exc, 200)}
        cache.set(key, out, 10)
        return out


def refresh_size(db: TenantDatabase) -> dict:
    if db.db_name == PILOT_DB:
        return {"ok": False, "error": "Refusing to size pilot database."}
    try:
        result = call_provisioner("tenant_db_size", {
            "db_name": db.db_name, "slug": db.school.slug,
        }, timeout=20)
        size = result.get("size_mb")
        TenantDatabase.objects.filter(pk=db.pk).update(
            size_mb=size, updated_at=timezone.now()
        )
        return {"ok": True, "size_mb": size}
    except ProvisionerError as exc:
        return {"ok": False, "error": safe_error(exc, 200)}


def create_backup(db: TenantDatabase, initiated_by=None) -> DatabaseBackup:
    try:
        with transaction.atomic():
            locked_db = TenantDatabase.objects.select_for_update().select_related("school").get(pk=db.pk)
            _validate_registered_database(locked_db)
            backup = DatabaseBackup.objects.create(
                database=locked_db, backup_type=DatabaseBackup.Type.MANUAL,
                status=DatabaseBackup.Status.PENDING, triggered_by=initiated_by,
            )
    except IntegrityError as exc:
        raise ValueError("A backup for this tenant is already queued or running.") from exc
    audit(admin=initiated_by, action="backup.manual.queued",
          object_type="DatabaseBackup", object_id=str(backup.pk), success=True,
          details={"tenant": locked_db.school.slug})
    return backup


def _execute_backup(backup_id):
    try:
        with transaction.atomic():
            database_id = DatabaseBackup.objects.only("database_id").get(pk=backup_id).database_id
            database = TenantDatabase.objects.select_for_update().select_related("school").get(
                pk=database_id
            )
            backup = DatabaseBackup.objects.select_for_update().get(pk=backup_id)
            if backup.status != DatabaseBackup.Status.PENDING:
                return backup
            school = _validate_registered_database(database)
            if school.tenant_status not in {TenantStatus.ACTIVE, TenantStatus.SUSPENDED}:
                raise ValueError("Tenant is not in a backup-eligible state.")
            backup.status = DatabaseBackup.Status.RUNNING
            backup.started_at = timezone.now()
            backup.attempts += 1
            backup.next_retry_at = None
            backup.error = ""
            backup.save(update_fields=["status", "started_at", "attempts", "next_retry_at", "error"])
    except Exception as exc:
        now = timezone.now()
        DatabaseBackup.objects.filter(pk=backup_id, status=DatabaseBackup.Status.PENDING).update(
            status=DatabaseBackup.Status.FAILED, error=_safe_backup_error(exc, 1000),
            finished_at=now,
        )
        audit(admin=None, action="backup.failed", object_type="DatabaseBackup",
              object_id=str(backup_id), success=False, details={"error": _safe_backup_error(exc, 500)})
        return DatabaseBackup.objects.get(pk=backup_id)

    audit(admin=backup.triggered_by, action="backup.started",
          object_type="DatabaseBackup", object_id=str(backup.pk), success=True,
          details={"tenant": school.slug, "type": backup.backup_type})

    try:
        params = {
            "db_name": database.db_name, "slug": school.slug,
            "backup_id": str(backup.artifact_id),
        }
        created = call_provisioner(
            "tenant_db_backup", params, timeout=settings.PROVISIONER_BACKUP_TIMEOUT,
        )
        if (created.get("verified") is not True
                or created.get("backup_id") != str(backup.artifact_id)
                or created.get("database") != database.db_name
                or created.get("slug") != school.slug):
            raise ProvisionerError("Backup helper returned mismatched tenant identity.")
        verified = call_provisioner(
            "tenant_db_backup_verify",
            {**params, "expected_sha256": created.get("sha256", "")},
            timeout=90,
        )
        size = verified.get("file_size_bytes")
        checksum = verified.get("sha256", "")
        if (verified.get("verified") is not True or size != created.get("file_size_bytes")
                or not isinstance(size, int) or size <= 0
                or not CHECKSUM_RE.fullmatch(checksum)
                or checksum != created.get("sha256")
                or verified.get("backup_id") != str(backup.artifact_id)
                or verified.get("database") != database.db_name
                or verified.get("slug") != school.slug):
            raise ProvisionerError("Backup artifact verification did not match the request.")
        now = timezone.now()
        policy = _backup_policy()
        retention = (school.backup_retention_days or policy["scheduled_retention"]
                     if backup.backup_type == DatabaseBackup.Type.SCHEDULED
                     else policy["manual_retention"])
        with transaction.atomic():
            locked = DatabaseBackup.objects.select_for_update().get(pk=backup.pk)
            if locked.status != DatabaseBackup.Status.RUNNING:
                raise ProvisionerError("Backup execution ownership was lost.")
            locked.file_path = f"{school.slug}/{backup.artifact_id}.dump"
            locked.file_size_bytes = size
            locked.size_mb = (Decimal(size) / Decimal(1024 * 1024)).quantize(Decimal("0.01"))
            locked.sha256 = checksum
            locked.verified_at = now
            locked.expires_at = now + timedelta(days=retention)
            locked.status = DatabaseBackup.Status.COMPLETED
            locked.finished_at = now
            locked.error = ""
            locked.save()
            TenantDatabase.objects.filter(pk=database.pk).update(
                last_backup_at=now, updated_at=now,
            )
        audit(admin=backup.triggered_by, action="backup.completed",
              object_type="DatabaseBackup", object_id=str(backup.pk), success=True,
              details={"tenant": school.slug, "size_bytes": size, "sha256": checksum})
        from apps.notifications.services import notify_admins
        notify_admins(
            title="Tenant backup completed",
            message=f"A verified backup completed for {school.slug}.",
            level="success", event_key=f"backup:{backup.pk}:completed",
        )
    except Exception as exc:
        logger.error("Backup failed for backup=%s tenant=%s error=%s",
                     backup.pk, school.slug, _safe_backup_error(exc, 500))
        now = timezone.now()
        with transaction.atomic():
            locked = DatabaseBackup.objects.select_for_update().get(pk=backup.pk)
            locked.status = DatabaseBackup.Status.FAILED
            locked.error = _safe_backup_error(exc, 1000)
            locked.finished_at = now
            locked.next_retry_at = (now + timedelta(hours=min(6 * (2 ** (locked.attempts - 1)), 48))
                                    if locked.attempts < MAX_BACKUP_ATTEMPTS else None)
            locked.save(update_fields=["status", "error", "finished_at", "next_retry_at"])
        audit(admin=backup.triggered_by, action="backup.failed",
              object_type="DatabaseBackup", object_id=str(backup.pk), success=False,
              details={"tenant": school.slug, "error": _safe_backup_error(exc, 500)})
        from apps.notifications.services import notify_admins
        notify_admins(
            title="Tenant backup failed",
            message=f"Backup {backup.pk} failed for {school.slug}; review Central Admin backup history.",
            level="error", event_key=f"backup:{backup.pk}:failed",
        )
    return DatabaseBackup.objects.get(pk=backup.pk)


def process_pending_backups(limit=20, should_stop=None):
    recover_stale_backups()
    processed = 0
    ids = list(DatabaseBackup.objects.filter(status=DatabaseBackup.Status.PENDING)
                .order_by("created_at").values_list("pk", flat=True)[:limit])
    for backup_id in ids:
        if should_stop and should_stop():
            break
        try:
            _execute_backup(backup_id)
            processed += 1
        except Exception:
            logger.exception("Could not execute queued backup %s", backup_id)
    return processed


def recover_stale_backups(now=None):
    now = now or timezone.now()
    stale_before = now - timedelta(seconds=settings.PROVISIONER_BACKUP_TIMEOUT + 300)
    stale = DatabaseBackup.objects.filter(status=DatabaseBackup.Status.RUNNING).filter(
        Q(started_at__lt=stale_before)
        | Q(started_at__isnull=True, created_at__lt=stale_before)
    ).values_list("pk", flat=True)
    recovered = 0
    for backup_id in stale:
        with transaction.atomic():
            backup = DatabaseBackup.objects.select_for_update().filter(
                pk=backup_id, status=DatabaseBackup.Status.RUNNING,
            ).first()
            if not backup:
                continue
            backup.status = DatabaseBackup.Status.FAILED
            backup.finished_at = now
            backup.error = "Worker lease expired while the backup was running."
            backup.next_retry_at = (now + timedelta(hours=min(6 * (2 ** (backup.attempts - 1)), 48))
                                    if backup.attempts < MAX_BACKUP_ATTEMPTS else None)
            backup.save(update_fields=["status", "finished_at", "error", "next_retry_at"])
            recovered += 1
        audit(admin=None, action="backup.recovered", object_type="DatabaseBackup",
              object_id=str(backup_id), success=True,
              details={"attempts": backup.attempts})
        audit(admin=None, action="backup.failed", object_type="DatabaseBackup",
              object_id=str(backup_id), success=False,
              details={"reason": "stale backup worker recovered"})
    return recovered


def schedule_due_backups(now=None):
    now = now or timezone.now()
    policy = _backup_policy()
    scheduled = 0
    databases = TenantDatabase.objects.select_related("school").filter(
        school__tenant_status__in=[TenantStatus.ACTIVE, TenantStatus.SUSPENDED],
    ).order_by("school_id")
    for db in databases.iterator():
        try:
            school = db.school
            _validate_registered_database(db)
            if school.tenant_status == TenantStatus.SUSPENDED and not policy["include_suspended"]:
                continue
            frequency = school.backup_frequency
            if frequency == BackupFrequency.INHERIT:
                frequency = policy["frequency"]
            if frequency == BackupFrequency.DISABLED:
                continue
            period = _period_start(now, frequency)
            with transaction.atomic():
                locked_db = TenantDatabase.objects.select_for_update().get(pk=db.pk)
                existing = DatabaseBackup.objects.select_for_update().filter(
                    database=locked_db, backup_type=DatabaseBackup.Type.SCHEDULED,
                    scheduled_for=period,
                ).first()
                if existing:
                    if (existing.status == DatabaseBackup.Status.FAILED
                            and existing.attempts < MAX_BACKUP_ATTEMPTS
                            and existing.next_retry_at and existing.next_retry_at <= now):
                        existing.status = DatabaseBackup.Status.PENDING
                        existing.error = ""
                        existing.save(update_fields=["status", "error"])
                        scheduled += 1
                    continue
                scheduled_backup = DatabaseBackup.objects.create(
                    database=locked_db, backup_type=DatabaseBackup.Type.SCHEDULED,
                    scheduled_for=period, status=DatabaseBackup.Status.PENDING,
                    expires_at=now + timedelta(days=policy["scheduled_retention"]),
                )
                TenantDatabase.objects.filter(pk=locked_db.pk).update(
                    next_backup_at=_next_period(period, frequency), updated_at=now,
                )
                scheduled += 1
                audit(admin=None, action="backup.scheduled",
                      object_type="DatabaseBackup", object_id=str(scheduled_backup.pk), success=True,
                      details={"tenant": school.slug, "period": period.isoformat(),
                               "frequency": frequency})
        except IntegrityError:
            # Another scheduler inserted the same tenant period concurrently.
            continue
        except Exception:
            logger.exception("Unable to schedule backup for tenant %s", db.school.slug)
    return scheduled


def run_backup_cycle(limit=20, should_stop=None):
    recover_stale_backups()
    scheduled = schedule_due_backups()
    processed = process_pending_backups(limit=limit, should_stop=should_stop)
    stopped = bool(should_stop and should_stop())
    expired = 0 if stopped else expire_old_backups(limit=limit)
    return {"scheduled": scheduled, "processed": processed,
            "retention_processed": expired, "stopped": stopped}


def expire_old_backups(now=None, limit=100):
    now = now or timezone.now()
    candidates = DatabaseBackup.objects.filter(
        status=DatabaseBackup.Status.COMPLETED, verified_at__isnull=False,
        expires_at__lte=now,
    ).select_related("database__school").order_by("expires_at")[:limit]
    removed = 0
    for candidate in candidates:
        try:
            with transaction.atomic():
                db = TenantDatabase.objects.select_for_update().get(pk=candidate.database_id)
                backup = DatabaseBackup.objects.select_for_update().get(pk=candidate.pk)
                if backup.restore_in_progress:
                    restore_stale_before = now - timedelta(
                        seconds=settings.PROVISIONER_RESTORE_TIMEOUT + 300
                    )
                    if backup.restore_started_at and backup.restore_started_at <= restore_stale_before:
                        backup.restore_in_progress = False
                        backup.restore_started_at = None
                        backup.save(update_fields=["restore_in_progress", "restore_started_at"])
                        audit(admin=None, action="backup.restore.recovered",
                              object_type="DatabaseBackup", object_id=str(backup.pk),
                              success=True, details={"tenant": db.school.slug})
                    else:
                        continue
                if backup.status != DatabaseBackup.Status.COMPLETED:
                    continue
                latest = (DatabaseBackup.objects.filter(
                    database=db, status=DatabaseBackup.Status.COMPLETED,
                    verified_at__isnull=False,
                ).order_by("-finished_at", "-created_at").values_list("pk", flat=True).first())
                if latest == backup.pk:
                    continue
                backup.deletion_attempted_at = now
                backup.deletion_error = ""
                backup.save(update_fields=["deletion_attempted_at", "deletion_error"])
                audit(admin=None, action="backup.retention.attempted",
                      object_type="DatabaseBackup", object_id=str(backup.pk), success=True,
                      details={"tenant": db.school.slug})
                # Hold the tenant DB row lock during helper verification/deletion to fence concurrent restores.
                result = call_provisioner("tenant_db_backup_delete", {
                    "db_name": db.db_name, "slug": db.school.slug,
                    "backup_id": str(backup.artifact_id), "sha256": backup.sha256,
                }, timeout=90)
                if (result.get("deleted") is not True
                        or result.get("backup_id") != str(backup.artifact_id)
                        or result.get("database") != db.db_name
                        or result.get("slug") != db.school.slug):
                    raise ProvisionerError("Helper did not confirm the requested artifact deletion.")
                backup.status = DatabaseBackup.Status.EXPIRED
                backup.file_path = ""
                backup.save(update_fields=["status", "file_path"])
                audit(admin=None, action="backup.retention.deleted",
                      object_type="DatabaseBackup", object_id=str(backup.pk), success=True,
                      details={"tenant": db.school.slug, "backup_id": str(backup.artifact_id)})
                try:
                    from apps.notifications.services import notify_admins
                    notify_admins(
                        title="Expired tenant backup removed",
                        message=f"An expired backup for {db.school.slug} was safely removed.",
                        level="info", event_key=f"backup:{backup.pk}:retention-deleted",
                    )
                except Exception:
                    logger.exception("Could not queue backup retention notification id=%s", backup.pk)
                removed += 1
        except Exception as exc:
            logger.error("Backup retention deletion failed for %s: %s",
                         candidate.pk, _safe_backup_error(exc, 500))
            DatabaseBackup.objects.filter(pk=candidate.pk).update(
                deletion_attempted_at=now, deletion_error=_safe_backup_error(exc, 500),
            )
            audit(admin=None, action="backup.retention.failed",
                  object_type="DatabaseBackup", object_id=str(candidate.pk), success=False,
                  details={"error": _safe_backup_error(exc, 500)})
            try:
                from apps.notifications.services import notify_admins
                notify_admins(
                    title="Tenant backup retention failed",
                    message=f"Retention could not remove an expired backup for {candidate.database.school.slug}.",
                    level="error", event_key=f"backup:{candidate.pk}:retention-failed",
                )
            except Exception:
                logger.exception("Could not queue backup retention failure notification id=%s", candidate.pk)
    return removed


def restore_backup(db: TenantDatabase, backup: DatabaseBackup,
                   initiated_by=None) -> dict:
    """
    Restore to a NEW database. Never overwrites the live database.
    Cutover must be a separate, explicitly-approved operation.
    """
    with transaction.atomic():
        locked_db = TenantDatabase.objects.select_for_update().select_related("school").get(pk=db.pk)
        _validate_registered_database(locked_db)
        locked = DatabaseBackup.objects.select_for_update().get(pk=backup.pk)
        if locked.database_id != locked_db.pk:
            raise ValueError("Backup does not belong to this database.")
        if not locked.is_verified or locked.restore_in_progress:
            raise ValueError("Only verified backups not currently restoring can be restored.")
        locked.restore_in_progress = True
        locked.restore_started_at = timezone.now()
        locked.save(update_fields=["restore_in_progress", "restore_started_at"])
    try:
        identity_params = {
            "db_name": locked_db.db_name, "slug": locked_db.school.slug,
            "backup_id": str(locked.artifact_id),
            "expected_sha256": locked.sha256,
        }
        artifact = call_provisioner("tenant_db_backup_verify", identity_params, timeout=90)
        if (artifact.get("verified") is not True or artifact.get("sha256") != locked.sha256
                or artifact.get("file_size_bytes") != locked.file_size_bytes
                or artifact.get("backup_id") != str(locked.artifact_id)
                or artifact.get("database") != locked_db.db_name
                or artifact.get("slug") != locked_db.school.slug):
            raise ProvisionerError("Backup failed restore-readiness verification.")
        result = call_provisioner("tenant_db_restore", {
            "db_name": locked_db.db_name,
            "db_user": locked_db.db_user,
            "slug": locked_db.school.slug,
            "backup_id": str(locked.artifact_id),
            "expected_sha256": locked.sha256,
        }, timeout=settings.PROVISIONER_RESTORE_TIMEOUT)
        restore_name = result.get("restore_db", "")
        expected_restore_pattern = (
            r"^librya_[a-z0-9_]{1,50}_db_restore_\d{8}_\d{6}_[a-f0-9]{8}$"
        )
        if (result.get("verified") is not True
                or result.get("owner") != locked_db.db_user
                or result.get("source_db") != locked_db.db_name
                or result.get("slug") != locked_db.school.slug
                or not re.fullmatch(expected_restore_pattern, restore_name)):
            raise ProvisionerError("Restored database was not verified.")
        with transaction.atomic():
            locked = DatabaseBackup.objects.select_for_update().get(pk=locked.pk)
            locked.restore_tested_at = timezone.now()
            locked.restore_in_progress = False
            locked.restore_started_at = None
            locked.save(update_fields=["restore_tested_at", "restore_in_progress", "restore_started_at"])
        audit(admin=initiated_by, action="backup.restore_to_temp",
              object_type="TenantDatabase", object_id=str(db.pk),
              success=True, details={"restore_db": result.get("restore_db", "")})
        try:
            from apps.notifications.services import notify_admins
            tested_at = timezone.now()
            notify_admins(
                title="Backup restore test completed",
                message=f"A verified backup for {locked_db.school.slug} was restored to an isolated database.",
                level="success",
                event_key=f"backup:{locked.pk}:restore-tested:{tested_at.isoformat()}",
            )
        except Exception:
            logger.exception("Could not queue backup restore notification id=%s", locked.pk)
        return {"ok": True, "restore_db": result.get("restore_db")}
    except Exception as exc:
        msg = _safe_backup_error(exc, 500)
        DatabaseBackup.objects.filter(pk=locked.pk).update(
            restore_in_progress=False, restore_started_at=None,
        )
        audit(admin=initiated_by, action="backup.restore_to_temp",
              object_type="TenantDatabase", object_id=str(db.pk),
              success=False, details={"error": msg})
        try:
            from apps.notifications.services import notify_admins
            notify_admins(
                title="Backup restore test failed",
                message=f"An isolated backup restore test failed for {locked_db.school.slug}.",
                level="error",
                event_key=f"backup:{locked.pk}:restore-failed:{timezone.now().isoformat()}",
            )
        except Exception:
            logger.exception("Could not queue backup restore failure notification id=%s", locked.pk)
        return {"ok": False, "error": msg}
