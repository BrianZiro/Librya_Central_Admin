import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q


class Notification(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.CASCADE, related_name="notifications"
    )
    email_recipient = models.EmailField(blank=True)
    title = models.CharField(max_length=200)
    message = models.TextField()
    level = models.CharField(max_length=16, default="info")  # info | success | warning | error
    is_read = models.BooleanField(default=False)
    event_key = models.CharField(max_length=180, blank=True)
    class EmailStatus(models.TextChoices):
        QUEUED = "queued", "Queued"
        SENDING = "sending", "Sending"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    email_status = models.CharField(
        max_length=12, choices=EmailStatus.choices, default=EmailStatus.SKIPPED,
    )
    email_attempts = models.PositiveSmallIntegerField(default=0)
    email_attempted_at = models.DateTimeField(null=True, blank=True)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    email_sent_at = models.DateTimeField(null=True, blank=True)
    email_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["recipient", "event_key"],
                condition=Q(recipient__isnull=False) & ~Q(event_key=""),
                name="notification_unique_user_event",
            ),
            models.UniqueConstraint(
                fields=["email_recipient", "event_key"],
                condition=Q(recipient__isnull=True) & ~Q(email_recipient="") & ~Q(event_key=""),
                name="notification_unique_email_event",
            ),
        ]
