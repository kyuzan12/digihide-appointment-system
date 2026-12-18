from base64 import b32encode
from secrets import token_bytes

from django.db import migrations, models

import scheduling.models


def populate_public_references(apps, schema_editor):
    appointments = apps.get_model("scheduling", "Appointment").objects.using(schema_editor.connection.alias)
    batch = []
    for appointment in appointments.only("pk").iterator(chunk_size=500):
        appointment.public_reference = b32encode(token_bytes(16)).decode("ascii").rstrip("=")
        batch.append(appointment)
        if len(batch) == 500:
            appointments.bulk_update(batch, ["public_reference"])
            batch.clear()
    appointments.bulk_update(batch, ["public_reference"])


class Migration(migrations.Migration):
    dependencies = [("scheduling", "0008_appointment_patient_group_and_more")]

    operations = [
        migrations.AddField(
            model_name="appointment",
            name="public_reference",
            field=models.CharField(max_length=26, editable=False, null=True),
        ),
        migrations.RunPython(populate_public_references, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="appointment",
            name="public_reference",
            field=models.CharField(max_length=26, editable=False, unique=True,
                                   default=scheduling.models.new_public_reference),
        ),
    ]
