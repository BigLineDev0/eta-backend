import datetime

import pytest
from django.utils import timezone

from apps.retention.models import Alert
from apps.students.models import EnrollmentStatusChange
from common.models import AuditLog

pytestmark = pytest.mark.django_db

URL = "/api/v1/retention/alerts/"


def tomorrow():
    return (timezone.localdate() + datetime.timedelta(days=1)).isoformat()


def report_body(world, **extra):
    return {
        "enrollment": world.awa_enrollment.pk,
        "signals": ["repeated_absences", "missing_work"],
        "comment": "Absent depuis deux semaines.",
        **extra,
    }


class TestReport:
    def test_trainer_reports_a_difficulty(self, client_for, world):
        response = client_for(world.trainer).post(URL, report_body(world), format="json")
        assert response.status_code == 201, response.data
        data = response.data
        assert data["state"] == "to_handle" and data["origin"] == "trainer_report"
        assert data["facts"][0]["values"]["labels"] == ["Absences répétées", "Travaux non rendus"]
        assert data["events"][0]["text"] == "Absent depuis deux semaines."
        world.awa_enrollment.refresh_from_db()
        assert world.awa_enrollment.participation_status == "alert"
        assert world.awa_enrollment.status == "confirmed"
        change = EnrollmentStatusChange.objects.get(
            enrollment=world.awa_enrollment, field="participation_status"
        )
        assert (change.from_value, change.to_value) == ("normal", "alert")

    def test_second_report_completes_the_open_alert(self, client_for, world):
        client = client_for(world.trainer)
        client.post(URL, report_body(world), format="json")
        response = client.post(URL, report_body(world, signals=["frequent_lateness"]), format="json")
        assert response.status_code == 200
        assert len(response.data["facts"]) == 2
        assert Alert.objects.count() == 1

    def test_report_escalates_a_watch_alert(self, client_for, world):
        from apps.retention import services

        services.record_signals(
            enrollment=world.awa_enrollment,
            facts=[{"rule": "x", "label": "Retards", "level": "watch", "fingerprint": "x:1", "values": {}}],
        )
        response = client_for(world.trainer).post(URL, report_body(world), format="json")
        assert response.status_code == 200 and response.data["state"] == "to_handle"

    def test_scope_and_validation(self, client_for, world, make_enrollment):
        client = client_for(world.trainer)
        outsider = make_enrollment(cohort=world.other_cohort, status="confirmed")
        response = client.post(URL, report_body(world, enrollment=outsider.pk), format="json")
        assert response.status_code == 400 and "enrollment" in response.data
        assert client.post(URL, report_body(world, signals=[]), format="json").status_code == 400
        assert client.post(URL, report_body(world, signals=["sanction"]), format="json").status_code == 400
        pending = make_enrollment(cohort=world.cohort)
        response = client.post(URL, report_body(world, enrollment=pending.pk), format="json")
        assert response.status_code == 409 and response.data["code"] == "enrollment_not_active"

    def test_who_can_report(self, client_for, world):
        assert (
            client_for(world.pedagogy).post(URL, report_body(world), format="json").data["origin"] == "staff"
        )
        # Le signalement de l'administrateur s'ajoute à l'alerte déjà ouverte.
        assert client_for(world.admin).post(URL, report_body(world), format="json").status_code == 200
        for user in (world.finance, world.awa.user):
            assert client_for(user).post(URL, report_body(world), format="json").status_code == 403


class TestFollowUp:
    def test_opinion_contact_note_and_action(self, client_for, world, reported):
        trainer = client_for(world.trainer)
        opinion = trainer.post(
            f"{URL}{reported.pk}/opinion/", {"opinion": "contest", "comment": "Était malade."}
        )
        assert opinion.status_code == 201 and opinion.data["payload"] == {"opinion": "contest"}
        assert (
            client_for(world.pedagogy)
            .post(f"{URL}{reported.pk}/opinion/", {"opinion": "confirm", "comment": "x"})
            .status_code
            == 403
        )
        contact = trainer.post(
            f"{URL}{reported.pk}/contacts/", {"channel": "whatsapp", "result": "not_reached"}
        )
        assert contact.status_code == 201 and contact.data["payload"]["channel"] == "whatsapp"
        future = (timezone.now() + datetime.timedelta(days=1)).isoformat()
        late = trainer.post(
            f"{URL}{reported.pk}/contacts/", {"channel": "call", "result": "reached", "occurred_at": future}
        )
        assert late.status_code == 400
        assert trainer.post(f"{URL}{reported.pk}/notes/", {"text": "Revenu ce matin."}).status_code == 201
        action = trainer.post(
            f"{URL}{reported.pk}/actions/",
            {
                "action_type": "tutoring",
                "description": "Atelier de soutien",
                "owner": world.trainer.pk,
                "due_date": tomorrow(),
            },
        )
        assert action.status_code == 201 and action.data["status"] == "planned"
        detail = client_for(world.pedagogy).get(f"{URL}{reported.pk}/").data
        assert [e["kind"] for e in detail["events"]] == [
            "signal",
            "trainer_opinion",
            "contact_attempt",
            "note",
        ]
        assert len(detail["actions"]) == 1
        assert reported.state == "to_handle"  # une contestation ne clôt pas l'alerte

    def test_action_owner_must_be_pedagogy_or_cohort_trainer(self, client_for, world, reported):
        body = {"action_type": "meeting", "description": "Entretien", "due_date": tomorrow()}
        client = client_for(world.pedagogy)
        for owner in (world.other_trainer, world.finance, world.awa.user):
            assert client.post(f"{URL}{reported.pk}/actions/", {**body, "owner": owner.pk}).status_code == 400
        assert (
            client.post(f"{URL}{reported.pk}/actions/", {**body, "owner": world.pedagogy2.pk}).status_code
            == 201
        )

    def test_action_update_by_owner_or_pedagogy(self, client_for, world, reported):
        from apps.retention import services

        mine = services.add_action(
            actor=world.pedagogy,
            alert=reported,
            data={
                "action_type": "tutoring",
                "description": "Soutien",
                "owner": world.trainer,
                "due_date": timezone.localdate(),
            },
        )
        theirs = services.add_action(
            actor=world.pedagogy,
            alert=reported,
            data={
                "action_type": "meeting",
                "description": "Entretien",
                "owner": world.pedagogy,
                "due_date": timezone.localdate(),
            },
        )
        trainer = client_for(world.trainer)
        done = trainer.patch(
            f"/api/v1/retention/actions/{mine.pk}/", {"status": "done", "outcome": "Présent"}, format="json"
        )
        assert done.status_code == 200 and done.data["status"] == "done"
        back = trainer.patch(f"/api/v1/retention/actions/{mine.pk}/", {"status": "planned"}, format="json")
        assert back.status_code == 409
        assert (
            trainer.patch(
                f"/api/v1/retention/actions/{theirs.pk}/", {"status": "done"}, format="json"
            ).status_code
            == 403
        )
        assert (
            client_for(world.other_trainer)
            .patch(f"/api/v1/retention/actions/{mine.pk}/", {"outcome": "x"}, format="json")
            .status_code
            == 404
        )
        assert (
            client_for(world.pedagogy)
            .patch(f"/api/v1/retention/actions/{theirs.pk}/", {"status": "cancelled"}, format="json")
            .status_code
            == 200
        )

    def test_assign_owner(self, client_for, world, reported):
        response = client_for(world.pedagogy).post(
            f"{URL}{reported.pk}/assign/", {"owner": world.pedagogy2.pk}
        )
        assert response.status_code == 200 and response.data["owner"]["id"] == world.pedagogy2.pk
        assert (
            client_for(world.trainer)
            .post(f"{URL}{reported.pk}/assign/", {"owner": world.trainer.pk})
            .status_code
            == 403
        )


class TestTransitions:
    def test_support_requires_a_planned_action(self, client_for, world, reported):
        client = client_for(world.pedagogy)
        refused = client.post(f"{URL}{reported.pk}/transition/", {"state": "support"})
        assert refused.status_code == 409 and refused.data["code"] == "no_planned_action"
        client.post(
            f"{URL}{reported.pk}/actions/",
            {
                "action_type": "meeting",
                "description": "Entretien",
                "owner": world.pedagogy.pk,
                "due_date": tomorrow(),
            },
        )
        response = client.post(
            f"{URL}{reported.pk}/transition/", {"state": "support", "reason": "Plan convenu"}
        )
        assert response.status_code == 200 and response.data["state"] == "support"
        assert response.data["allowed_transitions"] == ["interruption_to_confirm", "stabilized"]
        assert AuditLog.objects.filter(action="alert.transition").count() == 1

    def test_closure_requires_summary_and_updates_participation(self, client_for, world, reported):
        client = client_for(world.pedagogy)
        no_summary = client.post(f"{URL}{reported.pk}/transition/", {"state": "closed_no_action"})
        assert no_summary.status_code == 400 and "reason" in no_summary.data
        response = client.post(
            f"{URL}{reported.pk}/transition/", {"state": "closed_no_action", "reason": "Fausse alerte"}
        )
        assert response.status_code == 200
        assert response.data["is_open"] is False and response.data["closing_summary"] == "Fausse alerte"
        world.awa_enrollment.refresh_from_db()
        assert world.awa_enrollment.participation_status == "normal"
        again = client.post(f"{URL}{reported.pk}/notes/", {"text": "x"})
        assert again.status_code == 409 and again.data["code"] == "alert_closed"

    def test_forbidden_transitions(self, client_for, world, reported):
        client = client_for(world.pedagogy)
        response = client.post(f"{URL}{reported.pk}/transition/", {"state": "stabilized", "reason": "x"})
        assert response.status_code == 409 and response.data["code"] == "invalid_transition"
        assert (
            client.post(f"{URL}{reported.pk}/transition/", {"state": "dropout_confirmed"}).status_code == 400
        )
        assert (
            client_for(world.trainer)
            .post(f"{URL}{reported.pk}/transition/", {"state": "support"})
            .status_code
            == 403
        )


class TestDropout:
    def to_confirm(self, client_for, world, alert):
        client = client_for(world.pedagogy)
        client.post(
            f"{URL}{alert.pk}/transition/",
            {"state": "interruption_to_confirm", "reason": "Plus de nouvelles"},
        )
        return client

    def test_requires_a_contact_attempt(self, client_for, world, reported):
        client = self.to_confirm(client_for, world, reported)
        response = client.post(f"{URL}{reported.pk}/confirm-dropout/", {"reason_category": "financial"})
        assert response.status_code == 409 and response.data["code"] == "no_contact_attempt"
        world.awa_enrollment.refresh_from_db()
        assert world.awa_enrollment.status == "confirmed"

    def test_confirmation_withdraws_enrollment_and_keeps_reason_confidential(
        self, client_for, world, reported, confirmed_enrollment
    ):
        client = self.to_confirm(client_for, world, reported)
        client.post(f"{URL}{reported.pk}/contacts/", {"channel": "call", "result": "reached"})
        response = client.post(
            f"{URL}{reported.pk}/confirm-dropout/",
            {"reason_category": "financial", "comment": "Perte d'emploi du parent"},
        )
        assert response.status_code == 200, response.data
        assert response.data["state"] == "dropout_confirmed"
        assert response.data["closure_reason"] == "financial"
        assert response.data["reason_comment"] == "Perte d'emploi du parent"
        world.awa_enrollment.refresh_from_db()
        assert world.awa_enrollment.status == "withdrawn" and world.awa_enrollment.ended_at
        assert world.awa_enrollment.participation_status == "dropout_confirmed"
        assert world.awa_enrollment.end_reason == "financial"
        # Ni la catégorie ni le commentaire dans le journal ou l'historique de l'inscription.
        for log in AuditLog.objects.all():
            assert "financial" not in str(log.reason) + str(log.after) and "Perte" not in log.reason
        assert not EnrollmentStatusChange.objects.filter(reason__icontains="financ").exists()
        # Le formateur ne voit pas le motif (l'administrateur, qui a tous les droits, le voit).
        for user in (world.trainer,):
            detail = client_for(user).get(f"{URL}{reported.pk}/").data
            assert detail["closure_reason"] is None and detail["reason_comment"] is None
            reason_event = next(e for e in detail["events"] if e["kind"] == "reason_recorded")
            assert reason_event["payload"] == {}
        enrollment = client_for(world.finance).get(f"/api/v1/enrollments/{world.awa_enrollment.pk}/").data
        assert enrollment["end_reason"] is None
        assert (
            client_for(world.pedagogy)
            .get(f"/api/v1/enrollments/{world.awa_enrollment.pk}/")
            .data["end_reason"]
            == "financial"
        )

    def test_not_disclosed_reason_is_accepted(self, client_for, world, reported):
        client = self.to_confirm(client_for, world, reported)
        client.post(f"{URL}{reported.pk}/contacts/", {"channel": "sms", "result": "not_reached"})
        response = client.post(f"{URL}{reported.pk}/confirm-dropout/", {"reason_category": "not_disclosed"})
        assert response.status_code == 200

    def test_only_pedagogy_confirms(self, client_for, world, reported):
        self.to_confirm(client_for, world, reported)
        for user in (world.trainer, world.finance):
            response = client_for(user).post(
                f"{URL}{reported.pk}/confirm-dropout/", {"reason_category": "other"}
            )
            assert response.status_code == 403

    def test_installments_are_not_touched(self, client_for, world, confirmed_enrollment):
        from apps.retention import services

        enrollment = confirmed_enrollment()
        before = list(enrollment.installments.values_list("pk", "amount_due", "waived_at"))
        alert, _ = services.report(
            actor=world.pedagogy, enrollment=enrollment, signals=["participation_drop"], comment="x"
        )
        services.transition(actor=world.pedagogy, alert=alert, state="interruption_to_confirm")
        services.add_contact(actor=world.pedagogy, alert=alert, channel="call", result="reached")
        services.confirm_dropout(actor=world.pedagogy, alert=alert, reason_category="lack_of_time")
        assert list(enrollment.installments.values_list("pk", "amount_due", "waived_at")) == before


class TestVisibility:
    def test_list_scope(self, client_for, world, reported, make_enrollment):
        from apps.retention import services

        outsider = make_enrollment(cohort=world.other_cohort, status="confirmed")
        services.report(actor=world.other_trainer, enrollment=outsider, signals=["missing_work"], comment="x")
        assert client_for(world.trainer).get(URL).data["count"] == 1
        assert client_for(world.pedagogy).get(URL).data["count"] == 2
        admin_list = client_for(world.admin).get(URL).data
        assert admin_list["count"] == 2 and "facts" in admin_list["results"][0]
        assert client_for(world.other_trainer).get(f"{URL}{reported.pk}/").status_code == 404

    def test_finance_sees_existence_only(self, client_for, world, reported):
        data = client_for(world.finance).get(URL).data
        assert data["count"] == 1
        row = data["results"][0]
        assert row["is_open"] is True and "state" not in row and "facts" not in row
        assert client_for(world.finance).get(f"{URL}{reported.pk}/").status_code == 403

    def test_stats_and_students(self, client_for, world, reported):
        stats = client_for(world.finance).get(f"{URL}stats/")
        assert stats.status_code == 200 and stats.data["open_by_state"] == {"to_handle": 1}
        assert client_for(world.awa.user).get(URL).status_code == 403

    def test_student_does_not_see_participation_status(self, client_for, world, reported):
        [enrollment] = client_for(world.awa.user).get("/api/v1/me/enrollments/").data
        assert "participation_status" not in enrollment

    def test_filters(self, client_for, world, reported):
        client = client_for(world.pedagogy)
        assert client.get(URL, {"state": "to_handle"}).data["count"] == 1
        assert client.get(URL, {"is_open": "false"}).data["count"] == 0
        assert client.get(URL, {"cohort": world.other_cohort.pk}).data["count"] == 0


class TestRulesAndReasons:
    def test_rules_activation_and_validation(self, client_for, world):
        client = client_for(world.pedagogy)
        assert len(client.get("/api/v1/retention/rules/").data) == 5
        url = "/api/v1/retention/rules/consecutive_absences/"
        assert client.patch(url, {"params": {"count": 0}}, format="json").status_code == 400
        assert client.patch(url, {"params": {"nombre": 3}}, format="json").status_code == 400
        response = client.patch(url, {"params": {"count": 3}, "is_active": True}, format="json")
        assert response.status_code == 200 and response.data["is_active"] is True
        assert response.data["params"] == {"count": 3}
        assert AuditLog.objects.filter(action="retention_rule.update").exists()
        assert client_for(world.admin).get("/api/v1/retention/rules/").status_code == 200
        for user in (world.trainer, world.finance):
            assert client_for(user).patch(url, {"is_active": False}, format="json").status_code == 403

    def test_dropout_reasons_are_aggregated(self, client_for, world, reported):
        from apps.retention import services

        services.transition(actor=world.pedagogy, alert=reported, state="interruption_to_confirm")
        services.add_contact(actor=world.pedagogy, alert=reported, channel="call", result="reached")
        services.confirm_dropout(actor=world.pedagogy, alert=reported, reason_category="schedule")
        response = client_for(world.admin).get("/api/v1/retention/reasons/")
        assert response.status_code == 200
        assert response.data["total"] == 1 and len(response.data["reasons"]) == 13
        counts = {r["reason"]: r["count"] for r in response.data["reasons"]}
        assert counts["schedule"] == 1 and counts["not_disclosed"] == 0
        assert "student" not in str(response.data)
        assert client_for(world.finance).get("/api/v1/retention/reasons/").status_code == 403
        assert client_for(world.trainer).get("/api/v1/retention/reasons/").status_code == 403
