"""Séances (REGLES_METIER §6.1, PLN-001 à PLN-005). Données fictives de test."""

import datetime

import pytest
from django.utils import timezone

from apps.cohorts.models import CohortTrainer, Room
from apps.schedules.models import Seance
from common.models import AuditLog

pytestmark = pytest.mark.django_db

SEANCES = "/api/v1/seances/"


def at(day, hour, minute=0):
    return timezone.make_aware(datetime.datetime(2027, 1, day, hour, minute))


def payload(cohort, start, end, **extra):
    return {"cohort": cohort.pk, "starts_at": start.isoformat(), "ends_at": end.isoformat(), **extra}


@pytest.fixture
def trainer_cohort(make_trainer, make_cohort):
    trainer = make_trainer()
    return trainer, make_cohort(trainer=trainer)


class TestCreate:
    def test_pedagogy_plans_with_defaults(self, staff, client_for, trainer_cohort):
        trainer, cohort = trainer_cohort
        room = Room.objects.create(name="Salle 1")
        cohort.room = room
        cohort.save()
        response = client_for(staff("pedagogy")).post(
            SEANCES, payload(cohort, at(12, 9), at(12, 12)), format="json"
        )
        assert response.status_code == 201
        body = response.json()
        assert body["trainer"]["id"] == trainer.pk  # formateur principal par défaut
        assert body["room"]["name"] == "Salle 1" and body["status"] == "planned"
        assert body["delivery_mode"] == cohort.session.delivery_mode and body["warnings"] == []

    def test_overlap_for_cohort_and_trainer(
        self, staff, client_for, trainer_cohort, make_cohort, make_session
    ):
        trainer, cohort = trainer_cohort
        client = client_for(staff("pedagogy"))
        assert client.post(SEANCES, payload(cohort, at(12, 9), at(12, 12)), format="json").status_code == 201
        same_cohort = client.post(SEANCES, payload(cohort, at(12, 11), at(12, 13)), format="json")
        assert same_cohort.status_code == 409 and same_cohort.json()["code"] == "overlap"
        other = make_cohort(session=make_session(course=cohort.session.course), name="Autre promotion")
        CohortTrainer.objects.create(
            cohort=other, trainer=trainer, start_date=datetime.date(2026, 12, 1), role="assistant"
        )
        same_trainer = client.post(
            SEANCES, payload(other, at(12, 10), at(12, 11), trainer=trainer.pk), format="json"
        )
        assert same_trainer.status_code == 409
        back_to_back = client.post(SEANCES, payload(cohort, at(12, 12), at(12, 14)), format="json")
        assert back_to_back.status_code == 201

    def test_cancelled_seances_free_the_slot(self, staff, client_for, make_cohort, make_seance):
        cohort = make_cohort()
        make_seance(cohort=cohort, starts_at=at(12, 9), status="cancelled")
        response = client_for(staff("pedagogy")).post(
            SEANCES, payload(cohort, at(12, 9), at(12, 11)), format="json"
        )
        assert response.status_code == 201

    def test_room_conflict_is_only_a_warning(self, staff, client_for, make_cohort):
        room = Room.objects.create(name="Salle partagée")
        first, second = make_cohort(name="A"), make_cohort(name="B")
        client = client_for(staff("pedagogy"))
        client.post(SEANCES, payload(first, at(12, 9), at(12, 12), room=room.pk), format="json")
        response = client.post(SEANCES, payload(second, at(12, 10), at(12, 11), room=room.pk), format="json")
        assert response.status_code == 201
        assert len(response.json()["warnings"]) == 1 and "Salle partagée" in response.json()["warnings"][0]

    def test_validation(self, staff, client_for, make_cohort, make_trainer, make_course):
        cohort = make_cohort()
        client = client_for(staff("pedagogy"))
        assert client.post(SEANCES, payload(cohort, at(12, 12), at(12, 9)), format="json").status_code == 400
        stranger = make_trainer()
        response = client.post(
            SEANCES, payload(cohort, at(12, 9), at(12, 10), trainer=stranger.pk), format="json"
        )
        assert response.status_code == 400 and "trainer" in response.json()
        foreign_module = make_course().modules.first()
        response = client.post(
            SEANCES, payload(cohort, at(12, 9), at(12, 10), module=foreign_module.pk), format="json"
        )
        assert response.status_code == 400 and "module" in response.json()
        response = client.post(
            SEANCES, payload(cohort, at(12, 9), at(12, 10), delivery_mode="en-ligne"), format="json"
        )
        assert response.status_code == 400 and "delivery_mode" in response.json()

    def test_trainer_plans_only_for_own_cohorts(self, client_for, trainer_cohort, make_cohort):
        trainer, cohort = trainer_cohort
        client = client_for(trainer.user)
        assert client.post(SEANCES, payload(cohort, at(13, 9), at(13, 11)), format="json").status_code == 201
        other = make_cohort(name="Pas la sienne")
        response = client.post(SEANCES, payload(other, at(13, 14), at(13, 16)), format="json")
        assert response.status_code == 400 and "cohort" in response.json()

    @pytest.mark.parametrize("functions", ["finance"])
    def test_other_functions_only_read(self, staff, client_for, make_cohort, functions):
        client = client_for(staff(functions))
        assert client.get(SEANCES).status_code == 200
        response = client.post(SEANCES, payload(make_cohort(), at(12, 9), at(12, 10)), format="json")
        assert response.status_code == 403

    def test_students_cannot_use_team_routes(self, client_for, make_enrollment):
        user = make_enrollment().student.user
        assert client_for(user).get(SEANCES).status_code == 403


class TestScopeAndFilters:
    def test_trainer_sees_only_own_cohorts(self, client_for, trainer_cohort, make_seance, make_cohort):
        trainer, cohort = trainer_cohort
        mine = make_seance(cohort=cohort)
        other = make_seance(cohort=make_cohort(name="Autre"))
        client = client_for(trainer.user)
        assert [s["id"] for s in client.get(SEANCES).json()["results"]] == [mine.pk]
        assert client.get(f"{SEANCES}{other.pk}/").status_code == 404
        assert client.post(f"{SEANCES}{other.pk}/cancel/", {"reason": "x"}, format="json").status_code == 404

    def test_filters(self, staff, client_for, make_cohort, make_seance):
        cohort = make_cohort()
        jan12 = make_seance(cohort=cohort, starts_at=at(12, 9))
        jan20 = make_seance(cohort=cohort, starts_at=at(20, 9), status="cancelled")
        past = make_seance(cohort=cohort, starts_at=timezone.now() - datetime.timedelta(days=2))
        client = client_for(staff("pedagogy"))

        def ids(query):
            return [s["id"] for s in client.get(f"{SEANCES}?{query}").json()["results"]]

        assert ids("from=2027-01-10&to=2027-01-15") == [jan12.pk]
        assert ids("status=cancelled") == [jan20.pk]
        assert ids("attendance_pending=true") == [past.pk]
        assert ids(f"cohort={cohort.pk}") == [past.pk, jan12.pk, jan20.pk]


class TestUpdateCancelPostpone:
    def test_update_future_seance_only(self, staff, client_for, make_seance):
        future = make_seance()
        client = client_for(staff("pedagogy"))
        response = client.patch(f"{SEANCES}{future.pk}/", {"title": "Atelier HTML"}, format="json")
        assert response.status_code == 200 and response.json()["title"] == "Atelier HTML"
        past = make_seance(starts_at=timezone.now() - datetime.timedelta(hours=1))
        response = client.patch(f"{SEANCES}{past.pk}/", {"title": "Trop tard"}, format="json")
        assert response.status_code == 409 and response.json()["code"] == "seance_started"

    def test_update_checks_overlap(self, staff, client_for, make_cohort, make_seance):
        cohort = make_cohort()
        make_seance(cohort=cohort, starts_at=at(12, 9))
        other = make_seance(cohort=cohort, starts_at=at(12, 14))
        response = client_for(staff("pedagogy")).patch(
            f"{SEANCES}{other.pk}/",
            {"starts_at": at(12, 10).isoformat(), "ends_at": at(12, 11).isoformat()},
            format="json",
        )
        assert response.status_code == 409

    def test_cancel(self, staff, client_for, make_seance):
        seance = make_seance()
        client = client_for(staff("pedagogy"))
        assert client.post(f"{SEANCES}{seance.pk}/cancel/", {}, format="json").status_code == 400
        response = client.post(f"{SEANCES}{seance.pk}/cancel/", {"reason": "Formateur absent"}, format="json")
        assert response.status_code == 200 and response.json()["status"] == "cancelled"
        assert AuditLog.objects.get(action="seance.cancel").reason == "Formateur absent"
        assert client.post(f"{SEANCES}{seance.pk}/cancel/", {"reason": "x"}, format="json").status_code == 409

    def test_cannot_cancel_after_attendance(self, staff, client_for, make_seance):
        seance = make_seance(attendance_taken_at=timezone.now())
        response = client_for(staff("pedagogy")).post(
            f"{SEANCES}{seance.pk}/cancel/", {"reason": "x"}, format="json"
        )
        assert response.status_code == 409 and response.json()["code"] == "attendance_taken"

    def test_postpone_creates_linked_seance(self, staff, client_for, make_seance):
        seance = make_seance(title="Introduction")
        body = {
            "starts_at": at(14, 9).isoformat(),
            "ends_at": at(14, 11).isoformat(),
            "reason": "Coupure de courant",
        }
        response = client_for(staff("pedagogy")).post(f"{SEANCES}{seance.pk}/postpone/", body, format="json")
        assert response.status_code == 201
        replacement = response.json()
        assert replacement["title"] == "Introduction" and replacement["status"] == "planned"
        seance.refresh_from_db()
        assert seance.status == "postponed" and seance.postponed_to_id == replacement["id"]
        assert seance.change_reason == "Coupure de courant"
        assert AuditLog.objects.get(action="seance.postpone").after["seance"] == replacement["id"]

    def test_postpone_into_an_occupied_slot_changes_nothing(
        self, staff, client_for, make_cohort, make_seance
    ):
        cohort = make_cohort()
        seance = make_seance(cohort=cohort, starts_at=at(12, 9))
        make_seance(cohort=cohort, starts_at=at(14, 9))
        body = {"starts_at": at(14, 10).isoformat(), "ends_at": at(14, 11).isoformat(), "reason": "x"}
        response = client_for(staff("pedagogy")).post(f"{SEANCES}{seance.pk}/postpone/", body, format="json")
        assert response.status_code == 409
        seance.refresh_from_db()
        assert seance.status == "planned" and Seance.objects.count() == 2


class TestGenerate:
    @pytest.fixture
    def rhythmic_cohort(self, make_cohort, make_session):
        session = make_session(start_date=datetime.date(2027, 1, 11), end_date=datetime.date(2027, 1, 31))
        return make_cohort(
            session=session, weekdays=[0, 2], start_time=datetime.time(9, 0), end_time=datetime.time(12, 0)
        )

    def test_dry_run_then_create(self, staff, client_for, rhythmic_cohort, make_seance):
        make_seance(cohort=rhythmic_cohort, starts_at=at(13, 10))  # mercredi 13 janvier : chevauchement
        client = client_for(staff("pedagogy"))
        body = {"cohort": rhythmic_cohort.pk, "from": "2027-01-01", "to": "2027-02-28", "dry_run": True}
        preview = client.post(f"{SEANCES}generate/", body, format="json")
        assert preview.status_code == 200
        data = preview.json()
        # Lundis et mercredis de la session (11/01 au 31/01), sauf le 13 déjà occupé.
        days = [
            timezone.localtime(datetime.datetime.fromisoformat(s["starts_at"])).day for s in data["planned"]
        ]
        assert days == [11, 18, 20, 25, 27] and len(data["skipped"]) == 1 and data["created"] == 0
        assert Seance.objects.count() == 1

        body["dry_run"] = False
        response = client.post(f"{SEANCES}generate/", body, format="json")
        assert response.status_code == 201 and response.json()["created"] == 5
        assert Seance.objects.filter(cohort=rhythmic_cohort).count() == 6
        first = Seance.objects.filter(cohort=rhythmic_cohort).order_by("starts_at").first()
        assert timezone.localtime(first.starts_at).hour == 9

    def test_requires_rhythm(self, staff, client_for, make_cohort):
        cohort = make_cohort()
        body = {"cohort": cohort.pk, "from": "2027-01-01", "to": "2027-01-31"}
        response = client_for(staff("pedagogy")).post(f"{SEANCES}generate/", body, format="json")
        assert response.status_code == 400 and "cohort" in response.json()


class TestStudentPlanning:
    def test_me_seances(self, client_for, make_cohort, make_enrollment, make_seance):
        cohort = make_cohort()
        enrollment = make_enrollment(cohort=cohort, status="confirmed")
        mine = make_seance(cohort=cohort, starts_at=at(12, 9))
        cancelled = make_seance(cohort=cohort, starts_at=at(19, 9), status="cancelled", change_reason="Privé")
        make_seance(starts_at=at(12, 14))  # autre promotion
        client = client_for(enrollment.student.user)
        rows = client.get("/api/v1/me/seances/").json()
        assert [r["id"] for r in rows] == [mine.pk, cancelled.pk]
        assert "change_reason" not in rows[1] and "attendance_taken_by" not in rows[1]
        assert [r["id"] for r in client.get("/api/v1/me/seances/?from=2027-01-15").json()] == [cancelled.pk]
        assert client.get("/api/v1/me/seances/?from=hier").status_code == 400
