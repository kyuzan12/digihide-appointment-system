"""Development-only sample data: services, doctors, working hours, FAQ, and one staff account per role.
Usage: python manage.py seed_demo      (refuses to run when DEBUG is False)"""
from datetime import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from accounts.models import User
from inquiries.models import FAQ
from scheduling.models import AppointmentPurpose, Provider, Service, ServiceCategory, WorkingHours

DEMO_PASSWORD = "DemoPass123!"   # development only. Never use these accounts in production.

CATALOG = {
    "Consultation": ["General Consultation", "Follow-up Consultation"],
    "Counseling": ["Individual Counseling", "Family Counseling"],
    "Rehabilitation": ["Rehabilitation Program Intake", "Aftercare Session"],
}
# Placeholder dropdown options. The System Admin can change them in the app (Appointment purposes).
PURPOSES = ["Consultation", "Follow-up", "Counseling", "Other"]
STAFF = [
    ("admin1", "System", "Admin", User.ADMIN),
    ("frontdesk1", "Maria", "Santos", User.FRONT_DESK),
    ("doctor1", "Juan", "Dela Cruz", User.PROVIDER),
    ("doctor2", "Ana", "Reyes", User.PROVIDER),
]


class Command(BaseCommand):
    help = "Create demo data for development."

    def handle(self, *args, **opts):
        if not settings.DEBUG:
            raise CommandError("seed_demo only runs when DEBUG=True.")
        services = []
        for i, (cat, names) in enumerate(CATALOG.items()):
            c, _ = ServiceCategory.objects.get_or_create(name=cat, defaults={"order": i})
            for n in names:
                s, _ = Service.objects.get_or_create(category=c, name=n)
                services.append(s)
        for i, name in enumerate(PURPOSES):
            AppointmentPurpose.objects.get_or_create(name=name, defaults={"order": i})
        for username, first, last, role in STAFF:
            u, created = User.objects.get_or_create(username=username, defaults={
                "first_name": first, "last_name": last, "role": role, "email": f"{username}@example.com"})
            if created:
                u.set_password(DEMO_PASSWORD)
                u.save()
            if role == User.PROVIDER:
                p, _ = Provider.objects.get_or_create(user=u, defaults={"specialty": "General Medicine", "is_head": username == "doctor1"})
                p.services.set(services)
                if not p.hours.exists():
                    for wd in range(5):
                        WorkingHours.objects.create(provider=p, weekday=wd, start_time=time(8), end_time=time(12))
                        WorkingHours.objects.create(provider=p, weekday=wd, start_time=time(13), end_time=time(17))
        for q, a, o in [("What are your clinic hours?", "Monday to Friday, 8:00 AM to 5:00 PM.", 1),
                        ("How do I check my appointment?", "Use the Check Appointment Status page with your reference code and contact number.", 2),
                        ("Can I cancel my appointment?", "Yes. Open Check Appointment Status, enter your details, and choose Cancel.", 3)]:
            FAQ.objects.get_or_create(question=q, defaults={"answer": a, "order": o})
        self.stdout.write(self.style.SUCCESS(
            f"Demo data ready. Staff logins: admin1, frontdesk1, doctor1, doctor2 (password: {DEMO_PASSWORD})"))
