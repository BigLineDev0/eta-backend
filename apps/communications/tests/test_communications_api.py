"""Annonces et notifications (API_DOCUMENTATION §13, COM-001 à COM-003, PLN-005). Données fictives."""

import datetime
import io
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.communications.models import Announcement, Notification
from common.models import AuditLog

pytestmark = pytest.mark.django_db

ANNOUNCEMENTS = "/api/v1/announcements/"
NOTIFICATIONS = "/api/v1/notifications/"


@pytest.fixture
def world(make_course, make_session, make_cohort, make_trainer, make_student, make_enrollment, staff):
    course = make_course(modules=2)
    session = make_session(course=course, status="in_progress")
    trainer, other_trainer = make_trainer(), make_trainer()
    cohort = make_cohort(session=session, trainer=trainer, name="Promotion A")
    other_cohort = make_cohort(
        session=make_session(course=session.course, status=session.status, label="Session B"),
        trainer=other_trainer,
        name="Promotion B",
    )
    awa, moussa, binta = make_student(first_name="Awa"), make_student(first_name="Moussa"), make_student()
    return SimpleNamespace(
        course=course,
        session=session,
        cohort=cohort,
        other_cohort=other_cohort,
        trainer=trainer.user,
        trainer_profile=trainer,
        other_trainer=other_trainer.user,
        awa=make_enrollment(student=awa, cohort=cohort, status="confirmed"),
        moussa=make_enrollment(student=moussa, cohort=cohort, status="confirmed"),
        # Inscription annulée : plus aucune annonce ni notification de la promotion.
        cancelled=make_enrollment(student=binta, cohort=cohort, status="cancelled"),
        outsider=make_enrollment(student=make_student(), cohort=other_cohort, status="confirmed"),
        pedagogy=staff("pedagogy"),
        finance=staff("finance"),
        admin=staff("admin"),
        manager=staff("finance", "pedagogy"),
    )


def user_of(enrollment):
    return enrollment.student.user


def notified(user, kind=None):
    queryset = Notification.objects.filter(recipient=user)
    return queryset.filter(kind=kind) if kind else queryset


def publish(client_for, user, **data):
    return client_for(user).post(ANNOUNCEMENTS, {"title": "Atelier", "body": "Samedi à 10 h.", **data})


# --- Annonces : publication ---


def test_trainer_publishes_to_his_cohort_and_learners_are_notified(client_for, world):
    response = publish(client_for, world.trainer, cohort=world.cohort.pk)
    assert response.status_code == 201
    data = response.json()
    assert data["cohort"]["name"] == "Promotion A"
    assert data["audience"] == "students"
    assert data["author"]["full_name"] == world.trainer.get_full_name()
    assert notified(user_of(world.awa), "announcement").count() == 1
    assert notified(user_of(world.moussa)).get().link == "/espace/apprenant"
    for user in (user_of(world.cancelled), user_of(world.outsider), world.trainer, world.other_trainer):
        assert not notified(user).exists()


@pytest.mark.parametrize("cohort", ["other", None])
def test_trainer_cannot_publish_outside_his_cohorts(client_for, world, cohort):
    target = world.other_cohort.pk if cohort else None
    response = publish(client_for, world.trainer, cohort=target)
    assert response.status_code == 400
    assert "cohort" in response.json()
    assert not Announcement.objects.exists()


def test_publication_rights_by_function(client_for, world):
    assert publish(client_for, world.pedagogy, cohort=world.cohort.pk).status_code == 201
    assert publish(client_for, world.admin).status_code == 201
    # Finances : annonces générales seulement (matrice « M (générales) »).
    assert publish(client_for, world.finance).status_code == 201
    assert publish(client_for, world.finance, cohort=world.cohort.pk).status_code == 403
    assert publish(client_for, world.manager, cohort=world.cohort.pk).status_code == 201
    assert publish(client_for, user_of(world.awa)).status_code == 403
    assert client_for(None).post(ANNOUNCEMENTS, {}).status_code in (401, 403)


def test_publication_is_validated_by_the_server(client_for, world):
    assert publish(client_for, world.pedagogy, title="  ").status_code == 400
    assert publish(client_for, world.pedagogy, body="").status_code == 400
    assert publish(client_for, world.pedagogy, audience="everyone").status_code == 400
    type(world.cohort).objects.filter(pk=world.cohort.pk).update(status="closed")
    response = publish(client_for, world.pedagogy, cohort=world.cohort.pk)
    assert response.status_code == 400
    assert "cohort" in response.json()


def test_general_announcement_reaches_its_audience(client_for, world):
    publish(client_for, world.pedagogy, audience="trainers")
    assert notified(world.trainer).count() == 1
    assert notified(world.other_trainer).count() == 1
    assert not notified(user_of(world.awa)).exists()
    publish(client_for, world.pedagogy, audience="all")
    assert notified(user_of(world.outsider)).count() == 1
    assert notified(world.trainer).count() == 2
    assert not notified(world.pedagogy).exists()  # l'auteur n'est jamais notifié


# --- Annonces : lecture filtrée ---


def titles(client_for, user, **params):
    response = client_for(user).get(ANNOUNCEMENTS, params)
    assert response.status_code == 200
    return {row["title"] for row in response.json()["results"]}


def test_each_profile_reads_only_its_announcements(client_for, world):
    publish(client_for, world.pedagogy, title="Générale apprenants")
    publish(client_for, world.pedagogy, title="Générale formateurs", audience="trainers")
    publish(client_for, world.trainer, title="Promotion A", cohort=world.cohort.pk)
    publish(client_for, world.other_trainer, title="Promotion B", cohort=world.other_cohort.pk)

    assert titles(client_for, user_of(world.awa)) == {"Générale apprenants", "Promotion A"}
    assert titles(client_for, user_of(world.outsider)) == {"Générale apprenants", "Promotion B"}
    assert titles(client_for, user_of(world.cancelled)) == {"Générale apprenants"}
    assert titles(client_for, world.trainer) == {"Générale formateurs", "Promotion A"}
    assert titles(client_for, world.manager) == {
        "Générale apprenants", "Générale formateurs", "Promotion A", "Promotion B",
    }  # fmt: skip
    assert titles(client_for, world.manager, cohort=world.cohort.pk) == {"Promotion A"}
    assert titles(client_for, world.manager, general=True) == {"Générale apprenants", "Générale formateurs"}


# --- Notifications ---


def test_notifications_are_personal(client_for, world):
    publish(client_for, world.trainer, cohort=world.cohort.pk)
    publish(client_for, world.trainer, cohort=world.cohort.pk, title="Deuxième")
    awa, moussa = user_of(world.awa), user_of(world.moussa)
    data = client_for(awa).get(NOTIFICATIONS).json()
    assert data["count"] == 2
    assert {row["is_read"] for row in data["results"]} == {False}

    first = notified(awa).order_by("pk").first()
    others = notified(moussa).first()
    assert client_for(awa).post(f"{NOTIFICATIONS}{others.pk}/read/").status_code == 404
    response = client_for(awa).post(f"{NOTIFICATIONS}{first.pk}/read/")
    assert response.status_code == 200
    assert response.json()["is_read"] is True
    assert client_for(awa).get(NOTIFICATIONS, {"unread": "true"}).json()["count"] == 1

    assert client_for(awa).post(f"{NOTIFICATIONS}read-all/").json() == {"updated": 1}
    assert client_for(awa).get(NOTIFICATIONS, {"unread": "true"}).json()["count"] == 0
    assert notified(moussa).filter(read_at__isnull=True).count() == 2
    assert client_for(None).get(NOTIFICATIONS).status_code in (401, 403)


# --- Séances (PLN-005) ---


@pytest.fixture
def upcoming(world, make_seance):
    return make_seance(cohort=world.cohort, starts_at=timezone.now() + datetime.timedelta(days=2))


def test_seance_cancellation_notifies_learners_and_trainer_without_the_reason(world, upcoming):
    from apps.schedules import services

    upcoming.trainer = world.trainer_profile
    upcoming.save()
    services.cancel_seance(actor=world.pedagogy, seance=upcoming, reason="Formateur malade (motif interne)")
    for user in (user_of(world.awa), user_of(world.moussa), world.trainer):
        notification = notified(user, "seance_cancelled").get()
        assert "motif interne" not in notification.title + notification.body
    assert notified(user_of(world.awa)).get().link == "/espace/apprenant/planning"
    assert notified(world.trainer).get().link == "/espace/formateur/seances"
    assert not notified(user_of(world.outsider)).exists()
    assert not notified(world.pedagogy).exists()


def test_seance_changes_are_notified_only_when_they_matter(world, upcoming):
    from apps.schedules import services

    services.update_seance(actor=world.pedagogy, seance=upcoming, data={"title": "Nouveau titre"})
    assert not Notification.objects.exists()
    later = upcoming.starts_at + datetime.timedelta(hours=3)
    services.update_seance(
        actor=world.pedagogy,
        seance=upcoming,
        data={"starts_at": later, "ends_at": later + datetime.timedelta(hours=2)},
    )
    assert notified(user_of(world.awa), "seance_changed").count() == 1


def test_postponement_and_past_seances(world, upcoming, make_seance):
    from apps.schedules import services

    new_start = upcoming.starts_at + datetime.timedelta(days=7)
    services.postpone_seance(
        actor=world.pedagogy,
        seance=upcoming,
        starts_at=new_start,
        ends_at=new_start + datetime.timedelta(hours=2),
        reason="Salle indisponible",
    )
    assert notified(user_of(world.awa), "seance_postponed").get().title.startswith("Séance reportée au ")
    Notification.objects.all().delete()
    # Une séance passée saisie après coup : rien à annoncer.
    services.create_seance(
        actor=world.pedagogy,
        cohort=world.cohort,
        data={
            "starts_at": timezone.now() - datetime.timedelta(days=1),
            "ends_at": timezone.now() - datetime.timedelta(days=1) + datetime.timedelta(hours=2),
        },
    )
    assert not Notification.objects.exists()


# --- Devoirs, notes, suivi, demandes ---


def test_assignment_and_grade_notifications(world):
    from apps.learning import services

    assignment = services.create_assignment(
        actor=world.trainer,
        cohort=world.cohort,
        data={"title": "Projet", "kind": "project", "due_at": timezone.now() + datetime.timedelta(days=7)},
    )
    assert not Notification.objects.exists()  # brouillon : invisible des apprenants
    services.publish_assignment(actor=world.trainer, assignment=assignment)
    assert notified(user_of(world.awa), "assignment_published").get().title == "Nouveau devoir : Projet"
    assert not notified(user_of(world.cancelled)).exists()

    submission = services.submit(
        actor=user_of(world.awa),
        assignment=assignment,
        enrollment=world.awa,
        link="https://exemple.sn/projet",
    )
    grade = services.grade_submission(actor=world.trainer, submission=submission, score=12)
    assert not notified(user_of(world.awa), "grade_published").exists()  # note non publiée
    services.grade_submission(actor=world.trainer, submission=submission, score=12, publish=True)
    assert notified(user_of(world.awa), "grade_published").count() == 1
    services.grade_submission(
        actor=world.pedagogy, submission=submission, score=14, publish=True, reason="Erreur de barème"
    )
    assert notified(user_of(world.awa), "grade_changed").count() == 1
    assert grade.pk == submission.grade.pk
    assert not notified(user_of(world.moussa), "grade_published").exists()


def test_alert_notifications_never_reach_the_learner(world):
    from apps.retention import services

    alert, _ = services.report(
        actor=world.trainer, enrollment=world.awa, signals=["repeated_absences"], comment="Absent."
    )
    assert notified(world.pedagogy, "alert_to_handle").count() == 1
    assert not notified(world.finance).exists()
    assert not notified(world.trainer).exists()
    assert not notified(user_of(world.awa)).exists()

    services.assign(actor=world.pedagogy, alert=alert, owner=world.trainer)
    owned = notified(world.trainer, "alert_assigned").get()
    assert owned.link == "/espace/formateur/suivi"
    services.add_action(
        actor=world.pedagogy,
        alert=alert,
        data={
            "action_type": "meeting",
            "description": "Appeler l'apprenant.",
            "owner": world.pedagogy,
            "due_date": timezone.localdate(),
        },
    )
    assert not notified(world.pedagogy, "action_assigned").exists()  # confiée à soi-même
    assert not notified(user_of(world.awa)).exists()


def test_lead_assignment_notifies_the_new_owner(world):
    from apps.admissions import services

    lead = services.create_lead(
        actor=world.admin, data={"first_name": "Prospect", "phone": "+221770000001", "owner": world.finance}
    )
    notification = notified(world.finance, "lead_assigned").get()
    assert notification.link == f"/espace/equipe/demandes?demande={notification.target_id}"
    services.update_lead(actor=world.finance, lead=lead, data={"owner": world.admin})
    assert notified(world.admin, "lead_assigned").count() == 1
    services.update_lead(actor=world.admin, lead=lead, data={"owner": world.finance})
    assert notified(world.finance, "lead_assigned").count() == 2


# --- Échéances ---


def test_due_installments_are_reminded_once(confirmed_enrollment):
    from apps.finance import services

    enrollment = confirmed_enrollment()
    student = enrollment.student.user
    # Frais d'inscription dus à la date de confirmation (aujourd'hui), mensualités à partir du 05/02/2027.
    output = io.StringIO()
    call_command("notify_due_installments", stdout=output)
    assert output.getvalue().startswith("1 rappel(s)")
    reminder = notified(student, "installment_due").get()
    assert reminder.link == "/espace/apprenant/paiements"
    assert "10\u202f000 FCFA" in reminder.body
    assert services.notify_due_installments() == 0  # une seule fois par échéance
    # Mensualité du 05/02/2027 : dans le délai « à régler bientôt » (10 jours) au 30/01/2027.
    assert services.notify_due_installments(today=datetime.date(2027, 1, 30)) == 1
    assert services.notify_due_installments(today=datetime.date(2027, 1, 20)) == 0
    assert notified(student, "installment_due").count() == 2


# --- Annonces : brouillons et modifications ---


def test_a_draft_is_private_and_notifies_no_one(client_for, world):
    draft = publish(
        client_for, world.trainer, title="Brouillon", cohort=world.cohort.pk, publish=False
    ).json()
    assert draft["status"] == "draft" and draft["published_at"] is None
    assert not notified(user_of(world.awa)).exists()
    assert titles(client_for, user_of(world.awa)) == set()
    assert titles(client_for, world.manager) == set()  # même l'équipe ne lit pas le brouillon d'un autre
    assert titles(client_for, world.trainer) == {"Brouillon"}
    assert client_for(world.manager).get(f"{ANNOUNCEMENTS}{draft['id']}/").status_code == 404

    url = f"{ANNOUNCEMENTS}{draft['id']}/"
    response = client_for(world.trainer).patch(url, {"title": "Atelier samedi"})
    assert response.status_code == 200 and response.json()["edited_at"] is None
    response = client_for(world.trainer).post(f"{url}publish/")
    assert response.status_code == 200
    assert response.json()["status"] == "published" and response.json()["published_at"]
    assert notified(user_of(world.awa), "announcement").count() == 1
    assert titles(client_for, user_of(world.awa)) == {"Atelier samedi"}
    assert client_for(world.trainer).post(f"{url}publish/").status_code == 409


def test_only_the_author_edits_and_published_changes_are_traced(client_for, world):
    created = publish(client_for, world.pedagogy, title="Réunion").json()
    url = f"{ANNOUNCEMENTS}{created['id']}/"
    assert client_for(world.admin).patch(url, {"title": "Autre"}).status_code == 403
    assert client_for(user_of(world.awa)).patch(url, {"title": "Autre"}).status_code == 403

    response = client_for(world.pedagogy).patch(url, {"body": "Samedi à 11 h."})
    assert response.status_code == 200
    assert response.json()["body"] == "Samedi à 11 h." and response.json()["edited_at"]
    entry = AuditLog.objects.get(action="announcement.edit")
    assert entry.before["body"] == "Samedi à 10 h." and entry.after["body"] == "Samedi à 11 h."
    assert notified(user_of(world.awa)).count() == 1  # pas de nouvelle notification

    # Les destinataires d'une annonce publiée ne changent plus ; un texte vide est refusé.
    assert client_for(world.pedagogy).patch(url, {"audience": "all"}).status_code == 400
    assert client_for(world.pedagogy).patch(url, {"title": " "}).status_code == 400
    # Une annonce publiée ne se supprime pas ; un brouillon, si.
    assert client_for(world.pedagogy).delete(url).status_code == 409
    draft = publish(client_for, world.pedagogy, publish=False).json()
    assert client_for(world.pedagogy).delete(f"{ANNOUNCEMENTS}{draft['id']}/").status_code == 204


def test_a_trainer_draft_stays_in_his_cohorts(client_for, world):
    draft = publish(client_for, world.trainer, cohort=world.cohort.pk, publish=False).json()
    url = f"{ANNOUNCEMENTS}{draft['id']}/"
    assert client_for(world.trainer).patch(url, {"cohort": world.other_cohort.pk}).status_code == 400
    type(world.cohort).objects.filter(pk=world.cohort.pk).update(status="closed")
    assert client_for(world.trainer).post(f"{url}publish/").status_code == 400
