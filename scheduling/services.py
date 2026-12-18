"""Business rules: slot availability, booking, status changes, requests, and patient records.
Views call these functions so the rules live in one place."""
from collections import Counter
from datetime import datetime, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from . import notify
from .holidays import is_philippine_holiday
from .models import (Appointment, AppointmentNote, ChangeRequest, Patient, PatientContact, Provider, Service,
                     StatusLog, TimeOff, normalize_phone, patients_with_number)


class SlotTaken(Exception):
    pass


class NotAllowed(Exception):
    pass


class ContactInUse(Exception):
    """The contact number already belongs to a different patient."""


def group_slots(slots):
    """Split slot datetimes into (morning, afternoon), each sorted earliest first."""
    slots = sorted(slots)
    return [s for s in slots if timezone.localtime(s).hour < 12], [s for s in slots if timezone.localtime(s).hour >= 12]


def slot_delta():
    return timedelta(minutes=settings.APPOINTMENT_SLOT_MINUTES)


def bookable_window(staff=False):
    """(earliest allowed datetime, last allowed date). Staff (walk-ins/phone) may book the current slot."""
    now = timezone.localtime()
    earliest = now - slot_delta() + timedelta(seconds=1) if staff else now + timedelta(hours=settings.BOOKING_MIN_LEAD_HOURS)
    return earliest, now.date() + timedelta(days=settings.BOOKING_MAX_DAYS_AHEAD)


def _clinic_closed(day):
    return day.weekday() in settings.BOOKING_CLOSED_WEEKDAYS or is_philippine_holiday(day)


def _day_closed(day, staff):
    earliest, last_day = bookable_window(staff)
    return day > last_day or day < earliest.date() or _clinic_closed(day)


def _in_session(cur, step, day, tz):
    """True when the slot lies fully inside a bookable session (mornings and afternoons, never the lunch hour)."""
    for (h1, m1), (h2, m2) in settings.BOOKING_SESSIONS:
        lo = timezone.make_aware(datetime.combine(day, datetime.min.time().replace(hour=h1, minute=m1)), tz)
        hi = timezone.make_aware(datetime.combine(day, datetime.min.time().replace(hour=h2, minute=m2)), tz)
        if lo <= cur and cur + step <= hi:
            return True
    return False


def _blocks(day, start_time, end_time, earliest):
    tz, step = timezone.get_current_timezone(), slot_delta()
    cur = timezone.make_aware(datetime.combine(day, start_time), tz)
    end = timezone.make_aware(datetime.combine(day, end_time), tz)
    while cur + step <= end:
        if cur >= earliest and _in_session(cur, step, day, tz):
            yield cur
        cur += step


def provider_slots(provider, day, exclude_appointment=None, staff=False):
    """Free slot start times (aware datetimes) for one provider on one date."""
    if _day_closed(day, staff):
        return []
    if TimeOff.objects.filter(provider=provider, start_date__lte=day, end_date__gte=day).exists():
        return []
    earliest, _ = bookable_window(staff)
    taken = {timezone.localtime(t) for t in Appointment.objects.filter(
        provider=provider, status__in=Appointment.ACTIVE_STATUSES, start__date=day)
        .exclude(pk=getattr(exclude_appointment, "pk", None)).values_list("start", flat=True)}
    slots = []
    for block in provider.hours.filter(weekday=day.weekday()):
        slots += [s for s in _blocks(day, block.start_time, block.end_time, earliest) if s not in taken]
    return slots


def service_slots(service, day, exclude_appointment=None, staff=False):
    """Slots for a service that needs no doctor: its own opening hours, up to `slot_capacity` patients each."""
    if _day_closed(day, staff):
        return []
    earliest, _ = bookable_window(staff)
    counts = {}
    for t in Appointment.objects.filter(service=service, status__in=Appointment.ACTIVE_STATUSES, start__date=day) \
            .exclude(pk=getattr(exclude_appointment, "pk", None)).values_list("start", flat=True):
        t = timezone.localtime(t)
        counts[t] = counts.get(t, 0) + 1
    return [s for s in _blocks(day, service.open_time, service.close_time, earliest)
            if counts.get(s, 0) < max(service.slot_capacity, 1)]


def daily_full(service, day, exclude_appointment=None):
    """True when the service already has its daily maximum of appointments on that date."""
    if not service.daily_limit:
        return False
    return Appointment.objects.filter(service=service, status__in=Appointment.ACTIVE_STATUSES, start__date=day) \
        .exclude(pk=getattr(exclude_appointment, "pk", None)).count() >= service.daily_limit


def eligible_providers(service):
    return (Provider.objects.filter(is_active=True, user__is_active=True, services=service)
            .select_related("user").prefetch_related("hours"))


def slots_for(service, day, provider=None, exclude_appointment=None, staff=False):
    """Every free slot for a service on a date. provider=None means any doctor (or no doctor for such services)."""
    if daily_full(service, day, exclude_appointment):
        return []
    if not service.requires_doctor:
        return service_slots(service, day, exclude_appointment, staff)
    providers = [provider] if provider else list(eligible_providers(service))
    result = set()
    for p in providers:
        result.update(provider_slots(p, day, exclude_appointment, staff))
    return sorted(result)


def available_dates(service, provider=None, staff=False, exclude_appointment=None):
    """ISO dates inside the booking window that still have at least one free slot, so the calendar can
    offer only those dates. Works for one doctor, any doctor, or services that need no doctor."""
    earliest, last_day = bookable_window(staff)
    first = earliest.date()
    days = [first + timedelta(days=i) for i in range((last_day - first).days + 1)]
    days = [d for d in days if not _clinic_closed(d)]
    if not days:
        return []
    window = Appointment.objects.filter(status__in=Appointment.ACTIVE_STATUSES, start__date__gte=days[0], start__date__lte=days[-1]) \
        .exclude(pk=getattr(exclude_appointment, "pk", None))
    service_starts = [timezone.localtime(t) for t in window.filter(service=service).values_list("start", flat=True)]
    per_day = Counter(t.date() for t in service_starts)
    result = []
    if not service.requires_doctor:
        counts = Counter(service_starts)
        for d in days:
            if service.daily_limit and per_day[d] >= service.daily_limit:
                continue
            if any(counts.get(s, 0) < max(service.slot_capacity, 1) for s in _blocks(d, service.open_time, service.close_time, earliest)):
                result.append(d)
        return [d.isoformat() for d in result]
    providers = [provider] if provider else list(eligible_providers(service))
    taken = {p.pk: set() for p in providers}
    for pid, t in window.filter(provider__in=providers).values_list("provider_id", "start"):
        taken[pid].add(timezone.localtime(t))
    off = {p.pk: list(p.time_off.values_list("start_date", "end_date")) for p in providers}
    hours = {p.pk: list(p.hours.all()) for p in providers}
    for d in days:
        if service.daily_limit and per_day[d] >= service.daily_limit:
            continue
        if any(not any(a <= d <= b for a, b in off[p.pk]) and any(
                h.weekday == d.weekday() and any(s not in taken[p.pk] for s in _blocks(d, h.start_time, h.end_time, earliest))
                for h in hours[p.pk]) for p in providers):
            result.append(d)
    return [d.isoformat() for d in result]


def available_slots(service, day, provider=None, staff=False):
    return slots_for(service, day, provider, staff=staff)


def _new_reference(service):
    """SS-YYMMDD-NNNN: service serial number, booking date, and the running order number for that day."""
    prefix = f"{(service.code or 'SS').upper()}-{timezone.localtime():%y%m%d}-"
    last = (Appointment.objects.filter(reference__startswith=prefix).order_by("-reference")
            .values_list("reference", flat=True).first())
    nxt = int(last.rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}{nxt:04d}"


def log_status(appt, from_status, to_status, user=None, by_label="", note=""):
    StatusLog.objects.create(appointment=appt, from_status=from_status, to_status=to_status,
                             by=user if (user and user.is_authenticated) else None,
                             by_label=by_label, note=note[:300])


def _url(appt):
    return reverse("staff_appointment_detail", args=[appt.pk])


# ---- patients -----------------------------------------------------------------------
def _find_or_create_patient(data, staff):
    number = normalize_phone(data["contact_number"])
    same_person = Patient.objects.filter(first_name__iexact=data["first_name"], last_name__iexact=data["last_name"],
                                         birth_date=data["birth_date"])
    patient = same_person.filter(Q(contact_normalized=number) | Q(extra_contacts__normalized=number)).first()
    if patient:
        return patient
    if patients_with_number(number).exists():
        raise ContactInUse("This contact number is already registered to another patient.")
    if staff:                                      # staff verified the person: keep ONE record and add the new number to it
        existing = same_person.first()
        if existing:
            PatientContact.objects.create(patient=existing, number=data["contact_number"])
            return existing
    return Patient.objects.create(**data)


def merge_patients(keep, dupe, user=None):
    """Combine two records of the same person: appointments and contact numbers move to `keep`."""
    if keep.pk == dupe.pk:
        raise NotAllowed("Choose a different record.")
    with transaction.atomic():
        numbers = [dupe.contact_number] + [c.number for c in dupe.extra_contacts.all()]
        dupe.extra_contacts.all().delete()
        Appointment.objects.filter(patient=dupe).update(patient=keep)
        known = {keep.contact_normalized} | set(keep.extra_contacts.values_list("normalized", flat=True))
        for n in numbers:
            if normalize_phone(n) not in known:
                PatientContact.objects.create(patient=keep, number=n)
                known.add(normalize_phone(n))
        if not keep.email and dupe.email:
            keep.email = dupe.email
            keep.save(update_fields=["email"])
        dupe.delete()
    return keep


# ---- booking ------------------------------------------------------------------------
@transaction.atomic
def book_appointment(*, service, provider, start, patient_data, purpose, notes="", user=None, patient_group="", privacy_consent_at=None):
    """Create patient + appointment. For doctor services provider=None means 'Any available' (auto-assigned);
    services without a doctor ignore provider. Staff bookings start as Approved, online bookings as Pending."""
    staff = user is not None
    start = timezone.localtime(start)
    if not service.requires_doctor:
        provider = None
    elif provider is None:
        candidates = [p for p in eligible_providers(service).order_by("id") if start in provider_slots(p, start.date(), staff=staff)]
        if not candidates:
            raise SlotTaken("That time is no longer available.")
        # Spread the load: pick the provider with the fewest active appointments that day.
        provider = min(candidates, key=lambda p: Appointment.objects.filter(
            provider=p, start__date=start.date(), status__in=Appointment.ACTIVE_STATUSES).count())

    if provider is not None:                       # serialize concurrent bookings
        Provider.objects.select_for_update().get(pk=provider.pk)
    else:
        Service.objects.select_for_update().get(pk=service.pk)
    if start not in slots_for(service, start.date(), provider, staff=staff):
        raise SlotTaken("That time is no longer available." if not daily_full(service, start.date())
                        else "Sorry, this service is fully booked for that day.")

    patient = _find_or_create_patient(patient_data, staff)
    if Appointment.objects.filter(patient=patient, start=start, status__in=Appointment.ACTIVE_STATUSES).exists():
        raise SlotTaken("This patient already has an appointment at that time.")
    status = Appointment.APPROVED if user else Appointment.PENDING
    for _attempt in range(5):
        try:
            with transaction.atomic():
                appt = Appointment.objects.create(
                    reference=_new_reference(service), patient=patient, service=service, provider=provider,
                    start=start, purpose=purpose, notes=notes, status=status,
                    patient_group=patient_group, privacy_consent_at=privacy_consent_at,
                    source="staff" if user else "online", created_by=user)
            break
        except IntegrityError:
            if provider and Appointment.objects.filter(provider=provider, start=start, status__in=Appointment.ACTIVE_STATUSES).exists():
                raise SlotTaken("That time was just taken.")
            # otherwise two bookings picked the same order number at once: try again with the next one
    else:
        raise SlotTaken("Please try again.")
    log_status(appt, "", status, user=user, by_label="" if user else "Patient (Online)",
               note="Booked by Staff" if user else "Submitted Online")
    when = timezone.localtime(start).strftime("%b %d, %I:%M %p").replace(" 0", " ")
    if user:
        notify.notify_provider(appt, f"New appointment {appt.reference} for {patient.full_name} on {when}", _url(appt), skip=user)
    else:
        notify.notify_front_desk(f"New appointment request {appt.reference}: {patient.full_name}, {service.name}, {when}", _url(appt))
    return appt


# ---- status changes -----------------------------------------------------------------
ALLOWED = {
    Appointment.PENDING: {Appointment.APPROVED, Appointment.RESCHEDULED, Appointment.CANCELLED},
    Appointment.APPROVED: {Appointment.RESCHEDULED, Appointment.CANCELLED, Appointment.COMPLETED, Appointment.NO_SHOW},
    Appointment.RESCHEDULED: {Appointment.APPROVED, Appointment.RESCHEDULED, Appointment.CANCELLED},
    Appointment.COMPLETED: set(), Appointment.CANCELLED: set(), Appointment.NO_SHOW: set(),
}


def allowed_actions(user, appt):
    """Which target statuses this user may apply to this appointment right now (permission matrix + lifecycle)."""
    options = set(ALLOWED[appt.status])
    if settings.REQUIRE_APPOINTMENT_TIME_REACHED and appt.start > timezone.now():
        options -= {Appointment.COMPLETED, Appointment.NO_SHOW}        # the visit has not happened yet
    if user.is_front_desk:
        return options
    if user.is_provider_role and appt.provider_id and getattr(user, "provider_profile", None) == appt.provider:
        return options & {Appointment.COMPLETED, Appointment.NO_SHOW}
    return set()


def _resolve_requests(appt, to_status, user):
    """Close open requests that the new status answers, and tell the person who asked."""
    for r in appt.requests.filter(status=ChangeRequest.OPEN):
        schedule_matches = r.kind == ChangeRequest.RESCHEDULE and r.requested_start in (None, appt.start)
        if (to_status == Appointment.RESCHEDULED and schedule_matches) or \
                (to_status == Appointment.CANCELLED and r.kind == ChangeRequest.CANCEL):
            new, text = ChangeRequest.APPROVED, f"Your request for {appt.reference} was approved."
        elif to_status in (Appointment.CANCELLED, Appointment.COMPLETED, Appointment.NO_SHOW):
            new, text = ChangeRequest.CLOSED, f"Your request for {appt.reference} was closed because the appointment is now {appt.get_status_display().lower()}."
        else:
            continue
        r.status, r.handled_by, r.handled_at = new, user, timezone.now()
        r.save(update_fields=["status", "handled_by", "handled_at"])
        if r.requested_by and r.requested_by != user:
            notify.notify([r.requested_by], text, _url(appt))


@transaction.atomic
def change_status(appt, to_status, user=None, note="", by_label="", new_start=None, new_provider=None):
    """Apply a lifecycle transition. Pass user=None for patient-initiated changes (permission is then the caller's job)."""
    appt = Appointment.objects.select_for_update().get(pk=appt.pk)
    if to_status not in ALLOWED[appt.status]:
        raise NotAllowed(f"Cannot change from {appt.get_status_display()} to {dict(Appointment.STATUS_CHOICES)[to_status]}.")
    if user is not None and to_status not in allowed_actions(user, appt):
        raise NotAllowed("You are not allowed to do that.")
    if to_status == Appointment.CANCELLED and not note.strip():
        raise NotAllowed("A cancellation reason is required.")
    if to_status == Appointment.RESCHEDULED:
        if new_start is None:
            raise NotAllowed("Choose a new date and time.")
        new_start = timezone.localtime(new_start)
        provider = new_provider or appt.provider
        if provider is None:
            Service.objects.select_for_update().get(pk=appt.service_id)
        if new_start not in slots_for(appt.service, new_start.date(), provider, exclude_appointment=appt, staff=user is not None):
            raise SlotTaken("That time is not available.")
        appt.start, appt.provider = new_start, provider
    old = appt.status
    appt.status = to_status
    if to_status == Appointment.CANCELLED:
        appt.cancel_reason = note.strip()[:300]
    try:
        with transaction.atomic():
            appt.save()
    except IntegrityError:
        raise SlotTaken("That time was just taken.")
    log_status(appt, old, to_status, user=user, by_label=by_label, note=note)
    _resolve_requests(appt, to_status, user)

    label = {Appointment.APPROVED: "approved", Appointment.RESCHEDULED: "rescheduled", Appointment.CANCELLED: "cancelled",
             Appointment.COMPLETED: "marked completed", Appointment.NO_SHOW: "marked no-show"}[to_status]
    who = (user.display_name if user else (by_label or "The patient"))
    text = f"{appt.reference} {label} by {who}"
    if to_status in (Appointment.APPROVED, Appointment.RESCHEDULED, Appointment.CANCELLED):
        notify.notify_provider(appt, text, _url(appt), skip=user)
    if user is None and to_status == Appointment.CANCELLED:
        notify.notify_front_desk(text, _url(appt))
    if user is not None and user.is_provider_role:
        notify.notify_front_desk(text, _url(appt))
    return appt


# ---- messages and requests ----------------------------------------------------------
def add_note(appt, user, text):
    """A short message about one appointment between Provider and Front Desk. The other side gets a notification."""
    note = AppointmentNote.objects.create(appointment=appt, author=user, text=text.strip()[:1000])
    msg = f"Message from {user.display_name} on {appt.reference}: {text.strip()[:80]}"
    if user.is_provider_role:
        notify.notify_front_desk(msg, _url(appt), skip=user)
    else:
        notify.notify_provider(appt, msg, _url(appt), skip=user)
    return note


@transaction.atomic
def create_request(appt, kind, reason="", user=None, requested_start=None):
    """Ask the Front Desk to reschedule or cancel. user=None means the patient asked."""
    appt = Appointment.objects.select_for_update().get(pk=appt.pk)
    if not appt.is_active:
        raise NotAllowed("This appointment can no longer be changed.")
    if appt.requests.filter(status=ChangeRequest.OPEN, kind=kind, requested_by=user).exists():
        raise NotAllowed("You already have an open request of this kind. Please wait for the front desk.")
    req = ChangeRequest.objects.create(appointment=appt, kind=kind, requested_by=user, requested_start=requested_start,
                                       reason=reason.strip()[:300])
    who = user.display_name if user else "Patient"
    extra = ""
    if requested_start:
        extra = " for " + timezone.localtime(requested_start).strftime("%b %d, %I:%M %p").replace(" 0", " ")
    notify.notify_front_desk(f"{who} asked to {req.get_kind_display().lower()} {appt.reference}{extra}", _url(appt), skip=user)
    return req


def _lock_request(req):
    # Status changes lock the appointment before writing its requests.
    appt = Appointment.objects.select_for_update().get(pk=req.appointment_id)
    req = appt.requests.select_for_update().get(pk=req.pk)
    if not req.is_open:
        raise NotAllowed("This request was already handled.")
    return req


@transaction.atomic
def decline_request(req, user, response):
    req = _lock_request(req)
    if not response.strip():
        raise NotAllowed("Please give a short reason so the requester knows why.")
    req.status, req.response, req.handled_by, req.handled_at = ChangeRequest.DECLINED, response.strip()[:300], user, timezone.now()
    req.save()
    if req.requested_by:
        notify.notify([req.requested_by], f"Your request for {req.appointment.reference} was declined: {req.response}", _url(req.appointment))
    return req


@transaction.atomic
def approve_request(req, user):
    """One-click approval. A patient's chosen time becomes the new schedule (the patient already agreed to it)."""
    req = _lock_request(req)
    appt = req.appointment
    if req.kind == ChangeRequest.CANCEL:
        change_status(appt, Appointment.CANCELLED, user=user, note=req.reason or "Cancelled at request")
    elif req.requested_start:
        change_status(appt, Appointment.RESCHEDULED, user=user, new_start=req.requested_start, note="Rescheduled at the patient's request")
        change_status(appt, Appointment.APPROVED, user=user, note="Time chosen by the patient")
    else:
        raise NotAllowed("No time was suggested. Use Reschedule to choose a new time.")
