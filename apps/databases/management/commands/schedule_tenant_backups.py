from django.core.management.base import BaseCommand
from apps.databases.services import schedule_due_backups


class Command(BaseCommand):
    help = "Idempotently schedule due tenant database backups."

    def handle(self, *args, **options):
        count = schedule_due_backups()
        self.stdout.write(self.style.SUCCESS(f"Queued or retried {count} due backup(s)."))
