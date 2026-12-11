"""Allowlisted privileged operations the web process may request."""

ALLOWED_OPERATIONS = frozenset({
    "ping",
    "allocate_port",
    "create_tenant_database",
    "create_tenant_role",
    "write_tenant_env",
    "create_tenant_directory",
    "write_tenant_service",
    "write_nginx_site",
    "nginx_test",
    "nginx_reload",
    "systemctl_tenant_action",
    "tenant_migrate",
    "tenant_create_superuser",
    "tenant_health_check",
    "tenant_db_size",
    "tenant_db_backup",
    "tenant_db_restore",
    "delete_temp_database",
})

SENSITIVE_OPERATIONS = frozenset({
    "create_tenant_role",
    "write_tenant_env",
    "tenant_create_superuser",
    "delete_temp_database",
    "tenant_db_restore",
})