"""
One-shot variant: recover stale jobs, then drain the queue once.
Useful for cron or manual operations.
"""

from django.core.management.base import BaseCommand
from apps.provisioning.worker import (
    claim_next_job, run_one_job, recover_stale_jobs, worker_id,
)


class Command(BaseCommand):
    help = "Process all pending provisioning jobs, then exit."

    def handle(self, *args, **options):
        wid = worker_id()
        recover_stale_jobs()
        processed = 0
        while True:
            job = claim_next_job(wid)
            if job is None:
                break
            self.stdout.write(f"Processing job {job.pk} (school={job.school.slug})")
            run_one_job(job, wid)
            processed += 1
        self.stdout.write(self.style.SUCCESS(f"Processed {processed} job(s)."))