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
        if not ok:
            service.status = TenantService.State.DEGRADED
        elif action == "status" and result.get("state") == "inactive":
            service.status = TenantService.State.STOPPED
        elif action == "stop":
            service.status = TenantService.State.STOPPED
        else:
            service.status = TenantService.State.RUNNING
        if ok:
            service.last_error = ""
        service.save()
        if action != "status" or initiated_by is not None:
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


def check_hostname(school) -> dict:
    """Confirm the enabled Nginx site routes this tenant host to its port."""
    from apps.settings_app.runtime import get_platform_setting

    domain = school.subdomain or (
        f"{school.slug}.{get_platform_setting('default_tenant_domain')}"
    )
    try:
        result = call_provisioner("tenant_hostname_check", {
            "slug": school.slug, "domain": domain, "port": school.app_port,
        })
        return {"configured": bool(result.get("configured"))}
    except ProvisionerError as exc:
        return {"configured": False, "error": safe_error(exc, 300)}
