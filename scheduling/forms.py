import re
from datetime import date

from django import forms

from accounts.forms import BootstrapMixin
from .models import (AppointmentPurpose, Patient, PatientContact, Provider, Service, ServiceCategory, TimeOff,
                     WorkingHours, normalize_phone, patients_with_number)

DATE_FORMAT = "%Y-%m-%d"


def validate_ph_mobile(value):
    """Exactly 11 digits starting with 09 (e.g. 09171234567): never more, never fewer."""
    if not re.fullmatch(r"09\d{9}", (value or "").strip()):
        raise forms.ValidationError("Enter exactly 11 digits starting with 09 (example: 09171234567).")


def contact_in_use(number, first_name=None, last_name=None, birth_date=None, exclude_pk=None):
    """True if the number belongs to a *different* patient (a returning patient may reuse their own number)."""
    qs = patients_with_number(normalize_phone(number))
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    if first_name and last_name and birth_date:
        qs = qs.exclude(first_name__iexact=first_name, last_name__iexact=last_name, birth_date=birth_date)
    return qs.exists()


def phone_widget():
    return forms.TextInput(attrs={"inputmode": "numeric", "maxlength": "11", "minlength": "11",
                                  "pattern": "09[0-9]{9}", "data-digits": "1", "placeholder": "09171234567",
                                  "title": "11 digits starting with 09", "autocomplete": "tel"})


def dob_widget():
    return forms.DateInput(format=DATE_FORMAT, attrs={"class": "js-date", "data-max-today": "1",
                                                      "autocomplete": "off", "placeholder": "Select date of birth"})


class PatientDetailsForm(BootstrapMixin, forms.Form):
    first_name = forms.CharField(max_length=80)
    middle_name = forms.CharField(max_length=80, required=False)
    last_name = forms.CharField(max_length=80)
    contact_number = forms.CharField(label="Contact number", widget=phone_widget(), validators=[validate_ph_mobile],
                                     help_text="11 digits, starting with 09. Used to check your appointment status later.")
    email = forms.EmailField(required=False, label="Email")
    sex = forms.ChoiceField(choices=[("", "Select...")] + Patient.SEX_CHOICES)
    birth_date = forms.DateField(widget=dob_widget(), label="Date of birth", input_formats=[DATE_FORMAT])
    address = forms.CharField(max_length=255)
    purpose = forms.ChoiceField(label="Purpose of appointment")
    notes = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), required=False, label="Notes for staff")
    layout = [["first_name", "middle_name", "last_name"], ["contact_number", "email"], ["sex", "birth_date"],
              ["address"], ["purpose"], ["notes"]]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        names = list(AppointmentPurpose.objects.filter(is_active=True).values_list("name", flat=True))
        current = (self.initial or {}).get("purpose")
        if current and current not in names:
            names.append(current)
        self.fields["purpose"].choices = [("", "Select a purpose...")] + [(n, n) for n in names]
        self._style()

    def clean_birth_date(self):
        v = self.cleaned_data["birth_date"]
        if v > date.today() or v.year < 1900:
            raise forms.ValidationError("Enter a valid date of birth. Future dates are not allowed.")
        return v

    def clean(self):
        d = super().clean()
        if all(d.get(k) for k in ("contact_number", "first_name", "last_name", "birth_date")):
            if contact_in_use(d["contact_number"], d["first_name"], d["last_name"], d["birth_date"]):
                self.add_error("contact_number", "This contact number is already registered to another patient.")
        return d


class StatusCheckForm(BootstrapMixin, forms.Form):
    reference = forms.CharField(max_length=20, label="Reference code", help_text="Example: ABI-261210-0001")

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class ContactVerifyForm(BootstrapMixin, forms.Form):
    """Confirms who is asking before they can change or cancel an appointment."""
    contact_number = forms.CharField(label="Contact number", widget=phone_widget(), validators=[validate_ph_mobile],
                                     help_text="The number you used when booking.")

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class FindReferenceForm(BootstrapMixin, forms.Form):
    """For patients who lost their reference code: prove who they are with details they gave when booking."""
    first_name = forms.CharField(max_length=80)
    last_name = forms.CharField(max_length=80)
    birth_date = forms.DateField(widget=dob_widget(), label="Date of birth", input_formats=[DATE_FORMAT])
    contact_number = forms.CharField(label="Contact number", widget=phone_widget(), validators=[validate_ph_mobile],
                                     help_text="The number you used when booking.")
    layout = [["first_name", "last_name"], ["birth_date", "contact_number"]]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class PatientEditForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Patient
        fields = ["first_name", "middle_name", "last_name", "contact_number", "email", "sex", "birth_date", "address"]
        widgets = {"contact_number": phone_widget(), "birth_date": dob_widget()}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["birth_date"].input_formats = [DATE_FORMAT]
        self.fields["contact_number"].validators.append(validate_ph_mobile)
        self._style()

    def clean(self):
        d = super().clean()
        if d.get("contact_number") and contact_in_use(d["contact_number"], exclude_pk=self.instance.pk):
            self.add_error("contact_number", "This contact number is already registered to another patient.")
        return d


class CategoryForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = ServiceCategory
        fields = ["name", "description", "order", "is_active"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class ServiceForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Service
        fields = ["category", "name", "code", "description", "order", "requires_doctor", "daily_limit", "slot_capacity",
                  "open_time", "close_time", "is_active"]
        widgets = {"open_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
                   "close_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M")}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def clean_code(self):
        code = self.cleaned_data["code"].strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{2,6}", code):
            raise forms.ValidationError("Use 2 to 6 letters or digits, no spaces or dashes.")
        if code != "SS" and Service.objects.filter(code=code).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another service already uses this serial number.")
        return code


class PurposeForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = AppointmentPurpose
        fields = ["name", "order", "is_active"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class ProviderForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Provider
        fields = ["user", "specialty", "services", "order", "is_head", "is_active"]
        widgets = {"services": forms.CheckboxSelectMultiple}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        from accounts.models import User
        self._style()
        self.fields["services"].widget.attrs["class"] = "form-check-input"
        self.fields["services"].queryset = Service.objects.filter(requires_doctor=True)
        self.fields["services"].required = True
        self.fields["services"].help_text = "The doctor only appears for the services you tick."
        self.fields["is_head"].label, self.fields["is_active"].label = "Head Doctor", "Active"
        self.fields["is_head"].help_text = ""
        qs = User.objects.filter(role=User.PROVIDER)
        if self.instance.pk:
            self.fields["user"].disabled = True
        else:
            qs = qs.filter(provider_profile__isnull=True)
        self.fields["user"].queryset = qs


class WorkingHoursForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = WorkingHours
        fields = ["weekday", "start_time", "end_time"]
        widgets = {"start_time": forms.TimeInput(attrs={"type": "time"}),
                   "end_time": forms.TimeInput(attrs={"type": "time"})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def clean(self):
        d = super().clean()
        if d.get("start_time") and d.get("end_time") and d["start_time"] >= d["end_time"]:
            raise forms.ValidationError("End time must be after start time.")
        return d


class TimeOffForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = TimeOff
        fields = ["start_date", "end_date", "reason"]
        widgets = {
            "start_date": forms.DateInput(format=DATE_FORMAT, attrs={"class": "js-date", "data-min-today": "1", "autocomplete": "off"}),
            "end_date": forms.DateInput(format=DATE_FORMAT, attrs={"class": "js-date", "data-min-today": "1", "autocomplete": "off"})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def clean(self):
        d = super().clean()
        if d.get("start_date") and d.get("end_date") and d["end_date"] < d["start_date"]:
            raise forms.ValidationError("End date cannot be before start date.")
        return d


class ExtraContactForm(BootstrapMixin, forms.Form):
    number = forms.CharField(label="Contact number", widget=phone_widget(), validators=[validate_ph_mobile])

    def __init__(self, *a, patient=None, **kw):
        super().__init__(*a, **kw)
        self.patient = patient
        self._style()

    def clean_number(self):
        n = self.cleaned_data["number"]
        if contact_in_use(n, exclude_pk=None) and not (self.patient and self.patient.contact_normalized == normalize_phone(n)):
            raise forms.ValidationError("This number is already registered.")
        return n
