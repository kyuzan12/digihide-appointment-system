from django.db import migrations


def copy_replies(apps, schema_editor):
    """Move single replies saved by the first version into the new chat-style reply list."""
    Inquiry, Reply = apps.get_model("inquiries", "Inquiry"), apps.get_model("inquiries", "InquiryReply")
    for inq in Inquiry.objects.exclude(reply=""):
        if not Reply.objects.filter(inquiry=inq).exists():
            r = Reply.objects.create(inquiry=inq, text=inq.reply, by_id=inq.replied_by_id)
            if inq.replied_at:
                Reply.objects.filter(pk=r.pk).update(created_at=inq.replied_at)


class Migration(migrations.Migration):
    dependencies = [("inquiries", "0002_schema_updates")]
    operations = [migrations.RunPython(copy_replies, migrations.RunPython.noop)]
