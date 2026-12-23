"""Clôture et archivage d'une promotion (parcours G, PIL-007, REGLES_METIER §3.3). Données fictives."""

import datetime
from types import SimpleNamespace

import pytest
from django.utils import timezone

from apps.cohorts.models import Cohort
from apps.learning import services as learning
from apps.students.models import EnrollmentStatusChange
from common.models import AuditLog

pytestmark = pytest.mark.django_db


def url(cohort, action):
    return f"/api/v1/cohorts/{cohort.pk}/{action}/"


@pytest.fixture
def world(make_course, make_session, make_cohort, make_trainer, make_student, make_enrollment, staff):
    session = make_session(course=make_course(modules=1), status="in_progress")
    trainer = make_trainer()
    cohort = make_cohort(session=session, trainer=trainer, name="Promotion A")
    return SimpleNamespace(
        cohort=cohort,
        trainer=trainer.user,
        awa=make_enrollment(student=make_student(first_name="Awa"), cohort=cohort, status="confirmed"),
        moussa=make_enrollment(student=make_student(first_name="Moussa"), cohort=cohort, status="suspended"),
        cancelled=make_enrollment(student=make_student(), cohort=cohort, status="cancelled"),
        pedagogy=staff("pedagogy"),
        admin=staff("admin"),
        finance=staff("finance"),
        manager=staff("finance", "pedagogy"),
    )


def past(days=1):
    return timezone.now() - datetime.timedelta(days=days)


@pytest.fixture
def ungraded(world):
    """Devoir publié avec un rendu d'Awa, sans note publiée."""
    assignment = learning.create_assignment(
        actor=world.trainer,
        cohort=world.cohort,
        data={
            "title": "Projet final",
            "kind": "project",
            "due_at": timezone.now() + datetime.timedelta(days=2),
        },
    )
    learning.publish_assignment(actor=world.trainer, assignment=assignment)
    return learning.submit(
        actor=world.awa.student.user, assignment=assignment, enrollment=world.awa, link="https://exemple.sn/p"
    )


def test_check_lists_nothing_for_a_finished_cohort(client_for, world):
    response = client_for(world.pedagogy).get(url(world.cohort, "closure"))
    assert response.status_code == 200
    data = response.json()
    assert data["can_close"] is True
    assert data["waiver_required"] is False
    assert data["to_complete"] == 1
    assert data["suspended"] == 1
    assert data["pending_roll_calls"] == data["upcoming_seances"] == data["ungraded_submissions"] == []


def test_close_completes_confirmed_enrollments_and_is_journalised(client_for, world):
    response = client_for(world.pedagogy).post(url(world.cohort, "close"), {})
    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "closed"
    world.cohort.refresh_from_db()
    assert world.cohort.closed_by == world.pedagogy
    assert world.cohort.closed_at is not None
    for enrollment, expected in (
        (world.awa, "completed"),
        (world.moussa, "suspended"),
        (world.cancelled, "cancelled"),
    ):
        enrollment.refresh_from_db()
        assert enrollment.status == expected
    change = EnrollmentStatusChange.objects.get(enrollment=world.awa, to_value="completed")
    assert change.from_value == "confirmed"
    assert change.reason == "Clôture de la session"
    log = AuditLog.objects.get(action="cohort.close")
    assert log.after["completed_enrollments"] == [world.awa.pk]


def test_past_seance_without_roll_call_blocks_closure(client_for, world, make_seance):
    seance = make_seance(cohort=world.cohort, starts_at=past(2), title="Révisions")
    check = client_for(world.pedagogy).get(url(world.cohort, "closure")).json()
    assert check["can_close"] is False
    assert check["pending_roll_calls"][0]["id"] == seance.pk
    assert check["pending_roll_calls"][0]["title"] == "Révisions"

    response = client_for(world.pedagogy).post(url(world.cohort, "close"), {"waiver_reason": "Urgent"})
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "closure_blocked"
    assert body["pending"]["pending_roll_calls"] == 1
    world.cohort.refresh_from_db()
    world.awa.refresh_from_db()
    assert world.cohort.status == "active"
    assert world.awa.status == "confirmed"


def test_cancelled_or_taken_seances_do_not_block(client_for, world, make_seance):
    make_seance(cohort=world.cohort, starts_at=past(3), status="cancelled")
    make_seance(cohort=world.cohort, starts_at=past(2), status="held", attendance_taken_at=past(2))
    assert client_for(world.pedagogy).get(url(world.cohort, "closure")).json()["can_close"] is True


def test_planned_future_seance_blocks_closure(client_for, world, make_seance):
    make_seance(cohort=world.cohort, starts_at=timezone.now() + datetime.timedelta(days=3))
    response = client_for(world.pedagogy).post(url(world.cohort, "close"), {})
    assert response.status_code == 409
    assert response.json()["pending"]["upcoming_seances"] == 1


def test_pending_enrollment_blocks_closure(client_for, world, make_enrollment, make_student):
    make_enrollment(student=make_student(), cohort=world.cohort)
    check = client_for(world.pedagogy).get(url(world.cohort, "closure")).json()
    assert len(check["pending_enrollments"]) == 1
    assert client_for(world.pedagogy).post(url(world.cohort, "close"), {}).status_code == 409


def test_ungraded_submission_requires_a_waiver_reason(client_for, world, ungraded):
    check = client_for(world.pedagogy).get(url(world.cohort, "closure")).json()
    assert check["can_close"] is True
    assert check["waiver_required"] is True
    assert check["ungraded_submissions"][0]["assignment_title"] == "Projet final"

    response = client_for(world.pedagogy).post(url(world.cohort, "close"), {"waiver_reason": "  "})
    assert response.status_code == 400
    assert "waiver_reason" in response.json()

    response = client_for(world.pedagogy).post(url(world.cohort, "close"), {"waiver_reason": "Jury du 20/01"})
    assert response.status_code == 200
    log = AuditLog.objects.get(action="cohort.close")
    assert log.reason == "Jury du 20/01"
    assert log.after["ungraded_submissions"] == [ungraded.pk]


def test_published_grade_does_not_require_a_waiver(client_for, world, ungraded):
    learning.grade_submission(
        actor=world.trainer, submission=ungraded, score=15, rubric_levels=[], feedback="", publish=True
    )
    assert client_for(world.pedagogy).get(url(world.cohort, "closure")).json()["waiver_required"] is False


@pytest.mark.parametrize("who", ["finance", "trainer"])
def test_only_pedagogy_closes(client_for, world, who):
    response = client_for(getattr(world, who)).post(url(world.cohort, "close"), {})
    assert response.status_code == 403
    assert Cohort.objects.get(pk=world.cohort.pk).status == "active"


def test_trainer_cannot_read_the_closure_check(client_for, world):
    assert client_for(world.trainer).get(url(world.cohort, "closure")).status_code == 403
    assert client_for(world.finance).get(url(world.cohort, "closure")).status_code == 200


def test_closed_cohort_cannot_be_closed_again_then_is_archived(client_for, world):
    client = client_for(world.pedagogy)
    assert client.post(url(world.cohort, "close"), {}).status_code == 200
    second = client.post(url(world.cohort, "close"), {})
    assert second.status_code == 409
    assert second.json()["code"] == "invalid_transition"

    response = client_for(world.admin).post(url(world.cohort, "archive"), {"reason": "Fin d'année"})
    assert response.status_code == 200
    assert response.json()["status"] == "archived"
    assert AuditLog.objects.filter(action="cohort.archive", reason="Fin d'année").exists()
    # Les données restent consultables.
    assert client.get(f"/api/v1/cohorts/{world.cohort.pk}/").status_code == 200


def test_active_cohort_cannot_be_archived(client_for, world):
    response = client_for(world.pedagogy).post(url(world.cohort, "archive"), {})
    assert response.status_code == 409


def test_session_closes_and_archives_with_its_cohort(client_for, world):
    session = world.cohort.session
    assert client_for(world.pedagogy).post(f"/api/v1/sessions/{session.pk}/close/", {}).status_code == 409
    client_for(world.pedagogy).post(url(world.cohort, "close"), {})
    session.refresh_from_db()
    assert session.status == "closed"
    assert AuditLog.objects.filter(action="session.close", target_id=session.pk).exists()
    client_for(world.pedagogy).post(url(world.cohort, "archive"), {})
    session.refresh_from_db()
    assert session.status == "archived"


def test_closed_cohort_refuses_new_seances_and_submissions(client_for, world, ungraded):
    client_for(world.pedagogy).post(url(world.cohort, "close"), {"waiver_reason": "Jury"})
    world.awa.refresh_from_db()
    rows = client_for(world.awa.student.user).get("/api/v1/me/assignments/").json()
    assert rows and all(row["can_submit"] is False for row in rows)
    start = timezone.now() + datetime.timedelta(days=2)
    response = client_for(world.pedagogy).post(
        "/api/v1/seances/",
        {
            "cohort": world.cohort.pk,
            "starts_at": start.isoformat(),
            "ends_at": (start + datetime.timedelta(hours=2)).isoformat(),
        },
    )
    assert response.status_code == 409
