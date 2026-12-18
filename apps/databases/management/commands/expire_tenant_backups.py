from django.core.management.base import BaseCommand, CommandError
from apps.databases.services import expire_old_backups


class Command(BaseCommand):
    help = "Apply the guarded tenant backup retention policy."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 1000:
            raise CommandError("--limit must be between 1 and 1000")
        count = expire_old_backups(limit=limit)
        self.stdout.write(self.style.SUCCESS(f"Expired {count} backup(s)."))
