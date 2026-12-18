from .models import Notification


def staff_badges(request):
    """Recent notifications and the presence of unread updates for the staff header."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    notifications = Notification.objects.filter(user=user)
    return {
        "has_unread_notifications": notifications.filter(is_read=False).exists(),
        "bell_notifications": list(notifications[:6]),
    }
