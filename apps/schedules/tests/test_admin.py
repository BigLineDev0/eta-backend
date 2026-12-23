import pytest
from django.urls import reverse

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client, superuser):
    client.force_login(superuser)
    return client


def test_seances_and_attendance_are_read_only_in_admin(admin_client, make_seance):
    seance = make_seance()
    change_url = reverse("admin:schedules_seance_change", args=[seance.pk])
    assert admin_client.get(reverse("admin:schedules_seance_changelist")).status_code == 200
    assert admin_client.get(change_url).status_code == 200
    assert admin_client.post(change_url, {"status": "cancelled"}).status_code == 403
    assert admin_client.get(reverse("admin:schedules_seance_add")).status_code == 403
    assert admin_client.get(reverse("admin:attendance_attendance_changelist")).status_code == 200
    assert admin_client.get(reverse("admin:attendance_attendance_add")).status_code == 403
    seance.refresh_from_db()
    assert seance.status == "planned"
