from django.contrib import admin
from .models import ProvisioningJob, ProvisioningStep


class StepInline(admin.TabularInline):
    model = ProvisioningStep
    extra = 0
    readonly_fields = ("id", "name", "status", "started_at", "finished_at", "message")
    can_delete = False


@admin.register(ProvisioningJob)
class ProvisioningJobAdmin(admin.ModelAdmin):
    list_display = ("id", "school", "status", "current_step", "retry_count", "created_at")
    list_filter = ("status",)
    search_fields = ("school__name", "school__slug")
    readonly_fields = (
        "id", "started_at", "finished_at", "created_at", "updated_at",
        "admin_password_enc",
    )
    inlines = [StepInline]


@admin.register(ProvisioningStep)
class ProvisioningStepAdmin(admin.ModelAdmin):
    list_display = ("job", "name", "status", "started_at", "finished_at")
    list_filter = ("status", "name")