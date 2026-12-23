"""Propositions de contenu : le formateur propose, le responsable ou l'administrateur décide."""

import pytest

from apps.catalog.models import CourseProposal
from apps.communications.models import Notification
from common.models import AuditLog

pytestmark = pytest.mark.django_db

URL = "/api/v1/catalog/proposals/"


@pytest.fixture
def setup(make_course, make_session, make_cohort, make_trainer, staff):
    course = make_course(status="published", modules=2)
    trainer = make_trainer()
    make_cohort(session=make_session(course=course), trainer=trainer)
    return {
        "course": course,
        "other": make_course(),
        "trainer": trainer.user,
        "outsider": make_trainer().user,
        "manager": staff("pedagogy", "finance"),
        "admin": staff("admin"),
    }


def propose(client, setup, **extra):
    module = setup["course"].modules.first()
    payload = {
        "course": setup["course"].pk,
        "message": "Mise à jour après la première promotion.",
        "fields": {"summary": "Nouveau résumé", "objectives": ["Créer un site", " "]},
        "modules": [
            {"id": module.pk, "title": module.title, "topics": ["HTML", "CSS", "Accessibilité"]},
            {"title": "Déploiement", "topics": ["Hébergement"]},
        ],
        **extra,
    }
    return client.post(URL, payload, format="json")


def test_trainer_proposes_without_changing_the_course(client_for, setup):
    response = propose(client_for(setup["trainer"]), setup)
    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["status"] == "pending"
    assert body["changes"]["fields"] == {"summary": "Nouveau résumé", "objectives": ["Créer un site"]}
    assert len(body["changes"]["modules"]) == 2
    setup["course"].refresh_from_db()
    assert setup["course"].summary != "Nouveau résumé" and setup["course"].modules.count() == 2
    assert Notification.objects.filter(recipient=setup["manager"], kind="course_proposal").exists()
    # Une seule proposition à relire à la fois.
    assert propose(client_for(setup["trainer"]), setup).status_code == 409


def test_scope_and_rights(client_for, setup):
    assert propose(client_for(setup["outsider"]), setup).status_code == 400  # pas sa formation
    assert propose(client_for(setup["trainer"]), setup, course=setup["other"].pk).status_code == 400
    assert propose(client_for(setup["manager"]), setup).status_code == 403  # l'équipe modifie directement
    proposal = propose(client_for(setup["trainer"]), setup).json()
    assert client_for(setup["outsider"]).get(f"{URL}{proposal['id']}/").status_code == 404
    assert client_for(setup["trainer"]).post(f"{URL}{proposal['id']}/accept/").status_code == 403
    # Le formateur ne publie toujours pas la formation elle-même.
    course_url = f"/api/v1/catalog/courses/{setup['course'].pk}/"
    assert client_for(setup["trainer"]).patch(course_url, {"summary": "x"}).status_code == 403
    assert client_for(setup["trainer"]).post(f"{course_url}publish/").status_code == 403


def test_nothing_to_propose_and_unknown_fields(client_for, setup):
    client = client_for(setup["trainer"])
    course = setup["course"]
    response = client.post(URL, {"course": course.pk, "fields": {"summary": course.summary}}, format="json")
    assert response.status_code == 400
    response = client.post(URL, {"course": course.pk, "fields": {"code": "XX"}}, format="json")
    assert response.status_code == 400 or "code" not in response.json().get("changes", {}).get("fields", {})
    foreign = setup["other"].modules.first()
    response = client.post(
        URL, {"course": course.pk, "modules": [{"id": foreign.pk, "title": "X"}]}, format="json"
    )
    assert response.status_code == 400


def test_acceptance_applies_and_is_traced(client_for, setup):
    proposal = propose(client_for(setup["trainer"]), setup).json()
    response = client_for(setup["manager"]).post(f"{URL}{proposal['id']}/accept/", {"note": "Merci."})
    assert response.status_code == 200 and response.json()["status"] == "accepted"
    course = setup["course"]
    course.refresh_from_db()
    assert course.summary == "Nouveau résumé" and course.objectives == ["Créer un site"]
    assert course.publication_status == "published"
    assert course.modules.count() == 3 and course.modules.first().topics[-1] == "Accessibilité"
    assert AuditLog.objects.filter(action="course.proposal.accept").exists()
    assert Notification.objects.filter(recipient=setup["trainer"], kind="proposal_reviewed").exists()
    assert (
        client_for(setup["admin"]).post(f"{URL}{proposal['id']}/reject/", {"note": "Non"}).status_code == 409
    )


def test_rejection_needs_a_note_and_withdrawal(client_for, setup):
    proposal = propose(client_for(setup["trainer"]), setup).json()
    url = f"{URL}{proposal['id']}/"
    assert client_for(setup["admin"]).post(f"{url}reject/", {"note": " "}).status_code == 400
    assert client_for(setup["admin"]).post(f"{url}reject/", {"note": "Hors programme."}).status_code == 200
    second = propose(client_for(setup["trainer"]), setup).json()
    assert client_for(setup["trainer"]).post(f"{URL}{second['id']}/withdraw/").status_code == 200
    assert CourseProposal.objects.filter(status="pending").count() == 0


def test_outdated_proposal_is_not_applied(client_for, setup):
    proposal = propose(client_for(setup["trainer"]), setup).json()
    course = setup["course"]
    course.summary = "Changé par le responsable"
    course.save()
    response = client_for(setup["manager"]).post(f"{URL}{proposal['id']}/accept/")
    assert response.status_code == 409 and response.json()["code"] == "proposal_outdated"
    # Le formateur met sa proposition à jour, elle redevient applicable.
    response = client_for(setup["trainer"]).patch(
        f"{URL}{proposal['id']}/", {"fields": {"summary": "Nouveau résumé"}}, format="json"
    )
    assert response.status_code == 200
    assert client_for(setup["manager"]).post(f"{URL}{proposal['id']}/accept/").status_code == 200
