import logging
from django.core.cache import cache
from django.utils import timezone
from core.infrastructure.runner import call_provisioner, ProvisionerError
from core.redaction import safe_error
from core.services.audit import audit
from .models import DatabaseBackup, TenantDatabase

logger = logging.getLogger("apps.databases")

PILOT_DB = "librya_db"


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
        result = call_provisioner("tenant_db_connectivity", {"db_name": db.db_name})
        out = {"ok": bool(result.get("ok"))}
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
        result = call_provisioner("tenant_db_size", {"db_name": db.db_name})
        size = result.get("size_mb")
        TenantDatabase.objects.filter(pk=db.pk).update(
            size_mb=size, updated_at=timezone.now()
        )
        return {"ok": True, "size_mb": size}
    except ProvisionerError as exc:
        return {"ok": False, "error": safe_error(exc, 200)}


def create_backup(db: TenantDatabase, initiated_by=None) -> DatabaseBackup:
    if db.db_name == PILOT_DB:
        raise ValueError("Refusing to back up pilot database.")

    backup = DatabaseBackup.objects.create(
        database=db, status=DatabaseBackup.Status.RUNNING, triggered_by=initiated_by,
    )
    try:
        result = call_provisioner("tenant_db_backup", {"db_name": db.db_name})
        path = result.get("path", "")
        size = result.get("size_mb")
        if not path:
            raise ProvisionerError("Backup helper returned no file path.")

        backup.file_path = path
        backup.size_mb = size
        backup.status = DatabaseBackup.Status.COMPLETED
        backup.finished_at = timezone.now()
        backup.save()

        TenantDatabase.objects.filter(pk=db.pk).update(
            last_backup_at=timezone.now(), updated_at=timezone.now()
        )
        audit(admin=initiated_by, action="backup.create",
              object_type="TenantDatabase", object_id=str(db.pk),
              success=True, details={"backup_id": str(backup.pk), "size_mb": str(size)})
    except Exception as exc:
        backup.status = DatabaseBackup.Status.FAILED
        backup.error = safe_error(exc, 1000)
        backup.finished_at = timezone.now()
        backup.save()
        logger.exception("Backup failed for %s", db.db_name)
        audit(admin=initiated_by, action="backup.create",
              object_type="TenantDatabase", object_id=str(db.pk),
              success=False, details={"error": backup.error})

    return backup


def restore_backup(db: TenantDatabase, backup: DatabaseBackup,
                   initiated_by=None) -> dict:
    """
    Restore to a NEW database. Never overwrites the live database.
    Cutover must be a separate, explicitly-approved operation.
    """
    if db.db_name == PILOT_DB:
        raise ValueError("Refusing to restore pilot database.")
    if backup.database_id != db.pk:
        raise ValueError("Backup does not belong to this database.")
    if backup.status != DatabaseBackup.Status.COMPLETED:
        raise ValueError("Cannot restore from an incomplete backup.")

    try:
        result = call_provisioner("tenant_db_restore", {
            "db_name": db.db_name,
            "backup_path": backup.file_path,
        })
        audit(admin=initiated_by, action="backup.restore_to_temp",
              object_type="TenantDatabase", object_id=str(db.pk),
              success=True, details={"restore_db": result.get("restore_db", "")})
        return {"ok": True, "restore_db": result.get("restore_db")}
    except ProvisionerError as exc:
        msg = safe_error(exc, 500)
        audit(admin=initiated_by, action="backup.restore_to_temp",
              object_type="TenantDatabase", object_id=str(db.pk),
              success=False, details={"error": msg})
        return {"ok": False, "error": msg}