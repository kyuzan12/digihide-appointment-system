"""System Admin area: services, providers, FAQ, audit trail (Admin manages the system, not patients)."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.views.generic import CreateView, ListView, UpdateView

from accounts.decorators import RoleRequiredMixin, role_required
from accounts.models import User
from audit.models import AuditLog
from audit.utils import log
from inquiries.forms import FAQForm
from inquiries.models import FAQ
from .forms import CategoryForm, ProviderForm, PurposeForm, ServiceForm
from core.text import title_case
from .models import AppointmentPurpose, Provider, Service, ServiceCategory


class AdminOnly(RoleRequiredMixin):
    allowed_roles = (User.ADMIN,)


def _make(mdl, form, name, label, columns, order_by=None, plural=None):
    """Build list/create/edit views for a simple admin-managed model."""
    base = f"{name}"

    class L(AdminOnly, ListView):
        template_name = "sysadmin/list.html"
        def get_queryset(self):
            qs = mdl.objects.all()
            return qs.order_by(*order_by) if order_by else qs
        def get_context_data(self, **kw):
            c = super().get_context_data(**kw)
            def val(o, attr):
                v = getattr(o, attr)
                return ("Yes" if v else "No") if isinstance(v, bool) else v
            c.update(label=label, plural=plural or f"{label}s", headers=[title_case(h) for _, h in columns], new_url=f"{base}_create", edit_url=f"{base}_edit",
                     rows=[(o, [val(o, a) for a, _ in columns]) for o in c["object_list"]])
            return c

    class _Save:
        template_name = "sysadmin/form.html"
        form_class = form
        success_url = reverse_lazy(f"{base}_list")
        def form_valid(self, f):
            resp = super().form_valid(f)
            log(self.request, f"{base}_saved", str(self.object))
            messages.success(self.request, f"{label} saved.")
            return resp
        def get_context_data(self, **kw):
            c = super().get_context_data(**kw)
            c["title"] = title_case(("Edit " if getattr(self, "object", None) else "Add ") + label)
            c["back_url"] = f"{base}_list"
            return c

    class C(AdminOnly, _Save, CreateView):
        model = mdl
    class U(AdminOnly, _Save, UpdateView):
        model = mdl
    return L.as_view(), C.as_view(), U.as_view()


cat_l, cat_c, cat_u = _make(ServiceCategory, CategoryForm, "categories", "Service Category",
                            [("name", "Name"), ("description", "Description"), ("order", "Order"), ("is_active", "Active")],
                            plural="Service Categories")
svc_l, svc_c, svc_u = _make(Service, ServiceForm, "services", "Service",
                            [("name", "Name"), ("category", "Category"), ("code", "Serial no."), ("requires_doctor", "Needs doctor"), ("daily_limit", "Daily limit"), ("is_active", "Active")])
pur_l, pur_c, pur_u = _make(AppointmentPurpose, PurposeForm, "purposes", "Appointment Purpose",
                            [("name", "Purpose"), ("order", "Order"), ("is_active", "Active")])
prov_l, prov_c, prov_u = _make(Provider, ProviderForm, "providers", "Provider",
                               [("name", "Provider"), ("service_names", "Services"), ("schedule_summary", "Schedule"), ("is_head", "Head Doctor"),
                                ("is_active", "Active")])
faq_l, faq_c, faq_u = _make(FAQ, FAQForm, "faqs", "FAQ Item",
                            [("question", "Question"), ("order", "Order"), ("is_active", "Active")])


@role_required(User.ADMIN)
def overview(request):
    """One page that answers: which services need a doctor, and which doctor offers which service."""
    services = Service.objects.filter(is_active=True, category__is_active=True).select_related("category").prefetch_related("providers__user")
    doctors = Provider.objects.filter(is_active=True).select_related("user").prefetch_related("services", "hours")
    return render(request, "sysadmin/overview.html", {
        "services": [(s, [p for p in s.providers.all() if p.is_active]) for s in services], "doctors": doctors})


@role_required(User.ADMIN)
def audit_trail(request):
    qs = AuditLog.objects.all()
    user, action, day = request.GET.get("user", "").strip(), request.GET.get("action", "").strip(), request.GET.get("date", "")
    if user:
        qs = qs.filter(username__icontains=user)
    if action:
        qs = qs.filter(action__icontains=action)
    if day:
        qs = qs.filter(created_at__date=day) if len(day) == 10 else qs
    params = request.GET.copy(); params.pop("page", None)
    return render(request, "sysadmin/audit.html", {"page": Paginator(qs, 25).get_page(request.GET.get("page")),
                  "user_q": user, "action_q": action, "day": day, "querystring": params.urlencode()})
