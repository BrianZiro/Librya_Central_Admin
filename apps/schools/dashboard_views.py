from django.shortcuts import render
from django.db.models import Count, Q
from apps.schools.models import School
from apps.provisioning.models import ProvisioningJob
from apps.subscriptions.models import Subscription
from apps.monitoring.services import get_system_snapshot


def dashboard(request):
    schools = School.objects.all()
    total = schools.count()
    active = schools.filter(tenant_status="active").count()
    suspended = schools.filter(tenant_status="suspended").count()
    demos = schools.filter(is_demo=True).count()
    failed_jobs = ProvisioningJob.objects.filter(status="failed").count()

    # Subscription counts
    active_subs = Subscription.objects.filter(status="active").count()
    expired_subs = Subscription.objects.filter(status="expired").count()

    recently_registered = schools.order_by("-created_at")[:8]
    recent_jobs = ProvisioningJob.objects.select_related("school").order_by("-created_at")[:8]

    # Cross-app imports deferred to avoid circular dependency
    from apps.audit.models import AuditLog
    from apps.databases.models import TenantDatabase
    from apps.services.models import TenantService

    recent_activity = AuditLog.objects.select_related("admin").order_by("-created_at")[:10]

    tenant_dbs = TenantDatabase.objects.count() if hasattr(TenantDatabase, "objects") else 0
    services = TenantService.objects.all()
    running_services = services.filter(status="running").count() if hasattr(services, "filter") else 0

    snapshot = get_system_snapshot()  # cached; see monitoring app

    context = {
        "total_schools": total,
        "active_schools": active,
        "suspended_schools": suspended,
        "demo_schools": demos,
        "failed_jobs": failed_jobs,
        "active_subscriptions": active_subs,
        "expired_subscriptions": expired_subs,
        "tenant_databases": tenant_dbs,
        "running_services": running_services,
        "recent_schools": recently_registered,
        "recent_jobs": recent_jobs,
        "recent_activity": recent_activity,
        "snapshot": snapshot,
    }
    return render(request, "dashboard/index.html", context)