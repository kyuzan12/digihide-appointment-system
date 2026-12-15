from django.db import migrations


def convert(apps, schema_editor):
    """Requests used to be flagged notes. They are now structured change requests with a status."""
    Note, Req = apps.get_model("scheduling", "AppointmentNote"), apps.get_model("scheduling", "ChangeRequest")
    for n in Note.objects.filter(is_request=True):
        Req.objects.create(appointment_id=n.appointment_id, kind="reschedule", requested_by_id=n.author_id,
                           reason=n.text[:300], status="closed" if n.resolved else "open")
        n.delete()


class Migration(migrations.Migration):
    dependencies = [("scheduling", "0005_services_doctors_requests")]
    operations = [migrations.RunPython(convert, migrations.RunPython.noop)]
