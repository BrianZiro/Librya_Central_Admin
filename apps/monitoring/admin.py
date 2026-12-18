from django.contrib import admin
from .models import MonitoringResult


@admin.register(MonitoringResult)
class MonitoringResultAdmin(admin.ModelAdmin):
    list_display = ("checked_at", "school", "component", "status")
    list_filter = ("component", "status")
    search_fields = ("school__name", "school__slug", "component")
    readonly_fields = ("school", "component", "status", "details", "checked_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
