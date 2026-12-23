import pytest
from django.urls import reverse

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client, superuser):
    client.force_login(superuser)
    return client


@pytest.mark.parametrize("model", ["resource", "assignment", "submission", "grade"])
def test_learning_models_are_read_only_in_admin(admin_client, model):
    assert admin_client.get(reverse(f"admin:learning_{model}_changelist")).status_code == 200
    assert admin_client.get(reverse(f"admin:learning_{model}_add")).status_code == 403


def test_grade_page_shows_history(admin_client, world, submitted):
    from apps.learning import services

    _, submission = submitted()
    grade = services.grade_submission(actor=world.trainer, submission=submission, score=10, publish=True)
    services.grade_submission(
        actor=world.trainer, submission=submission, score=11, publish=True, reason="Recompte"
    )
    response = admin_client.get(reverse("admin:learning_grade_change", args=[grade.pk]))
    assert response.status_code == 200
    assert "Recompte" in response.content.decode()
