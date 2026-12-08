from django.db import migrations

# Placeholder options for the "Purpose of appointment" dropdown. The System Admin can edit them in the app.
DEFAULTS = ["Consultation", "Follow-up", "Counseling", "Other"]


def add_defaults(apps, schema_editor):
    Purpose = apps.get_model("scheduling", "AppointmentPurpose")
    for i, name in enumerate(DEFAULTS):
        Purpose.objects.get_or_create(name=name, defaults={"order": i})


class Migration(migrations.Migration):
    dependencies = [("scheduling", "0002_schema_updates")]
    operations = [migrations.RunPython(add_defaults, migrations.RunPython.noop)]
