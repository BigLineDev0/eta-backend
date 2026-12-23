import pytest
from django.urls import reverse

from apps.admissions import services
from apps.admissions.models import Lead

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client, superuser):
    client.force_login(superuser)
    return client


def test_leads_are_read_only_in_admin(admin_client):
    lead = services.create_lead(actor=None, data={"first_name": "Awa", "email": "awa@exemple.sn"})
    services.change_status(actor=None, lead=lead, status="to_contact")
    assert admin_client.get(reverse("admin:admissions_lead_changelist")).status_code == 200
    change_url = reverse("admin:admissions_lead_change", args=[lead.pk])
    page = admin_client.get(change_url)
    assert page.status_code == 200
    assert "Changement de statut" in page.content.decode()
    assert admin_client.post(change_url, {"status": "accepted"}).status_code == 403
    delete_url = reverse("admin:admissions_lead_delete", args=[lead.pk])
    assert admin_client.post(delete_url, {"post": "yes"}).status_code == 403
    assert admin_client.get(reverse("admin:admissions_lead_add")).status_code == 403
    assert Lead.objects.get().status == "to_contact"


def test_contact_messages_are_read_only_in_admin(admin_client):
    message = services.submit_contact_message(
        data={"full_name": "Moussa Diop", "email": "m@exemple.sn", "subject": "other", "message": "Bonjour."}
    )
    assert admin_client.get(reverse("admin:admissions_contactmessage_changelist")).status_code == 200
    assert (
        admin_client.get(reverse("admin:admissions_contactmessage_change", args=[message.pk])).status_code
        == 200
    )
    assert admin_client.get(reverse("admin:admissions_contactmessage_add")).status_code == 403
