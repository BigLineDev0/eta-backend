"""Suivi des demandes par l'équipe (REGLES_METIER §2, API_DOCUMENTATION §5). Données fictives."""

import datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.admissions import services
from apps.admissions.models import ContactMessage, Lead, LeadActivity
from common.models import AuditLog

LEADS = "/api/v1/admissions/leads/"
MESSAGES = "/api/v1/admissions/contact-messages/"

pytestmark = pytest.mark.django_db


def url(lead, suffix=""):
    return f"{LEADS}{lead.pk}/{suffix}"


@pytest.fixture
def make_lead(make_course):
    counter = {"n": 0}

    def _make(status="new", **data):
        counter["n"] += 1
        data.setdefault("first_name", "Prospect")
        data.setdefault("last_name", f"Test{counter['n']}")
        data.setdefault("email", f"prospect{counter['n']}@exemple.sn")
        lead = services.create_lead(actor=None, data=data)
        if status != "new":
            Lead.objects.filter(pk=lead.pk).update(status=status)
            lead.refresh_from_db()
        return lead

    return _make


@pytest.fixture
def finance(staff):
    return staff("finance")


@pytest.fixture
def pedagogy(staff):
    return staff("pedagogy")


class TestPermissions:
    @pytest.mark.parametrize(
        ("functions", "can_view", "can_update", "can_decide", "can_summary"),
        [
            (("finance",), True, True, True, True),
            (("admin",), True, True, True, True),
            (("pedagogy",), True, False, True, True),
            (("finance", "pedagogy"), True, True, True, True),
        ],
    )
    def test_matrix(
        self, staff, client_for, make_lead, functions, can_view, can_update, can_decide, can_summary
    ):
        client = client_for(staff(*functions))
        lead = make_lead(status="pre_registered")
        expect = lambda allowed, ok: ok if allowed else 403  # noqa: E731

        assert client.get(LEADS).status_code == expect(can_view, 200)
        assert client.get(url(lead)).status_code == expect(can_view, 200)
        assert client.get(url(lead, "activities/")).status_code == expect(can_view, 200)
        assert client.get(MESSAGES).status_code == expect(can_view, 200)
        assert client.get(f"{LEADS}summary/").status_code == expect(can_summary, 200)
        assert client.patch(url(lead), {"next_follow_up_at": None}, format="json").status_code == expect(
            can_update, 200
        )
        assert client.post(
            LEADS, {"first_name": "A", "phone": "771234567"}, format="json"
        ).status_code == expect(can_update, 201)
        activity = {"kind": "call", "outcome": "Rappel demandé"}
        assert client.post(url(lead, "activities/"), activity, format="json").status_code == expect(
            can_update, 201
        )
        decision = {"decision": "accepted"}
        assert client.post(url(lead, "decision/"), decision, format="json").status_code == expect(
            can_decide, 200
        )

    @pytest.mark.parametrize("kind", ["student", "trainer"])
    def test_learners_and_trainers_have_no_access(self, make_user, client_for, make_lead, kind):
        client = client_for(make_user(kind=kind))
        lead = make_lead()
        assert client.get(LEADS).status_code == 403
        assert client.get(url(lead)).status_code == 403
        assert client.get(f"{LEADS}summary/").status_code == 403
        assert client.get(MESSAGES).status_code == 403

    def test_anonymous_gets_401(self, api_client):
        assert api_client.get(LEADS).status_code == 401

    def test_no_delete_and_no_put(self, finance, client_for, make_lead):
        client = client_for(finance)
        lead = make_lead()
        # Action non déclarée : refusée par la permission (403) avant même le 405.
        assert client.delete(url(lead)).status_code in (403, 405)
        assert client.put(url(lead), {"first_name": "X"}, format="json").status_code in (403, 405)
        assert Lead.objects.filter(pk=lead.pk, first_name="Prospect").exists()


class TestListAndFilters:
    def test_list_filters_search_and_order(self, finance, client_for, make_lead, make_course):
        course = make_course()
        old = make_lead(course=course, origin_channel="whatsapp")
        Lead.objects.filter(pk=old.pk).update(created_at=timezone.now() - datetime.timedelta(days=10))
        recent = make_lead(status="to_contact", owner=finance, last_name="Sarr")
        client = client_for(finance)

        results = client.get(LEADS).json()["results"]
        assert [r["id"] for r in results] == [recent.pk, old.pk]
        assert results[0]["owner"] == {"id": finance.pk, "full_name": finance.get_full_name()}

        def ids(query):
            return [r["id"] for r in client.get(f"{LEADS}?{query}").json()["results"]]

        assert ids(f"course={course.pk}") == [old.pk]
        assert ids("status=new") == [old.pk]
        assert sorted(ids("status=new&status=to_contact")) == sorted([old.pk, recent.pk])
        assert ids(f"owner={finance.pk}") == [recent.pk]
        assert ids("unassigned=true") == [old.pk]
        assert ids("origin_channel=whatsapp") == [old.pk]
        assert ids("search=sarr") == [recent.pk]
        assert ids(f"search={recent.reference}") == [recent.pk]
        since = timezone.localdate() - datetime.timedelta(days=2)
        assert ids(f"created_after={since.isoformat()}") == [recent.pk]
        assert ids(f"created_before={since.isoformat()}") == [old.pk]

    def test_possible_duplicate_filter(self, finance, client_for, make_lead):
        original = make_lead(email="meme@exemple.sn")
        duplicate = make_lead(email="meme@exemple.sn")
        ids = [r["id"] for r in client_for(finance).get(f"{LEADS}?possible_duplicate=true").json()["results"]]
        assert ids == [duplicate.pk]
        assert duplicate.possible_duplicate_of == original

    def test_summary_counts_every_status_and_ignores_status_filter(
        self, staff, client_for, make_lead, make_course
    ):
        course = make_course()
        make_lead(course=course)
        make_lead(course=course, status="accepted")
        make_lead(status="accepted")
        body = client_for(staff("admin")).get(f"{LEADS}summary/?status=new").json()
        assert body["total"] == 3
        assert body["by_status"]["accepted"] == 2 and body["by_status"]["new"] == 1
        assert body["by_status"]["converted"] == 0
        assert len(body["by_status"]) == 9
        filtered = client_for(staff("admin")).get(f"{LEADS}summary/?course={course.pk}").json()
        assert filtered["total"] == 2

    def test_summary_rejects_invalid_filter(self, finance, client_for):
        assert client_for(finance).get(f"{LEADS}summary/?created_after=hier").status_code == 400

    def test_list_query_count_is_constant(self, finance, client_for, make_lead):
        client = client_for(finance)
        for _ in range(3):
            make_lead(owner=finance)
        with CaptureQueriesContext(connection) as small:
            client.get(LEADS)
        for _ in range(5):
            make_lead(owner=finance)
        with CaptureQueriesContext(connection) as large:
            client.get(LEADS)
        assert len(large) == len(small)


class TestCreateAndUpdate:
    def test_manual_creation(self, finance, client_for, make_course):
        course = make_course()
        payload = {
            "first_name": "Fatou",
            "last_name": "Fall",
            "phone": "+221 76 000 00 01",
            "course": course.pk,
            "origin_channel": "walk_in",
            "owner": finance.pk,
            "status": "accepted",
        }
        response = client_for(finance).post(LEADS, payload, format="json")
        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "new" and body["source"] == "manual"
        assert body["consent_at"] is None
        assert body["created_by"]["id"] == finance.pk
        assert body["owner_detail"]["id"] == finance.pk
        assert body["course_detail"]["slug"] == course.slug
        lead = Lead.objects.get(pk=body["id"])
        assert lead.activities.get().kind == "assignment"

    def test_email_or_phone_required(self, finance, client_for):
        response = client_for(finance).post(
            LEADS, {"first_name": "Sans", "last_name": "Contact"}, format="json"
        )
        assert response.status_code == 400
        assert "email" in response.json()

    def test_owner_must_handle_leads(self, finance, client_for, make_lead, pedagogy, staff):
        lead = make_lead()
        client = client_for(finance)
        assert client.patch(url(lead), {"owner": pedagogy.pk}, format="json").status_code == 400
        inactive = staff("admin")
        inactive.is_active = False
        inactive.save()
        assert client.patch(url(lead), {"owner": inactive.pk}, format="json").status_code == 400
        assert client.patch(url(lead), {"owner": finance.pk}, format="json").status_code == 200

    def test_owner_candidates_are_the_staff_who_handle_leads(
        self, finance, pedagogy, staff, client_for, superuser
    ):
        admin = staff("admin")
        manager = staff("finance", "pedagogy")
        inactive = staff("admin")
        inactive.is_active = False
        inactive.save()
        response = client_for(finance).get(f"{LEADS}owners/")
        assert response.status_code == 200
        ids = {person["id"] for person in response.json()}
        assert ids == {finance.pk, admin.pk, manager.pk}
        assert set(response.json()[0]) == {"id", "full_name"}

    def test_owner_candidates_need_the_right_to_handle_leads(self, pedagogy, client_for, make_user):
        assert client_for(pedagogy).get(f"{LEADS}owners/").status_code == 403
        assert client_for(make_user(kind="trainer")).get(f"{LEADS}owners/").status_code == 403

    def test_take_over_then_release(self, finance, client_for, make_lead):
        lead = make_lead()
        client = client_for(finance)
        taken = client.patch(url(lead), {"owner": finance.pk}, format="json").json()
        assert taken["owner_detail"]["id"] == finance.pk
        assert client.get(LEADS, {"owner": finance.pk}).json()["count"] == 1
        assert client.get(LEADS, {"unassigned": "true"}).json()["count"] == 0
        assert client.patch(url(lead), {"owner": None}, format="json").json()["owner_detail"] is None
        assert client.get(LEADS, {"unassigned": "true"}).json()["count"] == 1

    def test_technical_account_cannot_follow_a_lead(self, finance, client_for, make_lead, superuser):
        response = client_for(finance).patch(url(make_lead()), {"owner": superuser.pk}, format="json")
        assert response.status_code == 400

    def test_owner_change_is_logged(self, finance, staff, client_for, make_lead):
        lead = make_lead(owner=finance)
        other = staff("admin")
        client_for(finance).patch(url(lead), {"owner": other.pk}, format="json")
        texts = list(lead.activities.filter(kind="assignment").values_list("text", flat=True))
        assert any("→" in text for text in texts)

    def test_session_must_match_course(self, finance, client_for, make_lead, make_session, make_course):
        course = make_course()
        lead = make_lead(course=course)
        foreign = make_session(course=make_course())
        response = client_for(finance).patch(url(lead), {"preferred_session": foreign.pk}, format="json")
        assert response.status_code == 400
        assert "preferred_session" in response.json()

    @pytest.mark.parametrize("status", ["refused", "cancelled", "converted"])
    def test_closed_leads_are_read_only(self, finance, client_for, make_lead, status):
        lead = make_lead(status=status)
        response = client_for(finance).patch(url(lead), {"first_name": "Autre"}, format="json")
        assert response.status_code == 409
        assert response.json()["code"] == "invalid_transition"

    def test_status_and_decision_fields_are_not_writable(self, finance, client_for, make_lead):
        lead = make_lead()
        client_for(finance).patch(
            url(lead), {"status": "accepted", "decision_comment": "x", "reference": "DEM-0"}, format="json"
        )
        lead.refresh_from_db()
        assert lead.status == "new" and lead.decision_comment == "" and lead.reference.startswith("DEM-")


class TestStatusTransitions:
    @pytest.mark.parametrize(
        ("start", "target"),
        [
            ("new", "to_contact"),
            ("to_contact", "in_discussion"),
            ("in_discussion", "pre_registered"),
            ("in_discussion", "to_contact"),
            ("waiting", "pre_registered"),
        ],
    )
    def test_allowed(self, finance, client_for, make_lead, start, target):
        lead = make_lead(status=start)
        response = client_for(finance).post(
            url(lead, "status/"), {"status": target, "comment": "ok"}, format="json"
        )
        assert response.status_code == 200
        assert response.json()["status"] == target
        activity = lead.activities.get(kind="status_change")
        assert (activity.from_status, activity.to_status, activity.author) == (start, target, finance)
        assert activity.text == "ok"

    @pytest.mark.parametrize(
        ("start", "target"),
        [
            ("new", "in_discussion"),
            ("new", "pre_registered"),
            ("to_contact", "pre_registered"),
            ("pre_registered", "to_contact"),
            ("accepted", "pre_registered"),
            ("refused", "to_contact"),
            ("cancelled", "to_contact"),
            ("converted", "pre_registered"),
        ],
    )
    def test_forbidden_returns_409(self, finance, client_for, make_lead, start, target):
        lead = make_lead(status=start)
        response = client_for(finance).post(url(lead, "status/"), {"status": target}, format="json")
        assert response.status_code == 409
        assert response.json()["code"] == "invalid_transition"
        lead.refresh_from_db()
        assert lead.status == start
        assert not lead.activities.filter(kind="status_change").exists()

    @pytest.mark.parametrize("target", ["accepted", "refused", "waiting", "cancelled", "converted", "new"])
    def test_decisions_cancel_and_conversion_have_their_own_actions(
        self, finance, client_for, make_lead, target
    ):
        lead = make_lead(status="pre_registered")
        response = client_for(finance).post(url(lead, "status/"), {"status": target}, format="json")
        assert response.status_code == 400
        assert "status" in response.json()

    def test_back_from_waiting_clears_current_decision_but_keeps_history(
        self, finance, pedagogy, client_for, make_lead
    ):
        lead = make_lead(status="pre_registered")
        client_for(pedagogy).post(
            url(lead, "decision/"), {"decision": "waiting", "comment": "Session complète"}
        )
        client_for(finance).post(url(lead, "status/"), {"status": "pre_registered"}, format="json")
        lead.refresh_from_db()
        assert lead.status == "pre_registered" and lead.decided_at is None
        assert lead.activities.filter(to_status="waiting", text="Session complète").exists()
        assert AuditLog.objects.filter(action="lead.decision", target_id=lead.pk).exists()


class TestDecision:
    def test_accept_records_author_date_and_audit(self, pedagogy, client_for, make_lead):
        lead = make_lead(status="pre_registered")
        response = client_for(pedagogy).post(url(lead, "decision/"), {"decision": "accepted"}, format="json")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "accepted"
        assert body["decided_by"]["id"] == pedagogy.pk and body["decided_at"]
        log = AuditLog.objects.get(action="lead.decision")
        assert (log.actor, log.target_id, log.before, log.after) == (
            pedagogy,
            lead.pk,
            {"status": "pre_registered"},
            {"status": "accepted"},
        )

    @pytest.mark.parametrize("decision", ["refused", "waiting"])
    def test_comment_required_for_refusal_and_waiting(self, finance, client_for, make_lead, decision):
        lead = make_lead(status="pre_registered")
        client = client_for(finance)
        response = client.post(url(lead, "decision/"), {"decision": decision, "comment": "  "}, format="json")
        assert response.status_code == 400
        assert "comment" in response.json()
        assert not AuditLog.objects.exists()
        response = client.post(
            url(lead, "decision/"), {"decision": decision, "comment": "Motif"}, format="json"
        )
        assert response.status_code == 200
        assert AuditLog.objects.get().reason == "Motif"

    @pytest.mark.parametrize("decision", ["accepted", "refused"])
    def test_from_waiting(self, finance, client_for, make_lead, decision):
        lead = make_lead(status="waiting")
        response = client_for(finance).post(
            url(lead, "decision/"), {"decision": decision, "comment": "Place libérée"}, format="json"
        )
        assert response.status_code == 200

    @pytest.mark.parametrize("start", ["new", "to_contact", "in_discussion"])
    def test_follow_up_steps_are_optional(self, finance, client_for, make_lead, start):
        lead = make_lead(status=start)
        response = client_for(finance).post(
            url(lead, "decision/"), {"decision": "accepted", "comment": ""}, format="json"
        )
        assert response.status_code == 200, response.json()
        assert response.json()["status"] == "accepted"

    @pytest.mark.parametrize("start", ["accepted", "refused", "cancelled"])
    def test_not_decidable_after_decision(self, finance, client_for, make_lead, start):
        lead = make_lead(status=start)
        response = client_for(finance).post(
            url(lead, "decision/"), {"decision": "accepted", "comment": "x"}, format="json"
        )
        assert response.status_code == 409

    def test_waiting_to_waiting_is_refused(self, finance, client_for, make_lead):
        lead = make_lead(status="waiting")
        response = client_for(finance).post(
            url(lead, "decision/"), {"decision": "waiting", "comment": "x"}, format="json"
        )
        assert response.status_code == 409

    def test_unknown_decision(self, finance, client_for, make_lead):
        lead = make_lead(status="pre_registered")
        response = client_for(finance).post(url(lead, "decision/"), {"decision": "converted"}, format="json")
        assert response.status_code == 400


class TestCancel:
    @pytest.mark.parametrize("start", ["new", "to_contact", "in_discussion", "pre_registered"])
    def test_cancel_with_reason(self, finance, client_for, make_lead, start):
        lead = make_lead(status=start)
        response = client_for(finance).post(url(lead, "cancel/"), {"reason": "Doublon"}, format="json")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "cancelled" and body["cancel_reason"] == "Doublon"
        log = AuditLog.objects.get(action="lead.cancel")
        assert log.reason == "Doublon" and log.before == {"status": start}

    def test_reason_required(self, finance, client_for, make_lead):
        lead = make_lead()
        client = client_for(finance)
        assert client.post(url(lead, "cancel/"), {}, format="json").status_code == 400
        assert client.post(url(lead, "cancel/"), {"reason": "   "}, format="json").status_code == 400
        lead.refresh_from_db()
        assert lead.status == "new"

    @pytest.mark.parametrize("start", ["accepted", "waiting", "refused", "cancelled", "converted"])
    def test_not_cancellable_after_decision(self, finance, client_for, make_lead, start):
        lead = make_lead(status=start)
        response = client_for(finance).post(url(lead, "cancel/"), {"reason": "Retrait"}, format="json")
        assert response.status_code == 409


class TestActivities:
    def test_add_and_list(self, finance, pedagogy, client_for, make_lead):
        lead = make_lead()
        client = client_for(finance)
        response = client.post(
            url(lead, "activities/"),
            {"kind": "whatsapp", "outcome": "Intéressée", "text": "Attend les dates."},
            format="json",
        )
        assert response.status_code == 201
        assert response.json()["author"]["id"] == finance.pk
        client.post(url(lead, "status/"), {"status": "to_contact"}, format="json")
        history = client_for(pedagogy).get(url(lead, "activities/")).json()
        assert {item["kind"] for item in history} == {"whatsapp", "status_change"}

    @pytest.mark.parametrize("kind", ["status_change", "assignment", "fax"])
    def test_system_kinds_are_refused(self, finance, client_for, make_lead, kind):
        lead = make_lead()
        response = client_for(finance).post(
            url(lead, "activities/"), {"kind": kind, "text": "x"}, format="json"
        )
        assert response.status_code == 400

    def test_future_date_and_empty_content_are_refused(self, finance, client_for, make_lead):
        lead = make_lead()
        client = client_for(finance)
        future = (timezone.now() + datetime.timedelta(days=1)).isoformat()
        response = client.post(url(lead, "activities/"), {"kind": "call", "text": "x", "occurred_at": future})
        assert response.status_code == 400
        assert client.post(url(lead, "activities/"), {"kind": "note"}, format="json").status_code == 400
        assert not LeadActivity.objects.exists()


class TestContactMessages:
    @pytest.fixture
    def message(self):
        return services.submit_contact_message(
            data={
                "full_name": "Ibrahima Ba Sow",
                "email": "ibrahima@exemple.sn",
                "phone": "",
                "subject": "admission",
                "message": "Je voudrais m'inscrire en développement web.",
            }
        )

    def test_list_and_filter(self, pedagogy, client_for, message):
        client = client_for(pedagogy)
        assert client.get(MESSAGES).json()["results"][0]["id"] == message.pk
        assert client.get(f"{MESSAGES}?status=handled").json()["results"] == []
        assert client.post(f"{MESSAGES}{message.pk}/handle/").status_code == 403

    def test_handle(self, finance, client_for, message):
        client = client_for(finance)
        response = client.post(f"{MESSAGES}{message.pk}/handle/")
        assert response.status_code == 200
        assert response.json()["status"] == "handled"
        assert response.json()["handled_by"]["id"] == finance.pk
        assert client.post(f"{MESSAGES}{message.pk}/handle/").status_code == 409

    def test_to_lead_reuses_data_and_consent(self, finance, client_for, message, make_course):
        course = make_course()
        response = client_for(finance).post(
            f"{MESSAGES}{message.pk}/to-lead/", {"course": course.pk, "owner": finance.pk}, format="json"
        )
        assert response.status_code == 201
        body = response.json()
        assert (body["first_name"], body["last_name"]) == ("Ibrahima", "Ba Sow")
        assert body["source"] == "contact_form" and body["status"] == "new"
        assert body["contact_message"] == message.pk
        assert body["message"] == message.message
        message.refresh_from_db()
        assert message.status == "converted" and message.lead_id == body["id"]
        assert message.handled_by == finance
        lead = Lead.objects.get(pk=body["id"])
        assert (lead.consent_at, lead.consent_version) == (message.consent_at, message.consent_version)

    def test_to_lead_only_once(self, finance, client_for, message):
        client = client_for(finance)
        assert client.post(f"{MESSAGES}{message.pk}/to-lead/", {}, format="json").status_code == 201
        assert client.post(f"{MESSAGES}{message.pk}/to-lead/", {}, format="json").status_code == 409
        assert Lead.objects.count() == 1

    def test_detail_of_lead_without_message(self, finance, client_for, make_lead):
        lead = make_lead()
        assert client_for(finance).get(url(lead)).json()["contact_message"] is None

    def test_messages_cannot_be_deleted(self, finance, client_for, message):
        assert client_for(finance).delete(f"{MESSAGES}{message.pk}/").status_code in (403, 405)
        assert ContactMessage.objects.count() == 1
