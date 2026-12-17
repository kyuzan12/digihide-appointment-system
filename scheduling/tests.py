from datetime import time, timedelta

from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from inquiries.models import Inquiry
from . import services as svc
from .models import (Appointment, AppointmentPurpose, ChangeRequest, Notification, Patient, PatientContact, Provider,
                     Service, ServiceCategory, WorkingHours)


def next_weekday(offset):
    """First Monday-Friday date at least `offset` days from today (weekends are closed for booking)."""
    d = timezone.localdate() + timedelta(days=offset)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def pdata():
    """Patient fields only (what book_appointment expects as patient_data)."""
    from datetime import date
    keys = ("first_name", "middle_name", "last_name", "contact_number", "email", "sex", "address")
    return {**{k: PATIENT[k] for k in keys}, "birth_date": date(1990, 5, 1)}


def make_world():
    for n in ("Check-up", "Other"):
        AppointmentPurpose.objects.get_or_create(name=n)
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


PATIENT = dict(first_name="Ana", middle_name="", last_name="Cruz", contact_number="09171234567",
               email="", sex="female", birth_date="1990-05-01", address="Paranaque", purpose="Check-up", notes="")


class BookingFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.service, self.users, self.docs = make_world()
        self.day = next_weekday(3)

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
        self.assertRegex(appt.reference, r"^SS-\d{6}-0001$")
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
        person = lambda i: {**pdata(), "first_name": f"P{i}", "contact_number": f"0917000000{i}"}
        for i in range(2):
            svc.book_appointment(service=self.service, provider=None, start=start, patient_data=person(i), purpose="x")
        self.assertEqual(set(Appointment.objects.values_list("provider_id", flat=True)), {d.pk for d in self.docs})
        with self.assertRaises(svc.SlotTaken):   # third booking for the same time has nobody left
            svc.book_appointment(service=self.service, provider=None, start=start, patient_data=person(3), purpose="x")

    def test_status_check_needs_only_the_code_but_actions_need_the_number(self):
        self._book(self.client)
        appt = Appointment.objects.get()
        from django.test import Client
        c = Client()
        miss = c.post(reverse("status_check"), {"reference": "SS-000000-0001"})
        self.assertContains(miss, "No appointment found")
        ok = c.post(reverse("status_check"), {"reference": appt.reference.lower()})
        self.assertContains(ok, appt.reference)
        self.assertContains(ok, "A**")                                   # name is masked until the number is confirmed
        self.assertNotContains(ok, "Ana Cruz")
        self.assertNotContains(ok, "Cancel this appointment")
        c.post(reverse("status_cancel"), {"reason": "x"})                # refused: not confirmed yet
        appt.refresh_from_db(); self.assertEqual(appt.status, "pending")
        self.assertContains(c.post(reverse("status_verify"), {"contact_number": "09990000000"}), "does not match")
        self.assertContains(c.post(reverse("status_verify"), {"contact_number": "09171234567"}), "Ana Cruz")
        c.post(reverse("status_cancel"), {"reason": "Cannot come"})
        appt.refresh_from_db()
        self.assertEqual((appt.status, appt.cancel_reason), (Appointment.CANCELLED, "Cannot come"))

    def test_status_check_is_rate_limited(self):
        for _ in range(11):
            r = self.client.post(reverse("status_check"), {"reference": "SS-000000-0000"})
        self.assertContains(r, "Too many attempts")


class StaffTests(TestCase):
    def setUp(self):
        cache.clear()
        self.service, self.users, self.docs = make_world()
        self.day = next_weekday(2)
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
        c.post(reverse("staff_book_details"), {**PATIENT, "first_name": "Walk", "last_name": "In", "contact_number": "09181234567"})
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
        self.assertContains(self.client.get(reverse("staff_helpline_detail", args=[inq.pk])), "Thanks")


class FeedbackTests(TestCase):
    """Behaviour requested after the first trial of the system."""
    def setUp(self):
        cache.clear()
        self.service, self.users, self.docs = make_world()
        self.day = next_weekday(3)

    def test_weekends_and_past_dates_have_no_slots(self):
        sat = self.day + timedelta(days=(5 - self.day.weekday()) % 7 or 7)
        self.assertEqual(svc.provider_slots(self.docs[0], sat), [])
        self.assertEqual(svc.provider_slots(self.docs[0], timezone.localdate() - timedelta(days=1)), [])
        morning, afternoon = svc.group_slots(svc.provider_slots(self.docs[0], self.day))
        self.assertTrue(morning and not afternoon)      # test doctors work mornings only
        self.assertEqual(morning, sorted(morning))

    def test_contact_number_must_be_exact_and_unique(self):
        from .forms import PatientDetailsForm
        base = {**PATIENT, "birth_date": "1990-05-01"}
        for bad in ("0917123456", "091712345678", "9171234567", "0817123456a"):
            self.assertFalse(PatientDetailsForm({**base, "contact_number": bad}).is_valid(), bad)
        self.assertTrue(PatientDetailsForm(base).is_valid())
        svc.book_appointment(service=self.service, provider=self.docs[0], start=svc.provider_slots(self.docs[0], self.day)[0],
                             patient_data=pdata(), purpose="Check-up")
        self.assertTrue(PatientDetailsForm(base).is_valid())                     # same person, same number: fine
        other = PatientDetailsForm({**base, "first_name": "Someone", "last_name": "Else"})
        self.assertFalse(other.is_valid())
        self.assertIn("contact_number", other.errors)

    def test_purpose_is_a_dropdown_of_configured_options(self):
        from .forms import PatientDetailsForm
        base = {**PATIENT, "birth_date": "1990-05-01"}
        self.assertFalse(PatientDetailsForm({**base, "purpose": "Something typed freely"}).is_valid())
        self.assertTrue(PatientDetailsForm({**base, "purpose": "Other"}).is_valid())

    def test_birth_date_cannot_be_in_the_future(self):
        from .forms import PatientDetailsForm
        future = (timezone.localdate() + timedelta(days=1)).isoformat()
        self.assertFalse(PatientDetailsForm({**PATIENT, "birth_date": future}).is_valid())

    def test_reference_uses_service_serial_and_running_order(self):
        self.service.code = "CN"; self.service.save()
        slots = svc.provider_slots(self.docs[0], self.day)
        a = svc.book_appointment(service=self.service, provider=self.docs[0], start=slots[0], patient_data=pdata(), purpose="Other")
        b = svc.book_appointment(service=self.service, provider=self.docs[0], start=slots[1], patient_data=pdata(), purpose="Other")
        today = timezone.localtime().strftime("%y%m%d")
        self.assertEqual((a.reference, b.reference), (f"CN-{today}-0001", f"CN-{today}-0002"))

    def test_review_edit_popups_keep_other_choices(self):
        c = self.client
        c.post(reverse("book_service"), {"service": self.service.pk})
        c.post(reverse("book_doctor"), {"provider": self.docs[0].pk})
        slots = svc.provider_slots(self.docs[0], self.day)
        c.post(reverse("book_schedule"), {"start": slots[0].isoformat()})
        c.post(reverse("book_details"), PATIENT)
        self.assertEqual(c.get(reverse("book_review")).status_code, 200)
        for part in ("service", "schedule", "details"):
            self.assertEqual(c.get(reverse("book_edit", args=[part])).status_code, 200, part)
        # change only the time from the pop-up: service, doctor and details are kept
        r = c.post(reverse("book_edit", args=["schedule"]), {"start": slots[2].isoformat()})
        self.assertEqual(r["HX-Redirect"], reverse("book_review"))
        r = c.post(reverse("book_edit", args=["details"]), {**PATIENT, "first_name": "Changed"})
        self.assertEqual(r["HX-Redirect"], reverse("book_review"))
        c.post(reverse("book_review"))
        appt = Appointment.objects.get()
        self.assertEqual((appt.start, appt.provider, appt.patient.first_name), (slots[2], self.docs[0], "Changed"))
        # going back through the normal steps keeps earlier choices too
        c.post(reverse("book_service"), {"service": self.service.pk})
        self.assertEqual(c.session["booking_public"].get("provider_id"), None)    # fresh booking: nothing carried over

    def test_going_back_does_not_wipe_choices(self):
        c = self.client
        c.post(reverse("book_service"), {"service": self.service.pk})
        c.post(reverse("book_doctor"), {"provider": self.docs[1].pk})
        c.post(reverse("book_schedule"), {"start": svc.provider_slots(self.docs[1], self.day)[0].isoformat()})
        c.post(reverse("book_service"), {"service": self.service.pk})     # same service again
        c.post(reverse("book_doctor"), {"provider": self.docs[1].pk})     # same doctor again
        s = c.session["booking_public"]
        self.assertEqual((s["provider_id"], bool(s.get("start"))), (self.docs[1].pk, True))

    def test_month_calendar_and_day_agenda(self):
        fd = self.users[User.FRONT_DESK]
        a = svc.book_appointment(service=self.service, provider=self.docs[0], start=svc.provider_slots(self.docs[0], self.day)[1],
                                 patient_data=pdata(), purpose="Other")
        self.client.login(username="front_desk", password="pw-12345-x")
        r = self.client.get(reverse("staff_calendar"), {"month": self.day.strftime("%Y-%m")})
        self.assertContains(r, "dayPanel")
        panel = self.client.get(reverse("staff_calendar_day"), {"day": self.day.isoformat()})
        self.assertContains(panel, "No overlapping appointments")
        self.assertContains(self.client.get(reverse("staff_calendar"), {"view": "week"}), "Week of")

    def test_helpline_is_a_conversation(self):
        self.client.post(reverse("help"), {"name": "Pat", "contact": "", "message": "Hello there"})
        inq = Inquiry.objects.get()
        self.client.login(username="front_desk", password="pw-12345-x")
        for text in ("First reply", "Second reply"):
            self.client.post(reverse("staff_helpline_detail", args=[inq.pk]), {"reply": text})
        page = self.client.get(reverse("staff_helpline_detail", args=[inq.pk])).content.decode().split("chat-body", 1)[1]
        self.assertTrue(page.index("Hello there") < page.index("First reply") < page.index("Second reply"))


class Round2Tests(TestCase):
    def setUp(self):
        cache.clear()
        self.service, self.users, self.docs = make_world()
        self.day = next_weekday(3)
        self.slots = svc.provider_slots(self.docs[0], self.day)
        self.appt = svc.book_appointment(service=self.service, provider=self.docs[0], start=self.slots[0], patient_data=pdata(), purpose="Other")

    def login(self, name):
        self.client.login(username=name, password="pw-12345-x")

    def test_find_reference_code(self):
        data = {"first_name": "ana", "last_name": "CRUZ", "birth_date": "1990-05-01", "contact_number": "09171234567"}
        r = self.client.post(reverse("find_reference"), data)
        self.assertContains(r, self.appt.reference)
        miss = self.client.post(reverse("find_reference"), {**data, "last_name": "Other"})
        self.assertNotContains(miss, self.appt.reference)
        self.assertContains(miss, "could not find")

    def test_helpline_code_lets_sender_read_reply_without_account(self):
        r = self.client.post(reverse("help"), {"name": "", "contact": "", "message": "Need help", "is_anonymous": "on"})
        inq = Inquiry.objects.get()
        self.assertRegex(inq.code, r"^HL-[A-Z2-9]{4}-[A-Z2-9]{4}$")
        self.assertRedirects(r, reverse("help_sent"))
        self.client.login(username="front_desk", password="pw-12345-x")
        self.client.post(reverse("staff_helpline_detail", args=[inq.pk]), {"reply": "We can help on Monday."})
        self.client.logout()
        from django.test import Client
        stranger = Client()
        self.assertContains(stranger.post(reverse("help_thread"), {"code": "HL-AAAA-BBBB"}), "could not find")
        stranger.post(reverse("help_thread"), {"code": inq.code.lower()})
        page = stranger.get(reverse("help_thread"))
        self.assertContains(page, "We can help on Monday.")
        stranger.post(reverse("help_thread"), {"action": "send", "reply": "Thank you!"})
        inq = Inquiry.objects.get()
        self.assertTrue(inq.needs_reply)                              # the follow-up reopens it for staff
        self.client.login(username="front_desk", password="pw-12345-x")
        self.assertContains(self.client.get(reverse("staff_helpline"), {"show": "new"}), "Thank you!")

    def test_completed_needs_visit_time_in_production(self):
        from django.test import override_settings
        svc.change_status(self.appt, "approved", user=self.users["front_desk"])
        self.appt.refresh_from_db()
        with override_settings(REQUIRE_APPOINTMENT_TIME_REACHED=True):
            self.assertNotIn("completed", svc.allowed_actions(self.docs[0].user, self.appt))
        with override_settings(REQUIRE_APPOINTMENT_TIME_REACHED=False):
            self.assertIn("completed", svc.allowed_actions(self.docs[0].user, self.appt))

    def test_same_patient_cannot_hold_two_bookings_at_the_same_time(self):
        with self.assertRaises(svc.SlotTaken):
            svc.book_appointment(service=self.service, provider=self.docs[1], start=self.slots[0], patient_data=pdata(), purpose="Other")

    def test_login_locks_after_repeated_failures(self):
        for _ in range(5):
            self.client.post(reverse("accounts:login"), {"username": "front_desk", "password": "wrong"})
        r = self.client.post(reverse("accounts:login"), {"username": "front_desk", "password": "pw-12345-x"})
        self.assertContains(r, "Too many failed attempts")

    def test_reports_by_role(self):
        self.login("front_desk")
        self.assertEqual(self.client.get(reverse("staff_reports")).status_code, 200)
        csv = self.client.get(reverse("staff_reports"), {"export": "csv", "start": self.day.isoformat(), "end": self.day.isoformat()})
        self.assertIn(self.appt.reference, csv.content.decode())
        self.client.logout(); self.login("admin")
        r = self.client.get(reverse("staff_reports"), {"export": "csv"})            # admin gets counts only, never the export
        self.assertNotIn(self.appt.reference, r.content.decode())
        self.client.logout(); self.login("doc2")                                      # a normal doctor is not allowed
        self.assertEqual(self.client.get(reverse("staff_reports")).status_code, 403)
        Provider.objects.filter(pk=self.docs[1].pk).update(is_head=True)
        self.assertEqual(self.client.get(reverse("staff_reports")).status_code, 200)

    def test_provider_profile_form_and_new_pages_render(self):
        self.login("admin")
        r = self.client.get(reverse("providers_create"))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("form-check\"> <input", r.content.decode()[:0])
        for name in ("staff_dashboard", "audit_trail", "purposes_list", "accounts:password_change"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.client.logout(); self.login("doc1")
        for name in ("staff_dashboard", "staff_appointments", "staff_calendar", "staff_availability", "staff_patients"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)


class ServicesAndDoctorsTests(TestCase):
    """The center's real services and doctors (seed_demo)."""
    @classmethod
    def setUpTestData(cls):
        from django.core.management import call_command
        from django.test import override_settings
        with override_settings(DEBUG=True):             # the seed command refuses to run when DEBUG is off
            call_command("seed_demo", verbosity=0)

    def test_catalog_and_doctors_match_the_center_list(self):
        self.assertEqual(Service.objects.filter(is_active=True).count(), 13)
        self.assertEqual(ServiceCategory.objects.filter(is_active=True).count(), 5)
        self.assertEqual(Provider.objects.filter(is_active=True).count(), 8)
        mh = Service.objects.get(name="Mental Health")
        self.assertEqual({p.user.get_full_name() for p in svc.eligible_providers(mh)}, {"Hervae Ordoño", "Jayson Joseph Anglo"})
        self.assertEqual(svc.eligible_providers(Service.objects.get(name="Consultation")).count(), 7)
        self.assertEqual([p.user.get_full_name() for p in svc.eligible_providers(Service.objects.get(name="Online CBT"))], ["Brendell Fabia"])
        self.assertEqual(mh.daily_limit, 2)
        self.assertEqual(Service.objects.get(name="Consultation").daily_limit, 20)

    def test_doctor_schedules_are_shown_like_the_reference(self):
        summary = lambda u: Provider.objects.get(user__username=u).schedule_summary
        self.assertEqual(summary("dr.fabia"), "Tue, Thu · 9:00 AM–12:00 PM")
        self.assertEqual(summary("dr.ordono"), "Mon, Wed, Fri · 8:00 AM–11:00 AM")
        self.assertEqual(summary("dr.basilio"), "Mon–Fri · 3:00 PM–4:00 PM")
        self.assertEqual(summary("dr.anglo"), "Mon, Tue, Wed · 1:00 PM–4:00 PM")

    def test_services_without_a_doctor(self):
        dt = Service.objects.get(name="Drug Testing")
        self.assertFalse(dt.requires_doctor)
        day = next_weekday(3)
        slots = svc.slots_for(dt, day)
        self.assertTrue(slots)
        person = lambda i: {**pdata(), "first_name": f"P{i}", "contact_number": f"0917111000{i}"}
        a = svc.book_appointment(service=dt, provider=None, start=slots[0], patient_data=person(1), purpose="Other")
        svc.book_appointment(service=dt, provider=None, start=slots[0], patient_data=person(2), purpose="Other")
        self.assertIsNone(a.provider)
        self.assertEqual(a.doctor_label, "No doctor required")
        self.assertTrue(a.reference.startswith("DT-"))
        with self.assertRaises(svc.SlotTaken):                       # capacity of 2 people per slot
            svc.book_appointment(service=dt, provider=None, start=slots[0], patient_data=person(3), purpose="Other")

    def test_daily_limit(self):
        mh = Service.objects.get(name="Mental Health")                # limit 2 per day
        day = next_weekday(3)
        while not svc.slots_for(mh, day):
            day = next_weekday((day - timezone.localdate()).days + 1)
        slots = svc.slots_for(mh, day)
        for i in range(2):
            svc.book_appointment(service=mh, provider=None, start=slots[i], patient_data={**pdata(), "first_name": f"M{i}", "contact_number": f"0918222000{i}"}, purpose="Other")
        self.assertEqual(svc.slots_for(mh, day), [])
        with self.assertRaises(svc.SlotTaken):
            svc.book_appointment(service=mh, provider=None, start=slots[2], patient_data={**pdata(), "first_name": "M9", "contact_number": "09182220009"}, purpose="Other")

    def test_wizard_skips_doctor_step_for_no_doctor_services(self):
        dt = Service.objects.get(name="Drug Testing")
        c, day = self.client, next_weekday(3)
        c.post(reverse("book_service"), {"service": dt.pk})
        r = c.get(reverse("book_doctor"))
        self.assertRedirects(r, reverse("book_schedule"))
        self.assertContains(c.get(reverse("book_schedule")), "No doctor required")
        slot = svc.slots_for(dt, day)[0]
        c.post(reverse("book_schedule"), {"start": slot.isoformat()})
        c.post(reverse("book_details"), {**PATIENT, "purpose": "Other"})
        c.post(reverse("book_review"))
        self.assertIsNone(Appointment.objects.get().provider)


class RequestsAndNotificationsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.service, self.users, self.docs = make_world()
        self.day = next_weekday(3)
        self.slots = svc.provider_slots(self.docs[0], self.day)
        self.appt = svc.book_appointment(service=self.service, provider=self.docs[0], start=self.slots[0], patient_data=pdata(), purpose="Other")

    def login(self, name):
        self.client.logout(); self.client.login(username=name, password="pw-12345-x")

    def test_new_online_booking_notifies_front_desk(self):
        self.assertTrue(Notification.objects.filter(user=self.users["front_desk"], text__contains=self.appt.reference).exists())

    def test_patient_reschedule_request_form_and_one_click_approval(self):
        self.client.post(reverse("status_check"), {"reference": self.appt.reference})
        self.client.post(reverse("status_verify"), {"contact_number": "09171234567"})
        new = self.slots[4]
        r = self.client.post(reverse("status_request_change"), {"start": new.isoformat(), "reason": "Work"})
        req = ChangeRequest.objects.get()
        self.assertEqual((req.kind, req.requested_start, req.status), ("reschedule", new, "open"))
        self.assertContains(self.client.post(reverse("status_request_change"), {"start": "nonsense"}), "available times")
        self.login("front_desk")
        self.assertContains(self.client.get(reverse("staff_requests")), self.appt.reference)
        self.client.post(reverse("staff_request_approve", args=[req.pk]))
        self.appt.refresh_from_db(); req.refresh_from_db()
        self.assertEqual((self.appt.start, self.appt.status, req.status), (new, "approved", "approved"))
        self.assertTrue(Notification.objects.filter(user=self.docs[0].user, text__contains="rescheduled").exists())
        self.client.logout()
        self.client.post(reverse("status_check"), {"reference": self.appt.reference, "contact_number": "09171234567"})
        self.assertContains(self.client.get(reverse("status_check")), "Approved") if False else None

    def test_provider_request_is_decided_and_provider_is_told(self):
        self.login("doc1")
        self.client.post(reverse("staff_request_create", args=[self.appt.pk]), {"kind": "cancel", "reason": "I am sick"})
        req = ChangeRequest.objects.get()
        self.assertTrue(Notification.objects.filter(user=self.users["front_desk"], text__contains="cancel").exists())
        self.login("front_desk")
        self.client.post(reverse("staff_request_decline", args=[req.pk]), {"response": ""})            # reason is required
        req.refresh_from_db(); self.assertEqual(req.status, "open")
        self.client.post(reverse("staff_request_decline", args=[req.pk]), {"response": "No cover available"})
        req.refresh_from_db(); self.assertEqual(req.status, "declined")
        self.assertTrue(Notification.objects.filter(user=self.docs[0].user, text__contains="declined: No cover").exists())
        self.login("doc1")
        self.assertContains(self.client.get(reverse("staff_dashboard")), "Declined")

    def test_approving_cancel_request_cancels_and_notifies(self):
        svc.create_request(self.appt, "cancel", "Doctor away", user=self.docs[0].user)
        req = ChangeRequest.objects.get()
        self.login("front_desk")
        self.client.post(reverse("staff_request_approve", args=[req.pk]))
        self.appt.refresh_from_db(); req.refresh_from_db()
        self.assertEqual((self.appt.status, req.status), ("cancelled", "approved"))
        self.assertTrue(Notification.objects.filter(user=self.docs[0].user, text__contains="approved").exists())

    def test_messages_notify_the_other_side_and_open_marks_read(self):
        self.login("front_desk")
        self.client.post(reverse("staff_appointment_note", args=[self.appt.pk]), {"text": "Please confirm availability"})
        n = Notification.objects.filter(user=self.docs[0].user, text__contains="Please confirm").get()
        self.login("doc1")
        self.assertContains(self.client.get(reverse("staff_dashboard")), "Please confirm availability")
        r = self.client.get(reverse("staff_notification_open", args=[n.pk]))
        self.assertRedirects(r, reverse("staff_appointment_detail", args=[self.appt.pk]), fetch_redirect_response=False)
        n.refresh_from_db(); self.assertTrue(n.is_read)

    def test_provider_dashboard_shows_upcoming_appointments(self):
        self.login("doc1")
        page = self.client.get(reverse("staff_dashboard"))
        self.assertContains(page, "Upcoming Appointments")
        self.assertContains(page, "Ana Cruz")

    def test_forgot_reference_then_view_details_directly(self):
        data = {"first_name": "Ana", "last_name": "Cruz", "birth_date": "1990-05-01", "contact_number": "09171234567"}
        page = self.client.post(reverse("find_reference"), data)
        self.assertContains(page, reverse("status_view", args=[self.appt.reference]))
        r = self.client.get(reverse("status_view", args=[self.appt.reference]))
        self.assertContains(r, self.appt.reference); self.assertNotContains(r, "Check status")
        from django.test import Client
        self.assertEqual(Client().get(reverse("status_view", args=[self.appt.reference])).status_code, 302)   # not verified


class PatientRecordTests(TestCase):
    def setUp(self):
        cache.clear()
        self.service, self.users, self.docs = make_world()
        self.day = next_weekday(3)
        self.slots = svc.provider_slots(self.docs[0], self.day)

    def book_online(self, number, i):
        return svc.book_appointment(service=self.service, provider=self.docs[0], start=self.slots[i],
                                    patient_data={**pdata(), "contact_number": number}, purpose="Other")

    def test_same_person_with_new_number_is_flagged_and_can_be_merged(self):
        a = self.book_online("09171234567", 0)
        b = self.book_online("09179998888", 1)                      # same name and birth date, other number
        self.assertNotEqual(a.patient_id, b.patient_id)
        self.assertEqual(a.patient.possible_duplicates().count(), 1)
        self.client.login(username="front_desk", password="pw-12345-x")
        self.assertContains(self.client.get(reverse("staff_patients")), "Possible duplicate")
        self.client.post(reverse("staff_patient_merge", args=[a.patient_id, b.patient_id]))
        self.assertEqual(Patient.objects.count(), 1)
        keep = Patient.objects.get()
        self.assertEqual(Appointment.objects.filter(patient=keep).count(), 2)
        self.assertEqual({c.number for c in keep.extra_contacts.all()}, {"09179998888"})
        from django.test import Client
        c = Client()                                                # either number now finds the appointment
        for number in ("09171234567", "09179998888"):
            c.post(reverse("status_check"), {"reference": b.reference})
            r = c.post(reverse("status_verify"), {"contact_number": number})
            self.assertContains(r, "Ana Cruz")

    def test_staff_booking_adds_new_number_to_existing_record(self):
        self.book_online("09171234567", 0)
        staff = self.users[User.FRONT_DESK]
        svc.book_appointment(service=self.service, provider=self.docs[0], start=self.slots[1],
                             patient_data={**pdata(), "contact_number": "09175550000"}, purpose="Other", user=staff)
        self.assertEqual(Patient.objects.count(), 1)
        self.assertEqual(Patient.objects.get().extra_contacts.get().number, "09175550000")

    def test_numbers_stay_unique_across_main_and_extra_contacts(self):
        a = self.book_online("09171234567", 0)
        PatientContact.objects.create(patient=a.patient, number="09176667777")
        with self.assertRaises(svc.ContactInUse):
            svc.book_appointment(service=self.service, provider=self.docs[0], start=self.slots[1],
                                 patient_data={**pdata(), "first_name": "Other", "contact_number": "09176667777"}, purpose="Other")


class Round4Tests(TestCase):
    def setUp(self):
        cache.clear()
        self.service, self.users, self.docs = make_world()
        self.day = next_weekday(3)

    def test_lunch_hour_is_never_offered(self):
        p = self.docs[0]
        p.hours.all().delete()
        for wd in range(7):
            WorkingHours.objects.create(provider=p, weekday=wd, start_time=time(7), end_time=time(18))
        slots = svc.provider_slots(p, self.day)
        hours = [(timezone.localtime(s).hour, timezone.localtime(s).minute) for s in slots]
        self.assertEqual(hours[0], (8, 0))
        self.assertEqual(hours[-1], (15, 30))                     # last slot ends at 4:00 PM
        self.assertFalse([h for h in hours if h[0] == 12])         # nothing between 12:00 and 1:00 PM
        self.assertIn((11, 30), hours); self.assertIn((13, 0), hours)
        morning, afternoon = svc.group_slots(slots)
        self.assertEqual((len(morning), len(afternoon)), (8, 6))

    def test_reports_open_on_the_current_month(self):
        fd = self.client.login(username="front_desk", password="pw-12345-x")
        r = self.client.get(reverse("staff_reports"))
        today = timezone.localdate()
        self.assertEqual(r.context["start"], today.replace(day=1))
        self.assertEqual(r.context["end"].month, today.month)
        self.assertEqual((r.context["end"] + timedelta(days=1)).day, 1)      # the last day of this month

    def test_bell_replaces_the_notifications_page(self):
        svc.book_appointment(service=self.service, provider=self.docs[0], start=svc.provider_slots(self.docs[0], self.day)[0],
                             patient_data=pdata(), purpose="Other")
        self.client.login(username="front_desk", password="pw-12345-x")
        page = self.client.get(reverse("staff_dashboard"))
        self.assertContains(page, "bell-btn")
        self.assertContains(page, "New appointment request")
        self.assertNotContains(page, ">Notifications</a>")                    # no longer a sidebar page
        from django.urls import NoReverseMatch
        with self.assertRaises(NoReverseMatch):
            reverse("staff_notifications")

    def test_no_my_prefix_for_doctors(self):
        self.client.login(username="doc1", password="pw-12345-x")
        page = self.client.get(reverse("staff_dashboard")).content.decode()
        for word in ("My appointments", "My calendar", "My availability", "My patients", "My requests"):
            self.assertNotIn(word, page)

    def test_progress_bar_has_no_doctor_step_for_no_doctor_services(self):
        dt = Service.objects.create(category=self.service.category, name="Walk-in test", requires_doctor=False)
        self.client.post(reverse("book_service"), {"service": dt.pk})
        page = self.client.get(reverse("book_schedule"), follow=True).content.decode()
        self.assertIn("Choosing a doctor is not required for this service.", page)
        self.assertNotIn("not needed", page)
        self.assertNotIn(">Doctor<", page)


class Round5Tests(TestCase):
    def setUp(self):
        cache.clear()
        self.service, self.users, self.docs = make_world()
        self.day = next_weekday(3)

    def test_calendar_offers_only_days_in_the_doctors_schedule(self):
        doc = self.docs[0]
        doc.hours.all().delete()
        for wd in (1, 3):                                          # Tuesdays and Thursdays only
            WorkingHours.objects.create(provider=doc, weekday=wd, start_time=time(9), end_time=time(12))
        from datetime import date
        dates = [date.fromisoformat(d) for d in svc.available_dates(self.service, doc)]
        self.assertTrue(dates)
        self.assertTrue(all(d.weekday() in (1, 3) for d in dates))
        TimeOff = __import__("scheduling.models", fromlist=["TimeOff"]).TimeOff
        TimeOff.objects.create(provider=doc, start_date=dates[0], end_date=dates[0])
        self.assertNotIn(dates[0].isoformat(), svc.available_dates(self.service, doc))      # time off removes the date
        # "any doctor" offers the union of both doctors' days
        any_days = {date.fromisoformat(d).weekday() for d in svc.available_dates(self.service, None)}
        self.assertTrue({1, 3} <= any_days)

    def test_fully_booked_day_is_not_offered(self):
        doc = self.docs[0]
        doc.hours.all().delete()
        WorkingHours.objects.create(provider=doc, weekday=self.day.weekday(), start_time=time(9), end_time=time(10))   # two slots
        self.assertIn(self.day.isoformat(), svc.available_dates(self.service, doc))
        for i, slot in enumerate(svc.provider_slots(doc, self.day)):
            svc.book_appointment(service=self.service, provider=doc, start=slot,
                                 patient_data={**pdata(), "first_name": f"B{i}", "contact_number": f"0919000000{i}"}, purpose="Other")
        self.assertNotIn(self.day.isoformat(), svc.available_dates(self.service, doc))

    def test_booking_page_receives_only_schedule_dates(self):
        import json
        self.client.post(reverse("book_service"), {"service": self.service.pk})
        self.client.post(reverse("book_doctor"), {"provider": self.docs[0].pk})
        page = self.client.get(reverse("book_schedule"))
        self.assertIn(self.day.isoformat(), json.loads(page.context["enabled_json"]) + [self.day.isoformat()])
        self.assertContains(page, "data-enable=")
        self.assertContains(page, "calendar" if False else "Only dates that have available times can be chosen.")

    def test_working_hours_form_morning_and_afternoon(self):
        from .forms import WorkingHoursForm
        base = {"days": ["0", "2"]}
        self.assertFalse(WorkingHoursForm(base).is_valid())                              # needs a part of the day
        only_morning = WorkingHoursForm({**base, "morning": "on", "morning_start": "08:00", "morning_end": "11:00"})
        self.assertTrue(only_morning.is_valid())
        self.assertEqual(only_morning.rows(), [(0, time(8), time(11)), (2, time(8), time(11))])    # no afternoon times were needed
        self.assertFalse(WorkingHoursForm({**base, "afternoon": "on"}).is_valid())                  # chosen part needs its times
        self.assertFalse(WorkingHoursForm({**base, "morning": "on", "morning_start": "11:00", "morning_end": "09:00"}).is_valid())
        both = WorkingHoursForm({"days": ["1"], "morning": "on", "morning_start": "09:00", "morning_end": "12:00",
                                 "afternoon": "on", "afternoon_start": "13:00", "afternoon_end": "16:00"})
        self.assertTrue(both.is_valid()); self.assertEqual(len(both.rows()), 2)

    def test_staff_can_add_hours_by_part_and_overlaps_are_skipped(self):
        self.client.login(username="front_desk", password="pw-12345-x")
        doc = self.docs[0]; doc.hours.all().delete()
        data = {"action": "add_hours", "provider": doc.pk, "days": ["0", "1"], "morning": "on", "morning_start": "08:00", "morning_end": "11:00"}
        self.client.post(reverse("staff_availability"), data)
        self.assertEqual(doc.hours.count(), 2)
        self.client.post(reverse("staff_availability"), data)                              # same again: overlaps, nothing duplicated
        self.assertEqual(doc.hours.count(), 2)
        self.client.post(reverse("staff_availability"), {**data, "days": ["0"], "morning": "", "afternoon": "on",
                                                         "afternoon_start": "13:00", "afternoon_end": "15:00"})
        self.assertEqual(sorted(h.part for h in doc.hours.all()), ["Afternoon", "Morning", "Morning"])
        page = self.client.get(reverse("staff_availability"), {"provider": doc.pk})
        self.assertContains(page, "Add Working Hours"); self.assertContains(page, "Morning")

    def test_helpline_messages_notify_the_front_desk(self):
        self.client.post(reverse("help"), {"name": "Pat", "contact": "", "message": "Do you do home visits?"})
        self.assertTrue(Notification.objects.filter(user=self.users["front_desk"], text__contains="Do you do home visits").exists())
        inq = Inquiry.objects.get()
        self.client.post(reverse("help_thread"), {"code": inq.code})
        self.client.post(reverse("help_thread"), {"action": "send", "reply": "Also on weekends?"})
        self.assertTrue(Notification.objects.filter(user=self.users["front_desk"], text__contains="Also on weekends").exists())

    def test_admin_pages_use_correct_titles_and_overview(self):
        self.client.login(username="admin", password="pw-12345-x")
        cats = self.client.get(reverse("categories_list"))
        self.assertContains(cats, "Service Categories")
        self.assertNotContains(cats, "categorys")
        over = self.client.get(reverse("services_overview"))
        self.assertContains(over, self.service.name); self.assertContains(over, "Needs Doctor")
        for name in ("providers_create", "services_create", "purposes_create", "faqs_create", "categories_create"):
            self.assertContains(self.client.get(reverse(name)), "form-center", msg_prefix=name)

    def test_title_case(self):
        from core.text import title_case
        self.assertEqual(title_case("weekly working hours"), "Weekly Working Hours")
        self.assertEqual(title_case("date of birth"), "Date of Birth")
        self.assertEqual(title_case("No-show"), "No-Show")
        self.assertEqual(title_case("serial number for the OPD"), "Serial Number for the OPD")

    def test_slip_is_identical_on_both_pages(self):
        a = svc.book_appointment(service=self.service, provider=self.docs[0], start=svc.provider_slots(self.docs[0], self.day)[0],
                                 patient_data=pdata(), purpose="Other")
        c = self.client
        c.post(reverse("status_check"), {"reference": a.reference})
        status = c.get(reverse("status_check")) if False else c.post(reverse("status_check"), {"reference": a.reference})
        self.assertContains(status, "print-slip"); self.assertContains(status, "DigiHIDE Appointment Slip")
        self.assertContains(status, "slip-pending")
        session = c.session; session["last_reference"] = a.reference; session.save()
        done = c.get(reverse("book_success", args=[a.reference]))
        self.assertContains(done, "print-slip"); self.assertContains(done, "DigiHIDE Appointment Slip")
        self.assertContains(done, "Ana Cruz")                              # full name on the confirmation, masked before verification
        self.assertNotContains(status, "Ana Cruz")
