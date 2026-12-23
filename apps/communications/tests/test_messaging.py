"""Messagerie apprenant–formateur (COM-006, décision du 23/12/2026). Données fictives."""

import datetime
from types import SimpleNamespace

import pytest
from django.utils import timezone

from apps.communications.models import Conversation, Message, Notification
from common.models import AuditLog

pytestmark = pytest.mark.django_db

CONVERSATIONS = "/api/v1/conversations/"


@pytest.fixture
def world(make_course, make_session, make_cohort, make_trainer, make_student, make_enrollment, staff):
    session = make_session(course=make_course(), status="in_progress")
    trainer, other_trainer = make_trainer(), make_trainer()
    cohort = make_cohort(session=session, trainer=trainer, name="Promotion A")
    other_cohort = make_cohort(
        session=make_session(course=session.course, status=session.status, label="Session B"),
        trainer=other_trainer,
        name="Promotion B",
    )
    awa, moussa, binta = make_student(first_name="Awa"), make_student(first_name="Moussa"), make_student()
    return SimpleNamespace(
        cohort=cohort,
        trainer=trainer.user,
        trainer_profile=trainer,
        other_trainer=other_trainer.user,
        awa=make_enrollment(student=awa, cohort=cohort, status="confirmed").student.user,
        awa_enrollment=awa.enrollments.get(),
        moussa=make_enrollment(student=moussa, cohort=cohort, status="confirmed").student.user,
        cancelled=make_enrollment(student=binta, cohort=cohort, status="cancelled").student.user,
        outsider=make_enrollment(
            student=make_student(), cohort=other_cohort, status="confirmed"
        ).student.user,
        pedagogy=staff("pedagogy"),
        finance=staff("finance"),
        admin=staff("admin"),
    )


def start(client, cohort, person):
    return client.post(CONVERSATIONS, {"cohort": cohort.pk, "person": person.pk}, format="json")


def send(client, conversation_id, body="Bonjour, une question sur le devoir."):
    return client.post(f"{CONVERSATIONS}{conversation_id}/messages/", {"body": body}, format="json")


@pytest.fixture
def thread(world, client_for):
    """Fil ouvert par Awa avec son formateur, un message envoyé."""
    response = start(client_for(world.awa), world.cohort, world.trainer)
    assert response.status_code == 201, response.json()
    conversation_id = response.json()["id"]
    assert send(client_for(world.awa), conversation_id).status_code == 201
    return conversation_id


def test_contacts_follow_the_session(world, client_for):
    learner = client_for(world.awa).get(CONVERSATIONS + "contacts/").json()
    assert [row["person"]["id"] for row in learner] == [world.trainer.pk]
    trainer = client_for(world.trainer).get(CONVERSATIONS + "contacts/").json()
    assert {row["person"]["id"] for row in trainer} == {world.awa.pk, world.moussa.pk}  # ni annulée, ni autre
    assert client_for(world.pedagogy).get(CONVERSATIONS + "contacts/").json() == []


def test_learner_writes_and_trainer_is_notified(world, client_for, thread):
    notification = Notification.objects.get(recipient=world.trainer, kind="message_received")
    assert "question" not in notification.body  # le texte n'est jamais repris (copie e-mail)
    assert notification.link == f"/espace/formateur/messages?conversation={thread}"
    rows = client_for(world.trainer).get(CONVERSATIONS).json()["results"]
    assert rows[0]["unread"] == 1 and rows[0]["other"]["id"] == world.awa.pk
    assert rows[0]["last_message"].startswith("Bonjour")
    thread_data = client_for(world.trainer).get(f"{CONVERSATIONS}{thread}/messages/").json()
    assert thread_data["access"] == "participant" and thread_data["can_write"] is True
    assert client_for(world.trainer).get(CONVERSATIONS).json()["results"][0]["unread"] == 0
    assert Message.objects.get().read_at is not None


def test_reopening_returns_the_same_thread(world, client_for, thread):
    response = start(client_for(world.trainer), world.cohort, world.awa)
    assert (response.status_code, response.json()["id"]) == (200, thread)
    assert Conversation.objects.count() == 1


@pytest.mark.parametrize(
    "who, whom",
    [("awa", "moussa"), ("awa", "other_trainer"), ("trainer", "outsider"), ("trainer", "cancelled")],
)
def test_out_of_scope_pairs_are_refused(world, client_for, who, whom):
    response = start(client_for(getattr(world, who)), world.cohort, getattr(world, whom))
    assert response.status_code == 400 and "person" in response.json()


@pytest.mark.parametrize("who", ["moussa", "other_trainer", "pedagogy", "admin", "finance"])
def test_third_parties_cannot_read_an_unreported_thread(world, client_for, thread, who):
    client = client_for(getattr(world, who))
    assert client.get(f"{CONVERSATIONS}{thread}/messages/").status_code == 404
    assert send(client, thread).status_code == 404
    assert client.get(CONVERSATIONS).json()["results"] == []


def test_body_rules(world, client_for, thread):
    client = client_for(world.awa)
    assert send(client, thread, "   ").status_code == 400
    assert send(client, thread, "x" * 2001).status_code == 400


def test_thread_closes_when_the_enrollment_ends(world, client_for, thread):
    world.awa_enrollment.status = "completed"
    world.awa_enrollment.save(update_fields=["status"])
    data = client_for(world.trainer).get(f"{CONVERSATIONS}{thread}/messages/").json()
    assert data["can_write"] is False and len(data["messages"]) == 1  # toujours lisible
    response = send(client_for(world.trainer), thread)
    assert response.status_code == 409 and response.json()["code"] == "conversation_closed"


def test_thread_closes_when_the_trainer_leaves(world, client_for, thread):
    assignment = world.trainer_profile.assignments.get()
    assignment.start_date = timezone.localdate() - datetime.timedelta(days=10)
    assignment.end_date = timezone.localdate() - datetime.timedelta(days=1)
    assignment.save(update_fields=["start_date", "end_date"])
    assert send(client_for(world.awa), thread).status_code == 409


def test_report_lets_pedagogy_read_with_audit(world, client_for, thread):
    learner = client_for(world.awa)
    assert learner.post(f"{CONVERSATIONS}{thread}/report/", {"reason": ""}, format="json").status_code == 400
    response = learner.post(f"{CONVERSATIONS}{thread}/report/", {"reason": "Propos déplacés"}, format="json")
    assert response.status_code == 200 and response.json()["reported"] is True
    assert Notification.objects.filter(recipient=world.pedagogy, kind="message_reported").exists()
    again = learner.post(f"{CONVERSATIONS}{thread}/report/", {"reason": "Encore"}, format="json")
    assert again.status_code == 409

    pedagogy = client_for(world.pedagogy)
    [row] = pedagogy.get(CONVERSATIONS + "reported/").json()
    assert row["report_reason"] == "Propos déplacés" and row["reported_by"]["id"] == world.awa.pk
    data = pedagogy.get(f"{CONVERSATIONS}{thread}/messages/").json()
    assert (data["access"], data["can_write"], len(data["messages"])) == ("moderator", False, 1)
    assert Message.objects.get().read_at is None  # la lecture de la pédagogie ne vaut pas lecture
    assert AuditLog.objects.filter(action="conversation.moderate_view", actor=world.pedagogy).exists()
    assert send(pedagogy, thread).status_code == 403

    resolved = pedagogy.post(f"{CONVERSATIONS}{thread}/resolve/", {"note": "Rappel fait"}, format="json")
    assert resolved.status_code == 200 and resolved.json()["resolved_by"]["id"] == world.pedagogy.pk
    assert pedagogy.post(f"{CONVERSATIONS}{thread}/resolve/", {}, format="json").status_code == 409


@pytest.mark.parametrize("who", ["finance", "trainer", "awa"])
def test_reported_list_is_for_pedagogy_only(world, client_for, who):
    assert client_for(getattr(world, who)).get(CONVERSATIONS + "reported/").status_code == 403


def test_sending_is_rate_limited(world, client_for, thread, settings):
    rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "DEFAULT_THROTTLE_RATES": {**rates, "message_send": "2/min"},
    }
    from rest_framework.throttling import ScopedRateThrottle

    ScopedRateThrottle.THROTTLE_RATES = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    try:
        client = client_for(world.trainer)
        codes = [send(client, thread).status_code for _ in range(3)]
    finally:
        ScopedRateThrottle.THROTTLE_RATES = rates
    assert codes[-1] == 429
