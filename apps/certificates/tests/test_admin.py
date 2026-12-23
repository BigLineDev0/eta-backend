import pytest
from django.urls import reverse

from apps.certificates import services

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client, superuser):
    client.force_login(superuser)
    return client


def test_certificates_are_read_only_in_admin(admin_client, eligible):
    certificate = services.issue(actor=eligible.pedagogy, enrollment=eligible.awa_enrollment)
    assert admin_client.get(reverse("admin:certificates_certificate_changelist")).status_code == 200
    assert admin_client.get(reverse("admin:certificates_certificate_add")).status_code == 403
    page = admin_client.get(reverse("admin:certificates_certificate_change", args=[certificate.pk]))
    assert page.status_code == 200
    assert certificate.number in page.content.decode()
    delete = admin_client.post(reverse("admin:certificates_certificate_delete", args=[certificate.pk]))
    assert delete.status_code == 403
