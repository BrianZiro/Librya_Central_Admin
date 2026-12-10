from django.contrib import admin
from .models import SubscriptionPlan, Subscription


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(admin.ModelAdmin):
    list_display = ("name", "monthly_price", "annual_price", "max_users", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name",)


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("school", "plan", "start_date", "expiry_date", "status", "payment_status")
    list_filter = ("status", "payment_status", "plan")
    search_fields = ("school__name", "school__slug")
    autocomplete_fields = ("school", "plan")
    readonly_fields = ("id", "created_at", "updated_at")