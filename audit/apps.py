from django.apps import AppConfig


class AuditConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "audit"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
        from .utils import log

        user_logged_in.connect(lambda sender, request, user, **kw: log(request, "login", user.username, user=user),
                               weak=False, dispatch_uid="audit_login")
        user_logged_out.connect(lambda sender, request, user, **kw: log(request, "logout", getattr(user, "username", ""), user=user),
                                weak=False, dispatch_uid="audit_logout")
        user_login_failed.connect(lambda sender, credentials, request=None, **kw: log(request, "login_failed", credentials.get("username", "")),
                                  weak=False, dispatch_uid="audit_login_failed")
