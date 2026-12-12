import logging
from django.utils import timezone
from core.infrastructure.runner import call_provisioner, ProvisionerError
from core.redaction import safe_error
from core.services.audit import audit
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
        ok = bool(result.get("ok"))
        if action == "restart":
            service.last_restart = timezone.now()
        service.status = (
            TenantService.State.RUNNING if ok else TenantService.State.DEGRADED
        )
        service.save()
        audit(admin=initiated_by, action=f"service.{action}",
              object_type="TenantService", object_id=str(service.pk),
              success=ok, details={"output": (result.get("output") or "")[:300]})
        return result
    except ProvisionerError as exc:
        msg = safe_error(exc, 500)
        service.last_error = msg
        service.status = TenantService.State.UNREACHABLE
        service.save()
        audit(admin=initiated_by, action=f"service.{action}",
              object_type="TenantService", object_id=str(service.pk),
              success=False, details={"error": msg})
        return {"ok": False, "error": msg}


def check_health(service: TenantService) -> dict:
    try:
        result = call_provisioner("tenant_health_check", {
            "slug": service.school.slug, "port": service.port,
        })
        healthy = bool(result.get("healthy"))
        service.last_health_check = timezone.now()
        service.status = (
            TenantService.State.RUNNING if healthy
            else TenantService.State.DEGRADED
        )
        service.last_error = "" if healthy else (result.get("detail") or "")[:500]
        service.save()
        return {"healthy": healthy, "detail": result.get("detail", ""),
                "checked_at": service.last_health_check.isoformat()}
    except ProvisionerError as exc:
        msg = safe_error(exc, 500)
        service.last_error = msg
        service.status = TenantService.State.UNREACHABLE
        service.last_health_check = timezone.now()
        service.save()
        return {"healthy": False, "detail": msg,
                "checked_at": service.last_health_check.isoformat(),
                "unknown": True}