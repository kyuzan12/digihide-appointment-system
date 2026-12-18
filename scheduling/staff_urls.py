from django.urls import path

from . import staff_views as v, views as b

urlpatterns = [
    path("", v.dashboard, name="staff_dashboard"),
    path("appointments/", v.appointment_list, name="staff_appointments"),
    path("appointments/<int:pk>/", v.appointment_detail, name="staff_appointment_detail"),
    path("appointments/<int:pk>/action/", v.appointment_action, name="staff_appointment_action"),
    path("appointments/<int:pk>/reschedule/", v.appointment_reschedule, name="staff_appointment_reschedule"),
    path("appointments/<int:pk>/slots/", v.reschedule_slots, name="staff_reschedule_slots"),
    path("appointments/<int:pk>/note/", v.appointment_note, name="staff_appointment_note"),
    path("appointments/<int:pk>/request/", v.request_create, name="staff_request_create"),
    path("requests/", v.requests_list, name="staff_requests"),
    path("requests/<int:pk>/approve/", v.request_approve, name="staff_request_approve"),
    path("requests/<int:pk>/decline/", v.request_decline, name="staff_request_decline"),
    path("notifications/", v.notifications, name="staff_notifications"),
    path("notifications/read-all/", v.notifications_read_all, name="staff_notifications_read_all"),
    path("notifications/<int:pk>/", v.notification_open, name="staff_notification_open"),
    path("patients/<int:pk>/contacts/add/", v.patient_contact_add, name="staff_patient_contact_add"),
    path("contacts/<int:pk>/remove/", v.patient_contact_remove, name="staff_patient_contact_remove"),
    path("patients/<int:pk>/merge/<int:dupe_pk>/", v.patient_merge, name="staff_patient_merge"),
    path("calendar/", v.calendar_view, name="staff_calendar"),
    path("calendar/day/", v.calendar_day, name="staff_calendar_day"),
    path("reports/", v.reports, name="staff_reports"),
    path("availability/", v.availability, name="staff_availability"),
    path("patients/", v.patient_list, name="staff_patients"),
    path("patients/<int:pk>/", v.patient_detail, name="staff_patient_detail"),
    path("patients/<int:pk>/edit/", v.patient_edit, name="staff_patient_edit"),
]

# Walk-in / phone booking by Front Desk: same wizard as the public one, but staff_mode=True.
from accounts.decorators import role_required  # noqa: E402
from accounts.models import User  # noqa: E402

_front = role_required(User.FRONT_DESK)
urlpatterns += [
    path("book/", _front(b.book_service), {"staff": True}, name="staff_book_service"),
    path("book/doctor/", _front(b.book_doctor), {"staff": True}, name="staff_book_doctor"),
    path("book/schedule/", _front(b.book_schedule), {"staff": True}, name="staff_book_schedule"),
    path("book/schedule/slots/", _front(b.book_slots), {"staff": True}, name="staff_book_slots"),
    path("book/edit/<str:part>/", _front(b.book_edit), {"staff": True}, name="staff_book_edit"),
    path("book/edit-providers/", _front(b.book_edit_providers), {"staff": True}, name="staff_book_edit_providers"),
    path("book/details/", _front(b.book_details), {"staff": True}, name="staff_book_details"),
    path("book/review/", _front(b.book_review), {"staff": True}, name="staff_book_review"),
]
