import pytest
from unittest.mock import patch
from apps.provisioning.models import JobStatus
from apps.provisioning.services import execute_job


@patch("apps.provisioning.services.call_provisioner")
def test_active_only_after_health(mock_prov, school, superuser):
    from apps.provisioning.models import ProvisioningJob
    def fake(op, params=None, timeout=None):
        if op == "allocate_port":
            return {"port": 8123}
        if op == "tenant_health_check":
            return {"healthy": False, "detail": "timeout"}
        return {}
    mock_prov.side_effect = fake

    job = ProvisioningJob.objects.create(
        school=school, initiator=superuser,
        status=JobStatus.CLAIMED, worker_id="w-A",
        admin_email="", admin_full_name="",
    )
    execute_job(str(job.pk), "w-A")
    job.refresh_from_db()
    school.refresh_from_db()
    assert job.status == JobStatus.FAILED
    assert school.tenant_status == "failed"