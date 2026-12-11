import pytest
from django.test import override_settings


def test_school_password_roundtrip(school):
    school.db_password = "VerySecret123!@#"
    school.save()
    school.refresh_from_db()
    assert school.db_password == "VerySecret123!@#"
    assert "VerySecret123" not in school.db_password_enc


def test_job_password_roundtrip(school, superuser):
    from apps.provisioning.models import ProvisioningJob
    job = ProvisioningJob(school=school, initiator=superuser)
    job.admin_password = "AdminSecretABC"
    job.save()
    job.refresh_from_db()
    assert job.admin_password == "AdminSecretABC"
    assert "AdminSecretABC" not in job.admin_password_enc


def test_clear_credentials(school, superuser):
    from apps.provisioning.models import ProvisioningJob
    job = ProvisioningJob(school=school, initiator=superuser)
    job.admin_password = "X"
    job.admin_email = "x@example.com"
    job.admin_full_name = "X"
    job.save()
    job.clear_credentials()
    job.refresh_from_db()
    assert job.admin_password == ""
    assert job.admin_email == ""
    assert job.admin_full_name == ""


def test_redaction():
    from core.redaction import redact
    assert "hunter2" not in redact("password=hunter2")
    assert "sk-xxx" not in redact("token=sk-xxx")
    assert "hunter2" not in redact("authorization: bearer hunter2")