from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path("django-admin/", admin.site.urls),   # Django's built-in admin (developer use only)
    path("accounts/", include("accounts.urls")),
    path("staff/", include("scheduling.staff_urls")),
    path("staff/helpline/", include("inquiries.staff_urls")),
    path("staff/system/", include("scheduling.admin_urls")),
    path("", include("scheduling.urls")),
    path("", include("inquiries.urls")),
    path("", include("core.urls")),
]
