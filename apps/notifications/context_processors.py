def notifications_processor(request):
    if not request.user.is_authenticated:
        return {"unread_notifications": 0}
    from .models import Notification
    return {
        "unread_notifications": Notification.objects.filter(
            recipient=request.user, is_read=False
        ).count()
    }