"""Promotions, affectations des formateurs, avancement du programme, salles, formateurs."""

import pytest
from django.core import mail

from apps.accounts.models import TrainerProfile
from apps.cohorts import services
from apps.cohorts.models import Cohort, Room
from common.exceptions import Conflict
from common.models import AuditLog

pytestmark = pytest.mark.django_db

URL = "/api/v1/cohorts/"


class TestOneCohortPerSession:
    """Une session = une promotion (22/12/2026) : le groupe naît, change et disparaît avec la session."""

    def _create(self, client, course, **extra):
        payload = {
            "course": course.pk,
            "label": "Session d'automne",
            "start_date": "2027-01-11",
            "end_date": "2027-04-30",
            "delivery_mode": course.delivery_modes[0],
            **extra,
        }
        return client.post("/api/v1/sessions/", payload, format="json")

    def test_session_creates_its_cohort_with_modules(self, client_for, staff, make_course):
        response = self._create(
            client_for(staff("pedagogy")),
            make_course(modules=2),
            weekdays=[0, 2],
            start_time="09:00",
            end_time="12:00",
        )
        assert response.status_code == 201, response.json()
        assert response.json()["cohort"]["weekdays"] == [0, 2]
        cohort = Cohort.objects.get(session_id=response.json()["id"])
        assert cohort.name == "Session d'automne"
        assert [m.status for m in cohort.module_progress.all()] == ["planned", "planned"]

    def test_end_time_after_start_time(self, client_for, staff, make_course):
        response = self._create(
            client_for(staff("pedagogy")), make_course(), start_time="12:00", end_time="09:00"
        )
        assert response.status_code == 400
        assert "end_time" in str(response.json())

    def test_no_second_cohort(self, client_for, staff, make_cohort):
        cohort = make_cohort()
        response = client_for(staff("pedagogy")).post(URL, {"session": cohort.session_id})
        assert response.status_code in (403, 405)  # plus de création séparée
        with pytest.raises(Conflict):
            services.create_cohort(actor=None, session=cohort.session, data={})

    def test_label_and_organisation_follow_the_session(self, client_for, staff, make_cohort):
        cohort = make_cohort()
        room = Room.objects.create(name="Salle 2")
        response = client_for(staff("pedagogy")).patch(
            f"/api/v1/sessions/{cohort.session_id}/",
            {"label": "Session de mars", "room": room.pk, "weekdays": [1]},
            format="json",
        )
        assert response.status_code == 200, response.json()
        cohort.refresh_from_db()
        assert (cohort.name, cohort.room, cohort.weekdays) == ("Session de mars", room, [1])

    def test_deleting_a_draft_removes_its_cohort(self, client_for, staff, make_course):
        client = client_for(staff("pedagogy"))
        session_id = self._create(client, make_course()).json()["id"]
        assert client.delete(f"/api/v1/sessions/{session_id}/").status_code == 204
        assert not Cohort.objects.filter(session_id=session_id).exists()

    def test_enrollment_joins_the_session_group(self, make_cohort, make_student, staff):
        from apps.students import services as students

        cohort = make_cohort()
        enrollment = students.create_enrollment(
            actor=staff("admin"), student=make_student(), session=cohort.session
        )
        assert enrollment.cohort == cohort


class TestCohorts:
    def test_trainer_scope(self, client_for, make_trainer, make_cohort):
        trainer = make_trainer()
        mine, other = make_cohort(trainer=trainer), make_cohort()
        client = client_for(trainer.user)
        results = client.get(URL).json()["results"]
        assert [c["id"] for c in results] == [mine.pk]
        assert results[0]["lead_trainer"] == trainer.user.get_full_name()
        assert client.get(f"{URL}{other.pk}/").status_code == 404
        assert client.patch(f"{URL}{mine.pk}/", {"name": "X"}, format="json").status_code == 403

    def test_filter_by_trainer(self, client_for, staff, make_trainer, make_cohort):
        trainer = make_trainer()
        mine = make_cohort(trainer=trainer)
        make_cohort()
        results = client_for(staff("admin")).get(URL, {"trainer": trainer.pk}).json()["results"]
        assert [c["id"] for c in results] == [mine.pk]


class TestAssignments:
    def test_assign_lead_then_refuse_second_lead(self, client_for, staff, make_cohort, make_trainer):
        cohort = make_cohort()
        first, second = make_trainer(), make_trainer()
        client = client_for(staff("pedagogy"))
        ok = client.post(
            f"{URL}{cohort.pk}/trainers/", {"trainer": first.pk, "role": "lead", "start_date": "2027-01-11"}
        )
        assert ok.status_code == 201
        assert AuditLog.objects.filter(action="cohort.trainer.assign").exists()
        refused = client.post(
            f"{URL}{cohort.pk}/trainers/", {"trainer": second.pk, "role": "lead", "start_date": "2027-01-11"}
        )
        assert refused.status_code == 409
        assert refused.json()["code"] == "lead_exists"
        assistant = client.post(
            f"{URL}{cohort.pk}/trainers/",
            {"trainer": second.pk, "role": "assistant", "start_date": "2027-01-11"},
        )
        assert assistant.status_code == 201

    def test_inactive_trainer_refused(self, client_for, staff, make_cohort, make_trainer):
        trainer = make_trainer()
        trainer.status = "inactive"
        trainer.save()
        response = client_for(staff("pedagogy")).post(
            f"{URL}{make_cohort().pk}/trainers/", {"trainer": trainer.pk, "start_date": "2027-01-11"}
        )
        assert response.status_code == 400

    def test_end_assignment_allows_new_lead(self, client_for, staff, make_cohort, make_trainer):
        first = make_trainer()
        cohort = make_cohort(trainer=first)
        assignment = cohort.assignments.get()
        client = client_for(staff("admin"))
        ended = client.post(f"{URL}{cohort.pk}/trainers/{assignment.pk}/end/", {"end_date": "2027-02-01"})
        assert ended.status_code == 200
        assert ended.json()["end_date"] == "2027-02-01"
        second = make_trainer()
        overlapping = client.post(
            f"{URL}{cohort.pk}/trainers/", {"trainer": second.pk, "role": "lead", "start_date": "2027-02-01"}
        )
        assert overlapping.status_code == 409
        assert overlapping.json()["code"] == "lead_exists"
        following = client.post(
            f"{URL}{cohort.pk}/trainers/", {"trainer": second.pk, "role": "lead", "start_date": "2027-02-02"}
        )
        assert following.status_code == 201

    def test_finance_cannot_assign(self, client_for, staff, make_cohort, make_trainer):
        response = client_for(staff("finance")).post(
            f"{URL}{make_cohort().pk}/trainers/", {"trainer": make_trainer().pk, "start_date": "2027-01-11"}
        )
        assert response.status_code == 403


class TestModuleProgress:
    def test_trainer_updates_own_cohort(self, client_for, make_trainer, make_cohort):
        trainer = make_trainer()
        cohort = make_cohort(trainer=trainer)
        module_id = cohort.module_progress.first().module_id
        client = client_for(trainer.user)
        started = client.patch(f"{URL}{cohort.pk}/modules/{module_id}/", {"status": "in_progress"})
        assert started.status_code == 200
        assert started.json()["started_at"] and started.json()["done_at"] is None
        done = client.patch(f"{URL}{cohort.pk}/modules/{module_id}/", {"status": "done"})
        assert done.json()["done_at"]

    def test_other_trainer_and_finance_refused(self, client_for, make_trainer, make_cohort, staff):
        cohort = make_cohort(trainer=make_trainer())
        module_id = cohort.module_progress.first().module_id
        url = f"{URL}{cohort.pk}/modules/{module_id}/"
        assert client_for(make_trainer().user).patch(url, {"status": "done"}).status_code == 404
        assert client_for(staff("finance")).patch(url, {"status": "done"}).status_code == 403
        assert client_for(staff("pedagogy")).patch(url, {"status": "done"}).status_code == 200


class TestRooms:
    def test_admin_manages_staff_reads(self, client_for, staff):
        admin = client_for(staff("admin"))
        created = admin.post("/api/v1/rooms/", {"name": "Salle 1", "capacity": 20})
        assert created.status_code == 201
        assert client_for(staff("pedagogy")).get("/api/v1/rooms/").json()[0]["name"] == "Salle 1"
        assert client_for(staff("pedagogy")).post("/api/v1/rooms/", {"name": "Salle 2"}).status_code == 403


class TestTrainers:
    URL = "/api/v1/accounts/trainers/"

    def test_admin_creates_trainer_with_invitation(
        self, client_for, staff, django_capture_on_commit_callbacks
    ):
        # Création des comptes réservée à l'administrateur (décision des quatre rôles).
        payload = {"email": "x@exemple.sn", "first_name": "X", "last_name": "Y"}
        assert client_for(staff("finance", "pedagogy")).post(self.URL, payload).status_code == 403
        with django_capture_on_commit_callbacks(execute=True):
            response = client_for(staff("admin")).post(
                self.URL,
                {
                    "email": "Moussa@exemple.sn",
                    "first_name": "Moussa",
                    "last_name": "Fall",
                    "specialties": "Web",
                },
            )
        assert response.status_code == 201, response.json()
        body = response.json()
        assert body["email"] == "moussa@exemple.sn"
        assert body["specialties"] == "Web"
        assert body["must_set_password"] is True
        assert len(mail.outbox) == 1
        assert TrainerProfile.objects.get(pk=body["id"]).user.kind == "trainer"

    def test_finance_reads_only(self, client_for, staff, make_trainer):
        trainer = make_trainer()
        client = client_for(staff("finance"))
        assert client.get(self.URL).json()["count"] == 1
        assert client.patch(f"{self.URL}{trainer.pk}/", {"bio": "X"}).status_code == 403

    def test_trainers_cannot_list_colleagues(self, client_for, make_trainer):
        assert client_for(make_trainer().user).get(self.URL).status_code == 403
