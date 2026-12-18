import hashlib
import json
import uuid
from types import SimpleNamespace

import pytest

from deployment import provisioning_helper as helper


def _fake_psql_owner(db_user, marker):
    def fake(args, timeout=120, env=None, input_text=None):
        if args[0] == "psql" and "pg_database" in args[-1]:
            return SimpleNamespace(returncode=0, stdout=f"{db_user}|{marker}\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="; archive contents\n", stderr="")
    return fake


def _write_artifact(root, slug, db_name, artifact_id, content=b"custom postgres archive"):
    tenant_dir = root / slug
    tenant_dir.mkdir(parents=True)
    dump = tenant_dir / f"{artifact_id}.dump"
    dump.write_bytes(content)
    checksum = hashlib.sha256(content).hexdigest()
    (tenant_dir / f"{artifact_id}.dump.json").write_text(json.dumps({
        "backup_id": str(artifact_id), "slug": slug, "db_name": db_name,
        "file_size_bytes": len(content), "sha256": checksum,
    }))
    return dump, checksum


def _fake_system_run(cmd, **kwargs):
    if cmd[0] == "stat":
        return SimpleNamespace(returncode=0, stdout="root:postgres:710\n", stderr="")
    return SimpleNamespace(returncode=0, stdout="", stderr="")


def test_helper_verifies_identity_size_checksum_and_archive(tmp_path, monkeypatch):
    slug = "testschool"
    db_name = "librya_testschool_db"
    db_user = "librya_testschool_user"
    artifact_id = uuid.uuid4()
    dump, checksum = _write_artifact(tmp_path, slug, db_name, artifact_id)
    monkeypatch.setattr(helper, "BACKUP_DIR", str(tmp_path))
    monkeypatch.setattr(helper, "run", _fake_system_run)
    monkeypatch.setattr(helper, "psql_owner", _fake_psql_owner(db_user, f"librya-tenant:{slug}"))
    result = helper.op_tenant_db_backup_verify({
        "db_name": db_name, "slug": slug, "backup_id": str(artifact_id),
        "expected_sha256": checksum,
    })
    assert result["verified"] is True
    assert result["file_size_bytes"] == dump.stat().st_size


def test_helper_rejects_tampered_checksum(tmp_path, monkeypatch):
    slug = "testschool"
    artifact_id = uuid.uuid4()
    _write_artifact(tmp_path, slug, "librya_testschool_db", artifact_id)
    monkeypatch.setattr(helper, "BACKUP_DIR", str(tmp_path))
    monkeypatch.setattr(helper, "run", _fake_system_run)
    monkeypatch.setattr(helper, "psql_owner", _fake_psql_owner(
        "librya_testschool_user", f"librya-tenant:{slug}"
    ))
    (tmp_path / slug / f"{artifact_id}.dump").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="size|checksum"):
        helper.op_tenant_db_backup_verify({
            "db_name": "librya_testschool_db", "slug": slug,
            "backup_id": str(artifact_id),
        })


def test_helper_rejects_cross_tenant_database_identity(tmp_path, monkeypatch):
    slug = "testschool"
    artifact_id = uuid.uuid4()
    _write_artifact(tmp_path, slug, "librya_testschool_db", artifact_id)
    monkeypatch.setattr(helper, "BACKUP_DIR", str(tmp_path))
    monkeypatch.setattr(helper, "run", _fake_system_run)
    monkeypatch.setattr(helper, "psql_owner", _fake_psql_owner(
        "librya_other_user", f"librya-tenant:{slug}"
    ))
    with pytest.raises(ValueError, match="owner or identity marker"):
        helper.op_tenant_db_backup_verify({
            "db_name": "librya_testschool_db", "slug": slug,
            "backup_id": str(artifact_id),
        })


def test_helper_deletion_is_identity_checked_and_idempotent(tmp_path, monkeypatch):
    slug = "testschool"
    db_name = "librya_testschool_db"
    artifact_id = uuid.uuid4()
    _, checksum = _write_artifact(tmp_path, slug, db_name, artifact_id)
    monkeypatch.setattr(helper, "BACKUP_DIR", str(tmp_path))
    monkeypatch.setattr(helper, "run", _fake_system_run)
    monkeypatch.setattr(helper, "psql_owner", _fake_psql_owner(
        "librya_testschool_user", f"librya-tenant:{slug}"
    ))
    params = {"db_name": db_name, "slug": slug,
              "backup_id": str(artifact_id), "sha256": checksum}
    first = helper.op_tenant_db_backup_delete(params)
    second = helper.op_tenant_db_backup_delete(params)
    assert first["deleted"] is True
    assert second["deleted"] is True
    assert second["already_deleted"] is True
    assert (tmp_path / slug / f"{artifact_id}.dump.json").exists()
    assert not (tmp_path / slug / f"{artifact_id}.dump").exists()


def test_helper_rejects_path_traversal_slug():
    with pytest.raises(ValueError):
        helper._backup_paths("../other", str(uuid.uuid4()))
