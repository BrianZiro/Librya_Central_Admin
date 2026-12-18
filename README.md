# Librya Central Administration

Central Admin manages school registration, provisioning jobs, tenant databases and services, lifecycle operations, backups, monitoring, notifications, support cases and operational reports. Tenant library application code is maintained separately; Central Admin does not establish tenant-side behavior without validating a matching tenant release.

## Operations documentation

- [Platform operations and staging readiness](docs/platform-operations.md)
- [Tenant backup scheduling, verification, recovery and retention](docs/tenant-backups.md)
- After reviewing/applying the staged schema, synchronize managed role groups with `python manage.py setup_central_roles`.

## Local checks

Install `requirements-dev.txt` in an isolated development environment. Django settings require environment variables; tests additionally require `DJANGO_TESTING=1` and an explicitly disposable PostgreSQL database name in `TEST_DB_NAME` prefixed with `test_`. Never point the test configuration at production. See the staging guide before applying migrations or exercising infrastructure operations.
