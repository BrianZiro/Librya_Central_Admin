"""
Force-execute one job synchronously, bypassing the queue.
Intended for administrators and tests.
"""

from django.core.management.base import BaseCommand
from apps.provisioning.models import ProvisioningJob
from apps.provisioning.services import execute_job
from apps.provisioning.worker import worker_id


class Command(BaseCommand):
    help = "Execute one provisioning job synchronously."

    def add_arguments(self, parser):
        parser.add_argument("job_id", type=str)

    def handle(self, *args, **options):
        job = ProvisioningJob.objects.get(pk=options["job_id"])
        execute_job(str(job.pk), worker_id())
        job.refresh_from_db()
        self.stdout.write(f"Job {job.pk} finished with status: {job.status}")