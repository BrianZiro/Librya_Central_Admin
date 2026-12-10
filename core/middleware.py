from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponseForbidden


class AdminOnlyMiddleware:
    """
    Ensures every non-auth page requires an authenticated superuser.
    Login and logout flows are handled separately by their views.
    """

    PUBLIC_PATHS = {
        "/login/",
        "/logout/",
        "/password-reset/",
        "/password-reset/done/",
        "/reset/",
        "/reset/done/",
        "/static/",
        "/media/",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if path.startswith("/admin/"):
            return self.get_response(request)

        is_public = any(path.startswith(p) for p in self.PUBLIC_PATHS)
        if not is_public and not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not is_public and request.user.is_authenticated and not request.user.is_superuser:
            return HttpResponseForbidden("Central administration is restricted to superusers.")
        return self.get_response(request)