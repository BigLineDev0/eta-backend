import datetime

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.choices import UserKind
from apps.accounts.models import User


@pytest.fixture(autouse=True)
def _clear_cache():
    """La limitation de débit utilise le cache : chaque test repart de zéro."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture(autouse=True)
def _isolated_media(settings, tmp_path):
    """Les fichiers publics écrits par un test restent hors du dossier `media/` du projet."""
    settings.MEDIA_ROOT = tmp_path / "media"


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def client_for():
    """Client déjà authentifié (l'authentification elle-même est testée dans test_auth.py)."""

    def _client(user):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client

    return _client


@pytest.fixture
def make_user(db):
    """Fabrique de comptes de test (données fictives, domaine exemple.sn)."""
    counter = {"n": 0}

    def _make(kind=UserKind.STUDENT, functions=(), password="mot-de-passe-de-test-42", **extra):
        counter["n"] += 1
        user = User.objects.create_user(
            email=extra.pop("email", f"compte{counter['n']}@exemple.sn"),
            password=password,
            first_name=extra.pop("first_name", "Prénom"),
            last_name=extra.pop("last_name", f"Nom{counter['n']}"),
            kind=kind,
            **extra,
        )
        if functions:
            from django.contrib.auth.models import Group

            user.groups.add(*Group.objects.filter(name__in=functions))
        return user

    return _make


@pytest.fixture
def superuser(db):
    return User.objects.create_superuser(
        email="technique@exemple.sn",
        password="mot-de-passe-technique-42",
        first_name="Admin",
        last_name="Technique",
    )


# --- Catalogue, sessions, promotions (données fictives de test) ---


@pytest.fixture
def make_course(db):
    from apps.catalog.models import Category, CertificationCriteria, Course, Module

    counter = {"n": 0}

    def _make(status="published", modules=2, fees=(10000, 7500), modes=("presentiel", "hybride"), **extra):
        counter["n"] += 1
        n = counter["n"]
        extra.setdefault("format", "professional")
        extra.setdefault("duration_label", "3 mois")
        course = Course.objects.create(
            slug=extra.pop("slug", f"formation-{n}"),
            code=extra.pop(
                "code", "T" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[n % 26] + "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[n // 26]
            ),
            title=extra.pop("title", f"Formation {n}"),
            category=Category.objects.get(slug=extra.pop("category", "formation-professionnelle")),
            summary="Résumé",
            description="Description",
            delivery_modes=list(modes),
            reference_registration_fee=fees[0] if fees else None,
            reference_monthly_fee=fees[1] if fees else None,
            publication_status=status,
            **extra,
        )
        for order in range(1, modules + 1):
            Module.objects.create(course=course, order=order, title=f"Module {order}", topics=["Notion"])
        CertificationCriteria.objects.create(course=course)
        return course

    return _make


@pytest.fixture
def make_session(db, make_course):
    import datetime

    from apps.cohorts.models import Session

    def _make(course=None, status="published", registration_open=True, **extra):
        course = course or make_course()
        return Session.objects.create(
            course=course,
            label=extra.pop("label", "Session de test"),
            start_date=extra.pop("start_date", datetime.date(2027, 1, 11)),
            end_date=extra.pop("end_date", datetime.date(2027, 4, 30)),
            delivery_mode=extra.pop("delivery_mode", course.delivery_modes[0]),
            status=status,
            registration_open=registration_open,
            registration_fee=course.reference_registration_fee,
            monthly_fee=course.reference_monthly_fee,
            **extra,
        )

    return _make


@pytest.fixture
def make_trainer(make_user):
    from apps.accounts.models import TrainerProfile

    def _make(**extra):
        user = make_user(kind="trainer", **extra)
        return TrainerProfile.objects.create(user=user)

    return _make


@pytest.fixture
def make_cohort(db, make_session):
    import datetime

    from apps.cohorts import services
    from apps.cohorts.models import CohortTrainer

    def _make(session=None, trainer=None, name=None, **extra):
        session = session or make_session()
        cohort = services.create_cohort(
            actor=None, session=session, data={"name": name or f"Promotion {session.pk}", **extra}
        )
        if trainer is not None:
            CohortTrainer.objects.create(
                cohort=cohort, trainer=trainer, start_date=datetime.date(2027, 1, 11)
            )
        return cohort

    return _make


@pytest.fixture
def staff(make_user):
    """`staff("pedagogy")` : compte de l'équipe avec la fonction donnée."""

    def _staff(*functions):
        return make_user(kind="staff", functions=list(functions))

    return _staff


# --- Apprenants et inscriptions (données fictives de test) ---


@pytest.fixture
def billed_session(make_session):
    """Session publiée avec des conditions complètes (montants fictifs de test)."""

    def _make(**extra):
        extra.setdefault("installments_count", 3)
        extra.setdefault("first_installment_date", datetime.date(2027, 2, 5))
        return make_session(**extra)

    return _make


@pytest.fixture
def make_student(db):
    from apps.students import services as student_services

    counter = {"n": 0}

    def _make(**data):
        counter["n"] += 1
        data.setdefault("email", f"apprenant{counter['n']}@exemple.sn")
        data.setdefault("first_name", "Apprenant")
        data.setdefault("last_name", f"Test{counter['n']}")
        return student_services.create_student(actor=None, data=data)

    return _make


@pytest.fixture
def make_enrollment(make_student, billed_session):
    from apps.students import services as student_services

    def _make(student=None, session=None, cohort=None, status=None):
        enrollment = student_services.create_enrollment(
            actor=None,
            student=student or make_student(),
            session=session or (cohort.session if cohort else billed_session()),
            cohort=cohort,
        )
        if status:
            type(enrollment).objects.filter(pk=enrollment.pk).update(status=status)
            enrollment.refresh_from_db()
        return enrollment

    return _make


# --- Séances (données fictives de test) ---


@pytest.fixture
def make_seance(db, make_cohort):
    from django.utils import timezone

    from apps.schedules.models import Seance

    def _make(cohort=None, starts_at=None, hours=2, **extra):
        cohort = cohort or make_cohort()
        starts_at = starts_at or timezone.make_aware(datetime.datetime(2027, 1, 12, 9, 0))
        return Seance.objects.create(
            cohort=cohort,
            starts_at=starts_at,
            ends_at=starts_at + datetime.timedelta(hours=hours),
            delivery_mode=extra.pop("delivery_mode", cohort.session.delivery_mode),
            **extra,
        )

    return _make


# --- Finances (données fictives de test) ---


@pytest.fixture
def confirmed_enrollment(make_enrollment, billed_session):
    """Inscription confirmée avec son échéancier : inscription 10 000 au 10/01/2027, puis 3 × 7 500
    les 05/02, 05/03 et 05/04/2027 (montants fictifs de test)."""
    from apps.students import services as student_services

    def _make(session=None, student=None, **session_extra):
        session = session or billed_session(**session_extra)
        enrollment = make_enrollment(session=session, student=student)
        return student_services.confirm(actor=None, enrollment=enrollment)

    return _make
