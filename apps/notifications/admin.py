from django.contrib import admin
from .models import Notification


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("created_at", "recipient", "title", "level", "is_read")
    list_filter = ("level", "is_read")
    search_fields = ("title", "message", "recipient__username")
    readonly_fields = ("id", "created_at")