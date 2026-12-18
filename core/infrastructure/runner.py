"""
Safe privileged-operation client.

- Never runs shell commands.
- Never includes credentials in exceptions.
- Times out on socket I/O.
- Redacts responses before logging.
"""

import json
import socket
import logging
from django.conf import settings
from core.infrastructure.allowlist import ALLOWED_OPERATIONS
from core.redaction import safe_error

logger = logging.getLogger("core.infrastructure")


class ProvisionerError(Exception):
    """Raised for any provisioning failure. Never contains credentials."""


def _validate_params(operation: str, params: dict) -> dict:
    """Best-effort client-side validation. Helper re-validates."""
    from core.infrastructure import validators

    p = dict(params or {})
    if operation == "allocate_port":
        validators.validate_slug(p.get("slug", ""))
        if (p.get("min_port") != settings.TENANT_PORT_MIN or
                p.get("max_port") != settings.TENANT_PORT_MAX):
            raise ProvisionerError("Tenant port range does not match platform settings.")
        used = p.get("used_ports", [])
        if not isinstance(used, list) or any(
            not isinstance(port, int) or not settings.TENANT_PORT_MIN <= port <= settings.TENANT_PORT_MAX
            for port in used
        ):
            raise ProvisionerError("Invalid reserved port list.")
    if operation in {
        "create_tenant_database", "create_tenant_role", "tenant_db_size",
        "tenant_db_connectivity", "tenant_db_backup", "tenant_db_backup_verify",
        "tenant_db_backup_delete", "tenant_db_restore",
    }:
        validators.validate_tenant_db_for_slug(
            p.get("db_name", ""), p.get("slug", "")
        )
    if operation in {"tenant_db_backup", "tenant_db_backup_verify", "tenant_db_backup_delete", "tenant_db_restore"}:
        import uuid
        try:
            p["backup_id"] = str(uuid.UUID(str(p.get("backup_id", ""))))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ProvisionerError("Invalid backup identifier.") from exc
    if operation in {"tenant_db_backup_delete", "tenant_db_restore"}:
        checksum = p.get("sha256" if operation == "tenant_db_backup_delete" else "expected_sha256", "")
        if not isinstance(checksum, str) or len(checksum) != 64 or any(c not in "0123456789abcdef" for c in checksum):
            raise ProvisionerError("Invalid backup checksum.")
    if operation == "tenant_db_backup_verify" and "expected_sha256" in p:
        checksum = p["expected_sha256"]
        if (not isinstance(checksum, str) or len(checksum) != 64
                or any(c not in "0123456789abcdef" for c in checksum)):
            raise ProvisionerError("Invalid backup checksum.")
    if operation in {
        "create_tenant_role", "tenant_db_restore", "tenant_db_connectivity",
    }:
        validators.validate_db_user(p.get("db_user", ""))
        expected_user = validators.tenant_db_names(p["slug"])[1]
        if p["db_user"] != expected_user:
            raise ProvisionerError("Tenant database user does not match its slug.")
    if operation in {"create_tenant_role", "tenant_db_connectivity"}:
        password_key = "db_password" if operation == "tenant_db_connectivity" else "password"
        if not isinstance(p.get(password_key), str) or len(p[password_key]) < 16:
            raise ProvisionerError("Tenant DB password too short.")
    if operation in {
        "write_tenant_env", "tenant_migrate", "tenant_create_superuser",
        "tenant_hostname_check",
    }:
        validators.validate_slug(p.get("slug", ""))
    if operation == "systemctl_tenant_action":
        validators.validate_service_name(p.get("service_name", ""))
        if p.get("action") not in {"start", "stop", "restart", "status"}:
            raise ProvisionerError("Illegal systemctl action.")
    return p


def call_provisioner(operation: str, params: dict | None = None, timeout: int | None = None) -> dict:
    if operation not in ALLOWED_OPERATIONS:
        raise ProvisionerError(f"Operation not allowed: {operation}")

    params = _validate_params(operation, params or {})

    envelope = {
        "operation": operation,
        "params": params,
        "token": settings.PROVISIONER_SHARED_TOKEN,
    }
    payload = json.dumps(envelope).encode("utf-8")

    timeout = timeout or settings.PROVISIONER_TIMEOUT
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)

    try:
        try:
            sock.connect(settings.PROVISIONER_SOCKET)
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            # Do not include the socket path in the user-facing message.
            raise ProvisionerError("Provisioning service is not available.") from exc

        sock.sendall(payload)
        sock.shutdown(socket.SHUT_WR)

        chunks = []
        while True:
            data = sock.recv(65536)
            if not data:
                break
            chunks.append(data)
        raw = b"".join(chunks).decode("utf-8", errors="replace")
    except socket.timeout as exc:
        logger.error("Provisioner timeout for operation=%s", operation)
        raise ProvisionerError("Provisioning service timed out.") from exc
    except OSError as exc:
        logger.error("Provisioner socket error op=%s err=%s", operation, safe_error(exc))
        raise ProvisionerError("Provisioning service communication failed.") from exc
    finally:
        sock.close()

    try:
        response = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        logger.error("Provisioner returned malformed JSON op=%s", operation)
        raise ProvisionerError("Invalid response from provisioning service.")

    if not isinstance(response, dict) or response.get("protocol_version") != 2:
        raise ProvisionerError("Provisioning service protocol is incompatible.")
    if response.get("operation") not in {operation, "unknown"}:
        raise ProvisionerError("Provisioning service returned a mismatched operation.")

    if not response.get("ok"):
        # The helper is responsible for scrubbing its own error text,
        # but redact once more defensively.
        from core.redaction import redact
        err = redact(response.get("error", "Unknown provisioning error."))
        raise ProvisionerError(err)

    result = response.get("result")
    if not isinstance(result, dict):
        raise ProvisionerError("Provisioning service returned an invalid result.")
    return result
