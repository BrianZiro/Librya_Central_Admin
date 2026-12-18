import pytest
from unittest.mock import patch
from apps.provisioning.models import ProvisioningJob, JobStatus
from apps.provisioning.services import execute_job
from apps.databases.models import TenantDatabase
from apps.services.models import TenantService


@patch("apps.provisioning.services.call_provisioner")
def test_provisioning_populates_database_and_service(mock_prov, school, superuser):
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
        school=school, initiator=superuser,
        status=JobStatus.CLAIMED, worker_id="w-A",
    )
    execute_job(str(job.pk), "w-A")

    assert TenantDatabase.objects.filter(school=school).exists()
    assert TenantService.objects.filter(school=school).exists()
