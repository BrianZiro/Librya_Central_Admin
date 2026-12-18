from django.conf import settings

from .models import PlatformSettings


def platform_context(request):
    values = PlatformSettings.objects.filter(pk=1).values(
        "platform_name", "support_email", "support_phone",
    ).first() or {}
    return {
        "platform_name": values.get("platform_name") or settings.PLATFORM_NAME,
        "platform_support_email": values.get("support_email") or settings.SUPPORT_EMAIL,
        "platform_support_phone": values.get("support_phone") or settings.SUPPORT_PHONE,
    }
