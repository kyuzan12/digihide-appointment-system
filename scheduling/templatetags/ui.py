from django import template

from core.text import title_case
from scheduling.models import Appointment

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


@register.filter
def status_label(status):
    return dict(Appointment.STATUS_CHOICES).get(status, title_case(status.replace("_", " ")))


@register.filter
def label_title(value):
    return title_case(value)


@register.filter
def patient_group_label(value):
    return dict(Appointment.PatientGroup.choices).get(value, Appointment.PatientGroup.UNRECORDED.label)


@register.simple_tag
def page_links(page):
    return page.paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)
