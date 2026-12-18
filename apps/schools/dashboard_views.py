from django.shortcuts import render
from core.mixins import require_permission
from core.redaction import safe_error
from .models import School


@require_permission("schools.manage_school_operations")
def dashboard(request):
    schools = School.objects.all()
    active = schools.filter(tenant_status="active").count()
    suspended = schools.filter(tenant_status="suspended").count()
    provisioning = schools.filter(tenant_status="provisioning").count()
    failed_schools = schools.filter(tenant_status="failed").count()
    demos_total = schools.filter(is_demo=True).count()
    demos_active = schools.filter(
        is_demo=True, tenant_status="active",
        demo_expires_at__gt=__import__("django.utils.timezone", fromlist=["now"]).now()
    ).count()

    from apps.provisioning.models import ProvisioningJob, JobStatus
    active_jobs = ProvisioningJob.objects.filter(
        status__in=[
            JobStatus.PENDING, JobStatus.VALIDATING, JobStatus.DB_CREATION,
            JobStatus.ENV_SETUP, JobStatus.WEBSERVER_CONFIG,
            JobStatus.MIGRATION, JobStatus.ACCOUNT_CREATION,
            JobStatus.SERVICE_STARTUP, JobStatus.HEALTH_CHECK,
        ]
    ).count()
    failed_jobs = ProvisioningJob.objects.filter(status=JobStatus.FAILED).count()
    attention_jobs = ProvisioningJob.objects.filter(status=JobStatus.ATTENTION).count()

    from apps.audit.models import AuditLog
    from apps.databases.models import TenantDatabase
    from apps.services.models import TenantService

    context = {
        "total_schools": schools.count(),
        "active_schools": active,
        "suspended_schools": suspended,
        "provisioning_schools": provisioning,
        "failed_schools": failed_schools,
        "demo_schools": demos_total,
        "active_demos": demos_active,
        "active_jobs": active_jobs,
        "failed_jobs": failed_jobs,
        "attention_jobs": attention_jobs,
        "tenant_databases": TenantDatabase.objects.count(),
        "running_services": TenantService.objects.filter(status="running").count(),
        "recent_schools": schools.order_by("-created_at")[:8],
        "recent_jobs": ProvisioningJob.objects.select_related("school").order_by("-created_at")[:8],
        "recent_activity": AuditLog.objects.select_related("admin").order_by("-created_at")[:10],
        "snapshot": None,
        "monitoring_error": None,
    }

    # Never crash the dashboard if monitoring fails.
    try:
        from apps.monitoring.services import get_system_snapshot
        context["snapshot"] = get_system_snapshot()
    except Exception as exc:
        context["monitoring_error"] = safe_error(exc, 200)

    return render(request, "dashboard/index.html", context)
