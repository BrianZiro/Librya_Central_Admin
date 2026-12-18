from django.db import models
from apps.schools.models import School


class MonitoringResult(models.Model):
    class Status(models.TextChoices):
        HEALTHY = "healthy", "Healthy"
        UNHEALTHY = "unhealthy", "Unhealthy"
        UNKNOWN = "unknown", "Unknown"

    school = models.ForeignKey(
        School, null=True, blank=True, on_delete=models.CASCADE,
        related_name="monitoring_results",
    )
    component = models.CharField(max_length=40, db_index=True)
    status = models.CharField(max_length=12, choices=Status.choices, db_index=True)
    details = models.JSONField(default=dict, blank=True)
    checked_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["-checked_at"]
        indexes = [models.Index(fields=["school", "component", "-checked_at"])]

    def __str__(self):
        return f"{self.school_id or 'platform'}:{self.component}:{self.status}"
