import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone
from core.crypto import encrypt, decrypt
from apps.schools.models import School


class JobStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    CLAIMED = "claimed", "Claimed"
    VALIDATING = "validating", "Validating"
    DB_CREATION = "database_creation", "Database Creation"
    ENV_SETUP = "environment_setup", "Environment Setup"
    WEBSERVER_CONFIG = "web_server_configuration", "Web Server Configuration"
    MIGRATION = "migration", "Migration"
    ACCOUNT_CREATION = "account_creation", "Account Creation"
    SERVICE_STARTUP = "service_startup", "Service Startup"
    HEALTH_CHECK = "health_check", "Health Check"
    COMPLETED = "completed", "Completed"
    FAILED = "failed", "Failed"
    ATTENTION = "requires_attention", "Requires Attention"


# States a worker is actively running.
IN_FLIGHT_STATES = {
    JobStatus.CLAIMED, JobStatus.VALIDATING, JobStatus.DB_CREATION,
    JobStatus.ENV_SETUP, JobStatus.WEBSERVER_CONFIG, JobStatus.MIGRATION,
    JobStatus.ACCOUNT_CREATION, JobStatus.SERVICE_STARTUP, JobStatus.HEALTH_CHECK,
}

# Never automatically resume.
TERMINAL_STATES = {JobStatus.COMPLETED}

# No worker owns them; admin must decide.
ATTENTION_STATES = {JobStatus.ATTENTION}

# States from which an admin can requeue.
RETRYABLE_STATES = {JobStatus.FAILED, JobStatus.ATTENTION}

ALLOWED_TRANSITIONS = {
    JobStatus.PENDING: {JobStatus.CLAIMED, JobStatus.FAILED, JobStatus.ATTENTION},
    JobStatus.CLAIMED: {
        JobStatus.VALIDATING, JobStatus.PENDING,  # release
        JobStatus.FAILED, JobStatus.ATTENTION,
    },
    JobStatus.VALIDATING: {JobStatus.DB_CREATION, JobStatus.FAILED, JobStatus.ATTENTION},
    JobStatus.DB_CREATION: {JobStatus.ENV_SETUP, JobStatus.FAILED, JobStatus.ATTENTION},
    JobStatus.ENV_SETUP: {JobStatus.WEBSERVER_CONFIG, JobStatus.FAILED, JobStatus.ATTENTION},
    JobStatus.WEBSERVER_CONFIG: {JobStatus.MIGRATION, JobStatus.FAILED, JobStatus.ATTENTION},
    JobStatus.MIGRATION: {JobStatus.ACCOUNT_CREATION, JobStatus.FAILED, JobStatus.ATTENTION},
    JobStatus.ACCOUNT_CREATION: {JobStatus.SERVICE_STARTUP, JobStatus.FAILED, JobStatus.ATTENTION},
    JobStatus.SERVICE_STARTUP: {JobStatus.HEALTH_CHECK, JobStatus.FAILED, JobStatus.ATTENTION},
    JobStatus.HEALTH_CHECK: {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.ATTENTION},
    JobStatus.COMPLETED: set(),
    JobStatus.FAILED: {JobStatus.PENDING},
    JobStatus.ATTENTION: {JobStatus.PENDING},
}


class ProvisioningJob(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(
        School, on_delete=models.CASCADE, related_name="provisioning_jobs"
    )
    initiator = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL
    )

    status = models.CharField(
        max_length=32, choices=JobStatus.choices, default=JobStatus.PENDING
    )
    current_step = models.CharField(max_length=80, blank=True)
    retry_count = models.PositiveIntegerField(default=0)
    max_retries = models.PositiveIntegerField(default=3)
    last_error = models.TextField(blank=True)
    diagnostic_output = models.TextField(blank=True)

    # Worker ownership.
    worker_id = models.CharField(max_length=120, blank=True, db_index=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    # Contract version at creation (see Phase 1).
    env_contract_version = models.CharField(max_length=16, blank=True)

    # Credentials (encrypted).
    admin_full_name = models.CharField(max_length=200, blank=True)
    admin_email = models.EmailField(blank=True)
    admin_password_enc = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["worker_id", "heartbeat_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["school"],
                condition=models.Q(status__in=[
                    JobStatus.PENDING, JobStatus.CLAIMED, JobStatus.VALIDATING,
                    JobStatus.DB_CREATION, JobStatus.ENV_SETUP,
                    JobStatus.WEBSERVER_CONFIG, JobStatus.MIGRATION,
                    JobStatus.ACCOUNT_CREATION, JobStatus.SERVICE_STARTUP,
                    JobStatus.HEALTH_CHECK,
                ]),
                name="one_active_job_per_school",
            ),
        ]

    # --- Credentials ---

    @property
    def admin_password(self) -> str:
        return decrypt(self.admin_password_enc) if self.admin_password_enc else ""

    @admin_password.setter
    def admin_password(self, value: str) -> None:
        self.admin_password_enc = encrypt(value) if value else ""

    def clear_credentials(self) -> None:
        self.admin_full_name = ""
        self.admin_email = ""
        self.admin_password_enc = ""
        self.save(update_fields=["admin_full_name", "admin_email", "admin_password_enc"])

    # --- State helpers ---

    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATES

    def can_retry(self) -> bool:
        return self.status in RETRYABLE_STATES and self.retry_count < self.max_retries

    def transition_to(self, new_status: str, *, worker_id: str | None = None) -> None:
        """
        Transition, optionally verifying that `worker_id` still owns the job.
        Raises ValueError on illegal transition or lost ownership.
        """
        # Same-state transitions are used when several steps belong to one
        # lifecycle state. They still need to prove the worker owns the row;
        # otherwise a worker that lost its lease can continue dispatching work.
        if new_status == self.status:
            qs = ProvisioningJob.objects.filter(pk=self.pk, status=self.status)
            if worker_id is not None:
                qs = qs.filter(worker_id=worker_id)
            updated = qs.update(status=new_status, updated_at=timezone.now())
            if updated != 1:
                raise RuntimeError(
                    f"Lost ownership of job {self.pk} during same-state transition"
                )
            return

        allowed = ALLOWED_TRANSITIONS.get(self.status, set())
        if new_status not in allowed:
            raise ValueError(
                f"Illegal transition {self.status} -> {new_status} (job {self.pk})"
            )

        qs = ProvisioningJob.objects.filter(pk=self.pk, status=self.status)
        if worker_id is not None:
            qs = qs.filter(worker_id=worker_id)
        updated = qs.update(status=new_status, updated_at=timezone.now())
        if updated != 1:
            raise RuntimeError(
                f"Lost ownership of job {self.pk} during transition to {new_status}"
            )
        self.status = new_status


class ProvisioningStep(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job = models.ForeignKey(
        ProvisioningJob, on_delete=models.CASCADE, related_name="steps"
    )
    name = models.CharField(max_length=80)
    status = models.CharField(max_length=20, default="running")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    message = models.TextField(blank=True)
    attempt = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["started_at"]
        indexes = [models.Index(fields=["job", "name", "status"])]
