from django.contrib import admin
from .models import TenantDatabase, DatabaseBackup


@admin.register(TenantDatabase)
class TenantDatabaseAdmin(admin.ModelAdmin):
    list_display = ("db_name", "school", "size_mb", "last_migration_at", "last_backup_at")
    search_fields = ("db_name", "school__name", "school__slug")
    readonly_fields = ("id",)


@admin.register(DatabaseBackup)
class DatabaseBackupAdmin(admin.ModelAdmin):
    list_display = ("id", "database", "created_at", "size_mb", "status")
    list_filter = ("status",)
    readonly_fields = ("id", "created_at")