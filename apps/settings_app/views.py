from django import forms
from django.shortcuts import render, redirect
from .models import PlatformSettings


class SettingsForm(forms.ModelForm):
    class Meta:
        model = PlatformSettings
        fields = [
            "platform_name", "default_tenant_domain", "support_email",
            "support_phone", "default_demo_duration_days",
            "monitoring_interval_seconds",
        ]


def settings_index(request):
    instance = PlatformSettings.load()
    if request.method == "POST":
        form = SettingsForm(request.POST, instance=instance)
        if form.is_valid():
            form.save()
            return redirect("settings_app:index")
    else:
        form = SettingsForm(instance=instance)
    return render(request, "settings/index.html", {"form": form})