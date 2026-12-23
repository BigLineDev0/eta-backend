"""Paramètres de l'académie : réservés à l'administrateur, contrôlés et journalisés."""

import pytest
from django.core import mail

from common.models import AcademySettings, AuditLog

URL = "/api/v1/academy-settings/"


@pytest.fixture
def admin(make_user):
    return make_user(kind="staff", functions=("admin",))


@pytest.mark.parametrize(
    ("kind", "functions"), [("staff", ("pedagogy", "finance")), ("trainer", ()), ("student", ())]
)
def test_only_administrators(client_for, make_user, kind, functions):
    client = client_for(make_user(kind=kind, functions=functions))
    assert client.get(URL).status_code == 403
    assert client.patch(URL, {"due_soon_days": 5}, format="json").status_code == 403
    assert client.post(f"{URL}test-email/").status_code == 403


def test_read_and_update(client_for, admin):
    client = client_for(admin)
    # Coordonnées reprises du site par la migration content.0002 (communiquées par l'académie).
    assert client.get(URL).json()["official_email"] == "elitetechacademy@gmail.com"
    payload = {"official_phone": "+221 33 000 00 00", "due_soon_days": 7, "max_upload_mb": 10}
    response = client.patch(URL, payload, format="json")
    assert response.status_code == 200, response.json()
    assert AcademySettings.load().due_soon_days == 7
    entry = AuditLog.objects.get(action="academy_settings.update")
    assert entry.before == {"official_phone": "+221 78 475 16 39", "due_soon_days": 10}
    assert entry.after == {"official_phone": "+221 33 000 00 00", "due_soon_days": 7}


def test_unchanged_values_are_not_logged(client_for, admin):
    assert client_for(admin).patch(URL, {"due_soon_days": 10}, format="json").status_code == 200
    assert not AuditLog.objects.filter(action="academy_settings.update").exists()


@pytest.mark.parametrize(
    "payload",
    [{"due_soon_days": 0}, {"max_upload_mb": 500}, {"official_email": "abc"}, {"official_phone": "x"}],
)
def test_invalid_values(client_for, admin, payload):
    response = client_for(admin).patch(URL, payload, format="json")
    assert response.status_code == 400
    assert set(response.json()) >= set(payload)


def test_test_email_goes_to_the_administrator(client_for, admin):
    response = client_for(admin).post(f"{URL}test-email/")
    assert response.json() == {"delivery": "sent", "to": admin.email}
    assert mail.outbox[0].to == [admin.email]
