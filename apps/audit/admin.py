from django.contrib import admin
from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "admin", "action", "object_type", "object_id", "success")
    list_filter = ("success", "action", "object_type")
    search_fields = ("action", "object_id", "admin__username")
    readonly_fields = (
        "id", "admin", "action", "object_type", "object_id",
        "success", "details", "ip_address", "user_agent", "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False