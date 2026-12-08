from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models


class AppUserManager(UserManager):
    def create_superuser(self, username, email=None, password=None, **extra):
        extra.setdefault("role", User.ADMIN)
        return super().create_superuser(username, email, password, **extra)


class User(AbstractUser):
    """Staff account. Patients never log in, so they are not users."""
    ADMIN = "admin"
    FRONT_DESK = "front_desk"
    PROVIDER = "provider"
    ROLE_CHOICES = [
        (ADMIN, "System Admin"),
        (FRONT_DESK, "Front Desk / Nurse Staff"),
        (PROVIDER, "Provider"),
    ]
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=FRONT_DESK)

    objects = AppUserManager()

    @property
    def is_admin_role(self):
        return self.role == self.ADMIN

    @property
    def is_front_desk(self):
        return self.role == self.FRONT_DESK

    @property
    def is_provider_role(self):
        return self.role == self.PROVIDER

    @property
    def is_head_doctor(self):
        profile = getattr(self, "provider_profile", None)
        return bool(profile and profile.is_head)

    @property
    def can_view_reports(self):
        return self.role in (self.FRONT_DESK, self.ADMIN) or self.is_head_doctor

    @property
    def display_name(self):
        return self.get_full_name() or self.username
