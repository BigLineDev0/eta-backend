"""Cycle de vie d'une inscription (REGLES_METIER §3.1, §3.3). Données fictives."""

import datetime

import pytest

from apps.cohorts.models import Cohort
from apps.students.models import Enrollment
from common.models import AuditLog

pytestmark = pytest.mark.django_db

ENROLLMENTS = "/api/v1/enrollments/"


def act(client, enrollment, name, **payload):
    return client.post(f"{ENROLLMENTS}{enrollment.pk}/{name}/", payload, format="json")


class TestAssignCohort:
    """Une session = une promotion : l'affectation ne sert plus qu'à rattacher une inscription ancienne.

    Le changement de groupe et la capacité propre à un groupe ont disparu le 22/12/2026."""

    def test_first_assignment_needs_no_reason(self, staff, client_for, make_enrollment, make_cohort):
        enrollment = make_enrollment()
        cohort = make_cohort(session=enrollment.session)
        response = act(client_for(staff("pedagogy")), enrollment, "assign-cohort", cohort=cohort.pk)
        assert response.status_code == 200 and response.json()["cohort"]["id"] == cohort.pk
        assert enrollment.changes.filter(field="cohort", to_value=cohort.name).exists()
        assert not AuditLog.objects.filter(action="enrollment.cohort.change").exists()

    def test_cohort_of_another_session_or_closed(self, staff, client_for, make_enrollment, make_cohort):
        enrollment = make_enrollment()
        client = client_for(staff("admin"))
        foreign = make_cohort()
        response = act(client, enrollment, "assign-cohort", cohort=foreign.pk)
        assert response.status_code == 400 and "cohort" in response.json()
        closed = make_cohort(session=enrollment.session, name="Ancienne")
        Cohort.objects.filter(pk=closed.pk).update(status="closed")
        assert act(client, enrollment, "assign-cohort", cohort=closed.pk).status_code == 409


class TestSuspendResumeCancel:
    def test_suspend_and_resume(self, staff, client_for, make_enrollment):
        enrollment = make_enrollment(status="confirmed")
        client = client_for(staff("pedagogy"))
        assert act(client, enrollment, "suspend").status_code == 400
        response = act(client, enrollment, "suspend", reason="Raisons de santé")
        assert response.status_code == 200 and response.json()["status"] == "suspended"
        assert AuditLog.objects.get(action="enrollment.suspend").reason == "Raisons de santé"
        assert act(client, enrollment, "resume").json()["status"] == "confirmed"
        statuses = list(enrollment.changes.filter(field="status").values_list("to_value", flat=True))
        # Du plus récent au plus ancien ; la fixture pose « confirmée » sans passer par l'historique.
        assert statuses == ["confirmed", "suspended", "pending"]

    @pytest.mark.parametrize("start", ["pending", "suspended", "cancelled", "completed", "withdrawn"])
    def test_suspend_only_confirmed(self, staff, client_for, make_enrollment, start):
        enrollment = make_enrollment(status=start)
        assert act(client_for(staff("finance")), enrollment, "suspend", reason="x").status_code == 409

    def test_cancel_before_start(self, staff, client_for, make_enrollment):
        enrollment = make_enrollment(status="confirmed")
        client = client_for(staff("finance"))
        assert act(client, enrollment, "cancel").status_code == 400
        response = act(client, enrollment, "cancel", reason="Désistement")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "cancelled" and body["ended_at"] == datetime.date.today().isoformat()
        assert AuditLog.objects.get(action="enrollment.cancel").before == {"status": "confirmed"}

    def test_cancel_after_session_start_is_refused(self, staff, client_for, make_enrollment, billed_session):
        enrollment = make_enrollment(session=billed_session(status="in_progress"), status="confirmed")
        response = act(client_for(staff("finance")), enrollment, "cancel", reason="Abandon")
        assert response.status_code == 409 and response.json()["code"] == "session_started"

    def test_cancelled_enrollment_allows_reenrolment(self, staff, client_for, make_enrollment):
        enrollment = make_enrollment()
        act(client_for(staff("finance")), enrollment, "cancel", reason="Erreur de session")
        response = client_for(staff("admin")).post(
            ENROLLMENTS, {"student": enrollment.student.pk, "session": enrollment.session.pk}, format="json"
        )
        assert response.status_code == 201
        assert Enrollment.objects.filter(student=enrollment.student).count() == 2


class TestManualCreation:
    def test_admin_only(self, staff, client_for, make_student, billed_session):
        student, session = make_student(), billed_session()
        payload = {"student": student.pk, "session": session.pk}
        assert client_for(staff("finance")).post(ENROLLMENTS, payload, format="json").status_code == 403
        response = client_for(staff("admin")).post(ENROLLMENTS, payload, format="json")
        assert response.status_code == 201 and response.json()["status"] == "pending"
        again = client_for(staff("admin")).post(ENROLLMENTS, payload, format="json")
        assert again.status_code == 409 and again.json()["code"] == "already_enrolled"


class TestVisibility:
    def test_installments_visible_to_finance_admin_and_owner_only(self, staff, client_for, make_enrollment):
        enrollment = make_enrollment()
        client_for(staff("finance")).post(f"{ENROLLMENTS}{enrollment.pk}/confirm/")
        url = f"{ENROLLMENTS}{enrollment.pk}/"
        for functions, visible in [
            ("finance", True),
            ("admin", True),
            ("pedagogy", False),
        ]:
            installments = client_for(staff(functions)).get(url).json()["installments"]
            assert (installments is not None) == visible, functions
        own = client_for(enrollment.student.user).get(url).json()
        assert len(own["installments"]) == 4

    def test_student_sees_only_own_enrollments(self, client_for, make_enrollment):
        mine, other = make_enrollment(), make_enrollment()
        client = client_for(mine.student.user)
        assert [e["id"] for e in client.get(ENROLLMENTS).json()["results"]] == [mine.pk]
        assert client.get(f"{ENROLLMENTS}{other.pk}/").status_code == 404
        assert client.post(f"{ENROLLMENTS}{mine.pk}/confirm/").status_code == 403
        me = client.get("/api/v1/me/enrollments/").json()
        assert [e["id"] for e in me] == [mine.pk] and me[0]["installments"] == []

    def test_me_is_for_students_only(self, staff, client_for, make_trainer):
        assert client_for(staff("admin")).get("/api/v1/me/enrollments/").status_code == 403
        assert client_for(make_trainer().user).get("/api/v1/me/enrollments/").status_code == 403

    def test_trainers_have_no_enrollment_access(self, client_for, make_trainer, make_enrollment):
        enrollment = make_enrollment()
        client = client_for(make_trainer().user)
        assert client.get(ENROLLMENTS).status_code == 403
        assert client.get(f"{ENROLLMENTS}{enrollment.pk}/").status_code == 403

    def test_filters(self, staff, client_for, make_enrollment, make_cohort):
        cohort = make_cohort()
        in_cohort = make_enrollment(cohort=cohort, status="confirmed")
        make_enrollment()
        client = client_for(staff("pedagogy"))

        def ids(query):
            return [e["id"] for e in client.get(f"{ENROLLMENTS}?{query}").json()["results"]]

        assert ids(f"cohort={cohort.pk}") == [in_cohort.pk]
        assert ids("status=confirmed") == [in_cohort.pk]
        assert ids(f"student={in_cohort.student.pk}") == [in_cohort.pk]


def test_freed_seat_is_signalled_to_the_waiting_list(
    staff, client_for, billed_session, make_enrollment, make_user
):
    """ADM-010 : une session complète retrouve une place ; l'équipe est prévenue, rien n'est accepté."""
    from apps.admissions.models import Lead
    from apps.communications.models import Notification

    finance, owner = staff("finance"), staff("finance")
    session = billed_session(capacity=2)
    first, second = make_enrollment(session=session), make_enrollment(session=session)
    data = {"source": "application", "first_name": "Binta", "last_name": "Test", "email": "b@exemple.sn"}
    waiting = Lead.objects.create(
        reference="DEM-ATT", status="waiting", preferred_session=session, owner=owner, **data
    )
    client = client_for(finance)
    cancel = client.post(f"/api/v1/enrollments/{first.pk}/cancel/", {"reason": "Désistement"}, format="json")
    assert cancel.status_code == 200, cancel.data
    notice = Notification.objects.get(kind="seat_available")
    assert notice.recipient == owner and "1 demande en attente" in notice.body
    waiting.refresh_from_db()
    assert waiting.status == "waiting"
    # La session n'était plus complète : pas de second avis.
    client.post(f"/api/v1/enrollments/{second.pk}/cancel/", {"reason": "Désistement"}, format="json")
    assert Notification.objects.filter(kind="seat_available").count() == 1
