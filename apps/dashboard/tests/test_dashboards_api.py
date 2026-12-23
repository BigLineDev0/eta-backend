"""Tableaux de bord (API_DOCUMENTATION §14, REGLES_METIER §10). Données fictives de test."""

import datetime
import json

import pytest
from django.utils import timezone

from apps.admissions import services as lead_services
from apps.admissions.models import Lead, LeadActivity
from apps.catalog.models import CertificationCriteria
from apps.retention.models import Alert, AlertEvent

pytestmark = pytest.mark.django_db

DIRECTION = "/api/v1/dashboard/direction/"
PEDAGOGY = "/api/v1/dashboard/pedagogy/"
FINANCE = "/api/v1/dashboard/finance/"
TRAINER = "/api/v1/dashboard/trainer/"


def make_alert(enrollment, state, **extra):
    return Alert.objects.create(
        enrollment=enrollment, state=state, origin="staff", opened_at=timezone.now(), **extra
    )


def get(client_for, user, url, **params):
    return client_for(user).get(url, params)


# --- Droits ---

ALLOWED = {
    DIRECTION: {"admin"},
    PEDAGOGY: {"pedagogy", "admin", "manager"},
    FINANCE: {"finance", "admin", "manager"},
    TRAINER: {"trainer"},
}


@pytest.mark.parametrize("url", list(ALLOWED))
@pytest.mark.parametrize("profile", ["pedagogy", "admin", "finance", "manager", "trainer"])
def test_each_dashboard_is_closed_to_other_profiles(client_for, world, url, profile):
    response = get(client_for, getattr(world, profile), url)
    assert response.status_code == (200 if profile in ALLOWED[url] else 403)


@pytest.mark.parametrize("url", list(ALLOWED))
def test_dashboards_are_closed_to_students_and_anonymous(client_for, world, url):
    assert get(client_for, world.awa.student.user, url).status_code == 403
    assert get(client_for, None, url).status_code in (401, 403)


# --- Direction ---


def test_direction_returns_null_when_nothing_is_computable(client_for, world):
    data = get(client_for, world.admin, DIRECTION).json()
    assert data["period"] == {"from": None, "to": timezone.localdate().isoformat()}
    assert data["scope"] == {"course": None, "session": None, "cohort": None}
    assert data["attendance"]["rate"] is None
    assert data["success"]["rate"] is None
    assert data["leads"]["received"] == 0
    assert data["leads"]["handled_rate"] is None
    assert data["leads"]["conversion_rate"] is None
    assert data["alerts"]["return_rate"] is None
    assert data["finance"]["recovery_rate"] is None
    assert data["headcount"]["in_training"] == 2
    assert data["dropouts"]["rate"] == 0.0


def test_direction_never_exposes_learner_names(client_for, world, held_seance):
    held_seance({world.awa: "present", world.moussa: "absent"})
    make_alert(world.awa, state="to_handle")
    payload = json.dumps(get(client_for, world.admin, DIRECTION).json(), ensure_ascii=False)
    for name in ("Awa", "Moussa", "Diopfictif", "Ndiayefictif"):
        assert name not in payload


def test_attendance_rate_follows_the_attendance_formula(client_for, world, held_seance, make_student,
                                                        make_enrollment):  # fmt: skip
    third = make_enrollment(student=make_student(), cohort=world.cohort, status="confirmed")
    fourth = make_enrollment(student=make_student(), cohort=world.cohort, status="confirmed")
    # (présent + retard) / (présent + retard + absent) ; l'absence justifiée n'entre pas au dénominateur.
    held_seance({world.awa: "present", world.moussa: "late", third: "absent", fourth: "excused"})
    data = get(client_for, world.admin, DIRECTION).json()["attendance"]
    assert data["rate"] == round(2 / 3, 4)
    assert data["counts"] == {"present": 1, "late": 1, "absent": 1, "excused": 1}
    by_cohort = {row["cohort"]["name"]: row["rate"] for row in data["by_cohort"]}
    assert by_cohort == {"Promotion A": round(2 / 3, 4), "Promotion B": None}


def test_period_filter_excludes_seances_outside_the_period(client_for, world, held_seance):
    held_seance({world.awa: "absent"}, days_ago=40)
    held_seance({world.awa: "present"}, days_ago=2)
    since = (timezone.localdate() - datetime.timedelta(days=10)).isoformat()
    data = get(client_for, world.admin, DIRECTION, **{"from": since}).json()
    assert data["period"]["from"] == since
    assert data["attendance"]["rate"] == 1.0
    assert get(client_for, world.admin, DIRECTION).json()["attendance"]["rate"] == 0.5


def test_scope_filters_apply_to_every_block(client_for, world, held_seance):
    held_seance({world.awa: "present"})
    data = get(client_for, world.admin, DIRECTION, cohort=world.other_cohort.pk).json()
    assert data["scope"]["cohort"] == world.other_cohort.pk
    assert data["headcount"]["in_training"] == 0
    assert data["attendance"]["rate"] is None


def test_invalid_filters_are_rejected(client_for, world):
    response = get(client_for, world.admin, DIRECTION, **{"from": "2026-12-20", "to": "2026-12-01"})
    assert response.status_code == 400
    assert "from" in response.json()
    assert get(client_for, world.admin, DIRECTION, cohort=999999).status_code == 400


def test_leads_block_counts_the_admission_funnel_from_the_status_history(client_for, world):
    phones = iter(f"+22177000{n:04d}" for n in range(100))

    def lead(status="new", **data):
        created = lead_services.create_lead(
            actor=None, data={"first_name": "Prospect", "phone": next(phones), "course": world.course, **data}
        )
        if status != "new":
            Lead.objects.filter(pk=created.pk).update(status=status)
        return created

    lead(origin_channel="website")
    handled = lead("in_discussion", origin_channel="website", owner=world.admin)
    LeadActivity.objects.create(lead=handled, kind="call", occurred_at=timezone.now())
    converted = lead("converted", origin_channel="whatsapp")
    # Annulée après une discussion : elle a bien atteint l'étape « contact établi ».
    abandoned = lead("cancelled")
    LeadActivity.objects.create(
        lead=abandoned, kind="status_change", occurred_at=timezone.now(), to_status="in_discussion"
    )
    # Doublon annulé : exclu des demandes reçues.
    Lead.objects.filter(pk=lead("cancelled").pk).update(possible_duplicate_of=converted)

    data = get(client_for, world.admin, DIRECTION).json()["leads"]
    assert data["received"] == 4
    assert {row["step"]: row["count"] for row in data["funnel"]} == {
        "received": 4, "contacted": 3, "pre_registered": 1, "accepted": 1, "converted": 1,
    }  # fmt: skip
    assert data["conversion_rate"] == round(1 / 3, 4)
    assert data["handled_rate"] == 0.25
    assert {row["channel"]: row["count"] for row in data["by_origin"]} == {"website": 2, "whatsapp": 1}


def test_dropout_and_success_rates(client_for, world, make_student, make_enrollment):
    make_enrollment(student=make_student(), cohort=world.cohort, status="withdrawn")
    make_enrollment(student=make_student(), cohort=world.cohort, status="pending")
    data = get(client_for, world.admin, DIRECTION).json()
    # Interruptions / inscriptions commencées (les inscriptions en attente ne comptent pas).
    assert data["dropouts"]["rate"] == round(1 / 3, 4)
    assert data["dropouts"]["withdrawn_total"] == 1
    assert data["success"] == {"cohorts": 0, "evaluated": 0, "succeeded": 0, "rate": None}

    type(world.cohort).objects.filter(pk=world.cohort.pk).update(status="closed")
    success = get(client_for, world.admin, DIRECTION).json()["success"]
    assert success["cohorts"] == 1
    assert success["evaluated"] == 2  # l'interruption n'est pas évaluable
    # Critères par défaut (programme, devoirs obligatoires) : remplis une fois la promotion clôturée.
    assert success["rate"] == 1.0
    # Une moyenne minimale sans note publiée : critère non rempli (règles d'éligibilité, lot 8).
    CertificationCriteria.objects.filter(course=world.course).update(min_average=10)
    assert get(client_for, world.admin, DIRECTION).json()["success"]["rate"] == 0.0


def test_return_after_intervention_rate(client_for, world):
    now = timezone.now()
    stabilized = make_alert(world.awa, state="stabilized", closed_at=now)
    dropped = make_alert(world.moussa, state="dropout_confirmed", closed_at=now)
    for alert in (stabilized, dropped):
        AlertEvent.objects.create(alert=alert, kind="state_change", payload={"to_state": "support"})
    # Clôturée sans être passée par l'accompagnement : hors calcul.
    make_alert(world.awa, state="closed_no_action", closed_at=now)
    data = get(client_for, world.admin, DIRECTION).json()["alerts"]
    assert data["return_rate"] == 0.5
    assert data["closed_in_period"] == 3
    assert data["open"] == 0


def test_monthly_series_covers_six_months_up_to_the_end_date(client_for, world):
    data = get(client_for, world.admin, DIRECTION, to="2027-03-15").json()
    assert [row["month"] for row in data["monthly"]] == [
        "2026-10", "2026-11", "2026-12", "2027-01", "2027-02", "2027-03",
    ]  # fmt: skip


# --- Pédagogie ---


def test_pedagogy_lists_pending_roll_calls_and_cohort_overview(client_for, world, make_seance, held_seance):
    held_seance({world.awa: "present", world.moussa: "absent"})
    started = timezone.now() - datetime.timedelta(hours=1)
    pending = make_seance(cohort=world.cohort, starts_at=started)
    make_seance(cohort=world.cohort, starts_at=started - datetime.timedelta(days=3), status="cancelled")
    make_seance(cohort=world.cohort, starts_at=timezone.now() + datetime.timedelta(days=2))
    data = get(client_for, world.pedagogy, PEDAGOGY).json()
    assert [row["id"] for row in data["pending_roll_calls"]] == [pending.pk]
    overview = {row["name"]: row for row in data["cohorts"]}
    assert overview["Promotion A"]["attendance_rate"] == 0.5
    assert overview["Promotion A"]["students_count"] == 2
    assert overview["Promotion A"]["modules_total"] == 2
    assert overview["Promotion B"]["attendance_rate"] is None
    assert overview["Promotion B"]["average"] is None


# --- Finances ---


def test_finance_defaults_to_the_current_month(client_for, world):
    today = timezone.localdate()
    data = get(client_for, world.finance, FINANCE).json()
    assert data["period"]["from"] == today.replace(day=1).isoformat()
    assert data["period"]["to"][:7] == today.isoformat()[:7]
    assert data["period"]["to"] >= today.isoformat()


def test_finance_lists_are_only_returned_to_profiles_who_can_see_them(
    client_for, world, confirmed_enrollment
):
    confirmed_enrollment()
    lead_services.create_lead(actor=None, data={"first_name": "Prospect", "phone": "+221770000001"})
    for user in (world.finance, world.admin):
        data = get(client_for, user, FINANCE).json()
        assert isinstance(data["overdue_items"], list)
        assert isinstance(data["recent_payments"], list)
        assert len(data["leads_to_handle"]["items"]) == 1
    data = get(client_for, world.pedagogy, FINANCE)
    assert data.status_code == 403


# --- Formateur ---


def test_trainer_sees_only_his_cohorts(client_for, world, make_seance):
    started = timezone.now() - datetime.timedelta(hours=1)
    make_seance(cohort=world.cohort, starts_at=started)
    upcoming = make_seance(cohort=world.cohort, starts_at=timezone.now() + datetime.timedelta(days=1))
    make_seance(cohort=world.other_cohort, starts_at=started)
    make_alert(world.awa, state="to_handle")

    data = get(client_for, world.trainer, TRAINER).json()
    assert [row["name"] for row in data["cohorts"]] == ["Promotion A"]
    assert data["pending_roll_calls"] == 1
    assert data["learners_to_follow"] == 1
    assert data["next_seance"]["id"] == upcoming.pk

    other = get(client_for, world.other_trainer, TRAINER).json()
    assert [row["name"] for row in other["cohorts"]] == ["Promotion B"]
    assert other["learners_to_follow"] == 0
    assert other["next_seance"] is None


# --- Graphiques des accueils (22/12/2026) ---


def test_finance_dashboard_gives_six_months_of_collections(client_for, world):
    data = get(client_for, world.finance, FINANCE).json()
    assert len(data["monthly"]) == 6
    assert data["monthly"][-1]["month"] == timezone.localdate().strftime("%Y-%m")
    assert set(data["monthly"][0]) == {"month", "expected", "collected"}


def test_trainer_sees_attendance_of_recent_seances_in_order(client_for, world, held_seance):
    older = held_seance({world.awa: "present", world.moussa: "absent"}, days_ago=3)
    newer = held_seance({world.awa: "present", world.moussa: "late"}, days_ago=1)
    held_seance({world.awa: "absent"}, cohort=world.other_cohort)
    rows = get(client_for, world.trainer, TRAINER).json()["recent_seances"]
    assert [row["id"] for row in rows] == [older.pk, newer.pk]
    assert rows[0]["rate"] == 0.5 and rows[1]["rate"] == 1.0
    assert rows[0]["cohort"]["name"] == "Promotion A"
