"""Conversion d'une demande (REGLES_METIER §2.3) et confirmation (§3.1). Données fictives."""

import pytest
from django.core import mail

from apps.accounts.models import User
from apps.admissions import services as admissions
from apps.admissions.models import Lead
from apps.finance.models import Installment
from apps.students.models import Enrollment, StudentProfile
from common.models import AuditLog

pytestmark = pytest.mark.django_db

LEADS = "/api/v1/admissions/leads/"
ENROLLMENTS = "/api/v1/enrollments/"


@pytest.fixture
def accepted_lead(make_course):
    def _make(course=None, **data):
        data.setdefault("first_name", "Awa")
        data.setdefault("last_name", "Ndiaye")
        data.setdefault("email", "awa.ndiaye@exemple.sn")
        data.setdefault("phone", "77 123 45 67")
        data.setdefault("situation", "university_student")
        data.setdefault("level", "beginner")
        lead = admissions.create_lead(actor=None, data={"course": course, **data})
        Lead.objects.filter(pk=lead.pk).update(status="accepted")
        lead.refresh_from_db()
        return lead

    return _make


def convert(client, lead, **payload):
    return client.post(f"{LEADS}{lead.pk}/convert/", payload, format="json")


class TestConversion:
    def test_creates_account_profile_and_pending_enrollment(
        self,
        staff,
        client_for,
        accepted_lead,
        billed_session,
        make_cohort,
        django_capture_on_commit_callbacks,
    ):
        session = billed_session()
        cohort = make_cohort(session=session)
        lead = accepted_lead(course=session.course)
        finance = staff("finance")
        with django_capture_on_commit_callbacks(execute=True):
            response = convert(client_for(finance), lead, session=session.pk, cohort=cohort.pk)
        assert response.status_code == 201
        body = response.json()
        assert body["student"]["reference"].startswith("APP-")
        assert body["enrollment"]["status"] == "pending"
        assert body["enrollment"]["cohort"]["id"] == cohort.pk
        assert body["enrollment"]["installments"] == []  # rien n'est généré avant la confirmation

        user = User.objects.get(email="awa.ndiaye@exemple.sn")
        assert (user.kind, user.must_set_password, user.has_usable_password()) == ("student", True, False)
        assert (user.first_name, user.phone) == ("Awa", "77 123 45 67")
        profile = user.student_profile
        assert (profile.situation, profile.level, profile.origin_lead) == (
            "university_student",
            "beginner",
            lead,
        )

        lead.refresh_from_db()
        assert lead.status == "converted" and lead.enrollment_id == body["enrollment"]["id"]
        assert lead.activities.filter(kind="status_change", to_status="converted").exists()
        log = AuditLog.objects.get(action="lead.convert")
        assert log.after["account_created"] is True and log.actor == finance
        assert len(mail.outbox) == 1 and mail.outbox[0].to == ["awa.ndiaye@exemple.sn"]
        assert not Installment.objects.exists()

    def test_reuses_existing_student_account(
        self,
        staff,
        client_for,
        accepted_lead,
        billed_session,
        make_student,
        django_capture_on_commit_callbacks,
    ):
        existing = make_student(
            email="awa.ndiaye@exemple.sn", first_name="Awa", last_name="Ndiaye", city="Mbour"
        )
        session = billed_session()
        lead = accepted_lead(course=session.course, email="AWA.NDIAYE@exemple.sn")
        with django_capture_on_commit_callbacks(execute=True):
            response = convert(client_for(staff("admin")), lead, session=session.pk)
        assert response.status_code == 201
        assert response.json()["student"]["id"] == existing.pk
        assert StudentProfile.objects.count() == 1
        existing.refresh_from_db()
        assert existing.city == "Mbour" and existing.situation == "university_student"
        # Compte existant : pas de nouvelle invitation, seulement « inscription enregistrée ».
        assert [message.subject for message in mail.outbox] == [
            "Votre inscription est enregistrée — ELITE TECH ACADEMY"
        ]

    def test_requires_accepted_lead(self, staff, client_for, accepted_lead, billed_session):
        session = billed_session()
        lead = accepted_lead(course=session.course)
        Lead.objects.filter(pk=lead.pk).update(status="pre_registered")
        response = convert(client_for(staff("finance")), lead, session=session.pk)
        assert response.status_code == 409
        assert not Enrollment.objects.exists() and not User.objects.filter(kind="student").exists()

    def test_session_must_match_course_and_be_open(
        self, staff, client_for, accepted_lead, billed_session, make_course
    ):
        session = billed_session()
        lead = accepted_lead(course=make_course())
        client = client_for(staff("finance"))
        assert convert(client, lead, session=session.pk).status_code == 400
        lead_free = accepted_lead(course=None, email="libre@exemple.sn")
        draft = billed_session(status="draft")
        assert convert(client, lead_free, session=draft.pk).status_code == 409

    def test_email_required_and_staff_email_refused(self, staff, client_for, accepted_lead, billed_session):
        session = billed_session()
        client = client_for(staff("finance"))
        no_email = accepted_lead(course=session.course, email="")
        assert convert(client, no_email, session=session.pk).status_code == 400
        colleague = staff("pedagogy")
        lead = accepted_lead(course=session.course, email=colleague.email)
        response = convert(client, lead, session=session.pk)
        assert response.status_code == 409 and response.json()["code"] == "email_in_use"

    def test_already_enrolled(
        self, staff, client_for, accepted_lead, billed_session, make_student, make_enrollment
    ):
        session = billed_session()
        student = make_student(email="awa.ndiaye@exemple.sn")
        make_enrollment(student=student, session=session)
        response = convert(
            client_for(staff("finance")), accepted_lead(course=session.course), session=session.pk
        )
        assert response.status_code == 409 and response.json()["code"] == "already_enrolled"

    def test_capacity(self, staff, client_for, accepted_lead, billed_session, make_enrollment):
        session = billed_session(capacity=1)
        make_enrollment(session=session)
        lead = accepted_lead(course=session.course)
        response = convert(client_for(staff("finance")), lead, session=session.pk)
        assert response.status_code == 409 and response.json()["code"] == "capacity_reached"
        forced = convert(
            client_for(staff("finance")), lead, session=session.pk, force_capacity=True, reason="x"
        )
        assert forced.status_code == 403
        admin = staff("admin")
        assert convert(client_for(admin), lead, session=session.pk, force_capacity=True).status_code == 400
        response = convert(
            client_for(admin), lead, session=session.pk, force_capacity=True, reason="Place ajoutée"
        )
        assert response.status_code == 201
        assert AuditLog.objects.get(action="capacity.override").reason == "Place ajoutée"

    @pytest.mark.parametrize("functions", [("pedagogy",), ()])
    def test_only_finance_and_admin_convert(
        self, staff, client_for, accepted_lead, billed_session, functions
    ):
        session = billed_session()
        response = convert(
            client_for(staff(*functions)), accepted_lead(course=session.course), session=session.pk
        )
        assert response.status_code == 403


class TestConfirmation:
    def confirm(self, client, enrollment):
        return client.post(f"{ENROLLMENTS}{enrollment.pk}/confirm/")

    def test_freezes_terms_generates_schedule_and_audits(
        self, staff, client_for, make_enrollment, billed_session
    ):
        session = billed_session(other_fees=[{"label": "Kit", "amount": 2000}])
        enrollment = make_enrollment(session=session)
        finance = staff("finance")
        response = self.confirm(client_for(finance), enrollment)
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "confirmed" and body["confirmed_by"]["id"] == finance.pk
        assert (body["registration_fee"], body["monthly_fee"], body["installments_count"]) == (
            "10000",
            "7500",
            3,
        )
        assert [i["kind"] for i in body["installments"]] == [
            "registration",
            "other",
            "monthly",
            "monthly",
            "monthly",
        ]
        log = AuditLog.objects.get(action="enrollment.confirm")
        assert log.after["installments"] == 5 and log.before == {"status": "pending"}

        # Une modification ultérieure des conditions de la session ne touche pas l'inscription.
        session.monthly_fee = 9000
        session.save()
        enrollment.refresh_from_db()
        assert enrollment.monthly_fee == 7500
        assert set(Installment.objects.filter(kind="monthly").values_list("amount_due", flat=True)) == {7500}

    def test_only_once(self, staff, client_for, make_enrollment):
        enrollment = make_enrollment()
        client = client_for(staff("admin"))
        assert self.confirm(client, enrollment).status_code == 200
        assert self.confirm(client, enrollment).status_code == 409
        assert Installment.objects.filter(enrollment=enrollment).count() == 4

    def test_incomplete_terms_are_refused(self, staff, client_for, make_enrollment, billed_session):
        enrollment = make_enrollment(
            session=billed_session(installments_count=None, first_installment_date=None)
        )
        response = self.confirm(client_for(staff("finance")), enrollment)
        assert response.status_code == 400
        assert "nombre de mensualités" in response.json()["detail"]
        enrollment.refresh_from_db()
        assert enrollment.status == "pending" and not enrollment.installments.exists()

    def test_reactivates_a_deactivated_account(self, staff, client_for, make_enrollment):
        enrollment = make_enrollment()
        user = enrollment.student.user
        user.is_active = False
        user.save()
        assert self.confirm(client_for(staff("finance")), enrollment).status_code == 200
        user.refresh_from_db()
        assert user.is_active
        assert AuditLog.objects.filter(action="user.reactivate", target_id=user.pk).exists()

    @pytest.mark.parametrize("functions", [("pedagogy",), ()])
    def test_only_finance_and_admin_confirm(self, staff, client_for, make_enrollment, functions):
        assert self.confirm(client_for(staff(*functions)), make_enrollment()).status_code == 403
