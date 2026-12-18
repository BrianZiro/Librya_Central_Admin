# Tenant database backup subsystem

## Architecture and lifecycle

Manual requests from the Central Admin database page enqueue a `DatabaseBackup` row; they do not run `pg_dump` in the web request. The scheduled `run_backup_cycle` management command schedules due tenants, processes queued backups, recovers stale execution rows and applies retention. A source systemd oneshot service and hourly timer are provided for later staging deployment. They have not been installed or activated.

Each backup has a UUID artifact identifier. The privileged helper derives its path from the approved backup root, tenant slug and UUID; Django never supplies a filesystem path to create, restore or delete operations. The helper writes a private custom-format PostgreSQL archive and an identity manifest containing tenant slug, registered database name, artifact id, byte size and SHA-256. Central Admin stores only a relative opaque locator, never the absolute host path. It then makes a second helper request to independently verify the manifest, file size, checksum and `pg_restore --list` result before setting `verified_at` or `COMPLETED`.

`restore_tested_at` is separate from artifact verification. It is set only after the existing guarded restore-to-new-database operation succeeds and verifies database connectivity. The live tenant database is not replaced by that operation.

## Scheduling and policy

Platform defaults live in `PlatformSettings`: daily or weekly frequency, scheduled and manual retention days, and whether suspended tenants continue to be protected (default: yes). A school may inherit, use daily/weekly scheduling, or disable scheduled backups; it may override scheduled retention days. These policies are configurable in Central Admin settings and the School admin record.

Scheduling uses local timezone period boundaries. A unique constraint on `(database, scheduled_for)` makes repeated scheduler invocations idempotent. A partial unique constraint permits only one pending/running backup per tenant. Failed scheduled backups are retried with bounded exponential backoff up to three attempts. A retry endpoint is available for authorized Central Admin superusers.

Archived, pending, failed and unregistered schools are skipped. Suspended tenants remain included by default. Each tenant is isolated from failures in other tenants.

## Retention and safety

The retention process considers only completed, verified artifacts past `expires_at`. It locks the registered tenant database and backup row, refuses backups under restore, and always preserves the newest verified backup. Deletion is requested through the privileged helper using tenant identity, artifact UUID and recorded SHA-256. The helper independently validates the tenant database marker, manifest, canonical path, file size, checksum and PostgreSQL archive listing before unlinking the archive. It keeps a private identity tombstone so a lost helper response can be retried idempotently. Failed deletion leaves the row and metadata intact and records an error/audit event. No direct Django filesystem deletion is used.

The helper expects `/var/backups/librya` to be `root:postgres` mode `0710`, and per-tenant directories to be `postgres:postgres` mode `0700`. It creates a missing root or tenant directory with those permissions. Existing directories with unsafe ownership or mode are rejected without changing them. Artifacts and manifests are private; the UI and Django admin do not display artifact paths.

## Audit and states

`pending → running → completed` requires two successful helper responses and matching identity/size/checksum values. Failures enter `failed`; stale running rows are recovered after the configured helper timeout plus five minutes. Retention transitions successful removals to `expired`. Scheduled, started, completed, failed, recovered, retry and deletion outcomes are audited. Failure text is redacted and local backup paths are removed before being shown or logged.

## Required helper operations

- `tenant_db_backup`: create/reuse the artifact for one UUID and registered tenant.
- `tenant_db_backup_verify`: independently verify artifact identity, manifest, checksum and archive readability.
- `tenant_db_backup_delete`: verify identity and checksum again, then delete only the derived artifact and its manifest.
- `tenant_db_restore`: restore the verified artifact to a new, uniquely named database.

The Unix socket helper protocol remains version 2. Central Admin and helper must be deployed from matching source revisions; the helper operations in this repository have not been installed on any host.

## Commands

```sh
python manage.py schedule_tenant_backups
python manage.py process_tenant_backups --limit 20
python manage.py expire_tenant_backups --limit 100
python manage.py run_backup_cycle --limit 20
```

The combined command is the intended timer entry point. Example staged unit files are `deployment/librya-central-backup.service` and `deployment/librya-central-backup.timer`. On an isolated staging host only, after reviewing the source and secret setup, the installation shape is:

```sh
sudo install -d -o root -g root -m 0750 /opt/librya-provisioner
sudo install -d -o root -g root -m 0750 /etc/librya
sudo install -o root -g root -m 0750 deployment/provisioning_helper.py /opt/librya-provisioner/provisioner.py
# Create /etc/librya/provisioner.env through the host secret manager; root:root, mode 0600.
sudo install -o root -g root -m 0644 deployment/librya-provisioner.service /etc/systemd/system/
sudo install -o root -g root -m 0644 deployment/librya-central-backup.service /etc/systemd/system/
sudo install -o root -g root -m 0644 deployment/librya-central-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now librya-provisioner.service
sudo systemctl enable --now librya-central-backup.timer
```

Do not install or enable these on production from this task. Confirm the deployed helper token, socket group, tenant DB permissions and backup-root ownership on staging first.

## Isolated Linux staging procedure

1. Create a disposable Linux host and isolated PostgreSQL cluster; use a staging-only Central Admin database and two disposable tenant DBs. Do not point this configuration at the pilot database or production service.
2. Install matching Central Admin and helper revisions. Configure the helper token through the host's secret manager, not source control or chat. Ensure the helper socket is restricted to the Central Admin service group.
3. Create the backup root with `install -d -o root -g postgres -m 0710 /var/backups/librya`. Do not use an existing production backup directory for this test.
4. Configure staging tenant DB identities and review migration state and active backup rows. Before applying the partial unique constraint, confirm no duplicate pending/running rows with `SELECT database_id, count(*) FROM databases_databasebackup WHERE status IN ('pending', 'running') GROUP BY database_id HAVING count(*) > 1;`. Run `python manage.py migrate` against the staging Central Admin database only.
5. Run `python manage.py check`, then `DJANGO_TESTING=1 TEST_DB_NAME=test_librya_central python -m pytest` with staging-only PostgreSQL credentials and the test database configured as a disposable database. The current project test guard requires the explicit test database name.
6. Through the staging Central Admin UI, enqueue manual backups for both test tenants. Run `python manage.py process_tenant_backups --limit 20`; confirm both rows contain distinct artifact IDs, nonzero byte sizes, SHA-256 values and `verified_at` timestamps.
7. Alter a staged artifact copy and confirm helper verification rejects the checksum mismatch. Test empty/missing artifacts, helper timeout, wrong tenant slug/database pairing and duplicate scheduler invocation.
8. Run an isolated restore for each tenant to a new database and verify the restored tenant database. Confirm `restore_tested_at` is set only after the helper succeeds.
9. Set an expired time on an older staged verified backup with a newer verified backup available. Run `python manage.py expire_tenant_backups`; confirm only the older artifact is removed. Confirm the latest and restore-in-progress artifacts are retained.
10. Run the scheduler repeatedly and concurrently from staging processes; verify one scheduled row per tenant period and no overlapping tenant backup. Exercise suspended inclusion/exclusion and weekly policy boundaries.
11. Only after manual staging review, copy and review the source unit files on the staging host and run them there. Production installation/activation requires a separate authorization.

## Tests and limitations

`tests/test_backup_engine.py` covers idempotent scheduling, archived tenants, artifact verification failures, helper failures/retries, retention protections, cross-tenant restore rejection, superuser access and path privacy. These tests use mocks for privileged operations. They do not prove PostgreSQL locks, Linux permissions, archive integrity or restoration. The staging procedure above is still required before relying on backups operationally.

Pre-existing backups created before this subsystem have no UUID manifest/checksum metadata and therefore are not considered verified or eligible for restore/retention by this implementation. Preserve them and evaluate/migrate them separately in staging; do not delete them automatically.
