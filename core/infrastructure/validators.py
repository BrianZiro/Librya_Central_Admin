import hashlib
import re
from django.core.exceptions import ValidationError

SLUG_RE = re.compile(r"^[a-z][a-z0-9\-]{1,62}$")
TENANT_DB_RE = re.compile(r"^librya_[a-z0-9_]{1,50}_db$")
TENANT_DB_USER_RE = re.compile(r"^librya_[a-z0-9_]{1,50}_user$")
SERVICE_RE = re.compile(r"^librya-[a-z0-9\-]{1,62}$")
DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?)+$")
PORT_MIN, PORT_MAX = 1024, 65535

PILOT_DB_NAME = "librya_db"
PILOT_DB_USER = "librya_user"
RESERVED_SLUGS = {"admin", "www", "api", "mail", "smtp", "ftp", "pilot"}


def validate_slug(value: str) -> str:
    value = (value or "").strip().lower()
    if not SLUG_RE.match(value):
        raise ValidationError(
            "Slug must start with a letter and contain only lowercase "
            "letters, digits, and hyphens (2-63 characters)."
        )
    if value in RESERVED_SLUGS:
        raise ValidationError(f"'{value}' is a reserved slug.")
    return value


def validate_port(value: int) -> int:
    if not isinstance(value, int):
        raise ValidationError("Port must be an integer.")
    if not (PORT_MIN <= value <= PORT_MAX):
        raise ValidationError(f"Port must be between {PORT_MIN} and {PORT_MAX}.")
    return value


def validate_db_name(value: str) -> str:
    if not TENANT_DB_RE.match(value or ""):
        raise ValidationError("Invalid tenant database name format.")
    if value == PILOT_DB_NAME:
        raise ValidationError("Pilot database is off-limits.")
    return value


def validate_db_user(value: str) -> str:
    if not TENANT_DB_USER_RE.match(value or ""):
        raise ValidationError("Invalid tenant database user format.")
    if value == PILOT_DB_USER:
        raise ValidationError("Pilot user is off-limits.")
    return value


def validate_tenant_db_for_slug(db_name: str, slug: str) -> str:
    validate_slug(slug)
    validate_db_name(db_name)
    expected = f"{tenant_db_names(slug)[0]}"
    if db_name != expected:
        raise ValidationError("Tenant database name does not match its slug.")
    return db_name


def tenant_db_names(slug: str) -> tuple[str, str]:
    validate_slug(slug)
    component = slug.replace("-", "_")
    if len(component) > 50:
        digest = hashlib.sha256(slug.encode("utf-8")).hexdigest()[:8]
        component = f"{component[:41]}_{digest}"
    return f"librya_{component}_db", f"librya_{component}_user"


def validate_service_name(value: str) -> str:
    if not SERVICE_RE.match(value or ""):
        raise ValidationError("Invalid tenant service name format.")
    return value


def validate_domain(value: str) -> str:
    value = (value or "").lower()
    if not DOMAIN_RE.match(value):
        raise ValidationError("Invalid domain.")
    if value.endswith("..") or value.startswith(".") or value.endswith("."):
        raise ValidationError("Invalid domain.")
    return value
