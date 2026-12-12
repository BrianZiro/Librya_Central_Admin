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
from django.db import transaction
from django.utils import timezone
from core.infrastructure.runner import call_provisioner, ProvisionerError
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


# ---------------------------------------------------------------------------
# Creation
# ---------------------------------------------------------------------------

def start_provisioning_job(*, school, initiator, admin_full_name,
                           admin_email, admin_password):
    """
    Create the durable job. Caller MUST invoke this inside
    transaction.on_commit() so the outer transaction finishes first.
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
    job = _assert_owner(job_id, wid)

    if job.env_contract_version and job.env_contract_version != ENV_CONTRACT_VERSION:
        _fail(job, wid, reason=(
            f"Env contract mismatch: job={job.env_contract_version} "
            f"code={ENV_CONTRACT_VERSION}"
        ), attention=True)
        return

    job.started_at = job.started_at or timezone.now()
    job.save(update_fields=["started_at", "updated_at"])

    school = job.school

    # Deterministic identities — persisted so retries reuse them.
    db_name = school.db_name or f"librya_{school.slug.replace('-', '_')}_db"
    db_user = school.db_user or f"librya_{school.slug.replace('-', '_')}_user"
    service_name = school.service_name or f"librya-{school.slug}"

    db_password = school.db_password
    if not db_password:
        db_password = secrets.token_urlsafe(32)
        school.db_password = db_password
        school.save(update_fields=["db_password_enc", "updated_at"])

    School.objects.filter(pk=school.pk).update(
        db_name=db_name,
        db_user=db_user,
        service_name=service_name,
        subdomain=school.subdomain or f"{school.slug}.{settings.DEFAULT_TENANT_DOMAIN}",
        updated_at=timezone.now(),
    )
    school.refresh_from_db()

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
        ("register_service", JobStatus.SERVICE_STARTUP),  # Phase 3: fill TenantService
        ("health", JobStatus.HEALTH_CHECK),
    ]

    try:
        for step_name, status in steps:
            _run_step(job=job, step_name=step_name, status=status, wid=wid,
                      school=school, db_name=db_name, db_user=db_user,
                      db_password=db_password, service_name=service_name)

        job.transition_to(JobStatus.COMPLETED, worker_id=wid)
        ProvisioningJob.objects.filter(pk=job.pk, worker_id=wid).update(
            current_step="completed",
            finished_at=timezone.now(),
            last_error="",
        )
        School.objects.filter(pk=school.pk).update(
            tenant_status=TenantStatus.ACTIVE, updated_at=timezone.now()
        )
        audit(admin=job.initiator, action="provisioning.completed",
              object_type="School", object_id=str(school.pk), success=True)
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
    try:
        job.transition_to(new_status, worker_id=wid)
    except (ValueError, RuntimeError):
        logger.exception("Could not transition job %s to %s", job.pk, new_status)
        return

    ProvisioningJob.objects.filter(pk=job.pk, worker_id=wid).update(
        last_error=reason[:2000], finished_at=timezone.now(),
    )
    School.objects.filter(pk=job.school_id).update(
        tenant_status=TenantStatus.FAILED, updated_at=timezone.now()
    )
    audit(admin=job.initiator, action="provisioning.failed",
          object_type="School", object_id=str(job.school_id),
          success=False, details={"error": reason[:500]})


def _run_step(*, job, step_name, status, wid, school, db_name, db_user,
              db_password, service_name):
    if job.steps.filter(name=step_name, status="ok").exists():
        return

    job.transition_to(status, worker_id=wid)
    ProvisioningJob.objects.filter(pk=job.pk, worker_id=wid).update(
        current_step=step_name,
    )

    attempt = job.steps.filter(name=step_name).count() + 1
    step = ProvisioningStep.objects.create(
        job=job, name=step_name, status="running", attempt=attempt,
    )
    try:
        output = _dispatch(
            step_name,
            job=job, school=school, db_name=db_name,
            db_user=db_user, db_password=db_password,
            service_name=service_name,
        )
        step.status = "ok"
        step.message = (output or "")[:2000]
        step.finished_at = timezone.now()
        step.save()
    except Exception as exc:
        step.status = "failed"
        step.message = safe_error(exc)[:2000]
        step.finished_at = timezone.now()
        step.save()
        raise


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

def _dispatch(step, *, job, school, db_name, db_user,
              db_password, service_name) -> str:
    slug = school.slug
    tenant_dir = f"{settings.TENANT_BASE_DIR}/{slug}"
    env_path = f"{settings.TENANT_ENV_BASE}/{slug}.env"
    media_dir = f"{tenant_dir}/media"

    if step == "validate":
        call_provisioner("ping")
        return "helper reachable"

    if step == "port":
        if school.app_port:
            return f"reuse:{school.app_port}"
        result = call_provisioner("allocate_port", {
            "min_port": settings.TENANT_PORT_MIN,
            "max_port": settings.TENANT_PORT_MAX,
            "slug": slug,
        })
        port = int(result["port"])
        School.objects.filter(pk=school.pk).update(app_port=port)
        school.app_port = port
        return f"allocated:{port}"

    if step == "database":
        call_provisioner("create_tenant_database", {"db_name": db_name})
        call_provisioner("create_tenant_role", {
            "db_user": db_user, "password": db_password, "db_name": db_name,
        })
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
            "domain": f"{slug}.{settings.DEFAULT_TENANT_DOMAIN}",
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
            "domain": f"{slug}.{settings.DEFAULT_TENANT_DOMAIN}",
        })
        call_provisioner("nginx_test")
        call_provisioner("nginx_reload")
        return "nginx configured"

    if step == "migrate":
        call_provisioner("tenant_migrate", {
            "slug": slug, "service_name": service_name,
            "settings_module": TENANT_SETTINGS_MODULE,
        })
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
        call_provisioner("systemctl_tenant_action", {
            "service_name": service_name, "action": "restart",
        })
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