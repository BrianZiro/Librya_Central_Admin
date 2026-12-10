from django.core.management.base import BaseCommand
from apps.provisioning.models import ProvisioningJob, JobStatus
from apps.provisioning.services import run_provisioning_job


class Command(BaseCommand):
    help = "Process all pending provisioning jobs (safe for systemd timer)."

    def handle(self, *args, **options):
        pending = ProvisioningJob.objects.filter(status=JobStatus.PENDING)
        for job in pending:
            self.stdout.write(f"Processing job {job.pk} ({job.school.slug})")
            try:
                run_provisioning_job(job.pk)
            except Exception as exc:
                self.stderr.write(f"Failed: {exc}")