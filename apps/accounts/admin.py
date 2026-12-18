from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group

from core.roles import MANAGED_ROLE_NAMES
from core.services.audit import audit


User = get_user_model()


class CentralUserAdmin(UserAdmin):
    """Superuser-only account manager with controlled, audited role assignment."""

    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Personal information", {"fields": ("first_name", "last_name", "email")}),
        ("Access", {"fields": ("is_active", "is_staff", "is_superuser", "groups")}),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": (
            "username", "password1", "password2", "first_name", "last_name",
            "email", "is_active", "is_staff", "is_superuser", "groups",
        )}),
    )

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "groups":
            kwargs["queryset"] = Group.objects.filter(name__in=MANAGED_ROLE_NAMES).order_by("name")
        elif db_field.name == "user_permissions":
            kwargs["queryset"] = db_field.remote_field.model.objects.none()
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        previous = None
        if change:
            previous = User.objects.filter(pk=obj.pk).values(
                "is_active", "is_superuser", "is_staff",
            ).first()
        super().save_model(request, obj, form, change)
        audit(
            admin=request.user,
            action="admin.user.updated" if change else "admin.user.created",
            object_type="User", object_id=str(obj.pk), success=True,
            details={
                "active": obj.is_active,
                "staff": obj.is_staff,
                "superuser": obj.is_superuser,
                "previous_active": previous["is_active"] if previous else None,
                "previous_superuser": previous["is_superuser"] if previous else None,
            },
            request=request,
        )

    def save_related(self, request, form, formsets, change):
        previous = set()
        if change:
            previous = set(form.instance.groups.values_list("name", flat=True))
        super().save_related(request, form, formsets, change)
        current = set(form.instance.groups.values_list("name", flat=True))
        if previous != current:
            audit(
                admin=request.user, action="admin.user.roles_changed",
                object_type="User", object_id=str(form.instance.pk), success=True,
                details={
                    "assigned_roles": sorted(current - previous),
                    "revoked_roles": sorted(previous - current),
                }, request=request,
            )


class ReadOnlyCentralGroupAdmin(GroupAdmin):
    """Role permission definitions are code managed, not editable in the UI."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.unregister(User)
admin.site.register(User, CentralUserAdmin)
admin.site.unregister(Group)
admin.site.register(Group, ReadOnlyCentralGroupAdmin)
