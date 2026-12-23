"""Jeu de test des attestations (données fictives) : deux promotions avec chacune son formateur, deux
apprenants confirmés dans la première."""

import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.utils import timezone


@pytest.fixture
def world(make_course, make_session, make_cohort, make_trainer, make_student, make_enrollment, staff):
    course = make_course(modules=2, code="DW", title="Développement web")
    session = make_session(
        course=course,
        status="in_progress",
        start_date=datetime.date(2027, 1, 11),
        end_date=datetime.date(2027, 4, 30),
    )
    trainer, other_trainer = make_trainer(), make_trainer()
    cohort = make_cohort(session=session, trainer=trainer, name="Promotion A")
    other_cohort = make_cohort(
        session=make_session(course=session.course, status=session.status, label="Session B"),
        trainer=other_trainer,
        name="Promotion B",
    )
    awa = make_student(first_name="Awa", last_name="Ndiaye")
    moussa = make_student(first_name="Moussa", last_name="Diop")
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
        admin=staff("admin"),
        finance=staff("finance"),
        manager=staff("finance", "pedagogy"),
    )


@pytest.fixture
def criteria(world):
    """Modifie les critères de la formation : `criteria(min_attendance_rate="0.80", …)`."""

    def _set(**values):
        item = world.course.certification_criteria
        for key, value in values.items():
            setattr(item, key, Decimal(value) if isinstance(value, str) else value)
        item.save()
        return item

    return _set


@pytest.fixture
def finish_program(world):
    """Tous les modules de la promotion A terminés."""
    from apps.catalog.choices import ModuleProgress
    from apps.cohorts.models import CohortModule

    def _finish(cohort=None):
        CohortModule.objects.filter(cohort=cohort or world.cohort).update(status=ModuleProgress.DONE)

    return _finish


@pytest.fixture
def held_seance(world, make_seance):
    """Séance tenue, appel saisi ; `held_seance({inscription: statut})`."""
    from apps.attendance.models import Attendance

    counter = {"n": 0}

    def _make(statuses, cohort=None):
        counter["n"] += 1
        starts_at = timezone.now() - datetime.timedelta(days=counter["n"])
        seance = make_seance(
            cohort=cohort or world.cohort, starts_at=starts_at, status="held", attendance_taken_at=starts_at
        )
        for enrollment, status in statuses.items():
            Attendance.objects.create(
                seance=seance, enrollment=enrollment, status=status, recorded_by=world.trainer
            )
        return seance

    return _make


@pytest.fixture
def make_assignment(world):
    from apps.learning import services

    def _make(publish=True, **data):
        data.setdefault("title", "Projet de fin de module")
        data.setdefault("kind", "project")
        data.setdefault("due_at", timezone.now() + datetime.timedelta(days=7))
        assignment = services.create_assignment(actor=world.trainer, cohort=world.cohort, data=data)
        if publish:
            assignment = services.publish_assignment(actor=world.trainer, assignment=assignment)
        return assignment

    return _make


@pytest.fixture
def submit(world):
    from apps.learning import services

    def _submit(assignment, enrollment):
        return services.submit(
            actor=enrollment.student.user,
            assignment=assignment,
            enrollment=enrollment,
            link="https://github.com/exemple/projet",
        )

    return _submit


@pytest.fixture
def grade(world):
    from apps.learning import services

    def _grade(submission, score, publish=True):
        return services.grade_submission(
            actor=world.trainer, submission=submission, score=score, publish=publish
        )

    return _grade


@pytest.fixture
def eligible(world, finish_program):
    """Critères par défaut (devoirs obligatoires, programme) remplis pour la promotion A."""
    finish_program()
    return world
