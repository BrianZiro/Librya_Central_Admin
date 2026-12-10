import logging
from django.utils import timezone
from core.infrastructure.runner import call_provisioner, ProvisionerError
from apps.audit.services import record_audit
from .models import TenantService

logger = logging.getLogger("apps.services")

ALLOWED_ACTIONS = {"start", "stop", "restart", "status"}


def perform_action(service: TenantService, action: str, initiated_by=None) -> dict:
    if action not in ALLOWED_ACTIONS:
        raise ValueError(f"Illegal service action: {action}")
    try:
        result = call_provisioner("systemctl_tenant_action", {
            "service_name": service.service_name, "action": action,
        })
        if action == "restart":
            service.last_restart = timezone.now()
            service.status = "running" if result.get("ok") else "failed"
        service.save()
        record_audit(admin=initiated_by, action=f"service.{action}",
                     object_type="TenantService", object_id=str(service.pk),
                     success=result.get("ok", False),
                     details={"output": result.get("output", "")[:500]})
        return result
    except ProvisionerError as exc:
        service.last_error = str(exc)[:1000]
        service.status = "failed"
        service.save()
        record_audit(admin=initiated_by, action=f"service.{action}",
                     object_type="TenantService", object_id=str(service.pk),
                     success=False, details={"error": str(exc)[:500]})
        logger.exception("Service action failed: %s %s", service.service_name, action)
        return {"ok": False, "error": str(exc)}


def check_health(service: TenantService) -> dict:
    try:
        result = call_provisioner("tenant_health_check", {
            "slug": service.school.slug, "port": service.port,
        })
        service.last_health_check = timezone.now()
        service.status = "running" if result.get("healthy") else "degraded"
        service.save()
        return result
    except ProvisionerError as exc:
        service.last_error = str(exc)[:500]
        service.status = "unreachable"
        service.save()
        return {"healthy": False, "detail": str(exc)}