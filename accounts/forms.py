from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.password_validation import validate_password

from core.text import title_case
from .models import User


class BootstrapMixin:
    def _style(self):
        for f in self.fields.values():
            if f.label:
                f.label = title_case(f.label)
            w = f.widget
            extra = w.attrs.get("class", "")
            if isinstance(w, forms.CheckboxInput):
                base = "form-check-input"
            elif isinstance(w, forms.Select):
                base = "form-select"
            else:
                base = "form-control"
            w.attrs["class"] = f"{base} {extra}".strip()


class StaffLoginForm(BootstrapMixin, AuthenticationForm):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class StaffCreateForm(BootstrapMixin, forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput, help_text="At least 8 characters.")

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "role", "is_active"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def clean_password(self):
        pw = self.cleaned_data["password"]
        validate_password(pw)
        return pw

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password"])
        if commit:
            user.save()
        return user


class StaffEditForm(BootstrapMixin, forms.ModelForm):
    new_password = forms.CharField(widget=forms.PasswordInput, required=False,
                                   help_text="Leave blank to keep the current password.")

    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "role", "is_active"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def clean_new_password(self):
        pw = self.cleaned_data["new_password"]
        if pw:
            validate_password(pw)
        return pw

    def save(self, commit=True):
        user = super().save(commit=False)
        if self.cleaned_data.get("new_password"):
            user.set_password(self.cleaned_data["new_password"])
        if commit:
            user.save()
        return user


from django.contrib.auth.forms import PasswordChangeForm  # noqa: E402


class StaffPasswordChangeForm(BootstrapMixin, PasswordChangeForm):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()
