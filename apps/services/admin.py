from django.contrib import admin
from .models import TenantService


@admin.register(TenantService)
class TenantServiceAdmin(admin.ModelAdmin):
    list_display = ("service_name", "school", "port", "status", "last_health_check")
    list_filter = ("status",)
    search_fields = ("service_name", "school__name")
    readonly_fields = ("id", "updated_at")