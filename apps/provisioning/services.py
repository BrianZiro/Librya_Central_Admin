"""
Provisioning orchestration.

The orchestration lives here; the privileged implementation lives in
the helper. Every step is:
  - Idempotent (checked by name+status before running)
  - Recorded as a ProvisioningStep
  - Executed against a validated, typed input
  - Never given credentials in its arguments where avoidable

Functions that used to reference undefined names are now explicit.
"""

import logging
import secrets
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from apps.audit.services import audit
from apps.schools.models import School, TenantStatus
from core.infrastructure.runner import call_provisioner, ProvisionerError
from core.redaction import safe_error
from .models import ProvisioningJob, ProvisioningStep, JobStatus

logger = logging.getLogger("apps.provisioning")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def start_provisioning_job(*, school, initiator, admin_full_name,
                           admin_email, admin_password):
    """
    Create a durable job. Runs OUTSIDE of any outer atomic block's lifetime
    because callers wrap creation in their own transaction and call us
    on_commit (Problem 6). This function itself is atomic.
    """
    with transaction.atomic():
        existing = (
            ProvisioningJob.objects
            .select_for_update()
            .filter(
                school=school,
                status__in=[
                    JobStatus.PENDING, JobStatus.VALIDATING, JobStatus.DB_CREATION,
                    JobStatus.ENV_SETUP, JobStatus.WEBSERVER_CONFIG,
                    JobStatus.MIGRATION, JobStatus.ACCOUNT_CREATION,
                    JobStatus.SERVICE_STARTUP, JobStatus.HEALTH_CHECK,
                ],
            )
            .first()
        )
        if existing:
            logger.warning(
                "School %s already has an active provisioning job %s",
                school.slug, existing.pk,
            )
            return existing

        job = ProvisioningJob(school=school, initiator=initiator)
        job.admin_full_name = admin_full_name
        job.admin_email = admin_email
        job.admin_password = admin_password  # encrypted at rest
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
# Worker entry point (Problem 1)
# ---------------------------------------------------------------------------

def execute_job(job_id: str, worker_id: str) -> None:
    """
    Called by the background worker. Fully idempotent.

    The worker has already atomically claimed the job; we do not
    release the claim on success or terminal failure, only on
    recoverable interruption.
    """
    try:
        job = ProvisioningJob.objects.select_related("school").get(pk=job_id)
    except ProvisioningJob.DoesNotExist:
        logger.error("Job %s disappeared before execution", job_id)
        return

    if job.status == JobStatus.COMPLETED:
        logger.info("Job %s already completed", job_id)
        return

    job.started_at = job.started_at or timezone.now()
    job.save(update_fields=["started_at"])

    school = job.school

    # Deterministic identities — derived from slug, persisted for idempotency.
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
        ("env", JobStatus.ENV_SETUP),
        ("media_dir", JobStatus.ENV_SETUP),
        ("service", JobStatus.WEBSERVER_CONFIG),
        ("nginx", JobStatus.WEBSERVER_CONFIG),
        ("migrate", JobStatus.MIGRATION),
        ("superuser", JobStatus.ACCOUNT_CREATION),
        ("start_service", JobStatus.SERVICE_STARTUP),
        ("health", JobStatus.HEALTH_CHECK),
    ]

    try:
        for step_name, status in steps:
            _run_step(
                job=job, step_name=step_name, status=status,
                school=school, db_name=db_name, db_user=db_user,
                db_password=db_password, service_name=service_name,
            )
            job.heartbeat(worker_id)

        job.transition_to(JobStatus.COMPLETED)
        job.current_step = "completed"
        job.finished_at = timezone.now()
        job.last_error = ""
        job.save()

        School.objects.filter(pk=school.pk).update(
            tenant_status=TenantStatus.ACTIVE, updated_at=timezone.now()
        )
        audit(admin=job.initiator, action="provisioning.completed",
              object_type="School", object_id=str(school.pk), success=True)
        logger.info("Provisioning completed: school=%s", school.slug)

    except ProvisionerError as exc:
        _fail_job(job, school, str(exc), retryable=True)
    except Exception as exc:
        # Unexpected exceptions go to protected logs, not to the dashboard.
        logger.exception("Unexpected provisioning failure for job=%s", job_id)
        _fail_job(job, school, safe_error(exc), retryable=False)


def _fail_job(job: ProvisioningJob, school: School, message: str,
              retryable: bool) -> None:
    job.status = JobStatus.FAILED if retryable else JobStatus.ATTENTION
    job.last_error = message[:2000]
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "last_error", "finished_at", "updated_at"])

    School.objects.filter(pk=school.pk).update(
        tenant_status=TenantStatus.FAILED,
        updated_at=timezone.now(),
    )

    audit(admin=job.initiator, action="provisioning.failed",
          object_type="School", object_id=str(school.pk),
          success=False, details={"error": message[:500]})


def _run_step(*, job: ProvisioningJob, step_name: str, status: str,
              school: School, db_name: str, db_user: str,
              db_password: str, service_name: str) -> None:
    # Idempotent: skip if a prior attempt succeeded.
    if job.steps.filter(name=step_name, status="ok").exists():
        logger.debug("Step %s already ok for job %s", step_name, job.pk)
        return

    job.transition_to(status)
    job.current_step = step_name
    job.save(update_fields=["current_step", "updated_at"])

    attempt = job.steps.filter(name=step_name).count() + 1
    step = ProvisioningStep.objects.create(
        job=job, name=step_name, status="running", attempt=attempt,
    )

    try:
        output = _dispatch(
            step_name,
            job=job,
            school=school,
            db_name=db_name,
            db_user=db_user,
            db_password=db_password,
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
# Dispatch (Problem 4: `job` is a required, explicit parameter)
# ---------------------------------------------------------------------------

def _dispatch(step: str, *, job: ProvisioningJob, school: School,
              db_name: str, db_user: str, db_password: str,
              service_name: str) -> str:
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
        School.objects.filter(pk=school.pk).update(
            app_port=port, updated_at=timezone.now()
        )
        school.app_port = port
        return f"allocated:{port}"

    if step == "database":
        call_provisioner("create_tenant_database", {"db_name": db_name})
        call_provisioner("create_tenant_role", {
            "db_user": db_user, "password": db_password, "db_name": db_name,
        })
        return f"db={db_name}"

    if step == "env":
        call_provisioner("write_tenant_env", {
            "slug": slug, "env_path": env_path,
            "db_name": db_name, "db_user": db_user, "db_password": db_password,
            "port": school.app_port,
            "media_dir": media_dir,
            "domain": f"{slug}.{settings.DEFAULT_TENANT_DOMAIN}",
        })
        School.objects.filter(pk=school.pk).update(
            env_path=env_path, updated_at=timezone.now()
        )
        return env_path

    if step == "media_dir":
        call_provisioner("create_tenant_directory", {"path": media_dir})
        School.objects.filter(pk=school.pk).update(
            media_path=media_dir, updated_at=timezone.now()
        )
        return media_dir

    if step == "service":
        call_provisioner("write_tenant_service", {
            "slug": slug, "service_name": service_name,
            "port": school.app_port, "env_path": env_path,
            "workdir": settings.TENANT_APP_CODEBASE,
            "python_bin": settings.TENANT_PYTHON_BIN,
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
        })
        # Clear credentials from the DB immediately after use (Problem 3)
        job.clear_credentials()
        return f"superuser:{email}"

    if step == "start_service":
        call_provisioner("systemctl_tenant_action", {
            "service_name": service_name, "action": "restart",
        })
        return "service started"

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