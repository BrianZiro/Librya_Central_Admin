from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.schools.models import School, TenantStatus
from apps.settings_app.runtime import get_platform_setting
from core.mixins import require_permission
from .models import MonitoringResult
from .services import get_system_snapshot, monitor_school, monitor_tenants


@require_permission("schools.manage_school_operations")
def monitoring_index(request):
    if request.method == "POST":
        get_system_snapshot(force_refresh=True)
        checked = monitor_tenants()
        messages.success(request, f"Refreshed platform checks and monitored {checked} tenant(s).")
        return redirect("monitoring:index")
    snapshot = get_system_snapshot()
    ttl = get_platform_setting("monitoring_interval_seconds")
    latest = {}
    results = (MonitoringResult.objects.filter(school__isnull=False)
               .select_related("school")
               .order_by("school_id", "component", "-checked_at", "-pk")
               .distinct("school_id", "component"))
    for result in results:
        latest.setdefault((result.school_id, result.component), result)
    tenants = []
    for school in School.objects.filter(
        tenant_status__in=[TenantStatus.ACTIVE, TenantStatus.SUSPENDED],
    ).order_by("name"):
        checks = {}
        for component in ("service", "http", "database", "hostname"):
            result = latest.get((school.pk, component))
            if result:
                checks[component] = {
                    "status": result.status,
                    "stale": (timezone.now() - result.checked_at).total_seconds() > ttl * 2,
                    "checked_at": result.checked_at,
                }
            else:
                checks[component] = {"status": "unknown", "stale": False}
        tenants.append({"school": school, "checks": checks})
    return render(request, "monitoring/index.html", {
        "snapshot": snapshot, "tenants": tenants,
    })


@require_permission("schools.manage_school_operations")
def tenant_monitoring_refresh(request, pk):
    school = get_object_or_404(School, pk=pk)
    if request.method == "POST":
        monitor_school(school)
        messages.success(request, f"Monitoring checks completed for {school.name}.")
    return redirect("monitoring:index")
