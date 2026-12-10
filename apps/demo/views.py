from django import forms
from django.contrib import messages
from django.shortcuts import render, redirect, get_object_or_404
from apps.schools.models import School
from .services import create_demo, reset_demo


class DemoCreateForm(forms.Form):
    full_name = forms.CharField(max_length=200)
    email = forms.EmailField()
    password = forms.CharField(widget=forms.PasswordInput, min_length=12)


def demo_index(request):
    demos = School.objects.filter(is_demo=True).order_by("-created_at")
    return render(request, "demo/index.html", {"demos": demos})


def demo_create(request):
    if request.method == "POST":
        form = DemoCreateForm(request.POST)
        if form.is_valid():
            create_demo(
                admin_user=request.user,
                admin_full_name=form.cleaned_data["full_name"],
                admin_email=form.cleaned_data["email"],
                admin_password=form.cleaned_data["password"],
            )
            messages.success(request, "Demo provisioning started.")
            return redirect("demo:index")
    else:
        form = DemoCreateForm()
    return render(request, "demo/form.html", {"form": form})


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