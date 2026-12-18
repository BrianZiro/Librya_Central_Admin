import pytest
from unittest.mock import patch
from apps.schools.models import School
from apps.provisioning.services import execute_job
from apps.provisioning.models import ProvisioningJob, JobStatus


@pytest.fixture
def school(db):
    return School.objects.create(
        name="Demo School", slug="demo1", email="demo1@example.com",
        subdomain="demo1.librya.co.ke", tenant_status="provisioning",
    )


@patch("apps.provisioning.services.call_provisioner")
def test_provisioning_happy_path(mock_prov, school, db, django_user_model):
    admin = django_user_model.objects.create_superuser(
        username="a@librya.co.ke", password="pw", email="a@librya.co.ke"
    )
    def fake_call(op, params=None, timeout=None):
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
    mock_prov.side_effect = fake_call

    job = ProvisioningJob.objects.create(
        school=school, initiator=admin,
        admin_full_name="Admin", admin_email="x@example.com",
        status=JobStatus.CLAIMED, worker_id="test-worker",
    )
    job.admin_password = "VeryStrongPassword!"
    job.save()
    execute_job(str(job.pk), "test-worker")
    job.refresh_from_db()
    school.refresh_from_db()
    assert job.status == JobStatus.COMPLETED
    assert school.tenant_status == "active"


@patch("apps.provisioning.services.call_provisioner")
def test_provisioning_failure(mock_prov, school, db, django_user_model):
    admin = django_user_model.objects.create_superuser(
        username="a2@librya.co.ke", password="pw", email="a2@librya.co.ke"
    )
    from core.infrastructure.runner import ProvisionerError
    mock_prov.side_effect = ProvisionerError("infra down")
    job = ProvisioningJob.objects.create(
        school=school, initiator=admin,
        status=JobStatus.CLAIMED, worker_id="test-worker",
    )
    execute_job(str(job.pk), "test-worker")
    job.refresh_from_db()
    assert job.status == JobStatus.FAILED
    assert "infra down" in job.last_error
