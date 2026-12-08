from django import template

register = template.Library()
BADGES = {"pending": "warning text-dark", "approved": "success", "rescheduled": "primary",
          "cancelled": "danger", "completed": "secondary", "no_show": "dark"}


@register.filter
def badge(status):
    return BADGES.get(status, "secondary")
