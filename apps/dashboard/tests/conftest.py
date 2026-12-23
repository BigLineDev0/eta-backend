"""Jeux de données partagés des tests du pilotage (données fictives)."""

import datetime
from types import SimpleNamespace

import pytest
from django.utils import timezone

from apps.attendance.models import Attendance


@pytest.fixture
def world(make_course, make_session, make_cohort, make_trainer, make_student, make_enrollment, staff):
    course = make_course(modules=2)
    session = make_session(course=course, status="in_progress")
    trainer, other_trainer = make_trainer(), make_trainer()
    cohort = make_cohort(session=session, trainer=trainer, name="Promotion A")
    other_cohort = make_cohort(
        session=make_session(course=session.course, status=session.status, label="Session B"),
        trainer=other_trainer,
        name="Promotion B",
    )
    awa = make_student(first_name="Awa", last_name="Diopfictif")
    moussa = make_student(first_name="Moussa", last_name="Ndiayefictif")
    return SimpleNamespace(
        course=course,
        session=session,
        cohort=cohort,
        other_cohort=other_cohort,
        trainer=trainer.user,
        other_trainer=other_trainer.user,
        awa=make_enrollment(student=awa, cohort=cohort, status="confirmed"),
        moussa=make_enrollment(student=moussa, cohort=cohort, status="confirmed"),
        pedagogy=staff("pedagogy"),
        admin=staff("admin"),
        finance=staff("finance"),
        manager=staff("finance", "pedagogy"),
    )


@pytest.fixture
def held_seance(world, make_seance):
    def _make(statuses, days_ago=1, cohort=None):
        starts_at = timezone.now() - datetime.timedelta(days=days_ago)
        seance = make_seance(
            cohort=cohort or world.cohort, starts_at=starts_at, status="held", attendance_taken_at=starts_at
        )
        for enrollment, status in statuses.items():
            Attendance.objects.create(
                seance=seance, enrollment=enrollment, status=status, recorded_by=world.trainer
            )
        return seance

    return _make
