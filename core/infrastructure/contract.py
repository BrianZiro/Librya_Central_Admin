"""
Mirror of deployment/tenant_env_contract.py.

This module is imported by the web/worker process and by tests.
The helper imports the file directly from the deployment/ directory
(it lives on the same filesystem). Do not duplicate values here —
only structural helpers and validation.
"""

import importlib.util
from pathlib import Path
from django.conf import settings

_contract_path = Path(settings.BASE_DIR) / "deployment" / "tenant_env_contract.py"
_spec = importlib.util.spec_from_file_location("_tenant_env_contract", _contract_path)
_contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_contract)

ENV_CONTRACT_VERSION = _contract.ENV_CONTRACT_VERSION
TENANT_SETTINGS_MODULE = _contract.TENANT_SETTINGS_MODULE
TENANT_WSGI_APP = _contract.TENANT_WSGI_APP
ENV_VARS = _contract.ENV_VARS
FORBIDDEN_PREFIXES = _contract.FORBIDDEN_PREFIXES
REQUIRED_KEYS = _contract.REQUIRED_KEYS


def assert_env_matches_contract(env: dict) -> None:
    """Raise if an env dict violates the contract (for tests & validation)."""
    missing = REQUIRED_KEYS - set(env)
    if missing:
        raise ValueError(f"Missing required env keys: {sorted(missing)}")
    for key in env:
        for prefix in FORBIDDEN_PREFIXES:
            if key.startswith(prefix):
                raise ValueError(
                    f"Env key '{key}' uses forbidden prefix '{prefix}'."
                )