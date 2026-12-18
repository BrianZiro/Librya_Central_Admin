from django.contrib import admin
from .models import SupportCase, SupportNote


class SupportNoteInline(admin.TabularInline):
    model = SupportNote
    extra = 0
    can_delete = False
    readonly_fields = ("author", "body", "created_at")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(SupportCase)
class SupportCaseAdmin(admin.ModelAdmin):
    list_display = ("title", "school", "status", "priority", "assigned_to", "updated_at")
    list_filter = ("status", "priority", "category")
    search_fields = ("title", "school__name", "school__slug")
    readonly_fields = ("id", "created_by", "created_at", "updated_at", "resolved_at")
    inlines = (SupportNoteInline,)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SupportNote)
class SupportNoteAdmin(admin.ModelAdmin):
    list_display = ("case", "author", "created_at")
    readonly_fields = ("case", "author", "body", "created_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
