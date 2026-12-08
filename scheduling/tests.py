from datetime import time, timedelta

from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from inquiries.models import Inquiry
from . import services as svc
from .models import Appointment, Patient, Provider, Service, ServiceCategory, WorkingHours


def pdata():
    """Patient fields only (what book_appointment expects as patient_data)."""
    from datetime import date
    keys = ("first_name", "middle_name", "last_name", "contact_number", "email", "sex", "address")
    return {**{k: PATIENT[k] for k in keys}, "birth_date": date(1990, 5, 1)}


def make_world():
    cat = ServiceCategory.objects.create(name="Consultation")
    service = Service.objects.create(category=cat, name="General Consultation")
    users = {r: User.objects.create_user(r, password="pw-12345-x", role=r, first_name=r.title())
             for r in (User.ADMIN, User.FRONT_DESK)}
    docs = []
    for n in (1, 2):
        u = User.objects.create_user(f"doc{n}", password="pw-12345-x", role=User.PROVIDER, first_name=f"Doc{n}")
        p = Provider.objects.create(user=u)
        p.services.add(service)
        for wd in range(7):
            WorkingHours.objects.create(provider=p, weekday=wd, start_time=time(8), end_time=time(12))
        docs.append(p)
    return service, users, docs


PATIENT = dict(first_name="Ana", middle_name="", last_name="Cruz", contact_number="0917 123 4567",
               email="", sex="female", birth_date="1990-05-01", address="Paranaque", purpose="Check-up", notes="")


class BookingFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.service, self.users, self.docs = make_world()
        self.day = (timezone.localdate() + timedelta(days=3))

    def _book(self, client, provider="any", start=None):
        client.post(reverse("book_service"), {"service": self.service.pk})
        client.post(reverse("book_doctor"), {"provider": provider})
        slots = svc.available_slots(self.service, self.day, None if provider == "any" else Provider.objects.get(pk=provider))
        start = start or slots[0]
        r = client.post(reverse("book_schedule"), {"start": start.isoformat()})
        assert r.status_code == 302, r.content
        client.post(reverse("book_details"), PATIENT)
        return client.post(reverse("book_review"))

    def test_full_public_flow_creates_pending_appointment(self):
        r = self._book(self.client)
        appt = Appointment.objects.get()
        self.assertRedirects(r, reverse("book_success", args=[appt.reference]))
        self.assertEqual(appt.status, Appointment.PENDING)
        self.assertRegex(appt.reference, r"^DH-\d{6}-\d{4}$")
        self.assertEqual(self.client.get(reverse("book_success", args=[appt.reference])).status_code, 200)

    def test_success_page_hidden_from_other_browsers(self):
        self._book(self.client)
        ref = Appointment.objects.get().reference
        from django.test import Client
        self.assertEqual(Client().get(reverse("book_success", args=[ref])).status_code, 404)

    def test_slot_slots_endpoint_and_double_booking(self):
        self._book(self.client, provider=self.docs[0].pk)
        taken = Appointment.objects.get().start
        self.assertNotIn(taken, svc.provider_slots(self.docs[0], self.day))
        with self.assertRaises(svc.SlotTaken):
            svc.book_appointment(service=self.service, provider=self.docs[0], start=taken,
                                 patient_data=pdata(),
                                 purpose="x")

    def test_any_available_spreads_across_doctors(self):
        start = svc.available_slots(self.service, self.day)[0]
        for _ in range(2):
            svc.book_appointment(service=self.service, provider=None, start=start,
                                 patient_data=pdata(), purpose="x")
        self.assertEqual(set(Appointment.objects.values_list("provider_id", flat=True)), {d.pk for d in self.docs})
        with self.assertRaises(svc.SlotTaken):   # third booking for the same time has nobody left
            svc.book_appointment(service=self.service, provider=None, start=start,
                                 patient_data=pdata(), purpose="x")

    def test_status_check_and_patient_cancel(self):
        self._book(self.client)
        appt = Appointment.objects.get()
        wrong = self.client.post(reverse("status_check"), {"reference": appt.reference, "contact_number": "09990000000"})
        self.assertContains(wrong, "No appointment found")
        ok = self.client.post(reverse("status_check"), {"reference": appt.reference.lower(), "contact_number": "+63 917 123 4567"})
        self.assertContains(ok, appt.reference)
        self.client.post(reverse("status_cancel"), {"reason": "Cannot come"})
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.CANCELLED)
        self.assertEqual(appt.cancel_reason, "Cannot come")

    def test_status_check_is_rate_limited(self):
        for _ in range(11):
            r = self.client.post(reverse("status_check"), {"reference": "DH-000000-0000", "contact_number": "09170000000"})
        self.assertContains(r, "Too many attempts")


class StaffTests(TestCase):
    def setUp(self):
        cache.clear()
        self.service, self.users, self.docs = make_world()
        self.day = timezone.localdate() + timedelta(days=2)
        start = svc.available_slots(self.service, self.day, self.docs[0])[0]
        self.appt = svc.book_appointment(service=self.service, provider=self.docs[0], start=start,
                                         patient_data=pdata(), purpose="x")

    def login(self, username):
        self.client.login(username=username, password="pw-12345-x")

    def test_anonymous_redirected_to_login(self):
        r = self.client.get(reverse("staff_appointments"))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/accounts/login/", r["Location"])

    def test_admin_cannot_see_patient_data(self):
        self.login("admin")
        self.assertEqual(self.client.get(reverse("staff_appointments")).status_code, 403)
        self.assertEqual(self.client.get(reverse("staff_patients")).status_code, 403)
        self.assertContains(self.client.get(reverse("staff_dashboard")), "System usage only")

    def test_front_desk_lifecycle(self):
        self.login("front_desk")
        act = reverse("staff_appointment_action", args=[self.appt.pk])
        self.client.post(act, {"to": "approved"})
        self.appt.refresh_from_db(); self.assertEqual(self.appt.status, "approved")
        self.client.post(act, {"to": "cancelled"})     # no reason: rejected
        self.appt.refresh_from_db(); self.assertEqual(self.appt.status, "approved")
        self.client.post(act, {"to": "completed"})
        self.appt.refresh_from_db(); self.assertEqual(self.appt.status, "completed")
        self.client.post(act, {"to": "approved"})       # final status: cannot go back
        self.appt.refresh_from_db(); self.assertEqual(self.appt.status, "completed")
        self.assertEqual(self.appt.log.count(), 3)

    def test_reschedule_then_approve(self):
        self.login("front_desk")
        new = svc.available_slots(self.service, self.day, self.docs[1])[3]
        self.client.post(reverse("staff_appointment_reschedule", args=[self.appt.pk]),
                         {"provider": self.docs[1].pk, "start": new.isoformat(), "reason": "Doctor swap"})
        self.appt.refresh_from_db()
        self.assertEqual((self.appt.status, self.appt.provider), ("rescheduled", self.docs[1]))
        self.client.post(reverse("staff_appointment_action", args=[self.appt.pk]), {"to": "approved"})
        self.appt.refresh_from_db(); self.assertEqual(self.appt.status, "approved")

    def test_provider_scope_and_limited_actions(self):
        svc.change_status(self.appt, "approved", user=self.users["front_desk"])
        self.login("doc2")      # not this appointment's doctor
        self.assertEqual(self.client.get(reverse("staff_appointment_detail", args=[self.appt.pk])).status_code, 404)
        self.client.logout(); self.login("doc1")
        self.assertEqual(self.client.get(reverse("staff_appointment_detail", args=[self.appt.pk])).status_code, 200)
        r = self.client.post(reverse("staff_appointment_action", args=[self.appt.pk]), {"to": "cancelled", "reason": "x"})
        self.appt.refresh_from_db(); self.assertEqual(self.appt.status, "approved")   # provider cannot cancel
        self.client.post(reverse("staff_appointment_action", args=[self.appt.pk]), {"to": "no_show"})
        self.appt.refresh_from_db(); self.assertEqual(self.appt.status, "no_show")
        self.assertEqual(self.client.get(reverse("staff_availability")).status_code, 200)
        self.assertEqual(self.client.get(reverse("staff_book_service")).status_code, 403)

    def test_walk_in_booking_is_approved(self):
        self.login("front_desk")
        c = self.client
        c.post(reverse("staff_book_service"), {"service": self.service.pk})
        c.post(reverse("staff_book_doctor"), {"provider": "any"})
        slot = svc.available_slots(self.service, self.day, None, staff=True)[5]
        c.post(reverse("staff_book_schedule"), {"start": slot.isoformat()})
        c.post(reverse("staff_book_details"), {**PATIENT, "first_name": "Walk", "last_name": "In"})
        c.post(reverse("staff_book_review"))
        walk = Appointment.objects.get(patient__last_name="In")
        self.assertEqual((walk.status, walk.source, walk.created_by), ("approved", "staff", self.users["front_desk"]))

    def test_admin_creates_staff_and_audit_logs(self):
        self.login("admin")
        r = self.client.post(reverse("accounts:staff_create"), {"username": "nurse9", "first_name": "N", "last_name": "N",
                             "email": "", "role": "front_desk", "is_active": "on", "password": "Str0ng-Pass-77"})
        self.assertTrue(User.objects.filter(username="nurse9").exists())
        self.assertContains(self.client.get(reverse("audit_trail")), "staff_created")
        for name in ("categories_list", "services_list", "providers_list", "faqs_list", "accounts:staff_list"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("providers_create")).status_code, 200)

    def test_calendar_and_lists_render(self):
        self.login("front_desk")
        for name in ("staff_dashboard", "staff_calendar", "staff_appointments", "staff_availability", "staff_patients", "staff_helpline"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("staff_patient_detail", args=[self.appt.patient.pk])).status_code, 200)

    def test_helpline_anonymous_and_reply(self):
        cache.clear()
        self.client.post(reverse("help"), {"name": "Secret", "contact": "a@b.com", "message": "Hello", "is_anonymous": "on"})
        inq = Inquiry.objects.get()
        self.assertEqual((inq.name, inq.contact), ("", ""))
        self.login("front_desk")
        self.client.post(reverse("staff_helpline_detail", args=[inq.pk]), {"reply": "Thanks"})
        inq.refresh_from_db(); self.assertTrue(inq.is_replied)
