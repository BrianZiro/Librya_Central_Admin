from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from apps.databases.services import process_pending_backups


class Command(BaseCommand):
    help = "Process queued tenant database backups."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=20)

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 500:
            raise CommandError("--limit must be between 1 and 500")
        try:
            count = process_pending_backups(limit=limit)
            self.stdout.write(self.style.SUCCESS(f"Processed {count} backup(s)."))
        finally:
            close_old_connections()
