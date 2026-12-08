from django.urls import path

from . import views

urlpatterns = [
    path("", views.helpline, name="staff_helpline"),
    path("<int:pk>/", views.helpline, name="staff_helpline_detail"),
]
