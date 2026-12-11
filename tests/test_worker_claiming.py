import pytest
from django.utils import timezone
from apps.provisioning.models import ProvisioningJob, JobStatus
from apps.provisioning.worker import claim_next_job, recover_stale_jobs


@pytest.mark.django_db
def test_atomic_claim(school, superuser):
    ProvisioningJob.objects.create(school=school, initiator=superuser)
    j1 = claim_next_job("worker-A")
    assert j1 is not None
    assert j1.worker_id == "worker-A"
    j2 = claim_next_job("worker-B")
    assert j2 is None


@pytest.mark.django_db
def test_stale_recovery(school, superuser):
    job = ProvisioningJob.objects.create(
        school=school, initiator=superuser,
        status=JobStatus.DB_CREATION, worker_id="dead-worker",
        claimed_at=timezone.now() - timezone.timedelta(hours=1),
        heartbeat_at=timezone.now() - timezone.timedelta(hours=1),
    )
    recovered = recover_stale_jobs(stale_after_seconds=60)
    assert recovered == 1
    job.refresh_from_db()
    assert job.status == JobStatus.PENDING
    assert job.retry_count == 1


@pytest.mark.django_db
def test_stale_recovery_exceeds_retries(school, superuser):
    job = ProvisioningJob.objects.create(
        school=school, initiator=superuser,
        status=JobStatus.DB_CREATION, worker_id="dead-worker",
        retry_count=3, max_retries=3,
        claimed_at=timezone.now() - timezone.timedelta(hours=1),
        heartbeat_at=timezone.now() - timezone.timedelta(hours=1),
    )
    recover_stale_jobs(stale_after_seconds=60)
    job.refresh_from_db()
    assert job.status == JobStatus.ATTENTION