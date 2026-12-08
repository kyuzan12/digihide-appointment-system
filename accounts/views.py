from django.contrib.auth.views import LoginView, LogoutView
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from audit.utils import log
from .decorators import role_required
from .forms import StaffCreateForm, StaffEditForm, StaffLoginForm
from .models import User


class StaffLoginView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = StaffLoginForm
    redirect_authenticated_user = True


class StaffLogoutView(LogoutView):
    pass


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
    return render(request, "accounts/staff_form.html", {"form": form, "title": "Add staff account"})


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
