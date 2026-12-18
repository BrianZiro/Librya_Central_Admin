"""
Provisioning orchestration with strict ownership.

Every step:
  - skips itself if a prior attempt succeeded
  - verifies worker ownership before writing state
  - reads credentials exactly once, then clears them
"""

import logging
import secrets
from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone
from core.infrastructure.runner import call_provisioner, ProvisionerError
from core.infrastructure.validators import tenant_db_names
from core.infrastructure.contract import (
    ENV_CONTRACT_VERSION, TENANT_SETTINGS_MODULE, TENANT_WSGI_APP,
)
from core.redaction import safe_error
from core.services.audit import audit
from apps.schools.models import School, TenantStatus
from apps.databases.models import TenantDatabase
from apps.services.models import TenantService
from .models import (
    JobStatus, ProvisioningJob, ProvisioningStep,
)


logger = logging.getLogger("apps.provisioning")


class OwnershipLost(Exception):
    pass


def _allocate_port(*, job_id, wid, school_id):
    """Serialize port selection across workers and persist the reservation."""
    with transaction.atomic():
        job = ProvisioningJob.objects.select_for_update().get(pk=job_id)
        if job.worker_id != wid:
            raise OwnershipLost(f"Job {job_id} lost ownership before port allocation")
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [1279871566, 1])
        school = School.objects.select_for_update().get(pk=school_id)
        if school.app_port:
            if School.objects.filter(app_port=school.app_port).exclude(pk=school.pk).exists():
                raise ProvisionerError("Stored tenant port conflicts with another school.")
            return school.app_port

        used_ports = list(School.objects.exclude(app_port__isnull=True)
                          .values_list("app_port", flat=True))
        result = call_provisioner("allocate_port", {
            "min_port": settings.TENANT_PORT_MIN,
            "max_port": settings.TENANT_PORT_MAX,
            "slug": school.slug,
            "used_ports": used_ports,
        })
        try:
            port = int(result["port"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ProvisionerError("Provisioner returned an invalid tenant port.") from exc
        if not settings.TENANT_PORT_MIN <= port <= settings.TENANT_PORT_MAX:
            raise ProvisionerError("Provisioner returned a port outside the configured range.")
        if port in used_ports:
            raise ProvisionerError("Provisioner returned a port already assigned to a school.")
        school.app_port = port
        school.save(update_fields=["app_port", "updated_at"])
        return port


# ---------------------------------------------------------------------------
# Creation
# ---------------------------------------------------------------------------

def start_provisioning_job(*, school, initiator, admin_full_name,
                           admin_email, admin_password):
    """
    Create the durable job in the caller's transaction when one exists.
    Workers can only claim it after the transaction commits, so the school
    and its initial job remain atomic without a fragile on_commit callback.
    """
    with transaction.atomic():
        existing = (
            ProvisioningJob.objects
            .select_for_update()
            .filter(
                school=school,
                status__in=[
                    JobStatus.PENDING, JobStatus.CLAIMED, JobStatus.VALIDATING,
                    JobStatus.DB_CREATION, JobStatus.ENV_SETUP,
                    JobStatus.WEBSERVER_CONFIG, JobStatus.MIGRATION,
                    JobStatus.ACCOUNT_CREATION, JobStatus.SERVICE_STARTUP,
                    JobStatus.HEALTH_CHECK,
                ],
            )
            .first()
        )
        if existing:
            logger.warning("School %s already has active job %s",
                           school.slug, existing.pk)
            return existing

        job = ProvisioningJob(
            school=school, initiator=initiator,
            env_contract_version=ENV_CONTRACT_VERSION,
        )
        job.admin_full_name = admin_full_name
        job.admin_email = admin_email
        job.admin_password = admin_password
        job.save()

        School.objects.filter(pk=school.pk).update(
            tenant_status=TenantStatus.PROVISIONING,
            updated_at=timezone.now(),
        )
        audit(admin=initiator, action="provisioning.start",
              object_type="School", object_id=str(school.pk),
              success=True, details={"job_id": str(job.pk)})

    from apps.notifications.services import notify_admins
    notify_admins(
        title="School provisioning started",
        message=f"Provisioning started for school {school.slug}.",
        event_key=f"provisioning:{job.pk}:started",
    )
    logger.info("Queued provisioning job %s for %s", job.pk, school.slug)
    return job


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def _assert_owner(job_id: str, wid: str) -> ProvisioningJob:
    job = ProvisioningJob.objects.select_related("school").get(pk=job_id)
    if job.worker_id != wid:
        raise OwnershipLost(f"Job {job_id} not owned by {wid}")
    return job


def execute_job(job_id: str, wid: str) -> None:
    from apps.settings_app.runtime import get_platform_setting

    contract_error = ""
    with transaction.atomic():
        job = ProvisioningJob.objects.select_for_update(of=("self",)).select_related(
            "initiator"
        ).get(pk=job_id)
        if job.worker_id != wid:
            raise OwnershipLost(f"Job {job_id} not owned by {wid}")
        if job.env_contract_version and job.env_contract_version != ENV_CONTRACT_VERSION:
            contract_error = (
                f"Env contract mismatch: job={job.env_contract_version} "
                f"code={ENV_CONTRACT_VERSION}"
            )
            school = None
        else:
            school = School.objects.select_for_update().get(pk=job.school_id)
            job.started_at = job.started_at or timezone.now()
            job.save(update_fields=["started_at", "updated_at"])

    if contract_error:
        _fail(job, wid, reason=contract_error, attention=True)
        return

    # Deterministic identities — persisted so retries reuse them.
    with transaction.atomic():
        current_job = ProvisioningJob.objects.select_for_update().get(pk=job.pk)
        if current_job.worker_id != wid:
            raise OwnershipLost(f"Job {job.pk} lost ownership before configuration")
        school = School.objects.select_for_update().get(pk=job.school_id)
        expected_db, expected_user = tenant_db_names(school.slug)
        db_name = school.db_name or expected_db
        db_user = school.db_user or expected_user
        service_name = school.service_name or f"librya-{school.slug}"
        db_password = school.db_password or secrets.token_urlsafe(32)
        if not school.db_password_enc:
            school.db_password = db_password
        school.db_name = db_name
        school.db_user = db_user
        school.service_name = service_name
        school.subdomain = school.subdomain or (
            f"{school.slug}.{get_platform_setting('default_tenant_domain')}"
        )
        school.save(update_fields=[
            "db_password_enc", "db_name", "db_user", "service_name",
            "subdomain", "updated_at",
        ])

    steps = [
        ("validate", JobStatus.VALIDATING),
        ("port", JobStatus.VALIDATING),
        ("database", JobStatus.DB_CREATION),
        ("register_db", JobStatus.DB_CREATION),      # Phase 3: fill TenantDatabase
        ("env", JobStatus.ENV_SETUP),
        ("media_dir", JobStatus.ENV_SETUP),
        ("service", JobStatus.WEBSERVER_CONFIG),
        ("nginx", JobStatus.WEBSERVER_CONFIG),
        ("migrate", JobStatus.MIGRATION),
        ("superuser", JobStatus.ACCOUNT_CREATION),
        ("start_service", JobStatus.SERVICE_STARTUP),
        ("health", JobStatus.HEALTH_CHECK),
        ("register_service", JobStatus.HEALTH_CHECK),
    ]

    try:
        for step_name, status in steps:
            _run_step(job=job, step_name=step_name, status=status, wid=wid,
                      school=school, db_name=db_name, db_user=db_user,
                      db_password=db_password, service_name=service_name)

        with transaction.atomic():
            current_job = ProvisioningJob.objects.select_for_update().get(pk=job.pk)
            if current_job.worker_id != wid:
                raise OwnershipLost(f"Job {job.pk} lost ownership before completion")
            current_job.transition_to(JobStatus.COMPLETED, worker_id=wid)
            finished = timezone.now()
            updated = ProvisioningJob.objects.filter(
                pk=job.pk, worker_id=wid, status=JobStatus.COMPLETED,
            ).update(
                current_step="completed", finished_at=finished, last_error="",
                worker_id="", claimed_at=None, heartbeat_at=None,
                admin_full_name="", admin_email="", admin_password_enc="",
            )
            activated = School.objects.filter(
                pk=school.pk, tenant_status=TenantStatus.PROVISIONING,
            ).update(tenant_status=TenantStatus.ACTIVE, updated_at=finished)
            if updated != 1 or activated != 1:
                raise RuntimeError("Provisioning completion state changed unexpectedly.")
        audit(admin=job.initiator, action="provisioning.completed",
              object_type="School", object_id=str(school.pk), success=True)
        from apps.notifications.services import notify_admins
        notify_admins(
            title="School provisioning completed",
            message=f"Provisioning completed for {school.slug}.",
            level="success", event_key=f"provisioning:{job.pk}:completed",
        )
        logger.info("Provisioning completed: %s", school.slug)

    except OwnershipLost:
        logger.warning("Ownership lost mid-execution job=%s", job.pk)
        raise
    except ProvisionerError as exc:
        _fail(job, wid, reason=safe_error(exc), attention=False)
    except Exception as exc:
        logger.exception("Unexpected failure job=%s", job.pk)
        _fail(job, wid, reason=safe_error(exc), attention=True)


def _fail(job: ProvisioningJob, wid: str, *, reason: str, attention: bool) -> None:
    new_status = JobStatus.ATTENTION if attention else JobStatus.FAILED
    with transaction.atomic():
        current_job = ProvisioningJob.objects.select_for_update().get(pk=job.pk)
        if current_job.worker_id != wid:
            raise OwnershipLost(f"Job {job.pk} lost ownership before failure update")
        try:
            current_job.transition_to(new_status, worker_id=wid)
        except ValueError:
            logger.exception("Could not transition job %s to %s", job.pk, new_status)
            return
        finished = timezone.now()
        updated = ProvisioningJob.objects.filter(
            pk=job.pk, worker_id=wid, status=new_status,
        ).update(
            last_error=reason[:2000], finished_at=finished,
            worker_id="", claimed_at=None, heartbeat_at=None,
        )
        School.objects.filter(
            pk=job.school_id, tenant_status=TenantStatus.PROVISIONING,
        ).update(tenant_status=TenantStatus.FAILED, updated_at=finished)
        if updated != 1:
            raise OwnershipLost(f"Job {job.pk} changed during failure update")
    audit(admin=job.initiator, action="provisioning.failed",
          object_type="School", object_id=str(job.school_id),
          success=False, details={"error": reason[:500]})
    from apps.notifications.services import notify_admins
    notify_admins(
        title="School provisioning failed",
        message=f"Provisioning needs attention for school {job.school.slug}.",
        level="error", event_key=f"provisioning:{job.pk}:failed",
    )


def _run_step(*, job, step_name, status, wid, school, db_name, db_user,
              db_password, service_name):
    with transaction.atomic():
        current_job = ProvisioningJob.objects.select_for_update().get(pk=job.pk)
        if current_job.worker_id != wid:
            raise OwnershipLost(f"Job {job.pk} is no longer owned by {wid}")
        if current_job.steps.filter(name=step_name, status="ok").exists():
            return

        current_job.transition_to(status, worker_id=wid)
        updated = ProvisioningJob.objects.filter(
            pk=job.pk, worker_id=wid, status=status,
        ).update(current_step=step_name)
        if updated != 1:
            raise OwnershipLost(f"Job {job.pk} lost ownership before {step_name}")
        attempt = current_job.steps.filter(name=step_name).count() + 1
        step = ProvisioningStep.objects.create(
            job=current_job, name=step_name, status="running", attempt=attempt,
        )
        job.status = status
        job.current_step = step_name

    try:
        output = _dispatch(
            step_name,
            job=job, school=school, db_name=db_name,
            db_user=db_user, db_password=db_password,
            service_name=service_name,
        )
        with transaction.atomic():
            current_job = ProvisioningJob.objects.select_for_update().get(pk=job.pk)
            if current_job.worker_id != wid:
                raise OwnershipLost(f"Job {job.pk} lost ownership during {step_name}")
            ProvisioningStep.objects.filter(pk=step.pk, status="running").update(
                status="ok", message=(output or "")[:2000],
                finished_at=timezone.now(),
            )
    except Exception as exc:
        with transaction.atomic():
            current_job = ProvisioningJob.objects.select_for_update().get(pk=job.pk)
            if current_job.worker_id != wid:
                raise OwnershipLost(f"Job {job.pk} lost ownership during {step_name}") from exc
            ProvisioningStep.objects.filter(pk=step.pk, status="running").update(
                status="failed", message=safe_error(exc)[:2000],
                finished_at=timezone.now(),
            )
        raise


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def _dispatch(step, *, job, school, db_name, db_user,
              db_password, service_name) -> str:
    from apps.settings_app.runtime import get_platform_setting

    slug = school.slug
    domain = school.subdomain or (
        f"{slug}.{get_platform_setting('default_tenant_domain')}"
    )
    tenant_dir = f"{settings.TENANT_BASE_DIR}/{slug}"
    env_path = f"{settings.TENANT_ENV_BASE}/{slug}.env"
    media_dir = f"{tenant_dir}/media"

    if step == "validate":
        call_provisioner("ping")
        return "helper reachable"

    if step == "port":
        port = _allocate_port(job_id=job.pk, wid=job.worker_id, school_id=school.pk)
        school.app_port = port
        return f"reserved:{port}"

    if step == "database":
        database_result = call_provisioner(
            "create_tenant_database", {"db_name": db_name, "slug": slug}
        )
        role_result = call_provisioner("create_tenant_role", {
            "db_user": db_user, "password": db_password,
            "db_name": db_name, "slug": slug,
        })
        connectivity = call_provisioner("tenant_db_connectivity", {
            "db_name": db_name, "db_user": db_user,
            "db_password": db_password, "slug": slug,
        }, timeout=10)
        if (not database_result.get("verified") or
                not role_result.get("verified") or
                not connectivity.get("connected")):
            raise ProvisionerError("Tenant database ownership was not verified.")
        return f"db={db_name}"

    if step == "register_db":
        TenantDatabase.objects.update_or_create(
            school=school,
            defaults={"db_name": db_name, "db_user": db_user},
        )
        return f"registered:{db_name}"

    if step == "env":
        call_provisioner("write_tenant_env", {
            "slug": slug, "env_path": env_path,
            "db_name": db_name, "db_user": db_user, "db_password": db_password,
            "port": school.app_port,
            "media_dir": media_dir,
            "domain": domain,
            "settings_module": TENANT_SETTINGS_MODULE,
            "wsgi_app": TENANT_WSGI_APP,
            "env_contract_version": ENV_CONTRACT_VERSION,
        })
        School.objects.filter(pk=school.pk).update(env_path=env_path)
        return env_path

    if step == "media_dir":
        call_provisioner("create_tenant_directory", {"path": media_dir})
        School.objects.filter(pk=school.pk).update(media_path=media_dir)
        return media_dir

    if step == "service":
        call_provisioner("write_tenant_service", {
            "slug": slug, "service_name": service_name,
            "port": school.app_port, "env_path": env_path,
            "workdir": settings.TENANT_APP_CODEBASE,
            "python_bin": settings.TENANT_PYTHON_BIN,
            "settings_module": TENANT_SETTINGS_MODULE,
            "wsgi_app": TENANT_WSGI_APP,
        })
        return service_name

    if step == "nginx":
        call_provisioner("write_nginx_site", {
            "slug": slug, "service_name": service_name,
            "port": school.app_port,
            "domain": domain,
        })
        call_provisioner("nginx_test")
        call_provisioner("nginx_reload")
        return "nginx configured"

    if step == "migrate":
        call_provisioner("tenant_migrate", {
            "slug": slug, "service_name": service_name,
            "settings_module": TENANT_SETTINGS_MODULE,
        }, timeout=settings.PROVISIONER_MIGRATION_TIMEOUT)
        return "migrations applied"

    if step == "superuser":
        full_name = job.admin_full_name
        email = job.admin_email
        password = job.admin_password
        if not (email and password):
            return "skipped (no initial credentials)"
        call_provisioner("tenant_create_superuser", {
            "slug": slug, "service_name": service_name,
            "email": email, "full_name": full_name, "password": password,
            "settings_module": TENANT_SETTINGS_MODULE,
        })
        job.clear_credentials()
        return f"superuser:{email}"

    if step == "start_service":
        started = call_provisioner("systemctl_tenant_action", {
            "service_name": service_name, "action": "restart",
        })
        if not started.get("ok") or not started.get("active"):
            raise ProvisionerError("Tenant service did not become active.")
        return "service started"

    if step == "register_service":
        TenantService.objects.update_or_create(
            school=school,
            defaults={
                "service_name": service_name,
                "port": school.app_port,
                "status": TenantService.State.RUNNING,
            },
        )
        return service_name

    if step == "health":
        result = call_provisioner("tenant_health_check", {
            "slug": slug, "port": school.app_port,
        })
        if not result.get("healthy"):
            raise ProvisionerError(
                f"Health check failed: {result.get('detail')}"
            )
        return "healthy"

    raise ProvisionerError(f"Unknown step {step}")
