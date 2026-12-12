"""
Suspend demos whose demo_expires_at has passed.
Intended for a systemd timer (or cron), every 15 minutes.
"""

from django.core.management.base import BaseCommand
from django.utils import timezone
from apps.demo.services import suspend_demo
from apps.schools.models import School, TenantStatus


class Command(BaseCommand):
    help = "Suspend expired demo tenants."

    def handle(self, *args, **options):
        now = timezone.now()
        expired = School.objects.filter(
            is_demo=True,
            tenant_status=TenantStatus.ACTIVE,
            demo_expires_at__lt=now,
        )
        count = 0
        for school in expired:
            try:
                suspend_demo(school=school, admin_user=None)
                count += 1
            except Exception as exc:
                self.stderr.write(f"Failed for {school.slug}: {exc}")
        self.stdout.write(self.style.SUCCESS(f"Suspended {count} expired demos."))