import csv
from datetime import timedelta

from django.db.models import Avg, F, Sum
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.audit.models import AuditLog
from apps.databases.models import DatabaseBackup, TenantDatabase
from apps.monitoring.models import MonitoringResult
from apps.provisioning.models import JobStatus, ProvisioningJob
from apps.schools.models import School, TenantStatus
from apps.services.models import TenantService
from core.mixins import require_any_permission


def _filters(request):
    start = parse_date(request.GET.get("start", ""))
    end = parse_date(request.GET.get("end", ""))
    school = request.GET.get("school", "").strip()
    if school:
        try:
            School._meta.pk.to_python(school)
        except (ValidationError, ValueError, TypeError):
            school = ""
    school_status = request.GET.get("school_status", "").strip()
    backup_status = request.GET.get("backup_status", "").strip()
    return start, end, school, school_status, backup_status


def _filter_created(qs, field, start, end):
    if start:
        qs = qs.filter(**{f"{field}__date__gte": start})
    if end:
        qs = qs.filter(**{f"{field}__date__lte": end})
    return qs


@require_any_permission(
    "schools.manage_school_operations", "schools.view_operational_reports",
)
def reports_index(request):
    start, end, school_id, school_status, backup_status = _filters(request)
    if request.GET.get("export") in {"schools", "backups"}:
        return _export(request, request.GET["export"], start, end, school_id,
                        school_status, backup_status)

    schools = School.objects.all()
    if school_id:
        schools = schools.filter(pk=school_id)
    schools = _filter_created(schools, "created_at", start, end)
    if school_status in TenantStatus.values:
        schools = schools.filter(tenant_status=school_status)

    jobs = ProvisioningJob.objects.all()
    if school_id:
        jobs = jobs.filter(school_id=school_id)
    jobs = _filter_created(jobs, "created_at", start, end)
    backups = DatabaseBackup.objects.select_related("database__school")
    if school_id:
        backups = backups.filter(database__school_id=school_id)
    backups = _filter_created(backups, "created_at", start, end)
    if backup_status in DatabaseBackup.Status.values:
        backups = backups.filter(status=backup_status)

    now = timezone.now()
    jobs_total = jobs.count()
    jobs_complete = jobs.filter(status=JobStatus.COMPLETED).count()
    terminal_jobs = jobs.filter(status__in=[JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.ATTENTION]).count()
    average_duration = jobs.filter(
        status=JobStatus.COMPLETED, started_at__isnull=False, finished_at__isnull=False,
    ).aggregate(value=Avg(F("finished_at") - F("started_at")))["value"]
    average_duration = (average_duration.total_seconds()
                        if average_duration is not None else None)
    backup_bytes = backups.filter(status=DatabaseBackup.Status.COMPLETED).aggregate(
        total=Sum("file_size_bytes"),
    )["total"] or 0
    services = TenantService.objects.all()
    databases = TenantDatabase.objects.all()
    if school_id:
        services = services.filter(school_id=school_id)
        databases = databases.filter(school_id=school_id)
    alerts = MonitoringResult.objects.filter(
        status=MonitoringResult.Status.UNHEALTHY, checked_at__gte=now - timedelta(days=7),
    ).select_related("school").order_by("-checked_at")
    if school_id:
        alerts = alerts.filter(school_id=school_id)
    alerts = alerts[:30]
    activity = AuditLog.objects.all().select_related("admin").order_by("-created_at")
    if school_id:
        activity = activity.filter(object_id=str(school_id))
    activity = _filter_created(activity, "created_at", start, end)[:30]

    context = {
        "schools": schools,
        "school_counts": {key: schools.filter(tenant_status=key).count()
                           for key, _ in TenantStatus.choices},
        "demo_count": schools.filter(is_demo=True).count(),
        "waiting_count": schools.filter(tenant_status__in=[TenantStatus.PENDING, TenantStatus.PROVISIONING]).count(),
        "database_count": databases.count(),
        "service_counts": {key: services.filter(status=key).count()
                           for key, _ in TenantService.State.choices},
        "allocated_ports": schools.exclude(app_port__isnull=True).count(),
        "job_count": jobs_total,
        "pending_jobs": jobs.filter(status=JobStatus.PENDING).count(),
        "failed_jobs": jobs.filter(status__in=[JobStatus.FAILED, JobStatus.ATTENTION]).count(),
        "provisioning_success_rate": round(jobs_complete * 100 / terminal_jobs, 1) if terminal_jobs else None,
        "average_provisioning_seconds": round(average_duration) if average_duration is not None else None,
        "backup_count": backups.count(),
        "backup_success_count": backups.filter(status=DatabaseBackup.Status.COMPLETED).count(),
        "backup_failure_count": backups.filter(status=DatabaseBackup.Status.FAILED).count(),
        "verified_backup_count": backups.filter(status=DatabaseBackup.Status.COMPLETED, verified_at__isnull=False).count(),
        "restore_tested_count": backups.filter(restore_tested_at__isnull=False).count(),
        "expiring_backups": backups.filter(
            status=DatabaseBackup.Status.COMPLETED,
            expires_at__gte=now, expires_at__lte=now + timedelta(days=7),
        ).count(),
        "backup_storage_bytes": backup_bytes,
        "alerts": alerts,
        "activity": activity,
        "start": start.isoformat() if start else "",
        "end": end.isoformat() if end else "",
        "school_id": school_id,
        "school_status": school_status,
        "backup_status": backup_status,
        "school_options": School.objects.order_by("name"),
        "school_statuses": TenantStatus.choices,
        "backup_statuses": DatabaseBackup.Status.choices,
    }
    return render(request, "reports/index.html", context)


def _export(request, kind, start, end, school_id, school_status, backup_status):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="librya-{kind}-report.csv"'
    writer = csv.writer(response)
    if kind == "schools":
        qs = School.objects.all()
        if school_id:
            qs = qs.filter(pk=school_id)
        if school_status in TenantStatus.values:
            qs = qs.filter(tenant_status=school_status)
        qs = _filter_created(qs, "created_at", start, end).order_by("name")
        writer.writerow(["school", "slug", "email", "status", "demo", "created_at"])
        for row in qs.iterator():
            writer.writerow([_csv_safe(row.name), _csv_safe(row.slug), _csv_safe(row.email), row.tenant_status,
                             row.is_demo, row.created_at.isoformat()])
    else:
        qs = DatabaseBackup.objects.select_related("database__school")
        if school_id:
            qs = qs.filter(database__school_id=school_id)
        if backup_status in DatabaseBackup.Status.values:
            qs = qs.filter(status=backup_status)
        qs = _filter_created(qs, "created_at", start, end).order_by("-created_at")
        writer.writerow(["backup_id", "school", "type", "status", "bytes", "verified_at", "restore_tested_at", "created_at"])
        for row in qs.iterator():
            writer.writerow([str(row.pk), _csv_safe(row.database.school.slug), row.backup_type,
                             row.status, row.file_size_bytes or "", row.verified_at or "",
                             row.restore_tested_at or "", row.created_at.isoformat()])
    return response


def _csv_safe(value):
    """Avoid spreadsheet formula execution for user-controlled text cells."""
    value = "" if value is None else str(value)
    if value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value
