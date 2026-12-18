from unittest.mock import patch
import pytest
from django.utils import timezone
from apps.provisioning.models import ProvisioningJob, JobStatus
from apps.provisioning.services import execute_job, start_provisioning_job
from apps.schools.models import School


@pytest.fixture
def ready_school(school):
    School.objects.filter(pk=school.pk).update(tenant_status="provisioning")
    school.refresh_from_db()
    return school


@patch("apps.provisioning.services.call_provisioner")
def test_full_flow_success(mock_prov, ready_school, superuser):
    def fake(op, params=None, timeout=None):
        if op == "allocate_port":
            return {"port": 8123}
        if op == "create_tenant_database":
            return {"verified": True}
        if op == "create_tenant_role":
            return {"verified": True}
        if op == "tenant_db_connectivity":
            return {"connected": True}
        if op == "systemctl_tenant_action":
            return {"ok": True, "active": True}
        if op == "tenant_health_check":
            return {"healthy": True}
        return {}
    mock_prov.side_effect = fake

    job = ProvisioningJob.objects.create(
        school=ready_school, initiator=superuser,
        status=JobStatus.CLAIMED, worker_id="worker-A",
        admin_full_name="A", admin_email="a@example.com",
    )
    job.admin_password = "SuperStrongPass!1"
    job.save()

    execute_job(str(job.pk), "worker-A")
    job.refresh_from_db()
    ready_school.refresh_from_db()
    assert job.status == JobStatus.COMPLETED
    assert ready_school.tenant_status == "active"
    # Credentials cleared after superuser step
    assert job.admin_email == ""
    assert job.admin_password == ""


@patch("apps.provisioning.services.call_provisioner")
def test_full_flow_failure_on_db(mock_prov, ready_school, superuser):
    def fake(op, params=None, timeout=None):
        if op == "allocate_port":
            return {"port": 8123}
        if op == "create_tenant_database":
            from core.infrastructure.runner import ProvisionerError
            raise ProvisionerError("createdb failed")
        return {}
    mock_prov.side_effect = fake

    job = ProvisioningJob.objects.create(
        school=ready_school, initiator=superuser,
        status=JobStatus.CLAIMED, worker_id="worker-A",
    )
    execute_job(str(job.pk), "worker-A")
    job.refresh_from_db()
    assert job.status == JobStatus.FAILED
    assert "createdb failed" in job.last_error


def test_start_creates_job(ready_school, superuser):
    job = start_provisioning_job(
        school=ready_school, initiator=superuser,
        admin_full_name="A", admin_email="a@example.com",
        admin_password="SomeVeryStrong123!",
    )
    assert job.pk is not None
    assert job.status == JobStatus.PENDING
    ready_school.refresh_from_db()
    assert ready_school.tenant_status == "provisioning"


def test_duplicate_active_job_prevented(ready_school, superuser):
    ProvisioningJob.objects.create(school=ready_school, initiator=superuser)
    job2 = start_provisioning_job(
        school=ready_school, initiator=superuser,
        admin_full_name="B", admin_email="b@example.com",
        admin_password="SomeVeryStrong123!",
    )
    assert ProvisioningJob.objects.filter(school=ready_school).count() == 1
    assert job2 is not None
