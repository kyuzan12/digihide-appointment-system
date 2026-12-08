from django.conf import settings
from django.contrib import messages
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from accounts.decorators import role_required
from accounts.models import User
from audit.utils import client_ip, log
from core.ratelimit import too_many
from .forms import ContactForm, ReplyForm
from .models import FAQ, Inquiry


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


@role_required(User.FRONT_DESK)
def helpline(request):
    show = request.GET.get("show", "new")
    qs = Inquiry.objects.filter(replied_at__isnull=(show == "new")) if show in ("new", "replied") else Inquiry.objects.all()
    return render(request, "inquiries/helpline.html", {"page": Paginator(qs, 15).get_page(request.GET.get("page")), "show": show})


@role_required(User.FRONT_DESK)
def helpline_detail(request, pk):
    inq = get_object_or_404(Inquiry, pk=pk)
    form = ReplyForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        inq.reply, inq.replied_by, inq.replied_at = form.cleaned_data["reply"], request.user, timezone.now()
        inq.save()
        log(request, "inquiry_replied", f"inquiry #{inq.pk}")
        if "@" in inq.contact:   # email replies only; phone replies are done by staff outside the system
            send_mail("Reply from the Treatment and Rehabilitation Center", inq.reply, None, [inq.contact], fail_silently=True)
        messages.success(request, "Reply saved.")
        return redirect("staff_helpline")
    return render(request, "inquiries/helpline_detail.html", {"inq": inq, "form": form})
