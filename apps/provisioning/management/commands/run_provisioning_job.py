from django.core.management.base import BaseCommand
from apps.provisioning.services import run_provisioning_job


class Command(BaseCommand):
    help = "Execute a provisioning job synchronously (used by systemd worker)."

    def add_arguments(self, parser):
        parser.add_argument("job_id", type=str)

    def handle(self, *args, **options):
        run_provisioning_job(options["job_id"])
        self.stdout.write(self.style.SUCCESS(f"Job {options['job_id']} finished."))