from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from core.mixins import require_permission
from core.redaction import safe_error
from .models import TenantDatabase, DatabaseBackup
from .services import (
    check_connectivity,
    refresh_size,
    create_backup,
    restore_backup,
)


@require_permission("schools.manage_school_operations")
def database_list(request):
    dbs = TenantDatabase.objects.select_related("school").order_by("-id")
    return render(request, "databases/list.html", {"databases": dbs})


@require_permission("schools.manage_school_operations")
def database_detail(request, pk):
    db = get_object_or_404(TenantDatabase.objects.select_related("school"), pk=pk)

    # Cheap connectivity check (cached 30s). Do NOT hit size on page load.
    conn = check_connectivity(db)

    # Size is refreshed on explicit action, not on GET.
    backups = db.backups.all()[:20]
    return render(request, "databases/detail.html", {
        "database": db,
        "connection": conn,
        "backups": backups,
    })


@require_permission("schools.manage_school_operations")
def database_refresh_size(request, pk):
    db = get_object_or_404(TenantDatabase, pk=pk)
    if request.method != "POST":
        return redirect("databases:detail", pk=db.pk)
    result = refresh_size(db)
    if result.get("ok"):
        messages.success(request, f"Size: {result.get('size_mb')} MB")
    else:
        messages.error(request, f"Could not read size: {result.get('error')}")
    return redirect("databases:detail", pk=db.pk)


@require_permission("schools.manage_school_operations")
def backup_create(request, pk):
    db = get_object_or_404(TenantDatabase, pk=pk)
    if request.method != "POST":
        return render(request, "databases/confirm_backup.html", {"database": db})
    try:
        backup = create_backup(db, initiated_by=request.user)
        messages.success(request, "Backup queued. Its result will appear in backup history.")
    except Exception as exc:
        error = safe_error(exc, 200)
        from core.services.audit import audit
        audit(admin=request.user, action="backup.manual.rejected",
              object_type="TenantDatabase", object_id=str(db.pk), success=False,
              details={"error": error}, request=request)
        messages.error(request, f"Could not queue backup: {error}")
    return redirect("databases:detail", pk=db.pk)


@require_permission("schools.manage_school_operations")
def backup_restore(request, pk, backup_pk):
    db = get_object_or_404(TenantDatabase, pk=pk)
    backup = get_object_or_404(DatabaseBackup, pk=backup_pk, database=db)

    if request.method != "POST":
        return render(request, "databases/confirm_restore.html", {
            "database": db, "backup": backup,
        })

    result = restore_backup(db, backup, initiated_by=request.user)
    if result.get("ok"):
        messages.success(
            request,
            f"Restored to temporary database '{result['restore_db']}'. "
            f"Cutover is not performed automatically.",
        )
    else:
        messages.error(request, f"Restore failed: {result.get('error')}")
    return redirect("databases:detail", pk=db.pk)


@require_permission("schools.manage_school_operations")
def backup_retry(request, pk, backup_pk):
    db = get_object_or_404(TenantDatabase, pk=pk)
    if request.method != "POST":
        return redirect("databases:detail", pk=db.pk)
    with transaction.atomic():
        TenantDatabase.objects.select_for_update().get(pk=db.pk)
        backup = get_object_or_404(
            DatabaseBackup.objects.select_for_update(), pk=backup_pk, database=db,
        )
        if backup.status != DatabaseBackup.Status.FAILED or backup.attempts >= 3:
            from core.services.audit import audit
            audit(admin=request.user, action="backup.retry.rejected",
                  object_type="DatabaseBackup", object_id=str(backup.pk), success=False,
                  details={"reason": "not eligible"}, request=request)
            messages.error(request, "This backup is not eligible for retry.")
            return redirect("databases:detail", pk=db.pk)
        if DatabaseBackup.objects.filter(
            database=db, status__in=[DatabaseBackup.Status.PENDING, DatabaseBackup.Status.RUNNING],
        ).exclude(pk=backup.pk).exists():
            messages.error(request, "Another backup for this tenant is already queued or running.")
            return redirect("databases:detail", pk=db.pk)
        backup.status = DatabaseBackup.Status.PENDING
        backup.error = ""
        backup.next_retry_at = None
        backup.save(update_fields=["status", "error", "next_retry_at"])
    from core.services.audit import audit
    audit(admin=request.user, action="backup.retry.queued",
          object_type="DatabaseBackup", object_id=str(backup.pk), success=True,
          details={"tenant": db.school.slug}, request=request)
    messages.success(request, "Backup retry queued.")
    return redirect("databases:detail", pk=db.pk)
