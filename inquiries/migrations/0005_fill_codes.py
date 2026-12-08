import secrets

from django.db import migrations

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def fill(apps, schema_editor):
    """Give messages sent before this update a reply code too (staff can still read them in the inbox)."""
    Inquiry = apps.get_model("inquiries", "Inquiry")
    used = set(Inquiry.objects.exclude(code="").values_list("code", flat=True))
    for inq in Inquiry.objects.filter(code=""):
        while True:
            raw = "".join(secrets.choice(ALPHABET) for _ in range(8))
            code = f"HL-{raw[:4]}-{raw[4:]}"
            if code not in used:
                used.add(code)
                break
        inq.code = code
        inq.save(update_fields=["code"])


class Migration(migrations.Migration):
    dependencies = [("inquiries", "0004_feedback_round2")]
    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
