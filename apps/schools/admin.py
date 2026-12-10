from django.contrib import admin
from .models import School


@admin.register(School)
class SchoolAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "tenant_status", "is_demo", "county", "created_at")
    list_filter = ("tenant_status", "is_demo", "county", "category")
    search_fields = ("name", "slug", "email", "subdomain")
    readonly_fields = ("id", "created_at", "updated_at", "subdomain")
    ordering = ("-created_at",)