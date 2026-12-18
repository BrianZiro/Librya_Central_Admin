import pytest
from apps.provisioning.models import ProvisioningJob, JobStatus
from apps.provisioning.services import _assert_owner, OwnershipLost


@pytest.mark.django_db
def test_assert_owner_rejects_other_worker(school, superuser):
    job = ProvisioningJob.objects.create(
        school=school, initiator=superuser,
        status=JobStatus.CLAIMED, worker_id="w-A",
    )
    _assert_owner(str(job.pk), "w-A")
    with pytest.raises(OwnershipLost):
        _assert_owner(str(job.pk), "w-B")


@pytest.mark.django_db
def test_transition_requires_owner(school, superuser):
    job = ProvisioningJob.objects.create(
        school=school, initiator=superuser,
        status=JobStatus.CLAIMED, worker_id="w-A",
    )
    with pytest.raises(RuntimeError):
        job.transition_to(JobStatus.VALIDATING, worker_id="w-B")


@pytest.mark.django_db
def test_same_state_transition_requires_owner(school, superuser):
    job = ProvisioningJob.objects.create(
        school=school, initiator=superuser,
        status=JobStatus.VALIDATING, worker_id="w-A",
    )
    with pytest.raises(RuntimeError):
        job.transition_to(JobStatus.VALIDATING, worker_id="w-B")
