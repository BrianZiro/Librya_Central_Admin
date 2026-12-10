import logging
import secrets
from django.db import transaction
from django.utils import timezone
from django.conf import settings
from apps.schools.models import School, TenantStatus
from apps.audit.services import record_audit
from core.infrastructure.runner import call_provisioner, ProvisionerError
from .models import ProvisioningJob, ProvisioningStep, JobStatus

logger = logging.getLogger("apps.provisioning")


def _generate_db_password():
    return secrets.token_urlsafe(24)


def _generate_service_name(slug):
    return f"librya-{slug}"


def _generate_db_name(slug):
    return f"librya_{slug.replace('-', '_')}_db"


def _generate_db_user(slug):
    return f"librya_{slug.replace('-', '_')}_user"


@transaction.atomic
def start_provisioning_job(*, school, initiator, admin_full_name, admin_email, admin_password):
    """
    Creates a durable job. Password is stored temporarily (server side) and
    cleared once the worker has created the tenant superuser.
    """
    job = ProvisioningJob.objects.create(
        school=school,
        initiator=initiator,
        status=JobStatus.PENDING,
        admin_full_name=admin_full_name,
        admin_email=admin_email,
        admin_password_enc=admin_password,  # actually should be encrypted; see note
    )
    school.tenant_status = TenantStatus.PROVISIONING
    school.save(update_fields=["tenant_status", "updated_at"])
    record_audit(admin=initiator, action="provisioning.start", object_type="School",
                 object_id=str(school.pk), success=True,
                 details={"job_id": str(job.pk)})
    # In production use a real worker (Celery, RQ, or systemd-managed runner).
    # For deliverability here, we enqueue via signals or management command:
    from .tasks import enqueue_job
    enqueue_job(job.pk)
    return job


def run_provisioning_job(job_id):
    """
    Executes the full provisioning workflow. Called by the background worker.
    Fully idempotent: re-running a partially completed job will not create
    duplicate DBs, users, services or Nginx sites.
    """
    try:
        job = ProvisioningJob.objects.select_related("school").get(pk=job_id)
    except ProvisioningJob.DoesNotExist:
        logger.error("Provisioning job %s not found.", job_id)
        return

    if job.is_terminal():
        logger.info("Job %s already terminal: %s", job_id, job.status)
        return

    job.started_at = job.started_at or timezone.now()
    job.save(update_fields=["started_at"])
    school = job.school

    slug = school.slug
    db_name = school.db_name or _generate_db_name(slug)
    db_user = school.db_user or _generate_db_user(slug)
    service_name = school.service_name or _generate_service_name(slug)
    db_password = school.db_password_enc or _generate_db_password()

    # Persist derived names so retries reuse them (idempotency).
    School.objects.filter(pk=school.pk).update(
        db_name=db_name,
        db_user=db_user,
        service_name=service_name,
        db_password_enc=db_password,
        subdomain=school.subdomain or f"{slug}.{settings.DEFAULT_TENANT_DOMAIN}",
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
        for step, status in steps:
            _run_step(job, step, status, school=school, db_name=db_name,
                      db_user=db_user, db_password=db_password,
                      service_name=service_name)

        job.status = JobStatus.COMPLETED
        job.finished_at = timezone.now()
        job.current_step = "completed"
        job.save()
        School.objects.filter(pk=school.pk).update(tenant_status=TenantStatus.ACTIVE)
        record_audit(admin=job.initiator, action="provisioning.completed",
                     object_type="School", object_id=str(school.pk), success=True)
        logger.info("Provisioning completed: school=%s", school.slug)
    except Exception as exc:
        logger.exception("Provisioning failed for job=%s", job_id)
        job.status = JobStatus.FAILED
        job.last_error = f"{type(exc).__name__}: {exc}"[:2000]
        job.finished_at = timezone.now()
        job.save()
        School.objects.filter(pk=school.pk).update(tenant_status=TenantStatus.FAILED)
        record_audit(admin=job.initiator, action="provisioning.failed",
                     object_type="School", object_id=str(school.pk), success=False,
                     details={"error": job.last_error})


def _run_step(job, step_name, status, *, school, db_name, db_user, db_password, service_name):
    # Idempotent: skip if already completed successfully in a previous run.
    if job.steps.filter(name=step_name, status="ok").exists():
        return

    step = ProvisioningStep.objects.create(job=job, name=step_name, status="running")
    job.status = status
    job.current_step = step_name
    job.save(update_fields=["status", "current_step", "updated_at"])

    try:
        output = _dispatch(step_name, school=school, db_name=db_name,
                           db_user=db_user, db_password=db_password,
                           service_name=service_name)
        step.status = "ok"
        step.message = (output or "")[:2000]
        step.finished_at = timezone.now()
        step.save()
    except Exception as exc:
        step.status = "failed"
        step.message = str(exc)[:2000]
        step.finished_at = timezone.now()
        step.save()
        raise


def _dispatch(step, *, school, db_name, db_user, db_password, service_name):
    slug = school.slug
    tenant_dir = f"{settings.TENANT_BASE_DIR}/{slug}"
    env_path = f"{settings.TENANT_ENV_BASE}/{slug}.env"
    media_dir = f"{tenant_dir}/media"

    if step == "validate":
        return call_provisioner("ping")
    if step == "port":
        if school.app_port:
            return f"reuse:{school.app_port}"
        result = call_provisioner("allocate_port", {
            "min_port": settings.TENANT_PORT_MIN,
            "max_port": settings.TENANT_PORT_MAX,
            "slug": slug,
        })
        port = result["port"]
        School.objects.filter(pk=school.pk).update(app_port=port)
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
        })
        return service_name
    if step == "nginx":
        call_provisioner("write_nginx_site", {
            "slug": slug, "service_name": service_name,
            "port": school.app_port, "domain": f"{slug}.{settings.DEFAULT_TENANT_DOMAIN}",
        })
        call_provisioner("nginx_test")
        call_provisioner("nginx_reload")
        return "nginx configured"
    if step == "migrate":
        call_provisioner("tenant_migrate", {"slug": slug, "service_name": service_name})
        return "migrations applied"
    if step == "superuser":
        if job_admin_data := ProvisioningJob.objects.get(pk=job.pk):
            email = job_admin_data.admin_email
            full_name = job_admin_data.admin_full_name
            password = job_admin_data.admin_password_enc
            if email and password:
                call_provisioner("tenant_create_superuser", {
                    "slug": slug, "service_name": service_name,
                    "email": email, "full_name": full_name, "password": password,
                })
                ProvisioningJob.objects.filter(pk=job.pk).update(
                    admin_password_enc="", admin_full_name="", admin_email=""
                )
                return f"superuser:{email}"
        return "skipped (no initial credentials)"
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
            raise ProvisionerError(f"Health check failed: {result.get('detail')}")
        return "healthy"
    raise ProvisionerError(f"Unknown step {step}")