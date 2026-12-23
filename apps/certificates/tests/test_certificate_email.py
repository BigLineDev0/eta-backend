"""Envoi de l'attestation en PDF à l'apprenant (décision du 23/12/2026). Données fictives."""

import pytest
from django.core import mail

from apps.certificates.models import Certificate
from common.models import AcademySettings, AuditLog, EmailLog

pytestmark = pytest.mark.django_db

REGISTRY = "/api/v1/certificates/"


def issue(client, enrollment):
    return client.post(REGISTRY, {"enrollment": enrollment.pk, "confirm": True}, format="json")


def test_sent_automatically_with_pdf(eligible, client_for, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        response = issue(client_for(eligible.pedagogy), eligible.awa_enrollment)
    assert response.status_code == 201, response.data
    certificate = Certificate.objects.get()
    message = mail.outbox[-1]
    assert message.to == [eligible.awa.user.email]
    assert certificate.number in message.subject
    filename, content, mimetype = message.attachments[0]
    assert filename == f"attestation-{certificate.number}.pdf" and content.startswith(b"%PDF")
    assert f"code={certificate.verification_code}" in message.body
    assert EmailLog.objects.get(kind="certificate").target_id == certificate.pk


def test_not_sent_when_disabled(eligible, client_for, django_capture_on_commit_callbacks):
    config = AcademySettings.load()
    config.email_certificates = False
    config.save()
    with django_capture_on_commit_callbacks(execute=True):
        assert issue(client_for(eligible.pedagogy), eligible.awa_enrollment).status_code == 201
    assert not EmailLog.objects.filter(kind="certificate").exists()


def test_send_endpoint_rights_and_revoked(eligible, client_for):
    assert issue(client_for(eligible.pedagogy), eligible.awa_enrollment).status_code == 201
    certificate = Certificate.objects.get()
    url = f"{REGISTRY}{certificate.pk}/send/"
    assert client_for(eligible.finance).post(url).status_code == 403
    response = client_for(eligible.pedagogy).post(url)
    assert response.status_code == 200
    assert response.json() == {"delivery": "sent", "to": eligible.awa.user.email}
    assert AuditLog.objects.filter(action="certificate.email").count() == 1
    revoke = client_for(eligible.pedagogy).post(f"{REGISTRY}{certificate.pk}/revoke/", {"reason": "Erreur"})
    assert revoke.status_code == 200
    response = client_for(eligible.pedagogy).post(url)
    assert response.status_code == 409 and response.json()["code"] == "certificate_revoked"
