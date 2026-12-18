from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseForbidden


class SuperuserRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Class-based view mixin: requires active superuser."""

    raise_exception = True

    def test_func(self):
        return self.request.user.is_authenticated and self.request.user.is_superuser

    def handle_no_permission(self):
        if not self.request.user.is_authenticated:
            return super().handle_no_permission()
        return HttpResponseForbidden(
            "Central administration is restricted to superusers."
        )


def require_superuser(view_func):
    """Function-view decorator: requires active superuser."""
    from functools import wraps

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            from django.contrib.auth.views import redirect_to_login
            return redirect_to_login(request.get_full_path())
        if not request.user.is_superuser:
            return HttpResponseForbidden(
                "Central administration is restricted to superusers."
            )
        return view_func(request, *args, **kwargs)

    return wrapper


def require_permission(perm: str):
    """Requires a Django permission (e.g. 'schools.add_school')."""
    def deco(view_func):
        from functools import wraps

        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                raise PermissionDenied
            if not request.user.is_active or not (
                request.user.is_superuser or request.user.has_perm(perm)
            ):
                return HttpResponseForbidden("You do not have access to this Central Admin function.")
            return view_func(request, *args, **kwargs)

        return wrapper

    return deco


def require_any_permission(*permissions):
    """Require at least one explicit permission; superusers retain override."""
    def deco(view_func):
        from functools import wraps
        from django.contrib.auth.views import redirect_to_login

        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not request.user.is_active or not (
                request.user.is_superuser
                or any(request.user.has_perm(permission) for permission in permissions)
            ):
                return HttpResponseForbidden("You do not have access to this Central Admin function.")
            return view_func(request, *args, **kwargs)

        return wrapper

    return deco
