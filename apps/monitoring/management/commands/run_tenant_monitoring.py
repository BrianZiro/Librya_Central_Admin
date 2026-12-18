from django.core.management.base import BaseCommand, CommandError
from apps.monitoring.services import monitor_tenants


class Command(BaseCommand):
    help = "Check each active and suspended tenant independently."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=200)

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 2000:
            raise CommandError("--limit must be between 1 and 2000")
        count = monitor_tenants(limit=limit)
        self.stdout.write(self.style.SUCCESS(f"Monitored {count} tenant(s)."))
