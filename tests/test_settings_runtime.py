import pytest

from apps.settings_app.models import PlatformSettings
from apps.settings_app.runtime import get_platform_setting
from apps.settings_app.views import SettingsForm


def settings_data(**overrides):
    data = {
        "platform_name": "Librya Central",
        "default_tenant_domain": "schools.example.ke",
        "support_email": "support@example.ke",
        "support_phone": "+254700000000",
        "default_demo_duration_days": 14,
        "monitoring_interval_seconds": 60,
        "default_backup_frequency": "daily",
        "scheduled_backup_retention_days": 30,
        "manual_backup_retention_days": 90,
        "backup_suspended_schools": "on",
        "email_notifications_enabled": "",
        "notification_emails": "",
    }
    data.update(overrides)
    return data


def test_settings_form_accepts_valid_runtime_values():
    form = SettingsForm(data=settings_data())
    assert form.is_valid(), form.errors


@pytest.mark.parametrize("field,value", [
    ("default_tenant_domain", "https://bad.example"),
    ("default_demo_duration_days", 0),
    ("default_demo_duration_days", 91),
    ("monitoring_interval_seconds", 4),
    ("monitoring_interval_seconds", 3601),
])
def test_settings_form_rejects_out_of_range_values(field, value):
    form = SettingsForm(data=settings_data(**{field: value}))
    assert not form.is_valid()
    assert field in form.errors


@pytest.mark.django_db
def test_persisted_platform_setting_is_used():
    PlatformSettings.objects.create(pk=1, default_demo_duration_days=21)
    assert get_platform_setting("default_demo_duration_days") == 21
