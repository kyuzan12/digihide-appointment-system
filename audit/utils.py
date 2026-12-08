from .models import AuditLog


def client_ip(request):
    if request is None:
        return None
    fwd = request.META.get("HTTP_X_FORWARDED_FOR")
    return (fwd.split(",")[0].strip() if fwd else request.META.get("REMOTE_ADDR")) or None


def log(request, action, target="", detail="", user=None):
    """Record who did what. `request` may be None (e.g. management commands)."""
    user = user or (getattr(request, "user", None) if request else None)
    if user is not None and not getattr(user, "is_authenticated", False):
        user = None
    AuditLog.objects.create(
        user=user, username=(user.username if user else ""), action=action,
        target=str(target)[:120], detail=detail, ip_address=client_ip(request))
