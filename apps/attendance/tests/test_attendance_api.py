"""Présences (REGLES_METIER §6.2, §6.3 ; PLN-006, PLN-007, PLN-009). Données fictives de test."""

import datetime

import pytest
from django.utils import timezone

from apps.attendance import services
from apps.attendance.models import Attendance, AttendanceChange
from common.models import AuditLog

pytestmark = pytest.mark.django_db


def sheet_url(seance):
    return f"/api/v1/seances/{seance.pk}/attendance/"


def today_start():
    """Début d'une séance commencée aujourd'hui (heure de Dakar), même juste après minuit."""
    midnight = timezone.localtime().replace(hour=0, minute=0, second=1, microsecond=0)
    return max(midnight, timezone.now() - datetime.timedelta(hours=1))


@pytest.fixture
def setup(make_trainer, make_cohort, make_enrollment, make_seance):
    trainer = make_trainer()
    cohort = make_cohort(trainer=trainer)
    confirmed = make_enrollment(cohort=cohort, status="confirmed")
    suspended = make_enrollment(cohort=cohort, status="suspended")
    pending = make_enrollment(cohort=cohort)  # non attendue à l'appel
    seance = make_seance(cohort=cohort, starts_at=today_start())
    return {"trainer": trainer, "cohort": cohort, "confirmed": confirmed, "suspended": suspended,
            "pending": pending, "seance": seance}  # fmt: skip


def entries(*pairs):
    return {"entries": [{"enrollment": e.pk, "status": s} for e, s in pairs]}


class TestSheet:
    def test_sheet_lists_expected_enrollments(self, client_for, setup):
        body = client_for(setup["trainer"].user).get(sheet_url(setup["seance"])).json()
        assert {e["enrollment"] for e in body["entries"]} == {setup["confirmed"].pk, setup["suspended"].pk}
        assert all(e["status"] is None for e in body["entries"])
        assert body["can_record"] is True and body["correction_requires_reason"] is False

    def test_trainer_records_and_seance_becomes_held(self, client_for, setup):
        client = client_for(setup["trainer"].user)
        response = client.put(
            sheet_url(setup["seance"]),
            entries((setup["confirmed"], "present"), (setup["suspended"], "excused")),
            format="json",
        )
        assert response.status_code == 200
        statuses = {e["enrollment"]: e["status"] for e in response.json()["entries"]}
        assert statuses == {setup["confirmed"].pk: "present", setup["suspended"].pk: "excused"}
        seance = setup["seance"]
        seance.refresh_from_db()
        assert seance.status == "held" and seance.attendance_taken_by == setup["trainer"].user
        assert not AttendanceChange.objects.exists()

    def test_resubmission_updates_and_is_traced(self, client_for, setup):
        client = client_for(setup["trainer"].user)
        client.put(sheet_url(setup["seance"]), entries((setup["confirmed"], "absent")), format="json")
        # Même saisie : aucune correction ; puis changement le jour même, sans motif.
        client.put(sheet_url(setup["seance"]), entries((setup["confirmed"], "absent")), format="json")
        assert not AttendanceChange.objects.exists()
        response = client.put(
            sheet_url(setup["seance"]), entries((setup["confirmed"], "late")), format="json"
        )
        assert response.status_code == 200
        assert Attendance.objects.count() == 1
        change = AttendanceChange.objects.get()
        assert (change.from_status, change.to_status, change.reason) == ("absent", "late", "")
        assert not AuditLog.objects.filter(action="attendance.correct").exists()

    def test_correction_after_the_day_requires_reason_and_is_audited(
        self, staff, client_for, setup, make_seance
    ):
        past = make_seance(cohort=setup["cohort"], starts_at=timezone.now() - datetime.timedelta(days=3))
        client = client_for(staff("pedagogy"))
        client.put(sheet_url(past), entries((setup["confirmed"], "absent")), format="json")
        assert client.get(sheet_url(past)).json()["correction_requires_reason"] is True
        response = client.put(sheet_url(past), entries((setup["confirmed"], "excused")), format="json")
        assert response.status_code == 400 and "reason" in response.json()
        assert Attendance.objects.get().status == "absent"
        body = {**entries((setup["confirmed"], "excused")), "reason": "Certificat médical reçu"}
        assert client.put(sheet_url(past), body, format="json").status_code == 200
        assert AttendanceChange.objects.get().reason == "Certificat médical reçu"
        assert AuditLog.objects.get(action="attendance.correct").reason == "Certificat médical reçu"

    def test_unexpected_or_duplicated_enrollments(self, client_for, setup, make_enrollment):
        client = client_for(setup["trainer"].user)
        url = sheet_url(setup["seance"])
        assert client.put(url, entries((setup["pending"], "present")), format="json").status_code == 400
        assert client.put(url, entries((make_enrollment(), "present")), format="json").status_code == 400
        twice = entries((setup["confirmed"], "present"), (setup["confirmed"], "absent"))
        assert client.put(url, twice, format="json").status_code == 400
        assert client.put(url, {"entries": []}, format="json").status_code == 400
        assert not Attendance.objects.exists()

    def test_too_early_and_cancelled(self, client_for, setup, make_seance):
        client = client_for(setup["trainer"].user)
        future = make_seance(cohort=setup["cohort"], starts_at=timezone.now() + datetime.timedelta(days=1))
        response = client.put(sheet_url(future), entries((setup["confirmed"], "present")), format="json")
        assert response.status_code == 409 and response.json()["code"] == "too_early"
        assert client.get(sheet_url(future)).json()["can_record"] is False
        cancelled = make_seance(
            cohort=setup["cohort"], starts_at=timezone.now() - datetime.timedelta(days=1), status="cancelled"
        )
        assert (
            client.put(
                sheet_url(cancelled), entries((setup["confirmed"], "present")), format="json"
            ).status_code
            == 409
        )

    def test_access(self, staff, client_for, setup, make_trainer):
        url = sheet_url(setup["seance"])
        body = entries((setup["confirmed"], "present"))
        assert client_for(staff("admin")).get(url).status_code == 200
        assert client_for(staff("admin")).put(url, body, format="json").status_code == 200
        assert client_for(staff("finance")).get(url).status_code == 403
        assert client_for(make_trainer().user).get(url).status_code == 404
        assert client_for(setup["confirmed"].student.user).get(url).status_code == 403


class TestRateAndHistory:
    def record(self, cohort, enrollment, statuses, make_seance, actor):
        for index, status in enumerate(statuses):
            seance = make_seance(cohort=cohort, starts_at=timezone.now() - datetime.timedelta(days=index + 2))
            services.record_sheet(
                actor=actor, seance=seance, entries=[{"enrollment": enrollment.pk, "status": status}]
            )

    def test_rate_formula(self, staff, setup, make_seance):
        enrollment = setup["confirmed"]
        self.record(
            setup["cohort"],
            enrollment,
            ["present", "late", "absent", "excused"],
            make_seance,
            staff("pedagogy"),
        )
        summary = services.attendance_summary(Attendance.objects.filter(enrollment=enrollment))
        # (1 présent + 1 retard) / (1 + 1 + 1 absence non justifiée) ; l'absence justifiée est exclue.
        assert summary["rate"] == round(2 / 3, 4)
        assert summary["counts"] == {"present": 1, "late": 1, "excused": 1, "absent": 1}

    def test_rate_is_null_without_counted_seance(self, setup):
        assert services.attendance_summary(Attendance.objects.none())["rate"] is None

    def test_only_excused_gives_null(self, staff, setup, make_seance):
        self.record(setup["cohort"], setup["confirmed"], ["excused"], make_seance, staff("pedagogy"))
        assert services.attendance_summary(Attendance.objects.all())["rate"] is None

    def test_history_endpoint(self, staff, client_for, setup, make_seance, make_trainer):
        enrollment = setup["confirmed"]
        self.record(setup["cohort"], enrollment, ["present", "absent"], make_seance, staff("pedagogy"))
        url = f"/api/v1/attendance/?enrollment={enrollment.pk}"
        body = client_for(staff("pedagogy")).get(url).json()
        assert body["rate"] == 0.5 and len(body["records"]) == 2
        assert client_for(setup["trainer"].user).get(url).status_code == 200
        assert client_for(make_trainer().user).get(url).status_code == 404
        assert client_for(staff("finance")).get(url).status_code == 403
        assert client_for(staff("admin")).get("/api/v1/attendance/").status_code == 400

    def test_student_sees_own_attendance_without_comments(self, staff, client_for, setup, make_seance):
        enrollment = setup["confirmed"]
        seance = make_seance(cohort=setup["cohort"], starts_at=timezone.now() - datetime.timedelta(days=2))
        services.record_sheet(
            actor=staff("pedagogy"), seance=seance,
            entries=[{"enrollment": enrollment.pk, "status": "late", "comment": "Arrivé à 9 h 40"}],
        )  # fmt: skip
        rows = client_for(enrollment.student.user).get("/api/v1/me/attendance/").json()
        assert len(rows) == 1 and rows[0]["rate"] == 1.0
        record = rows[0]["records"][0]
        assert record["status"] == "late" and "comment" not in record and record["corrected"] is False
        assert client_for(staff("admin")).get("/api/v1/me/attendance/").status_code == 403
