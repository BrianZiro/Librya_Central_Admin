"""
Explicit allowlist of privileged operations the web application
may request from the privileged provisioning helper.
"""

ALLOWED_OPERATIONS = {
    "ping",
    "create_tenant_database",
    "drop_temp_database",
    "create_tenant_role",
    "rotate_tenant_credentials",
    "write_tenant_env",
    "create_tenant_directory",
    "write_tenant_service",
    "remove_tenant_service",
    "write_nginx_site",
    "remove_nginx_site",
    "nginx_test",
    "nginx_reload",
    "systemctl_tenant_action",   # start|stop|restart|status
    "tenant_migrate",
    "tenant_create_superuser",
    "tenant_health_check",
    "tenant_db_size",
    "tenant_db_backup",
    "tenant_db_restore",
    "allocate_port",
    "delete_temp_database",
}