from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError

from core.roles import ROLE_PERMISSIONS
from core.services.audit import audit


class Command(BaseCommand):
    help = "Create and synchronize the managed Central Admin role groups."

    def handle(self, *args, **options):
        for group_name, permission_names in ROLE_PERMISSIONS.items():
            permissions = []
            for full_name in sorted(permission_names):
                app_label, codename = full_name.split(".", 1)
                permission = Permission.objects.filter(
                    content_type__app_label=app_label, codename=codename,
                ).first()
                if not permission:
                    raise CommandError(
                        f"Permission {full_name} is missing. Apply migrations on the intended database first."
                    )
                permissions.append(permission)
            group, _ = Group.objects.get_or_create(name=group_name)
            group.permissions.set(permissions)
            audit(
                admin=None, action="admin.role.permissions_synced",
                object_type="Group", object_id=str(group.pk), success=True,
                details={"role": group_name, "permissions": sorted(permission_names)},
            )
            self.stdout.write(self.style.SUCCESS(
                f"Synchronized {group_name} ({len(permissions)} permissions)."
            ))
