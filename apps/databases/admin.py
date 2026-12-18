from django.contrib import admin
from .models import TenantDatabase, DatabaseBackup


@admin.register(TenantDatabase)
class TenantDatabaseAdmin(admin.ModelAdmin):
    list_display = ("db_name", "school", "size_mb", "last_migration_at", "last_backup_at")
    search_fields = ("db_name", "school__name", "school__slug")
    readonly_fields = ("id",)


@admin.register(DatabaseBackup)
class DatabaseBackupAdmin(admin.ModelAdmin):
    list_display = ("id", "database", "backup_type", "created_at", "size_mb", "status", "verified_at", "expires_at")
    list_filter = ("status", "backup_type")
    readonly_fields = (
        "id", "database", "backup_type", "scheduled_for", "artifact_id",
        "file_size_bytes", "size_mb", "sha256", "verified_at",
        "restore_tested_at", "restore_in_progress", "expires_at", "status",
        "restore_started_at",
        "safe_error_detail", "triggered_by", "created_at", "started_at", "finished_at",
        "attempts", "next_retry_at", "deletion_attempted_at", "safe_deletion_error_detail",
    )
    fields = readonly_fields
    exclude = ("file_path",)
    search_fields = ("database__school__slug", "database__db_name")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
