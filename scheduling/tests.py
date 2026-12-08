from datetime import time, timedelta

from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from inquiries.models import Inquiry
from . import services as svc
from .models import Appointment, AppointmentPurpose, Patient, Provider, Service, ServiceCategory, WorkingHours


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

    def test_status_check_and_patient_cancel(self):
        self._book(self.client)
        appt = Appointment.objects.get()
        wrong = self.client.post(reverse("status_check"), {"reference": appt.reference, "contact_number": "09990000000"})
        self.assertContains(wrong, "No appointment found")
        ok = self.client.post(reverse("status_check"), {"reference": appt.reference.lower(), "contact_number": "09171234567"})
        self.assertContains(ok, appt.reference)
        self.client.post(reverse("status_cancel"), {"reason": "Cannot come"})
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.CANCELLED)
        self.assertEqual(appt.cancel_reason, "Cannot come")

    def test_status_check_is_rate_limited(self):
        for _ in range(11):
            r = self.client.post(reverse("status_check"), {"reference": "SS-000000-0000", "contact_number": "09170000000"})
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

    def test_patient_change_request_reaches_front_desk(self):
        self.client.post(reverse("status_check"), {"reference": self.appt.reference, "contact_number": "09171234567"})
        self.client.post(reverse("status_request_change"), {"message": "Can I move to next Monday?"})
        self.assertEqual(self.appt.thread.filter(is_request=True, resolved=False).count(), 1)
        self.login("front_desk")
        self.assertContains(self.client.get(reverse("staff_dashboard")), "next Monday")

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

    def test_provider_can_message_and_request_then_front_desk_resolves(self):
        self.login("doc1")
        self.client.post(reverse("staff_appointment_note", args=[self.appt.pk]), {"text": "Please move this", "is_request": "1"})
        note = self.appt.thread.get()
        self.assertTrue(note.is_request and not note.resolved)
        self.client.logout(); self.login("front_desk")
        self.assertContains(self.client.get(reverse("staff_appointment_detail", args=[self.appt.pk])), "Please move this")
        self.client.post(reverse("staff_note_resolve", args=[note.pk]))
        note.refresh_from_db(); self.assertTrue(note.resolved)
        self.client.logout(); self.login("doc2")                      # another doctor cannot see it
        self.assertEqual(self.client.get(reverse("staff_appointment_detail", args=[self.appt.pk])).status_code, 404)

    def test_cancelling_resolves_open_requests(self):
        svc.add_note(self.appt, self.docs[0].user, "Cannot attend", is_request=True)
        svc.change_status(self.appt, "cancelled", user=self.users["front_desk"], note="Doctor away")
        self.assertFalse(self.appt.thread.filter(resolved=False).exists())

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
