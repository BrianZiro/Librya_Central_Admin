import logging
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponseForbidden, HttpResponseServerError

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
    Every non-public path requires an authenticated superuser.
    Monitoring failures must not crash the dashboard; those are handled
    at the view level, not here.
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

        if not request.user.is_superuser:
            logger.warning(
                "Non-superuser attempted central admin access: user=%s path=%s ip=%s",
                request.user.username, path, request.META.get("REMOTE_ADDR"),
            )
            return HttpResponseForbidden(
                "Central administration is restricted to superusers."
            )

        return self.get_response(request)
