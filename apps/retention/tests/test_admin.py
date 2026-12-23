import pytest
from django.urls import reverse

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client, superuser):
    client.force_login(superuser)
    return client


@pytest.mark.parametrize("model", ["alertrule", "alert", "supportaction"])
def test_retention_is_read_only_in_admin(admin_client, model):
    assert admin_client.get(reverse(f"admin:retention_{model}_changelist")).status_code == 200
    assert admin_client.get(reverse(f"admin:retention_{model}_add")).status_code == 403


def test_alert_page_hides_confidential_reason(admin_client, world, reported):
    from apps.retention import services

    services.transition(actor=world.pedagogy, alert=reported, state="interruption_to_confirm")
    services.add_contact(actor=world.pedagogy, alert=reported, channel="call", result="reached")
    services.confirm_dropout(
        actor=world.pedagogy,
        alert=reported,
        reason_category="personal",
        comment="Commentaire confidentiel de test",
    )
    page = admin_client.get(reverse("admin:retention_alert_change", args=[reported.pk])).content.decode()
    assert "Commentaire confidentiel de test" not in page
    assert "Problème personnel" not in page
