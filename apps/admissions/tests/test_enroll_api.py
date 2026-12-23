"""« Accepter et inscrire » (REGLES_METIER §2.3 bis, décision du 22/12/2026). Données fictives."""

import pytest
from django.core import mail

from apps.admissions import services as admissions
from apps.admissions.models import Lead
from apps.finance.models import Installment
from common.models import AuditLog

pytestmark = pytest.mark.django_db

LEADS = "/api/v1/admissions/leads/"


@pytest.fixture
def lead_in(make_course):
    def _make(status="new", course=None, **data):
        data.setdefault("first_name", "Awa")
        data.setdefault("last_name", "Ndiaye")
        data.setdefault("email", "awa.ndiaye@exemple.sn")
        data.setdefault("phone", "77 123 45 67")
        data.setdefault("situation", "university_student")
        lead = admissions.create_lead(actor=None, data={"course": course, **data})
        Lead.objects.filter(pk=lead.pk).update(status=status)
        lead.refresh_from_db()
        return lead

    return _make


def enroll(client, lead, **payload):
    return client.post(f"{LEADS}{lead.pk}/enroll/", payload, format="json")


def test_new_lead_is_enrolled_and_confirmed_in_one_action(
    staff, client_for, lead_in, billed_session, make_cohort, django_capture_on_commit_callbacks
):
    session = billed_session()
    cohort = make_cohort(session=session)
    lead = lead_in(course=session.course)
    actor = staff("admin")
    with django_capture_on_commit_callbacks(execute=True):
        response = enroll(client_for(actor), lead, session=session.pk, comment="Entretien concluant")
    assert response.status_code == 201, response.json()
    enrollment = response.json()["enrollment"]
    assert enrollment["status"] == "confirmed"
    assert enrollment["cohort"]["id"] == cohort.pk
    assert Installment.objects.filter(enrollment_id=enrollment["id"]).count() == 4  # inscription + 3

    lead.refresh_from_db()
    assert lead.status == "converted" and lead.decided_by == actor
    assert lead.decision_comment == "Entretien concluant"
    steps = set(lead.activities.filter(kind="status_change").values_list("to_status", flat=True))
    assert {"accepted", "converted"} <= steps
    actions = set(AuditLog.objects.values_list("action", flat=True))
    assert {"lead.decision", "lead.convert", "enrollment.confirm"} <= actions
    # Activation du compte et confirmation ; ni e-mail de décision ni « inscription enregistrée ».
    subjects = sorted(message.subject for message in mail.outbox)
    assert len(subjects) == 2
    assert any("Activez votre compte" in subject for subject in subjects)
    assert any("confirmée" in subject for subject in subjects)


def test_already_accepted_lead_can_be_enrolled(staff, client_for, lead_in, billed_session):
    session = billed_session()
    lead = lead_in(status="accepted", course=session.course)
    response = enroll(client_for(staff("finance")), lead, session=session.pk)
    assert response.status_code == 201, response.json()
    assert response.json()["enrollment"]["status"] == "confirmed"


@pytest.mark.parametrize("status", ["refused", "cancelled", "converted"])
def test_closed_lead_is_refused(staff, client_for, lead_in, billed_session, status):
    session = billed_session()
    response = enroll(
        client_for(staff("admin")), lead_in(status=status, course=session.course), session=session.pk
    )
    assert response.status_code == 409


def test_incomplete_terms_roll_everything_back(staff, client_for, lead_in, make_session):
    session = make_session()  # sans nombre de mensualités : confirmation impossible
    lead = lead_in(course=session.course)
    response = enroll(client_for(staff("admin")), lead, session=session.pk)
    assert response.status_code == 400
    lead.refresh_from_db()
    assert lead.status == "new" and lead.enrollment_id is None
    assert not AuditLog.objects.filter(action__in=["lead.decision", "lead.convert"]).exists()


def test_capacity_is_checked(staff, client_for, lead_in, billed_session, make_enrollment):
    session = billed_session(capacity=1)
    make_enrollment(session=session)
    response = enroll(client_for(staff("finance")), lead_in(course=session.course), session=session.pk)
    assert response.status_code == 409 and response.json()["code"] == "capacity_reached"


def test_rights(staff, client_for, lead_in, billed_session, make_trainer):
    session = billed_session()
    lead = lead_in(course=session.course)
    assert enroll(client_for(staff("pedagogy")), lead, session=session.pk).status_code == 403
    assert enroll(client_for(make_trainer().user), lead, session=session.pk).status_code == 403
