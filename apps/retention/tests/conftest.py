"""Jeu de test du suivi du décrochage (données fictives) : deux promotions avec chacune son formateur,
deux apprenants confirmés dans la première."""

import datetime
from types import SimpleNamespace

import pytest
from django.utils import timezone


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
    awa, moussa = make_student(first_name="Awa"), make_student(first_name="Moussa")
    return SimpleNamespace(
        course=course,
        session=session,
        cohort=cohort,
        other_cohort=other_cohort,
        trainer=trainer.user,
        other_trainer=other_trainer.user,
        awa=awa,
        moussa=moussa,
        awa_enrollment=make_enrollment(student=awa, cohort=cohort, status="confirmed"),
        moussa_enrollment=make_enrollment(student=moussa, cohort=cohort, status="confirmed"),
        pedagogy=staff("pedagogy"),
        pedagogy2=staff("pedagogy"),
        admin=staff("admin"),
        finance=staff("finance"),
        manager=staff("finance", "pedagogy"),
    )


@pytest.fixture
def reported(world):
    """Alerte « à traiter » ouverte par le formateur pour Awa."""
    from apps.retention import services

    alert, _ = services.report(
        actor=world.trainer,
        enrollment=world.awa_enrollment,
        signals=["repeated_absences"],
        comment="Ne répond plus aux messages du groupe.",
    )
    return alert


@pytest.fixture
def held_seance(world, make_seance):
    """Séance tenue, appel saisi pour la promotion A ; renvoie une fabrique `(jours_passés, statuts)`."""
    from apps.attendance.models import Attendance

    def _make(days_ago, statuses):
        starts_at = timezone.now() - datetime.timedelta(days=days_ago)
        seance = make_seance(
            cohort=world.cohort, starts_at=starts_at, status="held", attendance_taken_at=starts_at
        )
        for enrollment, status in statuses.items():
            Attendance.objects.create(
                seance=seance, enrollment=enrollment, status=status, recorded_by=world.trainer
            )
        return seance

    return _make
