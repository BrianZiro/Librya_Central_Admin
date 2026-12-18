# Librya Central platform operations

This repository contains the Central Admin application and its privileged host helper. The tenant Library Management System source is not present here, so the tenant-side health contract, tenant application behavior, and end-to-end tenant onboarding cannot be verified from this workspace.

## School lifecycle and access

School records are managed from the Central Admin dashboard. Provisioning is queued and performed by the existing provisioning worker and restricted helper protocol. Suspend, archive, and reactivation operations use the existing tenant service and health checks. Reactivation verifies the infrastructure state; it does not run a subscription or payment eligibility check. There is no tenant-user administration API in this repository, so operators must use the tenant application's own supported user administration mechanism when it is available.

Central Admin uses managed Django Groups for fine-grained access. `Platform Administrator` is represented by Django's `is_superuser` flag and is not assignable as an ordinary group. `Operations Manager` can use operational school, provisioning, service, database, demo, backup, monitoring and reporting workflows. `Support Agent` can manage support cases and see the restricted school directory. `Read-only Auditor` can view reports and audit history. Role users cannot access Django admin, payment or subscription pages, settings, or unmapped routes. Superusers can assign/revoke managed roles in the account admin; group permissions are code-managed and read-only in admin. Role assignment, revocation, account changes and activation changes are audited.

After applying the reviewed schema on an isolated staging database, run `python manage.py setup_central_roles`. Assign users to the named groups from Administrator accounts. Do not grant individual user permissions or edit the managed groups' permissions. Every role is validated in route middleware and at the view boundary; hiding navigation is only a usability measure. Tenant records remain isolated by registered school, slug, database name and database user checks before helper operations. The protected pilot database is excluded from tenant backup operations.

## Domains and routing

Provisioning writes tenant service and Nginx site configuration through the privileged helper's allowlisted operations. Domain checks inspect the configured hostname and tenant health endpoint. This application does not automate certificate issuance or renewal, and this change does not alter any live Nginx configuration. HTTPS, DNS, proxy routing and certificate behavior must be confirmed on an isolated Linux staging host with a disposable tenant and the matching tenant application release.

## Tenant application contract and demos

`deployment/tenant_env_contract.py` is the source contract used by the provisioner. It currently requires `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` and `MEDIA_ROOT`; it identifies `librya.settings` and `librya.wsgi:application`. The actual tenant repository is absent, so Central Admin cannot confirm those names against the tenant settings, test independent login/session behavior, or verify school data isolation. Treat the contract as an integration requirement until a matching tenant revision is available for staging.

Demo expiry is checked by `close_expired_demos`; it now queues an approaching-expiry alert within three days and suspends expired demos without deleting their databases. Demo reset is deliberately blocked until a verified baseline and reversible cutover path exist. Demo conversion into a permanent tenant is not implemented.

Conversion is not safe as a status-only update: the demo slug determines the registered database, database role, service identity and hostname. This repository has no helper operation for atomically renaming or transferring those resources, no tenant-side conversion contract, and no rollback/cutover journal. A safe conversion requires a school identity form, a verified backup and isolated restore, an explicit target-domain plan, a staged database/service/domain cutover with rollback, and tenant-application checks. Until those pieces exist, keep the demo in its current state and provision a permanent school separately.

## Monitoring

Platform disk, CPU, memory, PostgreSQL, Nginx and privileged-helper checks are cached according to the Central Admin monitoring interval. Worker status is inferred from active provisioning-job leases: fresh leases are healthy, stale in-flight leases are unhealthy, and an idle worker with no lease is unknown. This is not an independent process heartbeat. Tenant monitoring records independent service, HTTP, database and hostname results; one tenant's check failure does not stop checks for other tenants. The dashboard shows the latest status and marks results stale after twice the configured interval. Status transitions create deduplicated in-app alerts and optional email outbox entries.

`run_tenant_monitoring --limit 200` is the source command for periodic tenant checks. `deployment/librya-central-monitor.service` and `.timer` are examples only and have not been installed or enabled.

## Notifications

Operational events produce in-app notifications for active Central Admin superusers. Optional email delivery can include superuser addresses and a configured recipient list. Configure SMTP credentials with the host secret manager; do not commit them. When SMTP is not configured, Django uses the console backend, which is suitable only for local development. Delivery uses a database outbox, bounded attempts and backoff; operators should monitor failed rows and logs. Delivery is at-least-once across process crashes, so recipients may receive a duplicate if SMTP accepted a message immediately before a worker stopped.

`send_notifications --limit 100` sends queued email. The notification service and timer files under `deployment/` are staged source and have not been installed or enabled.

## Support and reports

Support cases retain a school reference, priority, assignment, lifecycle status and resolution timestamp. Internal notes are visible to Central Admin operators only. Case create and update operations are audited. Reports aggregate current schools, provisioning, database/service registration, backups, monitoring alerts and audit activity. CSV exports omit filesystem paths and credentials and neutralize spreadsheet formula cells in user-controlled school fields. Date and school filters are supported; the platform does not create payment or subscription reports as part of this scope.

## Backup and recovery

See [Tenant database backups](tenant-backups.md) for scheduling, independent artifact verification, restore testing, retention safeguards, helper operations and the isolated staging procedure. A backup being checksum-verified does not establish that a production recovery is ready; verify restore behavior on staging before relying on it.

The current restore action restores to a new, isolated database and records `restore_tested_at` only after database and ownership checks. It does not change the live tenant database. The audit history records each attempt; the backup row keeps the most recent restore-test timestamp. Live cutover, application-level integrity checks and automated rollback are not implemented.

## Migrations and deployment boundary

Generate migrations with `python manage.py makemigrations`. Review generated SQL, confirm the target database is the isolated Central Admin staging database, and inspect existing active backup rows before applying constraints. This implementation task generates migrations only; it does not apply them. The Central Admin database schema and the privileged helper revision must be deployed together after staging verification.

The generated migration sequence includes `schools`, `audit`, `support`, `settings_app`, `notifications` and `monitoring` additions, alongside the earlier `databases` and `provisioning` migrations in the working tree. Review dependency graph and migration history on staging; do not rewrite migration files already applied to a shared database.

No production database, tenant, service, environment file, Nginx configuration, systemd installation or live service was changed by this work. Timer and service files are uninstalled deployment examples. This workspace has no isolated PostgreSQL/Linux staging environment, so helper filesystem ownership, socket permissions, PostgreSQL archive verification, SMTP delivery, DNS, HTTPS and real restore behavior remain unverified.

## Staging checklist before production review

1. Use a disposable Linux host, isolated PostgreSQL cluster, staging-only Central Admin database and at least two disposable tenants. Confirm the tenant application and helper revisions match the Central Admin revision.
2. Review migration SQL and active backup rows. Apply the schema only to staging, run `python manage.py setup_central_roles`, then run Django checks and the full test suite against a dedicated disposable PostgreSQL test database.
3. Verify provisioning, service actions, HTTP health, database connectivity, hostname routing, DNS and HTTPS using staging tenants. Confirm one failing tenant does not block checks for another.
4. Exercise each lifecycle transition and support/report permission boundary. Verify email configuration, alert transitions, retries and stale outbox recovery.
5. Follow the backup staging procedure in `tenant-backups.md`, including checksum mismatch, repeated scheduling, concurrent workers, restore-to-new-database, retention and helper response-loss scenarios.
6. Install source timer/service files only on staging after reviewing service account, environment secret handling, working directory and command limits. Confirm logs and on-disk permissions before any separate production rollout decision.

## Test environment

Development dependencies are declared in `requirements-dev.txt`. Set `DJANGO_TESTING=1` and `TEST_DB_NAME=test_librya_central` (or another disposable name beginning with `test_`) in the test process. Configure `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST` and `DB_PORT` for an isolated test PostgreSQL cluster; Django uses `TEST_DB_NAME` for its disposable test database. The settings check rejects a test database name that matches the configured default database or lacks the `test_` prefix. Do not use SQLite for PostgreSQL locking, uniqueness or concurrency behavior.

Example after setting only test-cluster credentials in the process environment:

```powershell
$env:DJANGO_TESTING = "1"
$env:TEST_DB_NAME = "test_librya_central"
python -m pytest -q
python -m pytest --cov=apps --cov-report=term-missing
```
