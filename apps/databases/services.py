import logging
from django.conf import settings
from django.utils import timezone
from core.infrastructure.runner import call_provisioner, ProvisionerError
from .models import TenantDatabase, DatabaseBackup

logger = logging.getLogger("apps.databases")


def check_connection(db: TenantDatabase) -> dict:
    try:
        result = call_provisioner("tenant_db_size", {"db_name": db.db_name})
        return {"ok": True, "size_mb": result.get("size_mb")}
    except ProvisionerError as exc:
        return {"ok": False, "error": str(exc)}


def create_backup(db: TenantDatabase, initiated_by=None) -> DatabaseBackup:
    backup = DatabaseBackup.objects.create(
        database=db, file_path="", status=DatabaseBackup.Status.RUNNING
    )
    try:
        result = call_provisioner("tenant_db_backup", {"db_name": db.db_name})
        backup.file_path = result["path"]
        backup.size_mb = result.get("size_mb")
        backup.status = DatabaseBackup.Status.COMPLETED
        backup.save()
        db.last_backup_at = timezone.now()
        db.save(update_fields=["last_backup_at"])
        from apps.audit.services import record_audit
        record_audit(admin=initiated_by, action="backup.create",
                     object_type="TenantDatabase", object_id=str(db.pk),
                     success=True, details={"backup_id": str(backup.pk)})
    except Exception as exc:
        backup.status = DatabaseBackup.Status.FAILED
        backup.error = str(exc)[:1000]
        backup.save()
        logger.exception("Backup failed for %s", db.db_name)
        from apps.audit.services import record_audit
        record_audit(admin=initiated_by, action="backup.create",
                     object_type="TenantDatabase", object_id=str(db.pk),
                     success=False, details={"error": backup.error})
    return backup