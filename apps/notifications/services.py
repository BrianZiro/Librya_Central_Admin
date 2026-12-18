import logging
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.utils import timezone

from apps.settings_app.models import PlatformSettings
from core.redaction import safe_error
from core.services.audit import audit
from .models import Notification

logger = logging.getLogger("apps.notifications")
MAX_EMAIL_ATTEMPTS = 5


def _notification_policy():
    return PlatformSettings.objects.filter(pk=1).values(
        "email_notifications_enabled", "notification_emails",
    ).first() or {"email_notifications_enabled": False, "notification_emails": ""}


def _email_state(enabled, address):
    return (Notification.EmailStatus.QUEUED
            if enabled and address else Notification.EmailStatus.SKIPPED)


def _create_notification(*, recipient, email_recipient, title, message, level, event_key, email_enabled):
    defaults = {
        "title": title[:200], "message": message,
        "level": level, "is_read": False,
        "email_status": _email_state(email_enabled, email_recipient),
    }
    if event_key:
        lookup = ({"recipient": recipient, "event_key": event_key}
                  if recipient is not None else
                  {"recipient": None, "email_recipient": email_recipient,
                   "event_key": event_key})
        note, created = Notification.objects.get_or_create(
            **lookup, defaults={**defaults, "email_recipient": email_recipient},
        )
    else:
        note = Notification.objects.create(
            recipient=recipient, email_recipient=email_recipient,
            title=defaults["title"], message=message, level=level,
            email_status=defaults["email_status"],
        )
        created = True
    if created:
        audit(admin=None, action="notification.queued",
              object_type="Notification", object_id=str(note.pk), success=True,
              details={"level": level, "event_key": event_key or ""})
    return note


def notify_admins(*, title, message, level="info", event_key=None):
    """Create deduplicated in-app alerts and optional email outbox rows."""
    policy = _notification_policy()
    email_enabled = bool(policy["email_notifications_enabled"])
    User = get_user_model()
    notifications = []
    seen = set()
    for user in User.objects.filter(is_superuser=True, is_active=True).order_by("pk"):
        email = (user.email or "").strip()
        notifications.append(_create_notification(
            recipient=user, email_recipient=email, title=title, message=message,
            level=level, event_key=event_key, email_enabled=email_enabled,
        ))
        if email:
            seen.add(email.lower())
    if email_enabled:
        for email in (part.strip() for part in policy["notification_emails"].replace(";", ",").split(",")):
            if email and email.lower() not in seen:
                notifications.append(_create_notification(
                    recipient=None, email_recipient=email, title=title,
                    message=message, level=level, event_key=event_key,
                    email_enabled=True,
                ))
                seen.add(email.lower())
    return notifications


def notify_user(user, *, title, message, level="info", event_key=None):
    policy = _notification_policy()
    email = (getattr(user, "email", "") or "").strip()
    return _create_notification(
        recipient=user, email_recipient=email, title=title, message=message,
        level=level, event_key=event_key,
        email_enabled=bool(policy["email_notifications_enabled"]),
    )


def send_pending_notifications(*, limit=50, now=None):
    now = now or timezone.now()
    Notification.objects.filter(
        email_status=Notification.EmailStatus.SENDING,
        email_attempted_at__lt=now - timedelta(minutes=10),
    ).update(
        email_status=Notification.EmailStatus.FAILED,
        email_error="Delivery worker stopped before recording an outcome.",
        next_attempt_at=now,
    )
    delivered = 0
    ids = list(Notification.objects.filter(
        email_status__in=[Notification.EmailStatus.QUEUED, Notification.EmailStatus.FAILED],
        email_attempts__lt=MAX_EMAIL_ATTEMPTS,
    ).filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
      .exclude(email_recipient="").order_by("created_at").values_list("pk", flat=True)[:limit])

    for note_id in ids:
        with transaction.atomic():
            note = Notification.objects.select_for_update().filter(pk=note_id).first()
            if not note or note.email_status not in {
                Notification.EmailStatus.QUEUED, Notification.EmailStatus.FAILED,
            } or note.email_attempts >= MAX_EMAIL_ATTEMPTS:
                continue
            if not note.email_recipient:
                note.email_status = Notification.EmailStatus.SKIPPED
                note.save(update_fields=["email_status"])
                continue
            note.email_status = Notification.EmailStatus.SENDING
            note.email_attempts += 1
            note.email_attempted_at = now
            note.save(update_fields=["email_status", "email_attempts", "email_attempted_at"])
        try:
            sent = send_mail(
                subject=note.title,
                message=render_to_string("notifications/operational_email.txt", {
                    "title": note.title, "message": note.message,
                }),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[note.email_recipient], fail_silently=False,
            )
            if sent != 1:
                raise RuntimeError("Email backend did not confirm delivery.")
            Notification.objects.filter(pk=note.pk).update(
                email_status=Notification.EmailStatus.SENT,
                email_sent_at=timezone.now(), email_error="", next_attempt_at=None,
            )
            delivered += 1
        except Exception as exc:
            error = safe_error(exc, 500)
            delay_hours = min(2 ** max(note.email_attempts - 1, 0), 48)
            Notification.objects.filter(pk=note.pk).update(
                email_status=Notification.EmailStatus.FAILED,
                email_error=error,
                next_attempt_at=(timezone.now() + timedelta(hours=delay_hours)
                                if note.email_attempts < MAX_EMAIL_ATTEMPTS else None),
            )
            logger.warning("Notification email delivery failed id=%s error=%s", note.pk, error)
            audit(admin=None, action="notification.email.failed",
                  object_type="Notification", object_id=str(note.pk), success=False,
                  details={"attempt": note.email_attempts, "error": error})
    return delivered
