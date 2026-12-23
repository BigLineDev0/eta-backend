"""Inscription groupée d'apprenants existants sur une session (décision du 23/12/2026). Données fictives."""

import pytest
from django.core import mail

from apps.students.models import Enrollment
from common.models import AuditLog

pytestmark = pytest.mark.django_db

GROUP = "/api/v1/enrollments/group/"


def post(client, session, students, **extra):
    payload = {"session": session.pk, "students": [student.pk for student in students], **extra}
    return client.post(GROUP, payload, format="json")


class TestGroupEnrollment:
    def test_enrolls_and_confirms_each_student(
        self, client_for, staff, make_student, billed_session, django_capture_on_commit_callbacks
    ):
        session = billed_session()
        students = [make_student(), make_student()]
        with django_capture_on_commit_callbacks(execute=True):
            response = post(client_for(staff("finance")), session, students)
        assert response.status_code == 201, response.json()
        assert len(response.json()) == 2
        enrollments = Enrollment.objects.filter(session=session)
        assert {item.status for item in enrollments} == {"confirmed"}
        assert all(item.installments.count() == 4 for item in enrollments)
        assert AuditLog.objects.get(action="session.enroll_students").after["enrollments"]
        assert len([m for m in mail.outbox if "confirmée" in m.subject]) == 2

    def test_all_or_nothing_names_the_student(
        self, client_for, staff, make_student, make_enrollment, billed_session
    ):
        session = billed_session()
        fresh = make_student()
        already = make_student(first_name="Fatou", last_name="Sarr")
        make_enrollment(student=already, session=session)
        response = post(client_for(staff("finance")), session, [fresh, already])
        assert response.status_code == 409
        assert response.json()["code"] == "already_enrolled"
        assert response.json()["detail"].startswith("Fatou Sarr :")
        assert not Enrollment.objects.filter(student=fresh).exists()

    def test_capacity_is_checked_for_the_group(self, client_for, staff, make_student, billed_session):
        session = billed_session(capacity=1)
        response = post(client_for(staff("finance")), session, [make_student(), make_student()])
        assert response.status_code == 409
        assert response.json()["code"] == "capacity_reached"
        assert not Enrollment.objects.filter(session=session).exists()
        forced = post(
            client_for(staff("admin")), session, [make_student(), make_student()], force_capacity=True,
            reason="Salle agrandie",
        )  # fmt: skip
        assert forced.status_code == 201, forced.json()

    def test_closed_session_refused(self, client_for, staff, make_student, billed_session):
        session = billed_session(status="archived")
        response = post(client_for(staff("finance")), session, [make_student()])
        assert response.status_code == 409

    def test_rights_and_validation(self, client_for, staff, make_student, make_user, billed_session):
        session = billed_session()
        student = make_student()
        assert post(client_for(staff("pedagogy")), session, [student]).status_code == 403
        assert post(client_for(make_user(kind="trainer")), session, [student]).status_code == 403
        assert post(client_for(staff("finance")), session, []).status_code == 400
        duplicate = post(client_for(staff("finance")), session, [student, student])
        assert duplicate.status_code == 201 and len(duplicate.json()) == 1
