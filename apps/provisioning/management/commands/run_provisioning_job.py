"""
Force-execute one job synchronously, bypassing the queue.
Intended for administrators and tests.
"""

from django.core.management.base import BaseCommand, CommandError
from apps.provisioning.worker import claim_job, run_one_job, worker_id


class Command(BaseCommand):
    help = "Execute one provisioning job synchronously."

    def add_arguments(self, parser):
        parser.add_argument("job_id", type=str)

    def handle(self, *args, **options):
        wid = worker_id()
        job = claim_job(options["job_id"], wid)
        if job is None:
            raise CommandError("Job is missing or is not pending.")
        run_one_job(job, wid)
        job.refresh_from_db()
        self.stdout.write(f"Job {job.pk} finished with status: {job.status}")
