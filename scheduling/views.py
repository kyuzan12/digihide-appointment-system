"""Public (patient) side: booking wizard, edit pop-ups, success page, and status check. No patient accounts."""
import json
from datetime import date, datetime

from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.views.decorators.cache import never_cache

from audit.utils import client_ip, log
from core.ratelimit import too_many
from . import services as svc
from .forms import FindReferenceForm, PatientDetailsForm, StatusCheckForm
from django.db.models import Q

from .models import (Appointment, ChangeRequest, Provider, Service, ServiceCategory, normalize_phone, patients_with_number)

STEPS = ["service", "doctor", "schedule", "details", "review"]


def _key(staff):
    return "booking_staff" if staff else "booking_public"


def _url(staff, step, **kw):
    return reverse(("staff_book_" if staff else "book_") + step, kwargs=kw or None)


def _ctx(request, staff, step, **extra):
    urls = {s: _url(staff, s) for s in STEPS}
    service = _load_service(request, staff)
    no_doctor = bool(service and not service.requires_doctor)
    previous = {"service": reverse("staff_dashboard") if staff else reverse("home"), "doctor": urls["service"],
                "schedule": urls["service"] if no_doctor else urls["doctor"], "details": urls["schedule"], "review": urls["details"]}
    return {"staff_mode": staff, "step": step, "step_no": STEPS.index(step) + 1 if step in STEPS else 0, "no_doctor": no_doctor,
            "step_display": (STEPS.index(step) if no_doctor and STEPS.index(step) >= 2 else STEPS.index(step) + 1) if step in STEPS else 0,
            "base_template": "base_staff.html" if staff else "base.html", "urls": urls, "back_url": previous.get(step), **extra}


def _state(request, staff):
    return request.session.get(_key(staff), {})


def _save(request, staff, **values):
    data = _state(request, staff)
    data.update(values)
    request.session[_key(staff)] = data
    request.session.modified = True


def _clear(request, staff, *keys):
    data = _state(request, staff)
    for k in keys:
        data.pop(k, None)
    request.session[_key(staff)] = data
    request.session.modified = True


def _load_service(request, staff):
    sid = _state(request, staff).get("service_id")
    return Service.objects.filter(pk=sid, is_active=True).select_related("category").first() if sid else None


def _load_provider(request, staff):
    pid = _state(request, staff).get("provider_id")
    return Provider.objects.filter(pk=pid, is_active=True).select_related("user").first() if pid else None


def _details_state(form):
    data = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in form.cleaned_data.items()}
    data["privacy_consent_at"] = timezone.now().isoformat()
    return data


def _parse_start(value):
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return timezone.make_aware(dt) if timezone.is_naive(dt) else timezone.localtime(dt)


def _slot_context(service, provider, day, staff, selected=None, error=None):
    morning, afternoon = svc.group_slots(svc.available_slots(service, day, provider, staff=staff)) if day else ([], [])
    return {"morning": morning, "afternoon": afternoon, "day": day, "selected": selected, "error": error}


def _dates_context(service, provider, staff, exclude=None):
    """Dates the calendar may offer: only days that have a free slot for this choice."""
    dates = svc.available_dates(service, provider, staff=staff, exclude_appointment=exclude)
    return {"enabled_json": json.dumps(dates), "no_dates": not dates}


def _hx_redirect(url):
    resp = HttpResponse(status=200)
    resp["HX-Redirect"] = url
    return resp


# ---- steps --------------------------------------------------------------------------
def book_service(request, staff=False):
    st = _state(request, staff)
    if request.method == "POST":
        service = Service.objects.filter(pk=request.POST.get("service"), is_active=True,
                                         category__is_active=True).first()
        if service:
            if st.get("service_id") != service.pk:       # only reset later choices if the service really changed
                _clear(request, staff, "provider_id", "any_provider", "start")
            _save(request, staff, service_id=service.pk)
            return redirect(_url(staff, "doctor"))
        messages.error(request, "Please choose a service.")
    cats = ServiceCategory.objects.filter(is_active=True).prefetch_related("services")
    cats = [(c, [s for s in c.services.all() if s.is_active]) for c in cats]
    return render(request, "booking/service.html", _ctx(request, staff, "service",
                  categories=[(c, s) for c, s in cats if s], selected=st.get("service_id")))


def book_doctor(request, staff=False):
    service = _load_service(request, staff)
    if not service:
        return redirect(_url(staff, "service"))
    st = _state(request, staff)
    if not service.requires_doctor:                 # nothing to choose: go straight to the date and time
        _clear(request, staff, "provider_id")
        _save(request, staff, any_provider=False)
        return redirect(_url(staff, "schedule"))
    providers = svc.eligible_providers(service)
    if request.method == "POST":
        choice = request.POST.get("provider")
        new_id = None
        if choice == "any":
            ok = True
        else:
            p = providers.filter(pk=choice).first() if (choice or "").isdigit() else None
            ok, new_id = bool(p), (p.pk if p else None)
        if ok:
            if (new_id, choice == "any") != (st.get("provider_id"), bool(st.get("any_provider"))):
                _clear(request, staff, "start")
            _save(request, staff, provider_id=new_id, any_provider=(choice == "any"))
            return redirect(_url(staff, "schedule"))
        messages.error(request, "Please choose a doctor.")
    current = "any" if st.get("any_provider") else st.get("provider_id")
    return render(request, "booking/doctor.html", _ctx(request, staff, "doctor", service=service,
                  providers=providers, current=current))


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
        if start and start in svc.available_slots(service, start.date(), provider, staff=staff):
            _save(request, staff, start=start.isoformat())
            return redirect(_url(staff, "details"))
        messages.error(request, "Please choose a date and an available time.")
    earliest, last_day = svc.bookable_window(staff)
    current = _parse_start(st.get("start"))
    day = timezone.localtime(current).date() if current else None
    return render(request, "booking/schedule.html", _ctx(
        request, staff, "schedule", service=service, provider=provider,
        min_date=earliest.date().isoformat(), max_date=last_day.isoformat(), slots_url=_url(staff, "slots"),
        initial_date=day.isoformat() if day else "", **_dates_context(service, provider, staff),
        **_slot_context(service, provider, day, staff, selected=current)))


def book_slots(request, staff=False):
    """HTMX partial: free time slots (morning / afternoon) for the chosen date."""
    service = _load_service(request, staff)
    if not service:
        raise Http404
    try:
        day = date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        return render(request, "booking/_slots.html", _slot_context(service, None, None, staff, error="Choose a date."))
    return render(request, "booking/_slots.html", _slot_context(service, _load_provider(request, staff), day, staff))


def book_details(request, staff=False):
    service = _load_service(request, staff)
    st = _state(request, staff)
    if not service or not st.get("start"):
        return redirect(_url(staff, "schedule" if service else "service"))
    form = PatientDetailsForm(request.POST if request.method == "POST" else None, initial=st.get("details"), staff=staff)
    if request.method == "POST" and form.is_valid():
        _save(request, staff, details=_details_state(form))
        return redirect(_url(staff, "review"))
    return render(request, "booking/details.html", _ctx(request, staff, "details", form=form, service=service))


def book_review(request, staff=False):
    service = _load_service(request, staff)
    st = _state(request, staff)
    if not service:
        return redirect(_url(staff, "service"))
    if "any_provider" not in st:
        return redirect(_url(staff, "doctor"))
    if not st.get("start"):
        return redirect(_url(staff, "schedule"))
    d = dict(st.get("details") or {})
    if (not d.get("privacy_consent_at") or
            d.get("patient_group") not in (Appointment.PatientGroup.PWUD, Appointment.PatientGroup.NON_PWUD)):
        return redirect(_url(staff, "details"))
    provider = _load_provider(request, staff)
    start = _parse_start(st["start"])
    d["birth_date"] = date.fromisoformat(d["birth_date"])
    if request.method == "POST":
        patient_data = {k: d[k] for k in ("first_name", "middle_name", "last_name", "contact_number",
                                           "email", "sex", "birth_date", "address")}
        try:
            appt = svc.book_appointment(service=service, provider=provider, start=start, patient_data=patient_data,
                                        purpose=d["purpose"], notes=d.get("notes", ""),
                                        patient_group=d["patient_group"],
                                        privacy_consent_at=datetime.fromisoformat(d["privacy_consent_at"]),
                                        user=request.user if staff else None)
        except svc.SlotTaken:
            messages.error(request, "Sorry, that time was just taken. Please choose another time.")
            _clear(request, staff, "start")
            return redirect(_url(staff, "schedule"))
        except svc.ContactInUse as e:
            messages.error(request, str(e))
            return redirect(_url(staff, "details"))
        request.session.pop(_key(staff), None)
        if staff:
            log(request, "appointment_booked_by_staff", appt.reference)
            messages.success(request, f"Appointment {appt.reference} booked and approved.")
            return redirect("staff_appointment_detail", pk=appt.pk)
        request.session["last_reference"] = appt.reference
        return redirect("book_success", reference=appt.reference)
    return render(request, "booking/review.html", _ctx(
        request, staff, "review", service=service, provider=provider, start=start, d=d,
        patient_group_label=Appointment.PatientGroup(d["patient_group"]).label,
        edit_urls={p: _url(staff, "edit", part=p) for p in ("service", "schedule", "details")}))


# ---- edit pop-ups on the review page (no need to redo earlier steps) -----------------
def book_edit(request, part, staff=False):
    """HTMX modal content. GET shows the form; a valid POST saves it and reloads the review page."""
    if part not in ("service", "schedule", "details"):
        raise Http404
    service, st = _load_service(request, staff), _state(request, staff)
    if not service or "any_provider" not in st:
        return HttpResponse(status=409)
    provider = _load_provider(request, staff)
    review = _url(staff, "review")
    ctx = {"part": part, "post_url": _url(staff, "edit", part=part)}

    if part == "service":
        cats = [(c, [s for s in c.services.all() if s.is_active]) for c in
                ServiceCategory.objects.filter(is_active=True).prefetch_related("services")]
        ctx.update(categories=[(c, s) for c, s in cats if s], service=service,
                   providers=svc.eligible_providers(service), current="any" if st.get("any_provider") else st.get("provider_id"),
                   providers_url=_url(staff, "edit_providers"))
        if request.method == "POST":
            new_service = Service.objects.filter(pk=request.POST.get("service"), is_active=True).first()
            choice = request.POST.get("provider")
            providers = svc.eligible_providers(new_service) if new_service else Provider.objects.none()
            new_provider = providers.filter(pk=choice).first() if (choice or "").isdigit() else None
            if new_service and (not new_service.requires_doctor or choice == "any" or new_provider):
                _save(request, staff, service_id=new_service.pk, provider_id=new_provider.pk if new_provider else None,
                      any_provider=(choice == "any" and new_service.requires_doctor))
                start = _parse_start(st.get("start"))
                if start and start not in svc.available_slots(new_service, start.date(), new_provider, staff=staff):
                    _clear(request, staff, "start")
                    messages.info(request, "Your service or doctor changed, so please pick a new date and time.")
                return _hx_redirect(review)
            ctx["error"] = "Please choose a service and a doctor."
    elif part == "schedule":
        current = _parse_start(st.get("start"))
        day = timezone.localtime(current).date() if current else None
        earliest, last_day = svc.bookable_window(staff)
        ctx.update(service=service, provider=provider, min_date=earliest.date().isoformat(), max_date=last_day.isoformat(),
                   slots_url=_url(staff, "slots"), initial_date=day.isoformat() if day else "",
                   **_dates_context(service, provider, staff), **_slot_context(service, provider, day, staff, selected=current))
        if request.method == "POST":
            start = _parse_start(request.POST.get("start"))
            if start and start in svc.available_slots(service, start.date(), provider, staff=staff):
                _save(request, staff, start=start.isoformat())
                return _hx_redirect(review)
            ctx["error"] = "Please choose a date and an available time."
    else:
        form = PatientDetailsForm(request.POST if request.method == "POST" else None, initial=st.get("details"), staff=staff)
        if request.method == "POST" and form.is_valid():
            _save(request, staff, details=_details_state(form))
            return _hx_redirect(review)
        ctx["form"] = form
    return render(request, f"booking/_edit_{part}.html", ctx)


def book_edit_providers(request, staff=False):
    """HTMX: doctor dropdown for the service chosen in the edit pop-up."""
    service = Service.objects.filter(pk=request.GET.get("service"), is_active=True).first()
    if not service:
        raise Http404
    return render(request, "booking/_provider_select.html", {"providers": svc.eligible_providers(service),
                  "current": request.GET.get("current"), "no_doctor": not service.requires_doctor})


@never_cache
def book_success(request, reference):
    # Only the booking session can see this confirmation page.
    if request.session.get("last_reference") != reference:
        raise Http404
    appt = get_object_or_404(Appointment.objects.select_related("patient", "service", "provider__user"), reference=reference)
    return render(request, "booking/success.html", {"appt": appt})


# ---- status check -------------------------------------------------------------------
def _status_appt(request):
    appointment_id = request.session.get("status_appointment_id")
    ref = request.POST.get("appointment") if request.method == "POST" else request.GET.get("appointment")
    if not appointment_id or not ref:
        return None
    return Appointment.objects.select_related("patient", "service", "provider__user").filter(
        pk=appointment_id, reference=ref,
    ).first()


def _status_page(request, form, appt, **extra):
    ctx = {"form": form, "appt": appt, "back_url": reverse("home"), **extra}
    if appt:
        requests = appt.requests.filter(requested_by=None)
        open_reschedule = requests.filter(status=ChangeRequest.OPEN, kind=ChangeRequest.RESCHEDULE).exists()
        ctx.update(my_requests=list(requests[:5]), open_reschedule=open_reschedule)
        if appt.is_active and not open_reschedule:
            earliest, last_day = svc.bookable_window()
            ctx.update(min_date=earliest.date().isoformat(), max_date=last_day.isoformat(),
                       slots_url=f"{reverse('status_slots')}?appointment={appt.reference}",
                       **_dates_context(appt.service, appt.provider, False, exclude=appt))
    response = render(request, "booking/status.html", ctx)
    add_never_cache_headers(response)
    return response


def status_check(request):
    """Show the status by reference and open full details in an authorized session."""
    form = StatusCheckForm(request.POST if request.method == "POST" else None)
    appt = None
    public_status = None
    if request.method == "POST":
        request.session.pop("status_appointment_id", None)
        if too_many("status:" + (client_ip(request) or "?"), settings.STATUS_CHECK_MAX_ATTEMPTS,
                    settings.STATUS_CHECK_WINDOW_SECONDS):
            messages.error(request, "Too many attempts. Please wait a few minutes and try again.")
        elif form.is_valid():
            code = form.cleaned_data["reference"]
            appointments = Appointment.objects.select_related("patient", "service", "provider__user")
            record = appointments.filter(reference=code).first()
            if record:
                if code == request.session.get("last_reference") or code in request.session.get("verified_refs", []):
                    appt = record
                else:
                    public_status = {"reference": record.reference, "status": record.status,
                                     "label": record.get_status_display()}
            else:
                # Continue to accept the private codes issued on older slips.
                compact = code.replace("-", "")
                token = compact[-26:]
                candidate = appointments.filter(public_reference=token).first() if len(token) == 26 else None
                if candidate:
                    prefix = candidate.reference.rsplit("-", 1)[0]
                    if compact == token or code == f"{prefix}-{token}":
                        appt = candidate
            if appt:
                request.session["status_appointment_id"] = appt.pk
            elif not public_status:
                messages.error(request, "No appointment found. Check your reference code or choose Find My Reference Code to recover it.")
    return _status_page(request, form, appt, public_status=public_status)


def status_view(request, reference):
    """Open a result from the reference recovery page in the same session."""
    if reference not in request.session.get("verified_refs", []):
        return redirect("status_check")
    appt = get_object_or_404(
        Appointment.objects.select_related("patient", "service", "provider__user"), reference=reference,
    )
    request.session["status_appointment_id"] = appt.pk
    return _status_page(request, StatusCheckForm(), appt, back_url=reverse("find_reference"))


def status_slots(request):
    """HTMX: free times for the patient's own appointment (used by the reschedule request form)."""
    appt = _status_appt(request)
    if not appt or not appt.is_active:
        raise Http404
    try:
        day = date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        return render(request, "booking/_slots.html", _slot_context(appt.service, None, None, False, error="Choose a date."))
    slots = svc.slots_for(appt.service, day, appt.provider, exclude_appointment=appt)
    morning, afternoon = svc.group_slots(slot for slot in slots if slot != appt.start)
    return render(request, "booking/_slots.html", {"day": day, "morning": morning, "afternoon": afternoon})


def status_cancel(request):
    appt = _status_appt(request) if request.method == "POST" else None
    if not appt:
        return redirect("status_check")
    try:
        svc.change_status(appt, Appointment.CANCELLED, user=None, note=request.POST.get("reason", "").strip(), by_label="Patient")
        messages.success(request, "Your appointment was cancelled.")
    except (svc.NotAllowed, svc.SlotTaken) as e:
        messages.error(request, str(e))
    return _status_page(request, StatusCheckForm(), _status_appt(request))


def status_request_change(request):
    """Patient picks a new date and time on a form. The Front Desk then approves with one click or declines."""
    appt = _status_appt(request) if request.method == "POST" else None
    if not appt:
        return redirect("status_check")
    start = _parse_start(request.POST.get("start"))
    try:
        if not start or start == appt.start or start not in svc.slots_for(appt.service, start.date(), appt.provider, exclude_appointment=appt):
            raise svc.NotAllowed("Please choose a date and one of the available times.")
        svc.create_request(appt, ChangeRequest.RESCHEDULE, request.POST.get("reason", ""), user=None, requested_start=start)
        messages.success(request, "Request sent. You will see the decision on this page. Check again later with your reference code.")
    except svc.NotAllowed as e:
        messages.error(request, str(e))
    return _status_page(request, StatusCheckForm(), appt)


@never_cache
def find_reference(request):
    """Forgot the reference code? Find it again with name, date of birth and contact number."""
    form = FindReferenceForm(request.POST or None)
    results = None
    if request.method == "POST":
        request.session.pop("verified_refs", None)
        if too_many("find:" + (client_ip(request) or "?"), 8, settings.STATUS_CHECK_WINDOW_SECONDS):
            messages.error(request, "Too many attempts. Please wait a few minutes and try again.")
        elif form.is_valid():
            d = form.cleaned_data
            patients = patients_with_number(normalize_phone(d["contact_number"])).filter(
                first_name__iexact=d["first_name"].strip(), last_name__iexact=d["last_name"].strip(), birth_date=d["birth_date"])
            results = list(Appointment.objects.filter(patient__in=patients).select_related("service", "provider__user")
                           .order_by("-start")[:10])
            request.session["verified_refs"] = [a.reference for a in results]
            if results:
                log(request, "reference_lookup", f"patient #{results[0].patient_id}")
    return render(request, "booking/find_reference.html", {"form": form, "results": results})
