from django.contrib import messages
from django.contrib.auth import authenticate, login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.shortcuts import redirect, render
from django_ratelimit.decorators import ratelimit


@ratelimit(key="ip", rate="10/m", method="POST", block=True)
def login_view(request):
    if request.user.is_authenticated:
        return redirect("/dashboard/")
    error = None
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user = authenticate(request, username=username, password=password)
        if user is not None and user.is_superuser and user.is_active:
            login(request, user)
            return redirect(request.GET.get("next") or "/dashboard/")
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
            messages.success(request, "Password updated.")
            return redirect("profile")
    else:
        form = PasswordChangeForm(user=request.user)
    return render(request, "auth/password_change.html", {"form": form})