"""Deux modèles d'attestation : réussite et participation (ATT-006, décision du 22/12/2026)."""

import io

import pytest
from pypdf import PdfReader

from apps.certificates.models import Certificate
from apps.certificates.pdf import build_certificate
from common.models import AuditLog

from .test_certificates_api import ELIGIBILITY, issue

pytestmark = pytest.mark.django_db


@pytest.fixture
def unfinished_average(world, criteria, finish_program, held_seance, make_assignment, submit, grade):
    """Assiduité et programme remplis pour Awa ; moyenne 8/20 sous le minimum de 12/20."""
    criteria(min_attendance_rate="0.80", min_average="12", require_mandatory_assignments=False)
    finish_program()
    held_seance({world.awa_enrollment: "present", world.moussa_enrollment: "absent"})
    submission = submit(make_assignment(max_score=20), world.awa_enrollment)
    grade(submission, 8)
    return world


def test_eligibility_tells_participation_apart(client_for, unfinished_average):
    world = unfinished_average
    rows = client_for(world.pedagogy).get(ELIGIBILITY, {"cohort": world.cohort.pk}).data["rows"]
    rows = {row["student"]["full_name"]: row for row in rows}
    assert rows["Awa Ndiaye"]["all_met"] is False
    assert rows["Awa Ndiaye"]["participation_met"] is True
    assert rows["Moussa Diop"]["participation_met"] is False


def test_participation_is_issued_without_waiver(client_for, unfinished_average):
    world = unfinished_average
    response = issue(client_for(world.pedagogy), world.awa_enrollment, kind="participation")
    assert response.status_code == 201, response.data
    assert response.data["kind"] == "participation"
    assert response.data["kind_label"] == "Attestation de participation"
    assert response.data["document_label"] == "Attestation de participation"
    assert response.data["with_waiver"] is False
    codes = [item["code"] for item in response.data["criteria_snapshot"]["criteria"]]
    assert codes == ["attendance", "program"]
    log = AuditLog.objects.get(action="certificate.issue")
    assert log.after["kind"] == "participation"


def test_achievement_still_requires_every_criterion(client_for, unfinished_average):
    world = unfinished_average
    response = issue(client_for(world.pedagogy), world.awa_enrollment)
    assert response.status_code == 409
    assert response.data["code"] == "criteria_not_met"
    response = issue(
        client_for(world.pedagogy), world.awa_enrollment, waiver_reason="Rattrapage validé en jury"
    )
    assert response.status_code == 201
    assert response.data["kind"] == "achievement"
    assert response.data["document_label"] == "Attestation de réussite"


def test_participation_without_attendance_needs_a_waiver(client_for, unfinished_average):
    world = unfinished_average
    response = issue(client_for(world.pedagogy), world.moussa_enrollment, kind="participation")
    assert response.status_code == 409
    assert not Certificate.objects.filter(enrollment=world.moussa_enrollment).exists()


def test_participation_carries_no_mention(client_for, unfinished_average):
    world = unfinished_average
    response = issue(
        client_for(world.pedagogy), world.awa_enrollment, kind="participation", mention="Très bien"
    )
    assert response.status_code == 400
    assert "mention" in response.data


def test_unknown_kind_is_refused(client_for, unfinished_average):
    world = unfinished_average
    response = issue(client_for(world.pedagogy), world.awa_enrollment, kind="diplome")
    assert response.status_code == 400


def test_each_model_prints_its_own_wording(client_for, unfinished_average):
    world = unfinished_average
    issue(client_for(world.pedagogy), world.awa_enrollment, kind="participation")
    certificate = Certificate.objects.get(enrollment=world.awa_enrollment)
    buffer = io.BytesIO()
    build_certificate(buffer, certificate)
    text = PdfReader(io.BytesIO(buffer.getvalue())).pages[0].extract_text()
    assert "ATTESTATION DE PARTICIPATION" in text
    assert "a participé à la formation" in text
