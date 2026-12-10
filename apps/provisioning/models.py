import uuid
from django.conf import settings
from django.db import models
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


class ProvisioningJob(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="provisioning_jobs")
    initiator = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL
    )
    status = models.CharField(max_length=32, choices=JobStatus.choices, default=JobStatus.PENDING)
    current_step = models.CharField(max_length=80, blank=True)
    retry_count = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    diagnostic_output = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Consumed by the worker at job start; cleared immediately.
    admin_full_name = models.CharField(max_length=200, blank=True)
    admin_email = models.EmailField(blank=True)
    admin_password_enc = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "created_at"])]

    def is_terminal(self):
        return self.status in {JobStatus.COMPLETED, JobStatus.FAILED}


class ProvisioningStep(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job = models.ForeignKey(ProvisioningJob, on_delete=models.CASCADE, related_name="steps")
    name = models.CharField(max_length=80)
    status = models.CharField(max_length=20, default="running")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    message = models.TextField(blank=True)

    class Meta:
        ordering = ["started_at"]