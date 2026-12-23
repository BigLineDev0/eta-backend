"""Attestations en PDF (ATT-003, ATT-004). Données fictives."""

import io

import pytest
from pypdf import PdfReader

from apps.certificates import services

pytestmark = pytest.mark.django_db


def text_of(response) -> str:
    reader = PdfReader(io.BytesIO(response.content))
    return " ".join(page.extract_text() for page in reader.pages).replace("\xa0", " ")


@pytest.fixture
def certificate(eligible):
    return services.issue(actor=eligible.pedagogy, enrollment=eligible.awa_enrollment, mention="Très bien")


def staff_url(certificate):
    return f"/api/v1/certificates/{certificate.pk}/pdf/"


def my_url(certificate):
    return f"/api/v1/me/certificates/{certificate.number}/pdf/"


def test_pedagogy_downloads_a_landscape_certificate(client_for, eligible, certificate, settings):
    settings.FRONTEND_URL = "https://academie.exemple.sn"
    response = client_for(eligible.pedagogy).get(staff_url(certificate))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    page = PdfReader(io.BytesIO(response.content)).pages[0]
    assert page.mediabox.width > page.mediabox.height  # A4 paysage
    text = text_of(response)
    for expected in (
        "ATTESTATION DE RÉUSSITE",
        "Awa Ndiaye",
        "Développement web",
        "du 11 janvier 2027 au 30 avril 2027",
        "Mention : Très bien",
        certificate.number,
        certificate.verification_code,
        f"https://academie.exemple.sn/verifier-attestation?code={certificate.verification_code}",
    ):
        assert expected in text, expected
    assert "RÉVOQUÉE" not in text


def test_revoked_certificate_is_marked_and_hidden_from_the_learner(client_for, eligible, certificate):
    services.revoke(actor=eligible.pedagogy, certificate=certificate, reason="Erreur de délivrance")
    response = client_for(eligible.admin).get(staff_url(certificate))
    assert response.status_code == 200
    assert "RÉVOQUÉE" in text_of(response)
    assert client_for(eligible.awa.user).get(my_url(certificate)).status_code == 404


@pytest.mark.parametrize("who", ["finance", "trainer"])
def test_other_profiles_cannot_download(client_for, eligible, certificate, who):
    assert client_for(getattr(eligible, who)).get(staff_url(certificate)).status_code == 403


def test_learner_downloads_only_his_certificate(client_for, eligible, certificate):
    assert client_for(eligible.awa.user).get(my_url(certificate)).status_code == 200
    assert client_for(eligible.moussa.user).get(my_url(certificate)).status_code == 404
    assert client_for(eligible.awa.user).get(staff_url(certificate)).status_code == 403
