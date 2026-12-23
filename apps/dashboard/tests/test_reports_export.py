"""Rapports exportables du pilotage (PIL-004). Données fictives de test."""

import csv
import datetime
import io

import pytest
from django.utils import timezone

from common.models import AuditLog

pytestmark = pytest.mark.django_db

ATTENDANCE = "/api/v1/dashboard/export/attendance/"
RESULTS = "/api/v1/dashboard/export/results/"
OVERVIEW = "/api/v1/dashboard/export/overview/"


def read_csv(response):
    assert response.status_code == 200, response.content[:300]
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["Cache-Control"] == "private, no-store"
    text = response.content.decode("utf-8")
    assert text.startswith("\ufeff")
    return list(csv.reader(io.StringIO(text[1:]), delimiter=";"))


ALLOWED = {
    ATTENDANCE: {"pedagogy", "admin", "manager"},
    RESULTS: {"pedagogy", "admin", "manager"},
    OVERVIEW: {"admin"},
}


@pytest.mark.parametrize("url", list(ALLOWED))
@pytest.mark.parametrize("profile", ["pedagogy", "admin", "finance", "manager", "trainer"])
def test_each_report_follows_the_screen_rights(client_for, world, url, profile):
    response = client_for(getattr(world, profile)).get(url)
    assert response.status_code == (200 if profile in ALLOWED[url] else 403)


@pytest.mark.parametrize("url", list(ALLOWED))
def test_reports_are_closed_to_students_and_anonymous(client_for, world, url):
    assert client_for(world.awa.student.user).get(url).status_code == 403
    assert client_for(None).get(url).status_code in (401, 403)


def test_attendance_report_lists_each_record_and_is_logged(client_for, world, held_seance):
    held_seance({world.awa: "present", world.moussa: "absent"}, days_ago=2)
    rows = read_csv(client_for(world.pedagogy).get(ATTENDANCE, {"cohort": world.cohort.pk}))
    header, body = rows[0], rows[1:]
    assert header[:3] == ["Date", "Début", "Fin"] and "Présence" in header
    assert len(body) == 2
    by_name = {row[header.index("Apprenant")]: row for row in body}
    assert by_name["Awa Diopfictif"][header.index("Présence")] == "Présent"
    assert by_name["Moussa Ndiayefictif"][header.index("Présence")] == "Absence non justifiée"
    assert "Promotion" not in header  # une session = une promotion (22/12/2026)
    log = AuditLog.objects.get(action="report.export")
    assert log.after == {"document": "presences", "rows": 2, "filters": {"cohort": str(world.cohort.pk)}}


def test_attendance_report_respects_the_period(client_for, world, held_seance):
    held_seance({world.awa: "present"}, days_ago=40)
    held_seance({world.awa: "late"}, days_ago=2)
    since = (timezone.localdate() - datetime.timedelta(days=10)).isoformat()
    rows = read_csv(client_for(world.admin).get(ATTENDANCE, {"from": since}))
    assert len(rows) == 2 and rows[1][rows[0].index("Présence")] == "Retard"


def test_attendance_report_rejects_an_inverted_period(client_for, world):
    response = client_for(world.admin).get(ATTENDANCE, {"from": "2027-02-01", "to": "2027-01-01"})
    assert response.status_code == 400
    assert not AuditLog.objects.filter(action="report.export").exists()


def test_result_report_gives_one_row_per_learner(client_for, world, held_seance):
    held_seance({world.awa: "present", world.moussa: "absent"})
    rows = read_csv(client_for(world.pedagogy).get(RESULTS, {"course": world.course.pk}))
    header, body = rows[0], rows[1:]
    assert len(body) == 2
    by_name = {row[header.index("Apprenant")]: row for row in body}
    assert by_name["Awa Diopfictif"][header.index("Taux de présence")] == "100,0 %"
    assert by_name["Moussa Ndiayefictif"][header.index("Taux de présence")] == "0,0 %"
    # Aucune note publiée : moyenne vide, jamais 0.
    assert by_name["Awa Diopfictif"][header.index("Moyenne (sur 20)")] == ""
    assert by_name["Awa Diopfictif"][header.index("Statut de l'inscription")] == "Confirmée"


def test_overview_report_is_aggregated_without_names(client_for, world, held_seance):
    held_seance({world.awa: "present", world.moussa: "late"})
    rows = read_csv(client_for(world.admin).get(OVERVIEW))
    assert rows[0] == ["Rubrique", "Indicateur", "Valeur"]
    values = {(row[0], row[1]): row[2] for row in rows[1:]}
    assert values[("Effectifs", "En formation")] == "2"
    assert values[("Présence", "Taux de présence")] == "100,0 %"
    assert values[("Demandes", "Taux de conversion (contactées → inscrites)")] == ""
    text = "\n".join(";".join(row) for row in rows)
    for name in ("Awa", "Moussa", "Diopfictif", "Ndiayefictif"):
        assert name not in text


def test_cells_starting_with_a_formula_are_neutralised(client_for, world, held_seance):
    seance = held_seance({world.awa: "absent"})
    seance.attendances.update(comment='=HYPERLINK("http://exemple.sn")')
    rows = read_csv(client_for(world.admin).get(ATTENDANCE))
    assert rows[1][rows[0].index("Commentaire")].startswith("'=")
