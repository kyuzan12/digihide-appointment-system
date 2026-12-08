"""Staff side: dashboard, appointments, calendar, availability, patient records."""
import calendar as pycal
import csv
from collections import Counter
from datetime import date, datetime, timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from accounts.decorators import role_required
from accounts.models import User
from audit.utils import log
from . import services as svc
from .forms import PatientEditForm, TimeOffForm, WorkingHoursForm
from .models import Appointment, AppointmentNote, Patient, Provider, Service, TimeOff, WorkingHours

FRONT, PROV, ADMIN = User.FRONT_DESK, User.PROVIDER, User.ADMIN
STAFF_ALL = (FRONT, PROV, ADMIN)


def _scoped_appointments(user):
    """Appointments this user may see (permission matrix)."""
    qs = Appointment.objects.select_related("patient", "service", "provider__user")
    if user.is_front_desk:
        return qs
    if user.is_provider_role:
        return qs.filter(provider__user=user)
    return qs.none()          # System Admin sees counts only, never patient details


@role_required(*STAFF_ALL)
def dashboard(request):
    user, today = request.user, timezone.localdate()
    ctx = {}
    if user.is_admin_role:
        ctx.update(total_appointments=Appointment.objects.count(),
                   active_staff=User.objects.filter(is_active=True).count(),
                   active_services=Service.objects.filter(is_active=True).count(),
                   providers=Provider.objects.filter(is_active=True).count(),
                   by_status=[(label, Appointment.objects.filter(status=v).count()) for v, label in Appointment.STATUS_CHOICES])
    else:
        qs = _scoped_appointments(user)
        ctx.update(
            today_count=qs.filter(start__date=today, status__in=Appointment.ACTIVE_STATUSES).count(),
            pending_count=qs.filter(status=Appointment.PENDING).count(),
            approved_today=qs.filter(start__date=today, status=Appointment.APPROVED).count(),
            patients_count=Patient.objects.count() if user.is_front_desk else
            Patient.objects.filter(appointments__provider__user=user).distinct().count(),
            todays=qs.filter(start__date=today, status__in=Appointment.ACTIVE_STATUSES).order_by("start")[:10],
            needs_review=qs.filter(status=Appointment.PENDING).order_by("start")[:8] if user.is_front_desk else [])
        open_requests = AppointmentNote.objects.filter(is_request=True, resolved=False).select_related(
            "appointment__patient", "author")
        if user.is_provider_role:
            open_requests = open_requests.filter(appointment__provider__user=user)
        ctx["open_requests"] = open_requests.order_by("created_at")[:8]
    return render(request, "staff/dashboard.html", ctx)


@role_required(FRONT, PROV)
def appointment_list(request):
    qs = _scoped_appointments(request.user)
    q, status, day = request.GET.get("q", "").strip(), request.GET.get("status", ""), request.GET.get("date", "")
    if q:
        qs = qs.filter(Q(reference__icontains=q) | Q(patient__first_name__icontains=q) | Q(patient__last_name__icontains=q))
    if status in dict(Appointment.STATUS_CHOICES):
        qs = qs.filter(status=status)
    if day:
        try:
            qs = qs.filter(start__date=date.fromisoformat(day))
        except ValueError:
            pass
    page = Paginator(qs.order_by("-start"), 15).get_page(request.GET.get("page"))
    params = request.GET.copy(); params.pop("page", None)
    return render(request, "staff/appointment_list.html", {
        "page": page, "q": q, "status": status, "day": day, "statuses": Appointment.STATUS_CHOICES,
        "querystring": params.urlencode()})


@role_required(FRONT, PROV)
def appointment_detail(request, pk):
    appt = get_object_or_404(_scoped_appointments(request.user), pk=pk)
    actions = svc.allowed_actions(request.user, appt)
    return render(request, "staff/appointment_detail.html", {
        "appt": appt, "actions": actions, "log": appt.log.select_related("by"),
        "thread": appt.thread.select_related("author"), "open_requests": appt.thread.filter(is_request=True, resolved=False).count()})


@role_required(FRONT, PROV)
def appointment_note(request, pk):
    """Message between the Provider and the Front Desk about one appointment. Providers can flag it as a request."""
    appt = get_object_or_404(_scoped_appointments(request.user), pk=pk)
    text = request.POST.get("text", "").strip() if request.method == "POST" else ""
    if text:
        is_request = request.user.is_provider_role and request.POST.get("is_request") == "1"
        svc.add_note(appt, request.user, text, is_request=is_request)
        log(request, "appointment_request" if is_request else "appointment_message", appt.reference)
        messages.success(request, "Request sent to the front desk." if is_request else "Message sent.")
    elif request.method == "POST":
        messages.error(request, "Please type a message.")
    return redirect("staff_appointment_detail", pk=pk)


@role_required(FRONT)
def note_resolve(request, pk):
    note = get_object_or_404(AppointmentNote, pk=pk, is_request=True)
    if request.method == "POST":
        note.resolved = True
        note.save(update_fields=["resolved"])
        log(request, "request_resolved", note.appointment.reference)
    return redirect("staff_appointment_detail", pk=note.appointment_id)


@role_required(FRONT, PROV)
def appointment_action(request, pk):
    if request.method != "POST":
        return redirect("staff_appointment_detail", pk=pk)
    appt = get_object_or_404(_scoped_appointments(request.user), pk=pk)
    target = request.POST.get("to", "")
    if target not in dict(Appointment.STATUS_CHOICES) or target == Appointment.RESCHEDULED:
        raise PermissionDenied
    try:
        svc.change_status(appt, target, user=request.user, note=request.POST.get("reason", ""))
        log(request, f"appointment_{target}", appt.reference, request.POST.get("reason", ""))
        messages.success(request, f"Appointment {appt.reference} is now {dict(Appointment.STATUS_CHOICES)[target]}.")
    except (svc.NotAllowed, svc.SlotTaken) as e:
        messages.error(request, str(e))
    return redirect("staff_appointment_detail", pk=pk)


@role_required(FRONT)
def appointment_reschedule(request, pk):
    appt = get_object_or_404(_scoped_appointments(request.user), pk=pk)
    if Appointment.RESCHEDULED not in svc.allowed_actions(request.user, appt):
        messages.error(request, "This appointment can no longer be rescheduled.")
        return redirect("staff_appointment_detail", pk=pk)
    providers = svc.eligible_providers(appt.service)
    if request.method == "POST":
        try:
            start = datetime.fromisoformat(request.POST.get("start", ""))
            start = timezone.make_aware(start) if timezone.is_naive(start) else start
            prov = providers.filter(pk=request.POST.get("provider")).first() or appt.provider
            svc.change_status(appt, Appointment.RESCHEDULED, user=request.user, new_start=start, new_provider=prov,
                              note=request.POST.get("reason", "Rescheduled by staff"))
            log(request, "appointment_rescheduled", appt.reference)
            messages.success(request, "Rescheduled. Approve it once the patient has confirmed.")
            return redirect("staff_appointment_detail", pk=pk)
        except ValueError:
            messages.error(request, "Choose a new date and time.")
        except (svc.NotAllowed, svc.SlotTaken) as e:
            messages.error(request, str(e))
    earliest, last_day = svc.bookable_window(staff=True)
    return render(request, "staff/reschedule.html", {"appt": appt, "providers": providers,
                  "min_date": earliest.date().isoformat(), "max_date": last_day.isoformat()})


@role_required(FRONT)
def reschedule_slots(request, pk):
    appt = get_object_or_404(Appointment, pk=pk)
    try:
        day = date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        return render(request, "booking/_slots.html", {"morning": [], "afternoon": [], "error": "Choose a date."})
    prov = svc.eligible_providers(appt.service).filter(pk=request.GET.get("provider")).first() or appt.provider
    morning, afternoon = svc.group_slots(svc.provider_slots(prov, day, exclude_appointment=appt, staff=True))
    return render(request, "booking/_slots.html", {"morning": morning, "afternoon": afternoon, "day": day})


def _sunday_start(d):
    return d - timedelta(days=(d.weekday() + 1) % 7)


@role_required(FRONT, PROV)
def calendar_view(request):
    """Month calendar (default) or week view. Clicking a day opens that day's schedule in a side panel."""
    today = timezone.localdate()
    view = "week" if request.GET.get("view") == "week" else "month"
    prov = request.GET.get("provider", "")

    if view == "week":
        try:
            anchor = date.fromisoformat(request.GET.get("start", ""))
        except ValueError:
            anchor = today                                   # the current week, not the start of the month
        first = _sunday_start(anchor)
        grid = [[first + timedelta(days=i) for i in range(7)]]
        nav = {"prev": (first - timedelta(days=7)).isoformat(), "next": (first + timedelta(days=7)).isoformat(),
               "today": today.isoformat(), "param": "start", "label": f"Week of {first:%b} {first.day}, {first.year}"}
        month_no, month_value, week_start = first.month, (first + timedelta(days=3)).strftime("%Y-%m"), first.isoformat()
    else:
        try:
            y, m = (int(x) for x in request.GET.get("month", "").split("-"))
            anchor = date(y, m, 1)
        except ValueError:
            anchor = today.replace(day=1)
        grid = pycal.Calendar(firstweekday=6).monthdatescalendar(anchor.year, anchor.month)
        nav = {"prev": (anchor - timedelta(days=1)).strftime("%Y-%m"), "next": (anchor + timedelta(days=32)).strftime("%Y-%m"),
               "today": today.strftime("%Y-%m"), "param": "month", "label": anchor.strftime("%B %Y")}
        month_no, month_value = anchor.month, anchor.strftime("%Y-%m")
        in_this_month = (today.year, today.month) == (anchor.year, anchor.month)
        week_start = _sunday_start(today if in_this_month else anchor).isoformat()      # Week button: current week

    lo, hi = grid[0][0], grid[-1][-1]
    qs = _scoped_appointments(request.user).filter(start__date__gte=lo, start__date__lte=hi).exclude(status=Appointment.CANCELLED)
    if request.user.is_front_desk and prov.isdigit():
        qs = qs.filter(provider_id=int(prov))
    by_day = {}
    for a in qs.order_by("start"):
        by_day.setdefault(timezone.localtime(a.start).date(), []).append(a)
    weeks = [[{"date": d, "in_month": d.month == month_no, "is_today": d == today,
               "appts": by_day.get(d, [])[:3], "count": len(by_day.get(d, [])), "more": max(0, len(by_day.get(d, [])) - 3)}
              for d in week] for week in grid]
    return render(request, "staff/calendar.html", {
        "view": view, "weeks": weeks, "nav": nav, "prov": prov, "month_value": month_value, "week_start": week_start,
        "providers": Provider.objects.filter(is_active=True) if request.user.is_front_desk else [],
        "weekdays": ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]})


@role_required(FRONT, PROV)
def calendar_day(request):
    """HTMX partial for the side panel: one day's appointments in time order."""
    try:
        day = date.fromisoformat(request.GET.get("day", ""))
    except ValueError:
        raise Http404
    qs = _scoped_appointments(request.user).filter(start__date=day).exclude(status=Appointment.CANCELLED)
    prov = request.GET.get("provider", "")
    if request.user.is_front_desk and prov.isdigit():
        qs = qs.filter(provider_id=int(prov))
    appts, step = list(qs.order_by("start")), svc.slot_delta()
    seen = Counter((a.provider_id, a.start) for a in appts if a.is_active)
    for a in appts:
        a.end = a.start + step
        a.overlap = a.is_active and seen[(a.provider_id, a.start)] > 1
    return render(request, "staff/_day_panel.html", {"day": day, "appts": appts, "has_overlap": any(a.overlap for a in appts)})


@role_required(FRONT, PROV)
def availability(request):
    if request.user.is_provider_role:
        provider = get_object_or_404(Provider, user=request.user)
        providers = None
    else:
        providers = Provider.objects.filter(is_active=True)
        provider = providers.filter(pk=request.GET.get("provider") or request.POST.get("provider")).first() or providers.first()
        if provider is None:
            messages.info(request, "No providers yet. The System Admin must create provider profiles first.")
            return render(request, "staff/availability.html", {"provider": None})
    hours_form, off_form = WorkingHoursForm(), TimeOffForm()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "add_hours":
            hours_form = WorkingHoursForm(request.POST)
            if hours_form.is_valid():
                WorkingHours.objects.create(provider=provider, **hours_form.cleaned_data)
                log(request, "availability_added", provider.name)
                return redirect(f"{request.path}?provider={provider.pk}")
        elif action == "add_off":
            off_form = TimeOffForm(request.POST)
            if off_form.is_valid():
                TimeOff.objects.create(provider=provider, **off_form.cleaned_data)
                log(request, "time_off_added", provider.name)
                return redirect(f"{request.path}?provider={provider.pk}")
        elif action == "del_hours":
            WorkingHours.objects.filter(pk=request.POST.get("id"), provider=provider).delete()
            log(request, "availability_removed", provider.name)
            return redirect(f"{request.path}?provider={provider.pk}")
        elif action == "del_off":
            TimeOff.objects.filter(pk=request.POST.get("id"), provider=provider).delete()
            return redirect(f"{request.path}?provider={provider.pk}")
    return render(request, "staff/availability.html", {
        "provider": provider, "providers": providers, "hours": provider.hours.all(),
        "time_off": provider.time_off.all(), "hours_form": hours_form, "off_form": off_form})


def _scoped_patients(user):
    if user.is_front_desk:
        return Patient.objects.all()
    return Patient.objects.filter(appointments__provider__user=user).distinct()


@role_required(FRONT, PROV)
def patient_list(request):
    q = request.GET.get("q", "").strip()
    qs = _scoped_patients(request.user)
    if q:
        qs = qs.filter(Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(contact_number__icontains=q))
    return render(request, "staff/patient_list.html", {"page": Paginator(qs, 20).get_page(request.GET.get("page")), "q": q})


@role_required(FRONT, PROV)
def patient_detail(request, pk):
    patient = get_object_or_404(_scoped_patients(request.user), pk=pk)
    history = patient.appointments.select_related("service", "provider__user").order_by("-start")
    if request.user.is_provider_role:
        history = history.filter(provider__user=request.user)
    return render(request, "staff/patient_detail.html", {"patient": patient, "history": history})


@role_required(FRONT)
def patient_edit(request, pk):
    patient = get_object_or_404(Patient, pk=pk)
    form = PatientEditForm(request.POST or None, instance=patient)
    if request.method == "POST" and form.is_valid():
        form.save()
        log(request, "patient_updated", f"patient #{patient.pk}")
        messages.success(request, "Patient record updated.")
        return redirect("staff_patient_detail", pk=pk)
    return render(request, "staff/patient_form.html", {"form": form, "patient": patient})


@role_required(FRONT, PROV, ADMIN)
def reports(request):
    """Front Desk: summary + CSV export. Head Doctor: summary. System Admin: usage counts only."""
    user = request.user
    if not user.can_view_reports:
        raise PermissionDenied
    today = timezone.localdate()
    try:
        start = date.fromisoformat(request.GET.get("start", ""))
    except ValueError:
        start = today - timedelta(days=29)
    try:
        end = date.fromisoformat(request.GET.get("end", ""))
    except ValueError:
        end = today
    if end < start:
        start, end = end, start
    qs = Appointment.objects.filter(start__date__gte=start, start__date__lte=end)

    if request.GET.get("export") == "csv" and user.is_front_desk:
        log(request, "report_exported", f"{start} to {end}")
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = f'attachment; filename="appointments_{start}_{end}.csv"'
        w = csv.writer(resp)
        w.writerow(["Reference", "Patient", "Contact", "Service", "Doctor", "Schedule", "Status", "Source", "Purpose"])
        for a in qs.select_related("patient", "service", "provider__user").order_by("start"):
            w.writerow([a.reference, a.patient.full_name, a.patient.contact_number, a.service.name, a.provider.name,
                        timezone.localtime(a.start).strftime("%Y-%m-%d %H:%M"), a.get_status_display(), a.get_source_display(), a.purpose])
        return resp

    labels = dict(Appointment.STATUS_CHOICES)
    status_counts = {r["status"]: r["n"] for r in qs.values("status").annotate(n=Count("id"))}
    names = {p.pk: p.name for p in Provider.objects.select_related("user")}
    by_doctor = sorted(((names.get(r["provider_id"], "?"), r["n"]) for r in qs.values("provider_id").annotate(n=Count("id"))),
                       key=lambda x: -x[1])
    return render(request, "staff/reports.html", {
        "start": start, "end": end, "total": qs.count(),
        "by_status": [(labels[v], status_counts.get(v, 0), v) for v, _ in Appointment.STATUS_CHOICES],
        "by_service": list(qs.values_list("service__name").annotate(n=Count("id")).order_by("-n")),
        "by_doctor": by_doctor, "can_export": user.is_front_desk})
