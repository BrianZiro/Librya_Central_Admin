import pytest
from core.infrastructure.contract import (
    REQUIRED_KEYS, assert_env_matches_contract, ENV_VARS, FORBIDDEN_PREFIXES,
)


def test_required_keys_present():
    env = {k: "x" for k in REQUIRED_KEYS}
    assert_env_matches_contract(env)


def test_missing_key_fails():
    env = {k: "x" for k in REQUIRED_KEYS if k != "SECRET_KEY"}
    with pytest.raises(ValueError):
        assert_env_matches_contract(env)


def test_forbidden_prefix_fails():
    env = {k: "x" for k in REQUIRED_KEYS}
    env["DJANGO_SECRET_KEY"] = "x"
    with pytest.raises(ValueError):
        assert_env_matches_contract(env)