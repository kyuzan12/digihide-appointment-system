from django.urls import path

from . import views

urlpatterns = [
    path("help/", views.help_page, name="help"),
    path("help/sent/", views.help_sent, name="help_sent"),
    path("help/message/", views.help_thread, name="help_thread"),
]
