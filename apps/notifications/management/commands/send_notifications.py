from django.core.management.base import BaseCommand, CommandError
from apps.notifications.services import send_pending_notifications


class Command(BaseCommand):
    help = "Deliver queued operational notification emails with bounded retries."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=50)

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 500:
            raise CommandError("--limit must be between 1 and 500")
        sent = send_pending_notifications(limit=limit)
        self.stdout.write(self.style.SUCCESS(f"Sent {sent} notification email(s)."))
