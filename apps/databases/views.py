from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from core.mixins import require_superuser
from core.redaction import safe_error
from .models import TenantDatabase, DatabaseBackup
from .services import (
    check_connectivity,
    refresh_size,
    create_backup,
    restore_backup,
)


@require_superuser
def database_list(request):
    dbs = TenantDatabase.objects.select_related("school").order_by("-id")
    return render(request, "databases/list.html", {"databases": dbs})


@require_superuser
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


@require_superuser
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


@require_superuser
def backup_create(request, pk):
    db = get_object_or_404(TenantDatabase, pk=pk)
    if request.method != "POST":
        return render(request, "databases/confirm_backup.html", {"database": db})
    try:
        backup = create_backup(db, initiated_by=request.user)
        if backup.status == DatabaseBackup.Status.COMPLETED:
            messages.success(request, "Backup completed.")
        else:
            messages.error(request, f"Backup failed: {backup.error}")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("databases:detail", pk=db.pk)


@require_superuser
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