import logging
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponseForbidden

from .roles import CENTRAL_ROLE_PERMISSIONS, can_access

logger = logging.getLogger("django.security")

PUBLIC_PATH_PREFIXES = (
    "/login/",
    "/logout/",
    "/password-reset/",
    "/reset/",
    "/static/",
    "/media/",
    "/admin/login/",
)


class AdminOnlyMiddleware:
    """
    Non-public routes require an authenticated role with explicit route access.
    Superusers retain an override. Unmapped paths stay closed to role users.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if path.startswith("/admin/login/"):
            return self.get_response(request)

        if any(path.startswith(p) for p in PUBLIC_PATH_PREFIXES):
            return self.get_response(request)

        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())

        if request.user.is_superuser and request.user.is_active:
            return self.get_response(request)

        if not request.user.is_active:
            return HttpResponseForbidden("This Central Admin account is inactive.")

        routes = (
            ("/schools/directory/", ("schools.view_safe_school_information",)),
            ("/dashboard/", ("schools.manage_school_operations",)),
            ("/schools/", ("schools.manage_school_operations",)),
            ("/provisioning/", ("schools.manage_school_operations",)),
            ("/databases/", ("schools.manage_school_operations",)),
            ("/services/", ("schools.manage_school_operations",)),
            ("/demo/", ("schools.manage_school_operations",)),
            ("/monitoring/", ("schools.manage_school_operations",)),
            ("/audit/", (
                "schools.manage_school_operations", "audit.view_operational_history",
            )),
            ("/reports/", (
                "schools.manage_school_operations", "schools.view_operational_reports",
            )),
            ("/support/", ("support.manage_support_cases",)),
            ("/notifications/", tuple(CENTRAL_ROLE_PERMISSIONS)),
            ("/profile/", tuple(CENTRAL_ROLE_PERMISSIONS)),
        )
        allowed_permissions = next(
            (permissions for prefix, permissions in routes if path.startswith(prefix)),
            (),
        )
        if allowed_permissions and can_access(request.user, *allowed_permissions):
            return self.get_response(request)

        if not allowed_permissions:
            reason = "unmapped or restricted route"
        else:
            reason = "role lacks route permission"
        if request.user.is_authenticated:
            logger.warning(
                "Unauthorized Central Admin access: user=%s path=%s reason=%s ip=%s",
                request.user.username, path, reason, request.META.get("REMOTE_ADDR"),
            )
        return HttpResponseForbidden("You do not have access to this Central Admin function.")
