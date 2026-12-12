"""
AUTHORITATIVE CONTRACT for tenant deployments.

The tenant application (Librya_Library_Management_System) expects:

    Settings module : librya.settings
    WSGI module     : librya.wsgi:application
    Env var names   : SECRET_KEY, DEBUG, ALLOWED_HOSTS,
                      CSRF_TRUSTED_ORIGINS, DB_NAME, DB_USER,
                      DB_PASSWORD, DB_HOST, DB_PORT, MEDIA_ROOT

The provisioning helper MUST emit exactly these names.
Bump ENV_CONTRACT_VERSION when the set of variables changes so
that in-flight jobs can detect a mismatch and fail safely.
"""

ENV_CONTRACT_VERSION = "2"

TENANT_SETTINGS_MODULE = "librya.settings"
TENANT_WSGI_APP = "librya.wsgi:application"

# Exact variable names the tenant settings module reads.
ENV_VARS = {
    "SECRET_KEY": "unique-per-tenant",
    "DEBUG": "False",
    "ALLOWED_HOSTS": "comma-separated-domains",
    "CSRF_TRUSTED_ORIGINS": "comma-separated-https-origins",
    "DB_NAME": "tenant-db-name",
    "DB_USER": "tenant-db-user",
    "DB_PASSWORD": "tenant-db-password",
    "DB_HOST": "127.0.0.1",
    "DB_PORT": "5432",
    "MEDIA_ROOT": "absolute-path",
}

# Reserved names that must NEVER appear in a tenant env file.
FORBIDDEN_PREFIXES = ("DJANGO_", "PROVISIONER_", "CREDENTIAL_")

# Names that must be present in every generated env file.
REQUIRED_KEYS = set(ENV_VARS.keys())