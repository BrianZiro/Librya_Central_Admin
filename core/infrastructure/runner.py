"""
Safe privileged-operation client.

The web process never runs shell commands directly. It talks to the
local provisioning helper over a Unix domain socket using a JSON
envelope protected by a shared secret. The helper independently
re-validates every argument against the allowlist.
"""

import json
import socket
import logging
from django.conf import settings

logger = logging.getLogger("core.infrastructure")


class ProvisionerError(Exception):
    pass


def call_provisioner(operation: str, params: dict | None = None, timeout: int | None = None) -> dict:
    from core.infrastructure.allowlist import ALLOWED_OPERATIONS

    if operation not in ALLOWED_OPERATIONS:
        raise ProvisionerError(f"Operation not allowed: {operation}")

    params = params or {}
    payload = json.dumps({
        "operation": operation,
        "params": params,
        "token": settings.PROVISIONER_SHARED_TOKEN,
    }).encode("utf-8")

    timeout = timeout or settings.PROVISIONER_TIMEOUT
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(settings.PROVISIONER_SOCKET)
        sock.sendall(payload)
        sock.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            data = sock.recv(65536)
            if not data:
                break
            chunks.append(data)
        raw = b"".join(chunks).decode("utf-8", errors="replace")
    except (OSError, socket.timeout) as exc:
        logger.exception("Provisioner socket failure: op=%s", operation)
        raise ProvisionerError(f"Provisioner communication failed: {exc}") from exc
    finally:
        sock.close()

    try:
        response = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProvisionerError("Invalid response from provisioner.") from exc

    if not response.get("ok"):
        raise ProvisionerError(response.get("error", "Unknown provisioning error."))
    return response.get("result", {})