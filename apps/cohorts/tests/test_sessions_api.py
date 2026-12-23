"""Sessions : droits, conditions commerciales, cycle de vie, journal (REGLES_METIER §3.2, §9)."""

import pytest

from apps.cohorts.models import Session
from common.models import AuditLog

pytestmark = pytest.mark.django_db

URL = "/api/v1/sessions/"
COMMERCIAL = {"registration_fee", "monthly_fee", "installments_count", "first_installment_date", "other_fees"}


def new_session(course, **extra):
    return {
        "course": course.pk,
        "label": "Session de janvier 2027",
        "start_date": "2027-01-11",
        "end_date": "2027-04-30",
        "delivery_mode": "presentiel",
        **extra,
    }


class TestCreate:
    def test_terms_are_prefilled_from_course(self, client_for, staff, make_course):
        course = make_course()
        response = client_for(staff("pedagogy")).post(URL, new_session(course), format="json")
        assert response.status_code == 201, response.json()
        body = response.json()
        assert body["status"] == "draft"
        assert (body["registration_fee"], body["monthly_fee"]) == ("10000", "7500")
        assert body["course_detail"]["slug"] == course.slug

    def test_mode_must_be_offered_by_course(self, client_for, staff, make_course):
        course = make_course(modes=("presentiel",))
        response = client_for(staff("pedagogy")).post(
            URL, new_session(course, delivery_mode="en-ligne"), format="json"
        )
        assert response.status_code == 400
        assert "delivery_mode" in response.json()

    def test_end_before_start(self, client_for, staff, make_course):
        response = client_for(staff("pedagogy")).post(
            URL, new_session(make_course(), end_date="2026-12-01"), format="json"
        )
        assert response.status_code == 400

    def test_installments_need_a_first_date(self, client_for, staff, make_course):
        response = client_for(staff("pedagogy")).post(
            URL, new_session(make_course(), installments_count=4), format="json"
        )
        assert response.status_code == 400
        assert "first_installment_date" in response.json()

    def test_other_fees_format(self, client_for, staff, make_course):
        client = client_for(staff("pedagogy"))
        bad = client.post(
            URL, new_session(make_course(), other_fees=[{"label": "Kit", "amount": -5}]), format="json"
        )
        assert bad.status_code == 400
        ok = client.post(
            URL, new_session(make_course(), other_fees=[{"label": "Kit", "amount": 5000}]), format="json"
        )
        assert ok.status_code == 201
        assert ok.json()["other_fees"] == [{"label": "Kit", "amount": 5000}]

    @pytest.mark.parametrize("function", ["finance"])
    def test_not_allowed(self, client_for, staff, make_course, function):
        response = client_for(staff(function)).post(URL, new_session(make_course()), format="json")
        assert response.status_code == 403


class TestScopeAndVisibility:
    def test_trainer_sees_own_sessions_without_money(
        self, client_for, make_trainer, make_cohort, make_session
    ):
        trainer = make_trainer()
        mine = make_cohort(trainer=trainer).session
        other = make_session()
        client = client_for(trainer.user)
        results = client.get(URL).json()["results"]
        assert [s["id"] for s in results] == [mine.pk]
        assert not COMMERCIAL & set(results[0])
        assert client.get(f"{URL}{other.pk}/").status_code == 404

    def test_staff_sees_all_with_terms(self, client_for, staff, make_session):
        make_session()
        make_session()
        results = client_for(staff("finance")).get(URL).json()["results"]
        assert len(results) == 2
        assert set(results[0]) >= COMMERCIAL

    def test_student_has_no_access(self, client_for, make_user):
        assert client_for(make_user(kind="student")).get(URL).status_code == 403


class TestUpdate:
    def test_finance_edits_terms_only(self, client_for, staff, make_session):
        session = make_session(status="draft")
        client = client_for(staff("finance"))
        ok = client.patch(f"{URL}{session.pk}/", {"monthly_fee": "8000"}, format="json")
        assert ok.status_code == 200
        assert ok.json()["monthly_fee"] == "8000"
        assert client.patch(f"{URL}{session.pk}/", {"label": "Autre"}, format="json").status_code == 403

    def test_published_terms_change_is_audited(self, client_for, staff, make_session):
        session = make_session(status="published")
        client_for(staff("finance")).patch(f"{URL}{session.pk}/", {"monthly_fee": "8000"}, format="json")
        entry = AuditLog.objects.get(action="session.terms.change")
        assert entry.before == {"monthly_fee": "7500"} and entry.after == {"monthly_fee": "8000"}

    def test_started_session_requires_reason(self, client_for, staff, make_session):
        session = make_session(status="in_progress")
        client = client_for(staff("pedagogy"))
        refused = client.patch(f"{URL}{session.pk}/", {"end_date": "2027-05-15"}, format="json")
        assert refused.status_code == 400
        assert "reason" in refused.json()
        ok = client.patch(
            f"{URL}{session.pk}/", {"end_date": "2027-05-15", "reason": "Report"}, format="json"
        )
        assert ok.status_code == 200
        assert AuditLog.objects.get(action="session.terms.change").reason == "Report"

    def test_course_cannot_be_changed(self, client_for, staff, make_session, make_course):
        session = make_session(status="draft")
        other = make_course()
        client_for(staff("pedagogy")).patch(f"{URL}{session.pk}/", {"course": other.pk}, format="json")
        session.refresh_from_db()
        assert session.course_id != other.pk

    def test_closed_session_is_frozen(self, client_for, staff, make_session):
        session = make_session(status="closed")
        response = client_for(staff("pedagogy")).patch(f"{URL}{session.pk}/", {"label": "X"}, format="json")
        assert response.status_code == 409


class TestLifecycle:
    def test_publish_start_and_audit(self, client_for, staff, make_session):
        session = make_session(status="draft", registration_open=True)
        client = client_for(staff("pedagogy"))
        assert client.post(f"{URL}{session.pk}/publish/").json()["status"] == "published"
        started = client.post(f"{URL}{session.pk}/start/").json()
        assert started["status"] == "in_progress"
        assert started["registration_open"] is False
        actions = list(AuditLog.objects.order_by("id").values_list("action", flat=True))
        assert actions == ["session.publish", "session.start"]

    def test_suspension_needs_reason_and_closes_registration(self, client_for, staff, make_session):
        session = make_session(status="published", registration_open=True)
        client = client_for(staff("admin"))
        assert client.post(f"{URL}{session.pk}/suspend/", {}).status_code == 400
        response = client.post(f"{URL}{session.pk}/suspend/", {"reason": "Formateur indisponible"})
        assert response.json()["status"] == "suspended"
        assert response.json()["registration_open"] is False
        assert AuditLog.objects.get(action="session.suspend").reason == "Formateur indisponible"

    def test_invalid_transition(self, client_for, staff, make_session):
        session = make_session(status="draft")
        response = client_for(staff("pedagogy")).post(f"{URL}{session.pk}/start/")
        assert response.status_code == 409

    def test_cannot_close_with_active_cohort(self, client_for, staff, make_session, make_cohort):
        session = make_session(status="in_progress")
        make_cohort(session=session)
        response = client_for(staff("pedagogy")).post(f"{URL}{session.pk}/close/")
        assert response.status_code == 409
        assert response.json()["code"] == "active_cohorts"

    def test_only_drafts_can_be_deleted(self, client_for, staff, make_session):
        client = client_for(staff("pedagogy"))
        started = make_session(status="in_progress")
        response = client.delete(f"{URL}{started.pk}/")
        assert response.status_code == 409
        assert response.json()["code"] == "session_started"
        draft = make_session(status="draft")
        assert client.delete(f"{URL}{draft.pk}/").status_code == 204
        assert not Session.objects.filter(pk=draft.pk).exists()


class TestOpenSessions:
    def test_public_list(self, api_client, make_course, make_session):
        course = make_course(slug="web")
        visible = make_session(course=course)
        make_session(course=course, registration_open=False)
        make_session(course=course, status="draft")
        make_session(course=make_course(status="draft"))
        response = api_client.get("/api/v1/sessions/open/")
        assert response.status_code == 200
        assert [s["id"] for s in response.json()] == [visible.pk]
        assert "registration_fee" not in response.json()[0]
        assert api_client.get("/api/v1/sessions/open/", {"course": "autre"}).json() == []
        assert len(api_client.get("/api/v1/sessions/open/", {"course": "web"}).json()) == 1
