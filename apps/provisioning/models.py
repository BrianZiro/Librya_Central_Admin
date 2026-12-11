import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone
from core.crypto import encrypt, decrypt
from apps.schools.models import School


class JobStatus(models.TextChoices):
    PENDING = "pending", "Pending"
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


# States that will never automatically resume.
TERMINAL_STATES = {JobStatus.COMPLETED, JobStatus.ATTENTION}
# State from which an admin can retry (previous attempt failed safely).
RETRYABLE_STATES = {JobStatus.FAILED}

# Valid transitions (Problem 2)
ALLOWED_TRANSITIONS = {
    JobStatus.PENDING: {
        JobStatus.VALIDATING, JobStatus.FAILED, JobStatus.ATTENTION,
        JobStatus.PENDING,   # no-op
    },
    JobStatus.VALIDATING: {
        JobStatus.DB_CREATION, JobStatus.FAILED, JobStatus.ATTENTION,
    },
    JobStatus.DB_CREATION: {
        JobStatus.ENV_SETUP, JobStatus.FAILED, JobStatus.ATTENTION,
    },
    JobStatus.ENV_SETUP: {
        JobStatus.WEBSERVER_CONFIG, JobStatus.FAILED, JobStatus.ATTENTION,
    },
    JobStatus.WEBSERVER_CONFIG: {
        JobStatus.MIGRATION, JobStatus.FAILED, JobStatus.ATTENTION,
    },
    JobStatus.MIGRATION: {
        JobStatus.ACCOUNT_CREATION, JobStatus.FAILED, JobStatus.ATTENTION,
    },
    JobStatus.ACCOUNT_CREATION: {
        JobStatus.SERVICE_STARTUP, JobStatus.FAILED, JobStatus.ATTENTION,
    },
    JobStatus.SERVICE_STARTUP: {
        JobStatus.HEALTH_CHECK, JobStatus.FAILED, JobStatus.ATTENTION,
    },
    JobStatus.HEALTH_CHECK: {
        JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.ATTENTION,
    },
    JobStatus.FAILED: {
        JobStatus.PENDING,  # admin retry
        JobStatus.FAILED,   # no-op
    },
    JobStatus.ATTENTION: {
        JobStatus.PENDING,  # admin retry after intervention
    },
    JobStatus.COMPLETED: set(),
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

    # Worker ownership (Problem 1)
    worker_id = models.CharField(max_length=120, blank=True, db_index=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    # Credentials (Problem 3). Encrypted at rest via core.crypto.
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
            # Only one active job per school (Problem 2, prevents duplicates)
            models.UniqueConstraint(
                fields=["school"],
                condition=models.Q(
                    status__in=[
                        JobStatus.PENDING,
                        JobStatus.VALIDATING,
                        JobStatus.DB_CREATION,
                        JobStatus.ENV_SETUP,
                        JobStatus.WEBSERVER_CONFIG,
                        JobStatus.MIGRATION,
                        JobStatus.ACCOUNT_CREATION,
                        JobStatus.SERVICE_STARTUP,
                        JobStatus.HEALTH_CHECK,
                    ]
                ),
                name="one_active_job_per_school",
            ),
        ]

    # --- Credentials (Problem 3) ---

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

    # --- State helpers (Problem 2) ---

    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATES

    def can_retry(self) -> bool:
        return self.status in RETRYABLE_STATES and self.retry_count < self.max_retries

    def transition_to(self, new_status: str) -> None:
        if new_status == self.status:
            return
        allowed = ALLOWED_TRANSITIONS.get(self.status, set())
        if new_status not in allowed:
            raise ValueError(
                f"Illegal transition {self.status} -> {new_status}"
            )
        self.status = new_status
        self.save(update_fields=["status", "updated_at"])

    def heartbeat(self, worker_id: str) -> None:
        """Renew the lease."""
        self.worker_id = worker_id
        self.heartbeat_at = timezone.now()
        self.save(update_fields=["worker_id", "heartbeat_at", "updated_at"])

    def release(self) -> None:
        self.worker_id = ""
        self.claimed_at = None
        self.heartbeat_at = None
        self.save(update_fields=["worker_id", "claimed_at", "heartbeat_at", "updated_at"])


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
        indexes = [
            models.Index(fields=["job", "name", "status"]),
        ]