from django.shortcuts import render, get_object_or_404, redirect
from django.contrib import messages
from core.mixins import SuperuserRequiredMixin
from .models import TenantDatabase
from .services import check_connection, create_backup


def database_list(request):
    dbs = TenantDatabase.objects.select_related("school").order_by("-id")
    return render(request, "databases/list.html", {"databases": dbs})


def database_detail(request, pk):
    db = get_object_or_404(TenantDatabase.objects.select_related("school"), pk=pk)
    conn = check_connection(db)
    backups = db.backups.all()[:20]
    return render(request, "databases/detail.html", {
        "database": db, "connection": conn, "backups": backups,
    })


def backup_create(request, pk):
    db = get_object_or_404(TenantDatabase, pk=pk)
    if request.method != "POST":
        return render(request, "databases/confirm_backup.html", {"database": db})
    backup = create_backup(db, initiated_by=request.user)
    if backup.status == "completed":
        messages.success(request, "Backup completed.")
    else:
        messages.error(request, f"Backup failed: {backup.error}")
    return redirect("databases:detail", pk=db.pk)