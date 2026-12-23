"""Dossiers apprenants : droits, périmètre formateur, note interne, historique. Données fictives."""

import datetime

import pytest
from django.core import mail
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import User
from apps.admissions import services as admissions
from apps.cohorts.models import CohortTrainer
from common.models import AuditLog

pytestmark = pytest.mark.django_db

STUDENTS = "/api/v1/students/"


def detail(profile, suffix=""):
    return f"{STUDENTS}{profile.pk}/{suffix}"


class TestCreate:
    def test_finance_creates_record_and_invitation(
        self, staff, client_for, django_capture_on_commit_callbacks
    ):
        payload = {
            "email": "Modou.Ndour@exemple.sn",
            "first_name": "Modou",
            "last_name": "Ndour",
            "city": "Mbour",
        }
        with django_capture_on_commit_callbacks(execute=True):
            response = client_for(staff("finance")).post(STUDENTS, payload, format="json")
        assert response.status_code == 201
        body = response.json()
        assert body["reference"].startswith("APP-") and body["email"] == "modou.ndour@exemple.sn"
        user_id = body["account"].pop("id")
        assert user_id == User.objects.get(email="modou.ndour@exemple.sn").pk
        assert body["account"] == {"is_active": True, "invitation_pending": True, "last_login": None}
        assert body["enrollments"] == []
        assert User.objects.get(email="modou.ndour@exemple.sn").kind == "student"
        assert len(mail.outbox) == 1
        assert AuditLog.objects.filter(action="user.create").exists()

    def test_duplicate_email(self, staff, client_for, make_student):
        make_student(email="deja@exemple.sn")
        response = client_for(staff("admin")).post(
            STUDENTS, {"email": "DEJA@exemple.sn", "first_name": "A", "last_name": "B"}, format="json"
        )
        assert response.status_code == 400 and "email" in response.json()

    @pytest.mark.parametrize("functions", [("pedagogy",), ()])
    def test_others_cannot_create(self, staff, client_for, functions):
        payload = {"email": "x@exemple.sn", "first_name": "A", "last_name": "B"}
        assert client_for(staff(*functions)).post(STUDENTS, payload, format="json").status_code == 403


class TestUpdateAndNote:
    def test_finance_edits_admin_fields_not_the_note(self, staff, client_for, make_student):
        profile = make_student()
        client = client_for(staff("finance"))
        response = client.patch(
            detail(profile), {"city": "Saly", "phone": "+221 76 111 22 33"}, format="json"
        )
        assert response.status_code == 200 and response.json()["city"] == "Saly"
        assert client.patch(detail(profile), {"internal_note": "x"}, format="json").status_code == 403

    def test_pedagogy_edits_only_the_note(self, staff, client_for, make_student):
        profile = make_student()
        client = client_for(staff("pedagogy"))
        response = client.patch(detail(profile), {"internal_note": "Très motivée."}, format="json")
        assert response.status_code == 200 and response.json()["internal_note"] == "Très motivée."
        assert client.patch(detail(profile), {"city": "Joal"}, format="json").status_code == 403

    @pytest.mark.parametrize(
        ("functions", "visible"),
        [("pedagogy", True), ("finance", True), ("admin", True)],
    )
    def test_note_visibility(self, staff, client_for, make_student, functions, visible):
        profile = make_student()
        profile.internal_note = "Confidentiel"
        profile.save()
        body = client_for(staff(functions)).get(detail(profile)).json()
        assert ("internal_note" in body) == visible

    def test_email_is_not_editable_here(self, staff, client_for, make_student):
        profile = make_student(email="fixe@exemple.sn")
        client_for(staff("admin")).patch(detail(profile), {"email": "autre@exemple.sn"}, format="json")
        profile.user.refresh_from_db()
        assert profile.user.email == "fixe@exemple.sn"

    def test_invalid_phone(self, staff, client_for, make_student):
        response = client_for(staff("admin")).patch(detail(make_student()), {"phone": "12"}, format="json")
        assert response.status_code == 400


class TestAccessAndScope:
    def test_trainer_sees_only_students_of_current_cohorts_without_contact(
        self, client_for, make_trainer, make_cohort, make_enrollment
    ):
        trainer = make_trainer()
        mine = make_cohort(trainer=trainer)
        former = make_cohort(trainer=trainer, name="Ancienne promotion")
        CohortTrainer.objects.filter(cohort=former).update(
            start_date=datetime.date(2020, 1, 1), end_date=datetime.date(2020, 6, 30)
        )
        student_in = make_enrollment(cohort=mine).student
        student_former = make_enrollment(cohort=former).student
        stranger = make_enrollment().student
        cancelled = make_enrollment(cohort=mine, status="cancelled").student
        client = client_for(trainer.user)

        results = client.get(STUDENTS).json()["results"]
        assert [r["id"] for r in results] == [student_in.pk]
        assert set(results[0]) == {"id", "reference", "full_name", "enrollments"}
        assert client.get(detail(student_in)).status_code == 200
        for other in (student_former, stranger, cancelled):
            assert client.get(detail(other)).status_code == 404
        assert client.patch(detail(student_in), {"city": "x"}, format="json").status_code == 403
        assert client.get(detail(student_in, "timeline/")).status_code == 403

    def test_students_cannot_list_records(self, client_for, make_student):
        profile = make_student()
        assert client_for(profile.user).get(STUDENTS).status_code == 403
        assert client_for(profile.user).get(detail(profile)).status_code == 403

    def test_filters_apply_to_the_same_enrollment(
        self, staff, client_for, make_cohort, make_enrollment, make_student
    ):
        cohort = make_cohort()
        student = make_student()
        make_enrollment(student=student, cohort=cohort, status="cancelled")
        make_enrollment(student=student, status="confirmed")
        client = client_for(staff("pedagogy"))

        def ids(query):
            return [r["id"] for r in client.get(f"{STUDENTS}?{query}").json()["results"]]

        assert ids(f"cohort={cohort.pk}&enrollment_status=confirmed") == []
        assert ids(f"cohort={cohort.pk}&enrollment_status=cancelled") == [student.pk]
        assert ids("enrollment_status=confirmed") == [student.pk]
        assert ids(f"search={student.reference}") == [student.pk]

    def test_list_query_count_is_constant(self, staff, client_for, make_enrollment):
        client = client_for(staff("admin"))
        make_enrollment()
        client.get(STUDENTS)  # échauffement : droits de l'utilisateur mis en cache
        with CaptureQueriesContext(connection) as small:
            client.get(STUDENTS)
        for _ in range(4):
            make_enrollment()
        with CaptureQueriesContext(connection) as large:
            client.get(STUDENTS)
        assert len(large) == len(small)


class TestTimeline:
    def test_merges_lead_history_and_enrollment_changes(self, staff, client_for, billed_session):
        finance = staff("finance")
        session = billed_session()
        lead = admissions.create_lead(
            actor=finance, data={"first_name": "Khady", "last_name": "Sy", "email": "khady@exemple.sn"}
        )
        admissions.add_activity(actor=finance, lead=lead, kind="call", outcome="Intéressée")
        admissions.change_status(actor=finance, lead=lead, status="to_contact")
        lead.status = "accepted"
        lead.save()
        profile, enrollment = admissions.convert(actor=finance, lead=lead, session=session)
        client_for(finance).post(f"/api/v1/enrollments/{enrollment.pk}/confirm/")

        events = client_for(staff("pedagogy")).get(detail(profile, "timeline/")).json()
        labels = [event["label"] for event in events]
        assert labels[0] == "Inscription : En attente de confirmation → Confirmée"
        assert "Inscription créée : En attente de confirmation" in labels
        assert f"Demande {lead.reference} : Convertie" in labels
        assert "Appel" in labels
        assert events == sorted(events, key=lambda e: e["at"], reverse=True)
        assert client_for(staff()).get(detail(profile, "timeline/")).status_code == 403


class TestCohortStudents:
    def test_staff_and_trainer_views(self, staff, client_for, make_trainer, make_cohort, make_enrollment):
        trainer = make_trainer()
        cohort = make_cohort(trainer=trainer)
        enrolled = make_enrollment(cohort=cohort)
        make_enrollment(cohort=cohort, status="cancelled")
        url = f"/api/v1/cohorts/{cohort.pk}/students/"

        rows = client_for(staff("finance")).get(url).json()
        assert [r["id"] for r in rows] == [enrolled.pk] and "email" in rows[0]
        rows = client_for(trainer.user).get(url).json()
        assert [r["id"] for r in rows] == [enrolled.pk] and "email" not in rows[0]

        other = make_cohort()
        assert client_for(trainer.user).get(f"/api/v1/cohorts/{other.pk}/students/").status_code == 404
        assert client_for(enrolled.student.user).get(url).status_code == 403

    def test_headcount_counts_seats_only(self, staff, client_for, make_cohort, make_enrollment):
        cohort = make_cohort()
        make_enrollment(cohort=cohort, status="confirmed")
        make_enrollment(cohort=cohort)
        make_enrollment(cohort=cohort, status="cancelled")
        client = client_for(staff("pedagogy"))
        assert client.get(f"/api/v1/cohorts/{cohort.pk}/").json()["students_count"] == 2
        assert client.get("/api/v1/cohorts/").json()["results"][0]["students_count"] == 2
