from django import forms
from django.core.cache import cache
from django.shortcuts import render, redirect
from core.mixins import require_superuser
from core.infrastructure.validators import DOMAIN_RE
from core.services.audit import audit
from .models import PlatformSettings


class SettingsForm(forms.ModelForm):
    class Meta:
        model = PlatformSettings
        fields = [
            "platform_name", "default_tenant_domain", "support_email",
            "support_phone", "default_demo_duration_days",
            "monitoring_interval_seconds", "default_backup_frequency",
            "scheduled_backup_retention_days", "manual_backup_retention_days",
            "backup_suspended_schools", "email_notifications_enabled",
            "notification_emails",
        ]

    def clean_default_tenant_domain(self):
        domain = self.cleaned_data["default_tenant_domain"].strip().lower()
        if not DOMAIN_RE.fullmatch(domain):
            raise forms.ValidationError("Enter a valid tenant domain name.")
        return domain

    def clean_default_demo_duration_days(self):
        days = self.cleaned_data["default_demo_duration_days"]
        if not 1 <= days <= 90:
            raise forms.ValidationError("Default demo duration must be 1 to 90 days.")
        return days

    def clean_monitoring_interval_seconds(self):
        seconds = self.cleaned_data["monitoring_interval_seconds"]
        if not 5 <= seconds <= 3600:
            raise forms.ValidationError("Monitoring interval must be 5 to 3600 seconds.")
        return seconds

    def clean_scheduled_backup_retention_days(self):
        days = self.cleaned_data["scheduled_backup_retention_days"]
        if not 1 <= days <= 3650:
            raise forms.ValidationError("Scheduled backup retention must be 1 to 3650 days.")
        return days

    def clean_manual_backup_retention_days(self):
        days = self.cleaned_data["manual_backup_retention_days"]
        if not 1 <= days <= 3650:
            raise forms.ValidationError("Manual backup retention must be 1 to 3650 days.")
        return days

    def clean_notification_emails(self):
        from django.core.validators import validate_email
        raw = self.cleaned_data["notification_emails"]
        addresses = []
        for part in raw.replace(";", ",").split(","):
            address = part.strip()
            if not address:
                continue
            validate_email(address)
            if address.lower() not in {item.lower() for item in addresses}:
                addresses.append(address)
        return ", ".join(addresses)


@require_superuser
def settings_index(request):
    instance = PlatformSettings.load()
    if request.method == "POST":
        form = SettingsForm(request.POST, instance=instance)
        if form.is_valid():
            changed_fields = list(form.changed_data)
            saved = form.save()
            if "monitoring_interval_seconds" in changed_fields:
                cache.delete_many([
                    "mon:disk", "mon:cpu", "mon:memory", "mon:pg", "mon:nginx",
                    "mon:helper", "mon:worker",
                ])
            audit(admin=request.user, action="settings.update",
                  object_type="PlatformSettings", object_id=str(saved.pk),
                  success=True, details={"updated_fields": changed_fields},
                  request=request)
            return redirect("settings_app:index")
    else:
        form = SettingsForm(instance=instance)
    return render(request, "settings/index.html", {"form": form})
