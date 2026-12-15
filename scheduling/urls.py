from django.urls import path

from . import views

urlpatterns = [
    path("book/", views.book_service, name="book_service"),
    path("book/doctor/", views.book_doctor, name="book_doctor"),
    path("book/schedule/", views.book_schedule, name="book_schedule"),
    path("book/schedule/slots/", views.book_slots, name="book_slots"),
    path("book/edit/<str:part>/", views.book_edit, name="book_edit"),
    path("book/edit-providers/", views.book_edit_providers, name="book_edit_providers"),
    path("book/details/", views.book_details, name="book_details"),
    path("book/review/", views.book_review, name="book_review"),
    path("book/done/<str:reference>/", views.book_success, name="book_success"),
    path("status/", views.status_check, name="status_check"),
    path("status/find/", views.find_reference, name="find_reference"),
    path("status/view/<str:reference>/", views.status_view, name="status_view"),
    path("status/slots/", views.status_slots, name="status_slots"),
    path("status/verify/", views.status_verify, name="status_verify"),
    path("status/request-change/", views.status_request_change, name="status_request_change"),
    path("status/cancel/", views.status_cancel, name="status_cancel"),
]
