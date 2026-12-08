from django import forms

from accounts.forms import BootstrapMixin
from .models import FAQ, Inquiry


class ContactForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Inquiry
        fields = ["name", "contact", "message", "is_anonymous"]
        labels = {"is_anonymous": "Send anonymously", "contact": "Phone or email (optional)", "name": "Your name"}
        widgets = {"message": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def clean(self):
        d = super().clean()
        if d.get("is_anonymous"):          # anonymous means we do not keep who sent it
            d["name"], d["contact"] = "", ""
        return d


class ReplyForm(BootstrapMixin, forms.Form):
    reply = forms.CharField(widget=forms.Textarea(attrs={"rows": 4}), max_length=2000)

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class FAQForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = FAQ
        fields = ["question", "answer", "order", "is_active"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()
