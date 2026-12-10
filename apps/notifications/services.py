from django.conf import settings
from django.contrib.auth import get_user_model
from .models import Notification


def notify_admins(*, title, message, level="info"):
    User = get_user_model()
    for user in User.objects.filter(is_superuser=True, is_active=True):
        Notification.objects.create(
            recipient=user, title=title, message=message, level=level
        )


def notify_user(user, *, title, message, level="info"):
    Notification.objects.create(recipient=user, title=title, message=message, level=level)