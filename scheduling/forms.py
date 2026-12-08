from datetime import date

from django import forms

from accounts.forms import BootstrapMixin
from .models import Patient, ServiceCategory, Service, Provider, WorkingHours, TimeOff, normalize_phone


class PatientDetailsForm(BootstrapMixin, forms.Form):
    first_name = forms.CharField(max_length=80)
    middle_name = forms.CharField(max_length=80, required=False)
    last_name = forms.CharField(max_length=80)
    contact_number = forms.CharField(max_length=30, label="Contact number",
                                     help_text="Used to check your appointment status later.")
    email = forms.EmailField(required=False, label="Email (optional)")
    sex = forms.ChoiceField(choices=[("", "Select...")] + Patient.SEX_CHOICES)
    birth_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}), label="Date of birth")
    address = forms.CharField(max_length=255)
    purpose = forms.CharField(max_length=200, label="Purpose of appointment")
    notes = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), required=False, label="Notes for staff (optional)")

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def clean_contact_number(self):
        v = self.cleaned_data["contact_number"]
        if len(normalize_phone(v)) < 10:
            raise forms.ValidationError("Enter a valid contact number (at least 10 digits).")
        return v

    def clean_birth_date(self):
        v = self.cleaned_data["birth_date"]
        if v > date.today() or v.year < 1900:
            raise forms.ValidationError("Enter a valid date of birth.")
        return v


class StatusCheckForm(BootstrapMixin, forms.Form):
    reference = forms.CharField(max_length=20, label="Reference code", help_text="Example: DH-250617-0842")
    contact_number = forms.CharField(max_length=30, label="Contact number")

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class PatientEditForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Patient
        fields = ["first_name", "middle_name", "last_name", "contact_number", "email", "sex", "birth_date", "address"]
        widgets = {"birth_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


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
        fields = ["category", "name", "is_active"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class ProviderForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Provider
        fields = ["user", "specialty", "services", "is_head", "is_active"]
        widgets = {"services": forms.CheckboxSelectMultiple}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        from accounts.models import User
        self._style()
        self.fields["services"].widget.attrs["class"] = "form-check-input"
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
        widgets = {"start_date": forms.DateInput(attrs={"type": "date"}),
                   "end_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def clean(self):
        d = super().clean()
        if d.get("start_date") and d.get("end_date") and d["end_date"] < d["start_date"]:
            raise forms.ValidationError("End date cannot be before start date.")
        return d
