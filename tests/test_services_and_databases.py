from unittest.mock import patch
import pytest
from apps.services.services import perform_action, check_health
from apps.services.models import TenantService
from apps.databases.models import TenantDatabase
from apps.databases.services import create_backup


@pytest.fixture
def tenant_service(school):
    return TenantService.objects.create(
        school=school, service_name=f"librya-{school.slug}",
        port=8123, status=TenantService.State.UNKNOWN,
    )


@pytest.fixture
def tenant_db(school):
    return TenantDatabase.objects.create(
        school=school, db_name=f"librya_{school.slug}_db",
        db_user=f"librya_{school.slug}_user",
    )


@patch("apps.services.services.call_provisioner")
def test_service_restart_ok(mock_prov, tenant_service, superuser):
    mock_prov.return_value = {"ok": True, "output": "ok"}
    perform_action(tenant_service, "restart", initiated_by=superuser)
    tenant_service.refresh_from_db()
    assert tenant_service.status == TenantService.State.RUNNING
    assert tenant_service.last_restart is not None


@patch("apps.services.services.call_provisioner")
def test_health_unknown(mock_prov, tenant_service):
    from core.infrastructure.runner import ProvisionerError
    mock_prov.side_effect = ProvisionerError("socket gone")
    result = check_health(tenant_service)
    assert result["healthy"] is False
    assert result.get("unknown") is True


@patch("apps.databases.services.call_provisioner")
def test_backup_success(mock_prov, tenant_db, superuser):
    mock_prov.return_value = {"path": "/var/backups/x.dump", "size_mb": 5}
    backup = create_backup(tenant_db, initiated_by=superuser)
    assert backup.status == "completed"
    assert backup.file_path == "/var/backups/x.dump"


@patch("apps.databases.services.call_provisioner")
def test_backup_failure(mock_prov, tenant_db, superuser):
    from core.infrastructure.runner import ProvisionerError
    mock_prov.side_effect = ProvisionerError("pg_dump failed")
    backup = create_backup(tenant_db, initiated_by=superuser)
    assert backup.status == "failed"
    assert "pg_dump failed" in backup.error


def test_backup_refuses_pilot(tenant_db, superuser):
    tenant_db.db_name = "librya_db"
    with pytest.raises(ValueError):
        create_backup(tenant_db, initiated_by=superuser)