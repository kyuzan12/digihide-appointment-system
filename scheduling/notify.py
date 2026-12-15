"""In-app notifications so staff know when something needs them or when an action was taken."""
from accounts.models import User
from .models import Notification


def notify(users, text, url=""):
    Notification.objects.bulk_create([Notification(user=u, text=text[:200], url=url) for u in users if u])


def notify_front_desk(text, url="", skip=None):
    notify([u for u in User.objects.filter(role=User.FRONT_DESK, is_active=True) if u != skip], text, url)


def notify_provider(appt, text, url="", skip=None):
    if appt.provider and appt.provider.user != skip:
        notify([appt.provider.user], text, url)
