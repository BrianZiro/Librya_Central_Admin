from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from core.mixins import require_permission
from apps.schools.models import School
from .services import (
    create_demo, extend_demo, reactivate_demo, reset_demo, suspend_demo,
)


class DemoCreateForm(forms.Form):
    full_name = forms.CharField(max_length=200)
    email = forms.EmailField()
    password = forms.CharField(widget=forms.PasswordInput, min_length=12, strip=False)
    days = forms.IntegerField(min_value=1, max_value=90, required=False)


class DemoExtendForm(forms.Form):
    days = forms.IntegerField(min_value=1, max_value=90)


@require_permission("schools.manage_school_operations")
def demo_index(request):
    demos = School.objects.filter(is_demo=True).order_by("-created_at")
    return render(request, "demo/index.html", {"demos": demos})


@require_permission("schools.manage_school_operations")
def demo_create(request):
    if request.method == "POST":
        form = DemoCreateForm(request.POST)
        if form.is_valid():
            try:
                school = create_demo(
                    admin_user=request.user,
                    admin_full_name=form.cleaned_data["full_name"],
                    admin_email=form.cleaned_data["email"],
                    admin_password=form.cleaned_data["password"],
                    days=form.cleaned_data.get("days"),
                )
                messages.success(request, "Demo provisioning queued.")
                return redirect("demo:index")
            except Exception as exc:
                from core.redaction import safe_error
                messages.error(request, f"Could not create demo: {safe_error(exc, 200)}")
    else:
        form = DemoCreateForm()
    return render(request, "demo/form.html", {"form": form})


@require_permission("schools.manage_school_operations")
def demo_extend(request, pk):
    school = get_object_or_404(School, pk=pk, is_demo=True)
    if request.method == "POST":
        form = DemoExtendForm(request.POST)
        if form.is_valid():
            extend_demo(school=school, days=form.cleaned_data["days"],
                        admin_user=request.user)
            messages.success(request, "Demo extended.")
            return redirect("demo:index")
    else:
        form = DemoExtendForm()
    return render(request, "demo/extend.html", {"form": form, "school": school})


@require_permission("schools.manage_school_operations")
def demo_suspend(request, pk):
    school = get_object_or_404(School, pk=pk, is_demo=True)
    if request.method != "POST":
        return render(request, "demo/confirm_suspend.html", {"school": school})
    try:
        suspend_demo(school=school, admin_user=request.user)
        messages.success(request, "Demo suspended and its service stopped.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("demo:index")


@require_permission("schools.manage_school_operations")
def demo_reactivate(request, pk):
    school = get_object_or_404(School, pk=pk, is_demo=True)
    if request.method != "POST":
        return render(request, "demo/confirm_reactivate.html", {"school": school})
    try:
        reactivate_demo(school=school, admin_user=request.user)
        messages.success(request, "Demo reactivated after service checks.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("demo:index")


@require_permission("schools.manage_school_operations")
def demo_reset(request, pk):
    school = get_object_or_404(School, pk=pk, is_demo=True)
    if request.method != "POST":
        return render(request, "demo/confirm_reset.html", {"school": school})
    result = reset_demo(school=school, admin_user=request.user)
    if result["ok"]:
        messages.success(request, "Demo reset.")
    else:
        messages.error(request, f"Reset failed: {result['error']}")
    return redirect("demo:index")
