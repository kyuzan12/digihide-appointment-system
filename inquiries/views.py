from django.conf import settings
from django.contrib import messages
from django.core.mail import send_mail
from django.shortcuts import get_object_or_404, redirect, render

from accounts.decorators import role_required
from accounts.models import User
from audit.utils import client_ip, log
from scheduling.notify import notify_front_desk
from django.urls import reverse
from core.ratelimit import too_many
from .forms import ContactForm, ReplyForm
from .models import FAQ, Inquiry, InquiryReply


def help_page(request):
    form = ContactForm(request.POST or None)
    if request.method == "POST":
        if too_many("contact:" + (client_ip(request) or "?"), 5, 3600):
            messages.error(request, "Too many messages. Please try again later.")
        elif form.is_valid():
            inq = form.save()
            notify_front_desk(f"New helpline message from {inq.display_name}: {inq.message[:70]}", reverse("staff_helpline_detail", args=[inq.pk]))
            request.session["inquiry_code"] = inq.code       # lets this browser read the reply without an account
            return redirect("help_sent")
    return render(request, "inquiries/help.html", {"faqs": FAQ.objects.filter(is_active=True), "form": form})


def help_sent(request):
    code = request.session.get("inquiry_code")
    inq = Inquiry.objects.filter(code=code).first() if code else None
    if not inq:
        return redirect("help")
    return render(request, "inquiries/help_sent.html", {"inq": inq})


def help_thread(request):
    """Sender reads staff replies (and writes back) using the secret message code. No account needed."""
    ip = client_ip(request) or "?"
    if request.method == "POST" and request.POST.get("action") == "send":
        inq = Inquiry.objects.filter(code=request.session.get("inquiry_code", "")).first()
        form = ReplyForm(request.POST)
        if inq and form.is_valid() and not too_many("followup:" + ip, 20, 3600):
            InquiryReply.objects.create(inquiry=inq, text=form.cleaned_data["reply"].strip(), from_patient=True)
            notify_front_desk(f"{inq.display_name} replied on the helpline: {form.cleaned_data['reply'].strip()[:70]}", reverse("staff_helpline_detail", args=[inq.pk]))
        return redirect("help_thread")
    if request.method == "POST" and request.POST.get("action") == "close":
        request.session.pop("inquiry_code", None)
        return redirect("help_thread")
    error = None
    if request.method == "POST":
        code = request.POST.get("code", "").strip().upper().replace(" ", "")
        if too_many("thread:" + ip, 10, 15 * 60):
            error = "Too many attempts. Please wait a few minutes and try again."
        elif Inquiry.objects.filter(code=code).exists():
            request.session["inquiry_code"] = code
            return redirect("help_thread")
        else:
            error = "We could not find that code. Check it and try again."
    inq = (Inquiry.objects.prefetch_related("replies__by").filter(code=request.session.get("inquiry_code", "")).first()
           if request.session.get("inquiry_code") else None)
    return render(request, "inquiries/thread.html", {"inq": inq, "error": error, "form": ReplyForm()})


def _conversations(show):
    items = list(Inquiry.objects.prefetch_related("replies")[:500])
    if show == "new":
        items = [i for i in items if i.needs_reply]
    elif show == "replied":
        items = [i for i in items if not i.needs_reply]
    return items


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
    conversations = _conversations(show)
    conversations.sort(key=lambda i: i.last_activity, reverse=True)
    return render(request, "inquiries/helpline.html", {
        "page": conversations[:100], "show": show, "selected": selected, "form": ReplyForm(),
        "counts": {"new": sum(1 for i in _conversations("all") if i.needs_reply)}})
