from django.contrib import admin
from .models import School


@admin.register(School)
class SchoolAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "tenant_status", "is_demo", "county", "created_at")
    list_filter = ("tenant_status", "is_demo", "county", "category")
    search_fields = ("name", "slug", "email", "subdomain")
    readonly_fields = ("id", "created_at", "updated_at", "subdomain")
    ordering = ("-created_at",)
    fieldsets = (
        (None, {"fields": ("name", "slug", "email", "phone", "physical_address", "county", "category", "subdomain", "registration_date", "tenant_status", "is_demo", "demo_expires_at")}),
        ("Backup policy", {"fields": ("backup_frequency", "backup_retention_days")}),
        ("Tenant infrastructure", {"fields": ("db_name", "db_user", "app_port", "service_name", "env_path", "media_path", "application_version")}),
        ("Timestamps", {"fields": ("id", "created_at", "updated_at")}),
    )
