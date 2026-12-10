import logging
from .models import AuditLog

logger = logging.getLogger("apps.audit")


def _client_ip(request):
    if not request:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def record_audit(*, admin, action, object_type="", object_id="", success=True,
                 details=None, request=None):
    try:
        AuditLog.objects.create(
            admin=admin if admin and admin.is_authenticated else None,
            action=action,
            object_type=object_type,
            object_id=str(object_id) if object_id else "",
            success=success,
            details=details or {},
            ip_address=_client_ip(request),
            user_agent=(request.META.get("HTTP_USER_AGENT", "")[:300] if request else ""),
        )
    except Exception:
        logger.exception("Failed to write audit log for action=%s", action)