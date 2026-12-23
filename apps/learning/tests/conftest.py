"""Jeu de test de la pédagogie (données fictives) : une formation à deux modules, deux promotions
avec chacune son formateur, deux apprenants confirmés dans la première."""

import datetime
from types import SimpleNamespace

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

PDF_BYTES = b"%PDF-1.4\n% fichier de test\n"


@pytest.fixture(autouse=True)
def _private_media(settings, tmp_path):
    settings.PRIVATE_MEDIA_ROOT = tmp_path


@pytest.fixture
def pdf():
    def _make(name="support.pdf", content=PDF_BYTES):
        return SimpleUploadedFile(name, content, content_type="application/pdf")

    return _make


@pytest.fixture
def world(make_course, make_session, make_cohort, make_trainer, make_student, make_enrollment, staff):
    course = make_course(modules=2)
    session = make_session(course=course)
    trainer = make_trainer()
    other_trainer = make_trainer()
    cohort = make_cohort(session=session, trainer=trainer, name="Promotion A")
    other_cohort = make_cohort(
        session=make_session(course=session.course, status=session.status, label="Session B"),
        trainer=other_trainer,
        name="Promotion B",
    )
    awa, moussa = make_student(first_name="Awa"), make_student(first_name="Moussa")
    return SimpleNamespace(
        course=course,
        modules=list(course.modules.order_by("order")),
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
def make_assignment(world):
    from apps.learning import services

    def _make(cohort=None, publish=True, due_in_days=7, **data):
        data.setdefault("title", "Page de profil responsive")
        data.setdefault("kind", "exercise")
        data.setdefault("due_at", timezone.now() + datetime.timedelta(days=due_in_days))
        assignment = services.create_assignment(actor=world.trainer, cohort=cohort or world.cohort, data=data)
        if publish:
            assignment = services.publish_assignment(actor=world.trainer, assignment=assignment)
        return assignment

    return _make


@pytest.fixture
def submitted(world, make_assignment):
    """Devoir publié avec le rendu (lien) d'Awa."""
    from apps.learning import services

    def _make(**assignment_data):
        assignment = make_assignment(**assignment_data)
        submission = services.submit(
            actor=world.awa.user,
            assignment=assignment,
            enrollment=world.awa_enrollment,
            link="https://github.com/exemple/profil",
            comment="Version finale",
        )
        return assignment, submission

    return _make
