from django.contrib import admin
from .models import PlatformSettings


@admin.register(PlatformSettings)
class PlatformSettingsAdmin(admin.ModelAdmin):
    list_display = ("platform_name", "default_tenant_domain", "default_backup_frequency", "updated_at")

    def has_add_permission(self, request):
        # Singleton row only
        return not PlatformSettings.objects.exists()
