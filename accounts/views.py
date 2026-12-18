from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import LoginView, LogoutView, PasswordChangeView
from django.core.cache import cache
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy

from audit.utils import client_ip, log
from .decorators import role_required
from .forms import StaffCreateForm, StaffEditForm, StaffLoginForm, StaffPasswordChangeForm
from .models import User


class StaffLoginView(LoginView):
    """Login with a lock-out after repeated wrong passwords (per IP + username)."""
    template_name = "accounts/login.html"
    authentication_form = StaffLoginForm
    redirect_authenticated_user = False

    def _key(self):
        return f"login:{client_ip(self.request)}:{self.request.POST.get('username', '').lower()}"

    def post(self, request, *args, **kwargs):
        if cache.get(self._key(), 0) >= settings.LOGIN_MAX_FAILURES:
            form = self.get_form()
            form.add_error(None, "Too many failed attempts. Please wait 15 minutes and try again.")
            return self.render_to_response(self.get_context_data(form=form))
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        cache.add(self._key(), 0, timeout=settings.LOGIN_LOCK_SECONDS)
        try:
            cache.incr(self._key())
        except ValueError:
            cache.set(self._key(), 1, timeout=settings.LOGIN_LOCK_SECONDS)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(self._key())
        response = super().form_valid(form)
        self.request.session.cycle_key()
        self.request.session.set_expiry(0)
        return response


class StaffLogoutView(LogoutView):
    pass


class StaffPasswordChangeView(PasswordChangeView):
    template_name = "accounts/password_change.html"
    form_class = StaffPasswordChangeForm
    success_url = reverse_lazy("staff_dashboard")

    def form_valid(self, form):
        log(self.request, "password_changed", self.request.user.username)
        messages.success(self.request, "Your password was changed.")
        return super().form_valid(form)


@role_required(User.ADMIN)
def staff_list(request):
    return render(request, "accounts/staff_list.html", {"staff": User.objects.order_by("role", "username")})


@role_required(User.ADMIN)
def staff_create(request):
    form = StaffCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        log(request, "staff_created", user.username, f"role={user.role}")
        messages.success(request, f"Account '{user.username}' created.")
        if user.role == User.PROVIDER:
            messages.info(request, "Now create this provider's profile (specialty and services).")
            return redirect("providers_create")
        return redirect("accounts:staff_list")
    return render(request, "accounts/staff_form.html", {"form": form, "title": "Add Staff Account"})


@role_required(User.ADMIN)
def staff_edit(request, pk):
    user = get_object_or_404(User, pk=pk)
    form = StaffEditForm(request.POST or None, instance=user)
    if request.method == "POST" and form.is_valid():
        if user == request.user and (not form.cleaned_data["is_active"] or form.cleaned_data["role"] != User.ADMIN):
            messages.error(request, "You cannot deactivate yourself or remove your own admin role.")
        else:
            form.save()
            log(request, "staff_updated", user.username, f"role={user.role}, active={user.is_active}")
            messages.success(request, "Account updated.")
            return redirect("accounts:staff_list")
    return render(request, "accounts/staff_form.html", {"form": form, "title": f"Edit {user.username}"})
