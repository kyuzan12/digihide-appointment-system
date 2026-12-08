"""Public (patient) side: booking wizard, success page, and status check. No patient accounts."""
from datetime import date, datetime

from django.conf import settings
from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from audit.utils import client_ip
from core.ratelimit import too_many
from . import services as svc
from .forms import PatientDetailsForm, StatusCheckForm
from .models import Appointment, Provider, Service, ServiceCategory, normalize_phone

STEPS = ["service", "doctor", "schedule", "details", "review"]


def _key(staff):
    return "booking_staff" if staff else "booking_public"


def _url(staff, step, **kw):
    return reverse(("staff_book_" if staff else "book_") + step, kwargs=kw or None)


def _ctx(request, staff, step, **extra):
    return {"staff_mode": staff, "step": step, "step_no": STEPS.index(step) + 1 if step in STEPS else 0,
            "base_template": "base_staff.html" if staff else "base.html",
            "urls": {s: _url(staff, s) for s in STEPS}, **extra}


def _state(request, staff):
    return request.session.get(_key(staff), {})


def _save(request, staff, **values):
    data = _state(request, staff)
    data.update(values)
    request.session[_key(staff)] = data
    request.session.modified = True


def _load_service(request, staff):
    sid = _state(request, staff).get("service_id")
    return Service.objects.filter(pk=sid, is_active=True).select_related("category").first() if sid else None


def _load_provider(request, staff):
    pid = _state(request, staff).get("provider_id")
    return Provider.objects.filter(pk=pid, is_active=True).select_related("user").first() if pid else None


def _parse_start(value):
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return timezone.make_aware(dt) if timezone.is_naive(dt) else dt


# ---- steps --------------------------------------------------------------------------
def book_service(request, staff=False):
    if request.method == "POST":
        service = Service.objects.filter(pk=request.POST.get("service"), is_active=True,
                                         category__is_active=True).first()
        if service:
            _save(request, staff, service_id=service.pk, provider_id=None, start=None)
            return redirect(_url(staff, "doctor"))
        messages.error(request, "Please choose a service.")
    cats = ServiceCategory.objects.filter(is_active=True).prefetch_related("services")
    cats = [(c, [s for s in c.services.all() if s.is_active]) for c in cats]
    return render(request, "booking/service.html", _ctx(request, staff, "service",
                  categories=[(c, s) for c, s in cats if s], selected=_state(request, staff).get("service_id")))


def book_doctor(request, staff=False):
    service = _load_service(request, staff)
    if not service:
        return redirect(_url(staff, "service"))
    providers = svc.eligible_providers(service)
    if request.method == "POST":
        choice = request.POST.get("provider")
        if choice == "any":
            _save(request, staff, provider_id=None, start=None, any_provider=True)
            return redirect(_url(staff, "schedule"))
        p = providers.filter(pk=choice).first() if (choice or "").isdigit() else None
        if p:
            _save(request, staff, provider_id=p.pk, start=None, any_provider=False)
            return redirect(_url(staff, "schedule"))
        messages.error(request, "Please choose a doctor.")
    return render(request, "booking/doctor.html", _ctx(request, staff, "doctor", service=service, providers=providers))


def book_schedule(request, staff=False):
    service = _load_service(request, staff)
    if not service:
        return redirect(_url(staff, "service"))
    st = _state(request, staff)
    if "any_provider" not in st:
        return redirect(_url(staff, "doctor"))
    provider = _load_provider(request, staff)
    if request.method == "POST":
        start = _parse_start(request.POST.get("start"))
        valid = start and start in svc.available_slots(service, start.date(), provider, staff=staff)
        if valid:
            _save(request, staff, start=start.isoformat())
            return redirect(_url(staff, "details"))
        messages.error(request, "Please choose an available time.")
    earliest, last_day = svc.bookable_window(staff)
    return render(request, "booking/schedule.html", _ctx(
        request, staff, "schedule", service=service, provider=provider,
        min_date=earliest.date().isoformat(), max_date=last_day.isoformat(),
        slots_url=_url(staff, "slots")))


def book_slots(request, staff=False):
    """HTMX partial: free time slots for the chosen date."""
    service = _load_service(request, staff)
    if not service:
        raise Http404
    try:
        day = date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        return render(request, "booking/_slots.html", {"slots": [], "error": "Choose a date."})
    slots = svc.available_slots(service, day, _load_provider(request, staff), staff=staff)
    return render(request, "booking/_slots.html", {"slots": slots, "day": day})


def book_details(request, staff=False):
    service = _load_service(request, staff)
    st = _state(request, staff)
    if not service or not st.get("start"):
        return redirect(_url(staff, "schedule" if service else "service"))
    initial = st.get("details")
    form = PatientDetailsForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        d = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in form.cleaned_data.items()}
        _save(request, staff, details=d)
        return redirect(_url(staff, "review"))
    return render(request, "booking/details.html", _ctx(request, staff, "details", form=form, service=service))


def book_review(request, staff=False):
    service = _load_service(request, staff)
    st = _state(request, staff)
    if not service or not st.get("start") or not st.get("details"):
        return redirect(_url(staff, "details" if service and st.get("start") else "service"))
    provider = _load_provider(request, staff)
    start = _parse_start(st["start"])
    d = dict(st["details"])
    d["birth_date"] = date.fromisoformat(d["birth_date"])
    if request.method == "POST":
        patient_data = {k: d[k] for k in ("first_name", "middle_name", "last_name", "contact_number",
                                           "email", "sex", "birth_date", "address")}
        try:
            appt = svc.book_appointment(service=service, provider=provider, start=start, patient_data=patient_data,
                                        purpose=d["purpose"], notes=d.get("notes", ""),
                                        user=request.user if staff else None)
        except svc.SlotTaken:
            messages.error(request, "Sorry, that time was just taken. Please choose another time.")
            return redirect(_url(staff, "schedule"))
        request.session.pop(_key(staff), None)
        if staff:
            from audit.utils import log
            log(request, "appointment_booked_by_staff", appt.reference)
            messages.success(request, f"Appointment {appt.reference} booked and approved.")
            return redirect("staff_appointment_detail", pk=appt.pk)
        request.session["last_reference"] = appt.reference
        return redirect("book_success", reference=appt.reference)
    return render(request, "booking/review.html", _ctx(
        request, staff, "review", service=service, provider=provider, start=start, d=d))


def book_success(request, reference):
    # Only the browser that just booked can see this page (reference codes are not enumerable).
    if request.session.get("last_reference") != reference:
        raise Http404
    appt = get_object_or_404(Appointment.objects.select_related("patient", "service", "provider__user"), reference=reference)
    return render(request, "booking/success.html", {"appt": appt})


# ---- status check -------------------------------------------------------------------
def status_check(request):
    form = StatusCheckForm(request.POST or None)
    appt = None
    if request.method == "POST":
        if too_many("status:" + (client_ip(request) or "?"), settings.STATUS_CHECK_MAX_ATTEMPTS,
                    settings.STATUS_CHECK_WINDOW_SECONDS):
            messages.error(request, "Too many attempts. Please wait a few minutes and try again.")
        elif form.is_valid():
            appt = (Appointment.objects.select_related("patient", "service", "provider__user")
                    .filter(reference=form.cleaned_data["reference"].strip().upper(),
                            patient__contact_normalized=normalize_phone(form.cleaned_data["contact_number"])).first())
            if appt:
                request.session["status_reference"] = appt.reference
            else:
                messages.error(request, "No appointment found. Check the reference code and contact number.")
    return render(request, "booking/status.html", {"form": form, "appt": appt})


def status_cancel(request):
    ref = request.session.get("status_reference")
    appt = get_object_or_404(Appointment, reference=ref) if (request.method == "POST" and ref) else None
    if not appt:
        return redirect("status_check")
    reason = request.POST.get("reason", "").strip()
    try:
        svc.change_status(appt, Appointment.CANCELLED, user=None, note=reason or "", by_label="Patient")
        messages.success(request, "Your appointment was cancelled.")
    except (svc.NotAllowed, svc.SlotTaken) as e:
        messages.error(request, str(e))
    return render(request, "booking/status.html", {"form": StatusCheckForm(), "appt": Appointment.objects.select_related(
        "patient", "service", "provider__user").get(pk=appt.pk)})
