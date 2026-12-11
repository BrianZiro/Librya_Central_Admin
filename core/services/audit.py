"""
Single canonical audit writer. Every sensitive service MUST call this.

Never include passwords, tokens, credentials, or encryption keys
in the details payload.
"""

import logging
from core.redaction import redact

logger = logging.getLogger("apps.audit")


def _client_ip(request):
    if not request:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def _scrub_details(details):
    """Recursively redact sensitive key/value pairs."""
    if details is None:
        return {}
    if not isinstance(details, dict):
        return {"value": redact(str(details))}

    out = {}
    for k, v in details.items():
        kl = k.lower()
        if any(tok in kl for tok in ("password", "secret", "token", "key")):
            out[k] = "***REDACTED***"
        elif isinstance(v, dict):
            out[k] = _scrub_details(v)
        elif isinstance(v, (list, tuple)):
            out[k] = [redact(str(x)) for x in v]
        else:
            out[k] = redact(str(v)) if v is not None else None
    return out


def audit(*, admin, action, object_type="", object_id="", success=True,
          details=None, request=None):
    """Fire-and-forget audit write. Never raises."""
    try:
        from apps.audit.models import AuditLog
        AuditLog.objects.create(
            admin=admin if admin and getattr(admin, "is_authenticated", False) else None,
            action=action,
            object_type=object_type,
            object_id=str(object_id) if object_id else "",
            success=success,
            details=_scrub_details(details),
            ip_address=_client_ip(request),
            user_agent=(request.META.get("HTTP_USER_AGENT", "")[:300] if request else ""),
        )
    except Exception:
        logger.exception("Failed to write audit log action=%s", action)