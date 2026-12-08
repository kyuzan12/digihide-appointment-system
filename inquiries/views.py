from django.conf import settings
from django.contrib import messages
from django.core.mail import send_mail
from django.shortcuts import get_object_or_404, redirect, render

from accounts.decorators import role_required
from accounts.models import User
from audit.utils import client_ip, log
from core.ratelimit import too_many
from .forms import ContactForm, ReplyForm
from .models import FAQ, Inquiry, InquiryReply


def help_page(request):
    form = ContactForm(request.POST or None)
    if request.method == "POST":
        if too_many("contact:" + (client_ip(request) or "?"), 5, 3600):
            messages.error(request, "Too many messages. Please try again later.")
        elif form.is_valid():
            form.save()
            messages.success(request, "Thank you. Your message was sent to our staff.")
            return redirect("help")
    return render(request, "inquiries/help.html", {"faqs": FAQ.objects.filter(is_active=True), "form": form})


def _conversations(show):
    qs = Inquiry.objects.prefetch_related("replies")
    if show == "new":
        qs = qs.filter(replies__isnull=True)
    elif show == "replied":
        qs = qs.filter(replies__isnull=False).distinct()
    return qs


@role_required(User.FRONT_DESK)
def helpline(request, pk=None):
    """Messenger-style inbox: conversation list on the left, chat thread on the right."""
    show = request.GET.get("show", "all")
    show = show if show in ("all", "new", "replied") else "all"
    selected = get_object_or_404(Inquiry.objects.prefetch_related("replies", "replies__by"), pk=pk) if pk else None
    form = ReplyForm(request.POST or None)
    if request.method == "POST" and selected and form.is_valid():
        InquiryReply.objects.create(inquiry=selected, text=form.cleaned_data["reply"].strip(), by=request.user)
        log(request, "inquiry_replied", f"inquiry #{selected.pk}")
        if "@" in selected.contact:   # email replies only; phone replies are done by staff outside the system
            send_mail("Reply from the Treatment and Rehabilitation Center", form.cleaned_data["reply"], None,
                      [selected.contact], fail_silently=True)
        return redirect(f"{request.path}?show={show}")
    conversations = list(_conversations(show))
    conversations.sort(key=lambda i: i.last_activity, reverse=True)
    return render(request, "inquiries/helpline.html", {
        "page": conversations[:100], "show": show, "selected": selected, "form": ReplyForm(),
        "counts": {"all": Inquiry.objects.count(), "new": Inquiry.objects.filter(replies__isnull=True).count()}})
