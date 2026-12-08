from django.urls import path

from . import views

urlpatterns = [
    path("book/", views.book_service, name="book_service"),
    path("book/doctor/", views.book_doctor, name="book_doctor"),
    path("book/schedule/", views.book_schedule, name="book_schedule"),
    path("book/schedule/slots/", views.book_slots, name="book_slots"),
    path("book/details/", views.book_details, name="book_details"),
    path("book/review/", views.book_review, name="book_review"),
    path("book/done/<str:reference>/", views.book_success, name="book_success"),
    path("status/", views.status_check, name="status_check"),
    path("status/cancel/", views.status_cancel, name="status_cancel"),
]
