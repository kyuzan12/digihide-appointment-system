from django.conf import settings
import secrets

from django.db import models


class FAQ(models.Model):
    question = models.CharField(max_length=200)
    answer = models.TextField()
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["order", "id"]
        verbose_name = "FAQ"

    def __str__(self):
        return self.question


CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # no 0/O/1/I to avoid mix-ups


def new_code():
    while True:
        raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
        code = f"HL-{raw[:4]}-{raw[4:]}"
        if not Inquiry.objects.filter(code=code).exists():
            return code


class Inquiry(models.Model):
    """A message sent through Contact Us. Staff answer in a chat-style thread (see InquiryReply)."""
    name = models.CharField(max_length=120, blank=True)
    contact = models.CharField(max_length=120, blank=True, help_text="Phone or email, only if a reply is wanted.")
    message = models.TextField()
    is_anonymous = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    code = models.CharField(max_length=20, blank=True, db_index=True,
                            help_text="Secret code the sender uses to read replies (no account needed).")
    # Deprecated single-reply fields, replaced by InquiryReply (kept so no data is lost).
    reply = models.TextField(blank=True)
    replied_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    replied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "inquiries"

    @property
    def reply_list(self):
        return list(self.replies.all())          # uses prefetch_related("replies") when the view provides it

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = new_code()
        super().save(*args, **kwargs)

    @property
    def is_replied(self):
        return any(not r.from_patient for r in self.reply_list)

    @property
    def needs_reply(self):
        """True until staff answer, and again whenever the sender writes a follow-up."""
        replies = self.reply_list
        return (not replies) or replies[-1].from_patient

    @property
    def display_name(self):
        return "Anonymous" if self.is_anonymous else (self.name or "No name given")

    @property
    def initials(self):
        if self.is_anonymous or not self.name:
            return "?"
        return "".join(w[0] for w in self.name.split()[:2]).upper()

    @property
    def preview(self):
        replies = self.reply_list
        if not replies:
            return self.message
        return replies[-1].text if replies[-1].from_patient else f"You: {replies[-1].text}"

    @property
    def last_activity(self):
        replies = self.reply_list
        return replies[-1].created_at if replies else self.created_at


class InquiryReply(models.Model):
    inquiry = models.ForeignKey(Inquiry, on_delete=models.CASCADE, related_name="replies")
    text = models.TextField()
    from_patient = models.BooleanField(default=False)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
