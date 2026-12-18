from django.contrib import messages
from django.contrib.auth import authenticate, login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.utils.http import url_has_allowed_host_and_scheme
from django.shortcuts import redirect, render
from django_ratelimit.decorators import ratelimit
from core.roles import has_any_central_role, role_home
from core.services.audit import audit


@ratelimit(key="ip", rate="10/m", method="POST", block=True)
def login_view(request):
    if request.user.is_authenticated and has_any_central_role(request.user):
        return redirect(role_home(request.user))
    error = None
    if request.user.is_authenticated:
        error = "This account does not have a Central Admin role."
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user = authenticate(request, username=username, password=password)
        if user is not None and has_any_central_role(user):
            login(request, user)
            requested = request.POST.get("next") or request.GET.get("next") or ""
            if requested and url_has_allowed_host_and_scheme(
                requested, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
            ):
                return redirect(requested)
            return redirect(role_home(user))
        # Do not leak whether the username exists.
        error = "Invalid credentials or insufficient privileges."
    return render(request, "auth/login.html", {"error": error})


@login_required
def profile(request):
    return render(request, "auth/profile.html")


@login_required
def password_change(request):
    if request.method == "POST":
        form = PasswordChangeForm(user=request.user, data=request.POST)
        if form.is_valid():
            user = form.save()
            update_session_auth_hash(request, user)
            audit(
                admin=user, action="admin.user.password_changed",
                object_type="User", object_id=str(user.pk), success=True,
                request=request,
            )
            messages.success(request, "Password updated.")
            return redirect("profile")
    else:
        form = PasswordChangeForm(user=request.user)
    return render(request, "auth/password_change.html", {"form": form})
