import re
from django.core.exceptions import ValidationError

SLUG_RE = re.compile(r"^[a-z][a-z0-9\-]{1,62}$")
TENANT_DB_RE = re.compile(r"^librya_[a-z0-9_]{1,50}_db$")
SERVICE_RE = re.compile(r"^librya-[a-z0-9\-]{1,62}$")
PORT_MIN = 1024
PORT_MAX = 65535


def validate_slug(value: str) -> str:
    value = (value or "").strip().lower()
    if not SLUG_RE.match(value):
        raise ValidationError(
            "Slug must start with a letter and contain only lowercase letters, digits, and hyphens."
        )
    if value in {"admin", "www", "api", "mail", "demo", "smtp", "ftp"}:
        # demo is reserved only at provisioning level for demo tenant,
        # but disallowing generic conflict is safer — admin is CRITICAL.
        if value in {"admin", "www", "api", "mail", "smtp", "ftp"}:
            raise ValidationError(f"'{value}' is a reserved slug.")
    return value


def validate_port(value: int) -> int:
    if not isinstance(value, int):
        raise ValidationError("Port must be an integer.")
    if not (PORT_MIN <= value <= PORT_MAX):
        raise ValidationError(f"Port must be between {PORT_MIN} and {PORT_MAX}.")
    return value


def validate_db_name(value: str) -> str:
    if not TENANT_DB_RE.match(value):
        raise ValidationError("Invalid tenant database name format.")
    return value


def validate_service_name(value: str) -> str:
    if not SERVICE_RE.match(value):
        raise ValidationError("Invalid tenant service name format.")
    return value


def validate_domain(value: str) -> str:
    if not re.match(r"^[a-z0-9\.\-]+$", value or ""):
        raise ValidationError("Invalid domain.")
    if ".." in value or value.startswith(".") or value.endswith("."):
        raise ValidationError("Invalid domain.")
    return value