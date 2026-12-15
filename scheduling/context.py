from .models import ChangeRequest, Notification


def staff_badges(request):
    """Counts shown in the staff sidebar: unread notifications and requests waiting for action."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    data = {"unread_notifications": Notification.objects.filter(user=user, is_read=False).count(),
            "bell_notifications": list(Notification.objects.filter(user=user)[:10])}
    if getattr(user, "is_front_desk", False):
        data["open_requests_count"] = ChangeRequest.objects.filter(status=ChangeRequest.OPEN).count()
    elif getattr(user, "is_provider_role", False):
        data["open_requests_count"] = ChangeRequest.objects.filter(status=ChangeRequest.OPEN, requested_by=user).count()
    return data
