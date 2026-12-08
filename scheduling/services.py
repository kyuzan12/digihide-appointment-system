"""Business rules: slot availability, booking, and status transitions.
Views call these functions so the rules live in one place."""
import random
from datetime import datetime, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Appointment, Patient, Provider, StatusLog, TimeOff, normalize_phone


class SlotTaken(Exception):
    pass


class NotAllowed(Exception):
    pass


def slot_delta():
    return timedelta(minutes=settings.APPOINTMENT_SLOT_MINUTES)


def bookable_window(staff=False):
    """(earliest allowed datetime, last allowed date). Staff (walk-ins/phone) may book the current slot."""
    now = timezone.localtime()
    earliest = now - slot_delta() + timedelta(seconds=1) if staff else now + timedelta(hours=settings.BOOKING_MIN_LEAD_HOURS)
    return earliest, now.date() + timedelta(days=settings.BOOKING_MAX_DAYS_AHEAD)


def provider_slots(provider, day, exclude_appointment=None, staff=False):
    """Free slot start times (aware datetimes) for one provider on one date."""
    earliest, last_day = bookable_window(staff)
    if day > last_day or day < earliest.date():
        return []
    if TimeOff.objects.filter(provider=provider, start_date__lte=day, end_date__gte=day).exists():
        return []
    tz = timezone.get_current_timezone()
    taken = set(
        Appointment.objects.filter(provider=provider, status__in=Appointment.ACTIVE_STATUSES,
                                   start__date=day)
        .exclude(pk=getattr(exclude_appointment, "pk", None))
        .values_list("start", flat=True))
    taken = {timezone.localtime(t) for t in taken}
    step, slots = slot_delta(), []
    for block in provider.hours.filter(weekday=day.weekday()):
        cur = timezone.make_aware(datetime.combine(day, block.start_time), tz)
        end = timezone.make_aware(datetime.combine(day, block.end_time), tz)
        while cur + step <= end:
            if cur >= earliest and cur not in taken:
                slots.append(cur)
            cur += step
    return slots


def eligible_providers(service):
    return Provider.objects.filter(is_active=True, user__is_active=True, services=service).select_related("user")


def available_slots(service, day, provider=None, staff=False):
    """Sorted unique free slot start times. With provider=None (Any available) it is the union across providers."""
    providers = [provider] if provider else list(eligible_providers(service))
    result = set()
    for p in providers:
        result.update(provider_slots(p, day, staff=staff))
    return sorted(result)


def _new_reference():
    prefix = timezone.localtime().strftime("DH-%y%m%d-")
    for _ in range(20):
        ref = f"{prefix}{random.randint(0, 9999):04d}"
        if not Appointment.objects.filter(reference=ref).exists():
            return ref
    raise RuntimeError("Could not generate a unique reference code")


def log_status(appt, from_status, to_status, user=None, by_label="", note=""):
    StatusLog.objects.create(appointment=appt, from_status=from_status, to_status=to_status,
                             by=user if (user and user.is_authenticated) else None,
                             by_label=by_label, note=note[:300])


@transaction.atomic
def book_appointment(*, service, provider, start, patient_data, purpose, notes="", user=None):
    """Create patient + appointment. provider=None means 'Any available' (auto-assigned).
    Staff bookings (user given) start as Approved; online bookings start as Pending."""
    staff = user is not None
    if provider is None:
        candidates = [p for p in eligible_providers(service).order_by("id") if start in provider_slots(p, start.date(), staff=staff)]
        if not candidates:
            raise SlotTaken("That time is no longer available.")
        # Spread the load: pick the provider with the fewest active appointments that day.
        provider = min(candidates, key=lambda p: Appointment.objects.filter(
            provider=p, start__date=start.date(), status__in=Appointment.ACTIVE_STATUSES).count())
    elif start not in provider_slots(provider, start.date(), staff=staff):
        raise SlotTaken("That time is no longer available.")

    Provider.objects.select_for_update().get(pk=provider.pk)   # serialize concurrent bookings per provider
    if Appointment.objects.filter(provider=provider, start=start, status__in=Appointment.ACTIVE_STATUSES).exists():
        raise SlotTaken("That time was just taken.")

    patient = Patient.objects.filter(
        first_name__iexact=patient_data["first_name"], last_name__iexact=patient_data["last_name"],
        birth_date=patient_data["birth_date"],
        contact_normalized=normalize_phone(patient_data["contact_number"])).first()
    if patient is None:
        patient = Patient.objects.create(**patient_data)
    status = Appointment.APPROVED if user else Appointment.PENDING
    try:
        with transaction.atomic():
            appt = Appointment.objects.create(
                reference=_new_reference(), patient=patient, service=service, provider=provider,
                start=start, purpose=purpose, notes=notes, status=status,
                source="staff" if user else "online", created_by=user)
    except IntegrityError:
        raise SlotTaken("That time was just taken.")
    log_status(appt, "", status, user=user, by_label="" if user else "Patient (online)",
               note="Booked by staff" if user else "Submitted online")
    return appt


# ---- status transitions ------------------------------------------------------------
ALLOWED = {
    Appointment.PENDING: {Appointment.APPROVED, Appointment.RESCHEDULED, Appointment.CANCELLED},
    Appointment.APPROVED: {Appointment.RESCHEDULED, Appointment.CANCELLED, Appointment.COMPLETED, Appointment.NO_SHOW},
    Appointment.RESCHEDULED: {Appointment.APPROVED, Appointment.CANCELLED},
    Appointment.COMPLETED: set(), Appointment.CANCELLED: set(), Appointment.NO_SHOW: set(),
}


def allowed_actions(user, appt):
    """Which target statuses this user may apply to this appointment right now (permission matrix + lifecycle)."""
    options = set(ALLOWED[appt.status])
    if user.is_front_desk:
        return options
    if user.is_provider_role and getattr(user, "provider_profile", None) == appt.provider:
        return options & {Appointment.COMPLETED, Appointment.NO_SHOW}
    return set()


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
        provider = new_provider or appt.provider
        if new_start not in provider_slots(provider, new_start.date(), exclude_appointment=appt, staff=user is not None):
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
    return appt
