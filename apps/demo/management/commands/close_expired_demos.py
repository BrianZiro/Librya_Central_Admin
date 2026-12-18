"""
Suspend demos whose demo_expires_at has passed.
Intended for a systemd timer (or cron), every 15 minutes.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone
from apps.demo.services import suspend_demo
from apps.schools.models import School, TenantStatus


class Command(BaseCommand):
    help = "Suspend expired demo tenants."

    def handle(self, *args, **options):
        now = timezone.now()
        approaching = School.objects.filter(
            is_demo=True,
            tenant_status=TenantStatus.ACTIVE,
            demo_expires_at__gt=now,
            demo_expires_at__lte=now + timedelta(days=3),
        )
        from apps.notifications.services import notify_admins
        for school in approaching:
            notify_admins(
                title="Demo approaching expiry",
                message=f"Demo {school.slug} is scheduled to expire on {school.demo_expires_at:%Y-%m-%d %H:%M %Z}.",
                level="warning",
                event_key=f"demo-expiring:{school.pk}:{school.demo_expires_at.isoformat()}",
            )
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
                notify_admins(
                    title="Demo expired",
                    message=f"Demo {school.slug} expired and was suspended.",
                    level="warning", event_key=f"demo-expired:{school.pk}",
                )
            except Exception as exc:
                self.stderr.write(f"Failed for {school.slug}: {exc}")
        self.stdout.write(self.style.SUCCESS(f"Suspended {count} expired demos."))
