from django.contrib import admin
from .models import Payment


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("school", "amount", "currency", "method", "status", "payment_date")
    list_filter = ("status", "method", "currency")
    search_fields = ("school__name", "reference")
    readonly_fields = ("id", "created_at")
    autocomplete_fields = ("school",)