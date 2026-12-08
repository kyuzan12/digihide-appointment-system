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
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["category__order", "name"]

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

    class Meta:
        ordering = ["user__last_name", "user__first_name"]

    @property
    def name(self):
        return f"Dr. {self.user.get_full_name() or self.user.username}"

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

    def __str__(self):
        return self.full_name


class Appointment(models.Model):
    PENDING, APPROVED, RESCHEDULED = "pending", "approved", "rescheduled"
    CANCELLED, COMPLETED, NO_SHOW = "cancelled", "completed", "no_show"
    STATUS_CHOICES = [
        (PENDING, "Pending"), (APPROVED, "Approved"), (RESCHEDULED, "Rescheduled"),
        (CANCELLED, "Cancelled"), (COMPLETED, "Completed"), (NO_SHOW, "No-show"),
    ]
    ACTIVE_STATUSES = [PENDING, APPROVED, RESCHEDULED]   # these occupy a time slot
    SOURCE_CHOICES = [("online", "Online booking"), ("staff", "Booked by staff")]

    reference = models.CharField(max_length=20, unique=True, editable=False)
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="appointments")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="appointments")
    provider = models.ForeignKey(Provider, on_delete=models.PROTECT, related_name="appointments")
    start = models.DateTimeField(db_index=True)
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
