import uuid
import re
from django.conf import settings
from django.db import models
from core.redaction import redact
from apps.schools.models import School


class TenantDatabase(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.OneToOneField(
        School, on_delete=models.CASCADE, related_name="database"
    )
    db_name = models.CharField(max_length=100)
    db_user = models.CharField(max_length=100)
    last_migration_at = models.DateTimeField(null=True, blank=True)
    last_backup_at = models.DateTimeField(null=True, blank=True)
    next_backup_at = models.DateTimeField(null=True, blank=True)
    size_mb = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=~models.Q(db_name="librya_db"),
                name="tenant_db_not_pilot",
            ),
        ]

    def __str__(self):
        return self.db_name


class DatabaseBackup(models.Model):
    class Type(models.TextChoices):
        MANUAL = "manual", "Manual"
        SCHEDULED = "scheduled", "Scheduled"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        EXPIRED = "expired", "Expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    database = models.ForeignKey(
        TenantDatabase, on_delete=models.CASCADE, related_name="backups"
    )
    backup_type = models.CharField(max_length=12, choices=Type.choices, default=Type.MANUAL)
    scheduled_for = models.DateTimeField(null=True, blank=True)
    artifact_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    file_path = models.CharField(max_length=500, blank=True)
    file_size_bytes = models.PositiveBigIntegerField(null=True, blank=True)
    size_mb = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    restore_tested_at = models.DateTimeField(null=True, blank=True)
    restore_in_progress = models.BooleanField(default=False)
    restore_started_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    error = models.TextField(blank=True)
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    deletion_attempted_at = models.DateTimeField(null=True, blank=True)
    deletion_error = models.TextField(blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_retry_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["database", "status"]),
            models.Index(fields=["backup_type", "scheduled_for"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["database", "scheduled_for"],
                condition=models.Q(backup_type="scheduled", scheduled_for__isnull=False),
                name="backup_unique_scheduled_period",
            ),
            models.UniqueConstraint(
                fields=["database"],
                condition=models.Q(status__in=["pending", "running"]),
                name="backup_one_active_per_database",
            ),
            models.CheckConstraint(
                check=(models.Q(backup_type="manual", scheduled_for__isnull=True) |
                       models.Q(backup_type="scheduled", scheduled_for__isnull=False)),
                name="backup_scheduled_period_consistent",
            ),
        ]

    @property
    def is_verified(self):
        return bool(
            self.status == self.Status.COMPLETED and self.verified_at
            and self.file_size_bytes and self.file_size_bytes > 0
            and re.fullmatch(r"[0-9a-f]{64}", self.sha256 or "")
        )

    @property
    def safe_error_detail(self):
        return re.sub(r"(?:[A-Za-z]:)?/(?:[^\s/:]+/)+[^\s/:]*",
                      "[backup path]", redact(self.error or ""))

    @property
    def safe_deletion_error_detail(self):
        return re.sub(r"(?:[A-Za-z]:)?/(?:[^\s/:]+/)+[^\s/:]*",
                      "[backup path]", redact(self.deletion_error or ""))
