"""Development-only sample data: the center's services and doctors, FAQ, purposes, and demo staff accounts.
Usage: python manage.py seed_demo      (refuses to run when DEBUG is False; safe to run again)"""
from datetime import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from accounts.models import User
from inquiries.models import FAQ
from scheduling.models import AppointmentPurpose, Provider, Service, ServiceCategory, WorkingHours

DEMO_PASSWORD = "DemoPass123!"   # development only. Never use these accounts in production.

# (category, [(service, serial no., description, needs a doctor, daily limit)])
CATALOG = [
    ("Drug Screening", [
        ("Drug Testing", "DT", "Screening for employment, school, or legal needs.", False, 20),
        ("Drug Dependency Examination (DDE)", "DDE", "Clinical assessment of substance dependency.", True, 20)]),
    ("Drug Abuse Treatment and Rehabilitation", [
        ("Alcohol Brief Intervention (ABI)", "ABI", "Short, focused counseling on alcohol use.", False, 20),
        ("AfterCare Program (ACP)", "ACP", "Continuing support after completing treatment.", False, 20),
        ("Outpatient Department (OPD) Program", "OPD", "Structured treatment while living at home.", False, 20),
        ("Residential", "RES", "Live-in treatment and rehabilitation care.", False, 20)]),
    ("Medical Consultation (YAKAP)", [
        ("Mental Health", "MH", "Consultation for mental health concerns.", True, 2),
        ("Medical Detoxification", "MD", "Medically supervised withdrawal care.", True, 20),
        ("Consultation", "CON", "General medical consultation.", True, 20)]),
    ("Telemedicine and Teletherapy", [
        ("Online Consultation", "OC", "Consult a provider remotely by video call.", True, 20),
        ("Online CBT", "CBT", "Cognitive behavioral therapy sessions online.", True, 20)]),
    ("Others", [
        ("Legal Services", "LS", "Assistance with court-related rehabilitation requirements.", False, 20),
        ("Psychological Test", "PT", "Standardized psychological evaluation.", False, 20)]),
]
IN_PERSON = ["Consultation", "Medical Detoxification", "Drug Dependency Examination (DDE)"]

# (username, first name, last name, services, weekdays (Mon=0), start, end)
DOCTORS = [
    ("dr.ordono", "Hervae", "Ordoño", IN_PERSON + ["Mental Health"], [0, 2, 4], time(8), time(11)),
    ("dr.anglo", "Jayson Joseph", "Anglo", IN_PERSON + ["Mental Health"], [0, 1, 2], time(13), time(16)),
    ("dr.salangad", "Bienvida", "Salangad", IN_PERSON, [1, 3], time(8), time(13)),
    ("dr.tolarba", "Shannah", "Tolarba", IN_PERSON, [0, 3], time(9), time(15)),
    ("dr.rubio", "Azrielle", "Rubio", IN_PERSON, [1, 4], time(8), time(16)),
    ("dr.batalla", "Rachelle", "Batalla", IN_PERSON, [2], time(8), time(15)),
    ("dr.basilio", "April", "Basilio", IN_PERSON, [0, 1, 2, 3, 4], time(15), time(16)),
    ("dr.fabia", "Brendell", "Fabia", ["Online Consultation", "Online CBT"], [1, 3], time(9), time(12)),
]
STAFF = [("admin1", "System", "Admin", User.ADMIN), ("frontdesk1", "Maria", "Santos", User.FRONT_DESK)]
PURPOSES = ["Consultation", "Follow-up", "Counseling", "Other"]     # placeholders; the System Admin can edit them
RENAMED = {"categories": {"Drug Abuse Treatment And Rehabilitation": "Drug Abuse Treatment and Rehabilitation",
                          "Telemedicine And Therapy": "Telemedicine and Teletherapy"},
           "services": {"Drug Testing (DT)": "Drug Testing", "Out Patient Department (OPD) Program": "Outpatient Department (OPD) Program"}}
OLD_DEMO = {"categories": ["Consultation", "Counseling", "Rehabilitation"],
            "services": ["General Consultation", "Follow-up Consultation", "Individual Counseling", "Family Counseling",
                         "Rehabilitation Program Intake", "Aftercare Session"],
            "doctors": ["doctor1", "doctor2"]}


class Command(BaseCommand):
    help = "Create demo data for development."

    def handle(self, *args, **opts):
        if not settings.DEBUG:
            raise CommandError("seed_demo only runs when DEBUG=True.")
        for old, new in RENAMED["categories"].items():           # spellings now follow the center's own list
            ServiceCategory.objects.filter(name=old).update(name=new)
        for old, new in RENAMED["services"].items():
            Service.objects.filter(name=old).update(name=new)
        services = {}
        for i, (cat, items) in enumerate(CATALOG):
            c, _ = ServiceCategory.objects.get_or_create(name=cat, defaults={"order": i})
            ServiceCategory.objects.filter(pk=c.pk).update(is_active=True, order=i)
            for j, (name, code, desc, needs_doctor, limit) in enumerate(items):
                s, created = Service.objects.get_or_create(category=c, name=name, defaults={"code": code})
                Service.objects.filter(pk=s.pk).update(code=code, description=desc, order=j, requires_doctor=needs_doctor, daily_limit=limit,
                                                       slot_capacity=1 if needs_doctor else 2, is_active=True)
                services[name] = s
        # earlier sample items are switched off (not deleted, because appointments may refer to them)
        ServiceCategory.objects.filter(name__in=OLD_DEMO["categories"]).update(is_active=False)
        Service.objects.filter(name__in=OLD_DEMO["services"]).exclude(pk__in=[s.pk for s in services.values()]).update(is_active=False)
        for username in OLD_DEMO["doctors"]:
            User.objects.filter(username=username).update(is_active=False)
            Provider.objects.filter(user__username=username).update(is_active=False)

        for name, first, last, role in [(u, f, l, r) for u, f, l, r in STAFF]:
            u, created = User.objects.get_or_create(username=name, defaults={
                "first_name": first, "last_name": last, "role": role, "email": f"{name}@example.com"})
            if created:
                u.set_password(DEMO_PASSWORD)
                u.save()
        for k, (username, first, last, svc_names, days, start, end) in enumerate(DOCTORS):
            u, created = User.objects.get_or_create(username=username, defaults={
                "first_name": first, "last_name": last, "role": User.PROVIDER, "email": f"{username}@example.com"})
            if created:
                u.set_password(DEMO_PASSWORD)
                u.save()
            p, _ = Provider.objects.get_or_create(user=u)
            Provider.objects.filter(pk=p.pk).update(order=k, is_active=True)
            u.is_active = True
            u.save(update_fields=["is_active"])
            p.services.set([services[n] for n in svc_names])
            if not p.hours.exists():
                for wd in days:
                    WorkingHours.objects.create(provider=p, weekday=wd, start_time=start, end_time=end)
        for i, n in enumerate(PURPOSES):
            AppointmentPurpose.objects.get_or_create(name=n, defaults={"order": i})
        for q, a, o in [("What are your clinic hours?", "Monday to Friday. Weekends are closed.", 1),
                        ("How do I check my appointment?", "Use the Check Appointment Status page with your reference code and contact number.", 2),
                        ("Can I cancel my appointment?", "Yes. Open Check Appointment Status, enter your details, and choose Cancel.", 3)]:
            FAQ.objects.get_or_create(question=q, defaults={"answer": a, "order": o})
        self.stdout.write(self.style.SUCCESS(
            "Demo data ready: services and doctors loaded.\n"
            f"Logins (password {DEMO_PASSWORD}): admin1, frontdesk1, and doctors dr.ordono, dr.anglo, dr.salangad, "
            "dr.tolarba, dr.rubio, dr.batalla, dr.basilio, dr.fabia"))
