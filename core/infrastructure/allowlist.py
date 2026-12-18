"""Allowlisted privileged operations the web process may request."""

ALLOWED_OPERATIONS = frozenset({
    "ping",
    "allocate_port",
    "create_tenant_database",
    "create_tenant_role",
    "tenant_db_connectivity",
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
    "tenant_hostname_check",
    "tenant_db_size",
    "tenant_db_backup",
    "tenant_db_backup_verify",
    "tenant_db_backup_delete",
    "tenant_db_restore",
})

SENSITIVE_OPERATIONS = frozenset({
    "create_tenant_role",
    "write_tenant_env",
    "tenant_create_superuser",
    "tenant_db_restore",
    "tenant_db_backup",
    "tenant_db_backup_verify",
    "tenant_db_backup_delete",
})
