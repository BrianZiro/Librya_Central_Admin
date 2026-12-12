"""
Backwards-compatible shim. All new code should import from
core.services.audit.audit directly.
"""

from core.services.audit import audit as _audit

# Re-export under the canonical name so `from apps.audit.services import audit`
# works, as well as the legacy `record_audit`.
audit = _audit


def record_audit(*, admin, action, object_type="", object_id="", success=True,
                 details=None, request=None):
    return _audit(
        admin=admin, action=action, object_type=object_type,
        object_id=object_id, success=success, details=details, request=request,
    )