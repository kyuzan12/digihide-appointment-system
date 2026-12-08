from django import template

register = template.Library()
BADGES = {"pending": "warning text-dark", "approved": "success", "rescheduled": "primary",
          "cancelled": "danger", "completed": "secondary", "no_show": "dark"}


@register.filter
def badge(status):
    return BADGES.get(status, "secondary")


@register.filter
def field(form, name):
    """{{ form|field:"first_name" }} gives that bound field (used for the grid layout)."""
    return form[name]
