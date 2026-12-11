import uuid
from django.db import models
from apps.schools.models import School


class TenantService(models.Model):
    class State(models.TextChoices):
        UNKNOWN = "unknown", "Unknown"
        RUNNING = "running", "Running"
        STOPPED = "stopped", "Stopped"
        DEGRADED = "degraded", "Degraded"
        UNREACHABLE = "unreachable", "Unreachable"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.OneToOneField(
        School, on_delete=models.CASCADE, related_name="service"
    )
    service_name = models.CharField(max_length=100)
    port = models.PositiveIntegerField()
    status = models.CharField(
        max_length=20, choices=State.choices, default=State.UNKNOWN
    )
    last_health_check = models.DateTimeField(null=True, blank=True)
    last_restart = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    application_version = models.CharField(max_length=50, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.service_name