from base64 import b32encode
from datetime import time
from secrets import token_bytes

from django.conf import settings
from django.db import models
from django.db.models import Q


class ServiceCategory(models.Model):
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=200, blank=True)
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["order", "name"]
        verbose_name_plural = "service categories"

    def __str__(self):
        return self.name


class Service(models.Model):
    category = models.ForeignKey(ServiceCategory, on_delete=models.PROTECT, related_name="services")
    name = models.CharField(max_length=120)
    code = models.CharField("Serial number", max_length=6, default="SS",
                            help_text="2-6 letters/digits used at the start of the reference code (SS-YYMMDD-NNNN). 'SS' is a placeholder.")
    description = models.CharField(max_length=200, blank=True, help_text="One short line shown to patients under the service name.")
    order = models.PositiveIntegerField(default=0, help_text="Position inside its category (smaller comes first).")
    requires_doctor = models.BooleanField(default=True, help_text="Untick for services that need no doctor: patients then just pick a date and time.")
    daily_limit = models.PositiveIntegerField(null=True, blank=True, help_text="Most appointments accepted per day for this service. Leave empty for no limit.")
    slot_capacity = models.PositiveSmallIntegerField(default=1, help_text="Patients allowed in the same time slot. Only used when no doctor is required.")
    open_time = models.TimeField(default=time(8, 0), help_text="Service hours. Only used when no doctor is required.")
    close_time = models.TimeField(default=time(16, 0))
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["category__order", "order", "name"]

    def __str__(self):
        return self.name


class AppointmentPurpose(models.Model):
    """Options for the 'Purpose of appointment' dropdown. Managed by the System Admin."""
    name = models.CharField(max_length=120, unique=True)
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class Provider(models.Model):
    """Doctor / clinician profile attached to a staff user with the Provider role."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="provider_profile")
    specialty = models.CharField(max_length=120, blank=True)
    services = models.ManyToManyField(Service, blank=True, related_name="providers")
    is_head = models.BooleanField(default=False, help_text="Head Doctor (can view reports).")
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0, help_text="Position in the doctor list (smaller comes first).")

    class Meta:
        ordering = ["order", "user__last_name", "user__first_name"]

    @property
    def name(self):
        return f"Dr. {self.user.get_full_name() or self.user.username}"

    @property
    def service_names(self):
        return ", ".join(self.services.values_list("name", flat=True))

    @property
    def initials(self):
        parts = (self.user.get_full_name() or self.user.username).split()
        return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()

    @property
    def schedule_blocks(self):
        """e.g. 'Mon, Wed, Fri · 8:00 AM–11:00 AM' (days with the same hours are grouped)."""
        names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        fmt = lambda t: t.strftime("%I:%M %p").lstrip("0")
        groups = {}
        for h in self.hours.all():
            groups.setdefault((h.start_time, h.end_time), set()).add(h.weekday)

        def days(ds):
            ds = sorted(ds)
            if len(ds) >= 5 and ds == list(range(ds[0], ds[-1] + 1)):
                return f"{names[ds[0]]}–{names[ds[-1]]}"
            return ", ".join(names[d] for d in ds)
        return [f"{days(d)} · {fmt(s)}–{fmt(e)}" for (s, e), d in sorted(groups.items(), key=lambda kv: min(kv[1]))]

    @property
    def schedule_summary(self):
        return "; ".join(self.schedule_blocks)

    def __str__(self):
        return self.name


class WorkingHours(models.Model):
    """Weekly recurring availability. A provider may have several blocks per day (e.g. morning/afternoon)."""
    WEEKDAYS = [(0, "Monday"), (1, "Tuesday"), (2, "Wednesday"), (3, "Thursday"),
                (4, "Friday"), (5, "Saturday"), (6, "Sunday")]
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="hours")
    weekday = models.PositiveSmallIntegerField(choices=WEEKDAYS)
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        ordering = ["weekday", "start_time"]
        verbose_name_plural = "working hours"

    @property
    def part(self):
        if self.end_time <= time(12, 0):
            return "Morning"
        if self.start_time >= time(13, 0):
            return "Afternoon"
        return "Whole Day"

    def __str__(self):
        return f"{self.provider} {self.get_weekday_display()} {self.start_time:%H:%M}-{self.end_time:%H:%M}"


class TimeOff(models.Model):
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="time_off")
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["start_date"]


def normalize_phone(value):
    """Digits only, with a leading +63 / 63 turned into 0 (so 0917..., +63917... and 63917... all match)."""
    digits = "".join(ch for ch in (value or "") if ch.isdigit())
    if digits.startswith("63") and len(digits) == 12:
        digits = "0" + digits[2:]
    return digits


class Patient(models.Model):
    SEX_CHOICES = [("male", "Male"), ("female", "Female"), ("na", "Prefer not to say")]
    first_name = models.CharField(max_length=80)
    middle_name = models.CharField(max_length=80, blank=True)
    last_name = models.CharField(max_length=80)
    contact_number = models.CharField(max_length=30)
    contact_normalized = models.CharField(max_length=30, db_index=True, editable=False)
    email = models.EmailField(blank=True)
    sex = models.CharField(max_length=10, choices=SEX_CHOICES)
    birth_date = models.DateField()
    address = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["last_name", "first_name"]

    def save(self, *args, **kwargs):
        self.contact_normalized = normalize_phone(self.contact_number)
        super().save(*args, **kwargs)

    @property
    def full_name(self):
        parts = [self.first_name, self.middle_name, self.last_name]
        return " ".join(p for p in parts if p)

    def possible_duplicates(self):
        """Other records with the same name and birth date (usually the same person with another contact number)."""
        return Patient.objects.filter(first_name__iexact=self.first_name, last_name__iexact=self.last_name,
                                      birth_date=self.birth_date).exclude(pk=self.pk)

    def __str__(self):
        return self.full_name


class PatientContact(models.Model):
    """An extra contact number for a patient (the main one is on the Patient itself)."""
    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name="extra_contacts")
    number = models.CharField(max_length=30)
    normalized = models.CharField(max_length=30, db_index=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        self.normalized = normalize_phone(self.number)
        super().save(*args, **kwargs)


def patients_with_number(normalized):
    """Every patient who owns this number, as the main or an extra contact."""
    return Patient.objects.filter(Q(contact_normalized=normalized) | Q(extra_contacts__normalized=normalized)).distinct()


def new_public_reference():
    return b32encode(token_bytes(16)).decode("ascii").rstrip("=")


class Appointment(models.Model):
    class PatientGroup(models.TextChoices):
        PWUD = "pwud", "PWUD"
        NON_PWUD = "non_pwud", "Non-PWUD"
        UNRECORDED = "", "Unrecorded"

    PENDING, APPROVED, RESCHEDULED = "pending", "approved", "rescheduled"
    CANCELLED, COMPLETED, NO_SHOW = "cancelled", "completed", "no_show"
    STATUS_CHOICES = [
        (PENDING, "Pending"), (APPROVED, "Approved"), (RESCHEDULED, "Rescheduled"),
        (CANCELLED, "Cancelled"), (COMPLETED, "Completed"), (NO_SHOW, "No-Show"),
    ]
    ACTIVE_STATUSES = [PENDING, APPROVED, RESCHEDULED]   # these occupy a time slot
    SOURCE_CHOICES = [("online", "Online Booking"), ("staff", "Booked by Staff")]

    reference = models.CharField(max_length=20, unique=True, editable=False)
    public_reference = models.CharField(max_length=26, unique=True, editable=False, default=new_public_reference)
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="appointments")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="appointments")
    provider = models.ForeignKey(Provider, null=True, blank=True, on_delete=models.PROTECT, related_name="appointments")
    start = models.DateTimeField(db_index=True)
    patient_group = models.CharField(max_length=8, choices=PatientGroup.choices, blank=True,
                                     default=PatientGroup.UNRECORDED, db_index=True)
    privacy_consent_at = models.DateTimeField(null=True, blank=True)
    purpose = models.CharField(max_length=200)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default=PENDING, db_index=True)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default="online")
    cancel_reason = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["start"]
        constraints = [
            # Database-level guard against double booking: one active appointment per provider per slot.
            models.UniqueConstraint(fields=["provider", "start"],
                                    condition=Q(status__in=["pending", "approved", "rescheduled"]),
                                    name="uniq_active_slot_per_provider"),
        ]

    @property
    def is_active(self):
        return self.status in self.ACTIVE_STATUSES

    @property
    def doctor_label(self):
        return self.provider.name if self.provider else "No doctor required"

    def __str__(self):
        return self.reference


class StatusLog(models.Model):
    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name="log")
    from_status = models.CharField(max_length=15, blank=True)
    to_status = models.CharField(max_length=15)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    by_label = models.CharField(max_length=80, blank=True)   # e.g. "Patient" when no user
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]


class AppointmentNote(models.Model):
    """Messages about one appointment between the Provider and the Front Desk, or a patient's change request.
    A 'request' needs the Front Desk's action and stays open until handled."""
    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name="thread")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    text = models.TextField()
    is_request = models.BooleanField(default=False)
    resolved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    @property
    def label(self):
        return self.author.display_name if self.author else "Patient"

    @property
    def role_label(self):
        return self.author.get_role_display() if self.author else "Patient"


class ChangeRequest(models.Model):
    """A structured request to reschedule or cancel. Raised by the patient (status page) or the doctor, decided by the Front Desk."""
    RESCHEDULE, CANCEL = "reschedule", "cancel"
    KIND_CHOICES = [(RESCHEDULE, "Reschedule"), (CANCEL, "Cancel")]
    OPEN, APPROVED, DECLINED, CLOSED = "open", "approved", "declined", "closed"
    STATUS_CHOICES = [(OPEN, "Open"), (APPROVED, "Approved"), (DECLINED, "Declined"), (CLOSED, "Closed")]

    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name="requests")
    kind = models.CharField(max_length=12, choices=KIND_CHOICES)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    requested_start = models.DateTimeField(null=True, blank=True)
    reason = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=OPEN, db_index=True)
    response = models.CharField(max_length=300, blank=True)
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    handled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    @property
    def requester_label(self):
        return self.requested_by.display_name if self.requested_by else "Patient"

    @property
    def is_open(self):
        return self.status == self.OPEN

    @property
    def needs_rescheduling(self):
        return self.is_open and self.kind == self.RESCHEDULE


class Notification(models.Model):
    """An in-app update for one staff member with a read state."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    text = models.CharField(max_length=200)
    url = models.CharField(max_length=200, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
