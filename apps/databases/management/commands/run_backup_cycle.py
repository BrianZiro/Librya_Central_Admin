import logging
import signal

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from apps.databases.services import run_backup_cycle

logger = logging.getLogger("apps.databases")


class Command(BaseCommand):
    help = "Schedule due tenant backups, process queued backups, and apply retention."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=20)

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 500:
            raise CommandError("--limit must be between 1 and 500")
        stopping = {"value": False}
        old_handlers = {}

        def request_stop(signum, frame):
            stopping["value"] = True
            logger.info("Backup cycle received signal %s; finish the current backup and stop.", signum)

        for signum in (signal.SIGTERM, signal.SIGINT):
            old_handlers[signum] = signal.signal(signum, request_stop)
        try:
            result = run_backup_cycle(limit=limit, should_stop=lambda: stopping["value"])
            self.stdout.write(self.style.SUCCESS(
                "Backup cycle: scheduled={scheduled}, processed={processed}, retention={retention_processed}, stopped={stopped}".format(**result)
            ))
        finally:
            for signum, handler in old_handlers.items():
                signal.signal(signum, handler)
            close_old_connections()
