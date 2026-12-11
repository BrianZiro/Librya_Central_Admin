import logging
from django.utils import timezone
from core.infrastructure.runner import call_provisioner, ProvisionerError
from core.redaction import safe_error
from core.services.audit import audit
from .models import TenantDatabase, DatabaseBackup

logger = logging.getLogger("apps.databases")


def check_connection(db: TenantDatabase) -> dict:
    if db.db_name == "librya_db":
        return {"ok": False, "error": "Refusing to check pilot database."}
    try:
        result = call_provisioner("tenant_db_size", {"db_name": db.db_name})
        size = result.get("size_mb")
        TenantDatabase.objects.filter(pk=db.pk).update(
            size_mb=size, updated_at=timezone.now()
        )
        return {"ok": True, "size_mb": size}
    except ProvisionerError as exc:
        return {"ok": False, "error": safe_error(exc, 300)}


def create_backup(db: TenantDatabase, initiated_by=None) -> DatabaseBackup:
    if db.db_name == "librya_db":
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