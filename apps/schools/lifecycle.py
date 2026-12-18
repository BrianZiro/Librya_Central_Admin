"""Guarded school activation and suspension operations."""

from django.utils import timezone

from apps.audit.services import audit
from apps.databases.models import TenantDatabase
from apps.databases.services import check_connectivity
from apps.provisioning.models import JobStatus, ProvisioningJob
from apps.services.models import TenantService
from apps.services.services import check_health, check_hostname, perform_action
from .models import School, TenantStatus


def _service_for(school: School) -> TenantService:
    service = TenantService.objects.filter(school=school).first()
    if not service or service.port != school.app_port:
        raise ValueError("School service registration is missing or inconsistent.")
    return service


def suspend_school(*, school: School, admin_user) -> None:
    if school.db_name == "librya_db" or school.service_name == "librya.service":
        raise ValueError("Refusing to operate on the protected pilot tenant.")
    service = _service_for(school)
    result = perform_action(service, "stop", initiated_by=admin_user)
    if not result.get("ok"):
        raise ValueError("Tenant service could not be stopped; school remains unchanged.")
    school.tenant_status = TenantStatus.SUSPENDED
    school.save(update_fields=["tenant_status", "updated_at"])
    audit(admin=admin_user, action="school.suspend", object_type="School",
          object_id=str(school.pk), success=True)
    from apps.notifications.services import notify_admins
    notify_admins(
        title="School suspended", message=f"School {school.slug} was suspended.",
        level="warning", event_key=f"school:{school.pk}:suspended:{school.updated_at.isoformat()}",
    )


def reactivate_school(*, school: School, admin_user) -> None:
    if school.is_demo:
        raise ValueError("Use the demo lifecycle to reactivate a demo school.")
    if school.db_name == "librya_db" or school.service_name == "librya.service":
        raise ValueError("Refusing to operate on the protected pilot tenant.")

    service = None
    try:
        database = TenantDatabase.objects.filter(
            school=school, db_name=school.db_name
        ).first()
        if not database or not school.db_name:
            raise ValueError("School has no matching registered tenant database.")
        if not check_connectivity(database).get("ok"):
            raise ValueError("Tenant database is unavailable.")

        service = _service_for(school)
        if not school.subdomain.startswith(f"{school.slug}."):
            raise ValueError("School hostname does not match its registered subdomain.")
        if not check_hostname(school).get("configured"):
            raise ValueError("Tenant hostname configuration is unavailable or incorrect.")

        latest_job = ProvisioningJob.objects.filter(school=school).order_by(
            "-created_at"
        ).first()
        if latest_job and latest_job.status in {
            JobStatus.FAILED, JobStatus.ATTENTION,
        }:
            raise ValueError("The latest provisioning job requires administrator review.")

        started = perform_action(service, "start", initiated_by=admin_user)
        if not started.get("ok"):
            raise ValueError("Tenant service could not be started.")
        if not check_health(service).get("healthy"):
            perform_action(service, "stop", initiated_by=admin_user)
            raise ValueError("Tenant health check failed; service was stopped again.")

        school.tenant_status = TenantStatus.ACTIVE
        school.save(update_fields=["tenant_status", "updated_at"])
    except Exception as exc:
        audit(admin=admin_user, action="school.reactivate", object_type="School",
              object_id=str(school.pk), success=False,
              details={"error": str(exc)[:300]})
        raise

    audit(admin=admin_user, action="school.reactivate", object_type="School",
          object_id=str(school.pk), success=True)
    from apps.notifications.services import notify_admins
    notify_admins(
        title="School reactivated", message=f"School {school.slug} was reactivated.",
        level="success", event_key=f"school:{school.pk}:active:{school.updated_at.isoformat()}",
    )
