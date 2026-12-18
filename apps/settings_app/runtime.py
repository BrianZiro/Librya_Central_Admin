"""Read persisted non-secret platform defaults with settings fallbacks."""

from django.conf import settings

from .models import PlatformSettings


FALLBACKS = {
    "platform_name": settings.PLATFORM_NAME,
    "platform_name": settings.PLATFORM_NAME,
    "default_tenant_domain": settings.DEFAULT_TENANT_DOMAIN,
    "support_email": settings.SUPPORT_EMAIL,
    "support_phone": settings.SUPPORT_PHONE,
    "default_demo_duration_days": settings.DEFAULT_DEMO_DURATION_DAYS,
    "monitoring_interval_seconds": settings.MONITORING_CACHE_SECONDS,
}


def get_platform_setting(name):
    if name not in FALLBACKS:
        raise KeyError(f"Unsupported runtime setting: {name}")
    value = PlatformSettings.objects.filter(pk=1).values_list(name, flat=True).first()
    return FALLBACKS[name] if value is None else value
