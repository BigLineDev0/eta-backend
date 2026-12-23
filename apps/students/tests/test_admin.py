import pytest
from django.urls import reverse

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client, superuser):
    client.force_login(superuser)
    return client


def test_enrollments_are_read_only_in_admin(admin_client, make_enrollment):
    enrollment = make_enrollment()
    change_url = reverse("admin:students_enrollment_change", args=[enrollment.pk])
    assert admin_client.get(reverse("admin:students_enrollment_changelist")).status_code == 200
    assert admin_client.get(change_url).status_code == 200
    assert admin_client.post(change_url, {"status": "confirmed"}).status_code == 403
    assert admin_client.get(reverse("admin:students_enrollment_add")).status_code == 403
    delete_url = reverse("admin:students_enrollment_delete", args=[enrollment.pk])
    assert admin_client.post(delete_url, {"post": "yes"}).status_code == 403
    enrollment.refresh_from_db()
    assert enrollment.status == "pending"


def test_student_profiles_are_read_only_in_admin(admin_client, make_student):
    profile = make_student()
    assert (
        admin_client.get(reverse("admin:students_studentprofile_change", args=[profile.pk])).status_code
        == 200
    )
    assert admin_client.get(reverse("admin:students_studentprofile_add")).status_code == 403
