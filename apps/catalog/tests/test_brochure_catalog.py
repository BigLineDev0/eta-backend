"""Chargement du catalogue de la brochure 2026-2027 (décisions du 21/12/2026)."""

import pytest
from django.core.management import call_command

from apps.catalog.models import Category, Course
from common.models import AuditLog

pytestmark = pytest.mark.django_db


def load(*args):
    call_command("load_brochure_catalog", *args, stdout=open("/dev/null", "w"))  # noqa: SIM115


def test_loads_six_filieres_and_fifty_three_courses():
    load("--publish")
    filieres = Category.objects.exclude(code="")
    assert sorted(filieres.values_list("code", flat=True)) == ["DSN", "IAD", "INF", "MOB", "RCS", "WEB"]
    assert Course.objects.filter(code__startswith="ETA-").count() == 53
    assert Course.objects.filter(category__code="RCS").count() == 10
    course = Course.objects.get(code="ETA-WEB-A04")
    assert (course.title, course.format, course.level, course.duration_label, course.hours) == (
        "Développement Fullstack", "advanced", "beginner_advanced", "9 mois", 324,
    )  # fmt: skip
    assert course.publication_status == "published"
    assert course.reference_registration_fee is None  # frais communiqués sur demande
    web = Category.objects.get(code="WEB")
    assert web.paths[0]["title"] == "Devenir développeur web"
    assert Category.objects.get(code="RCS").note.startswith("Les travaux pratiques de cybersécurité")


def test_is_idempotent_and_keeps_team_changes():
    load()
    course = Course.objects.get(code="ETA-INF-M05")
    assert course.publication_status == "draft"
    Course.objects.filter(pk=course.pk).update(summary="Texte revu par l'équipe")
    Category.objects.filter(code="INF").update(objective="Objectif revu")
    load("--publish")
    assert Course.objects.filter(code__startswith="ETA-").count() == 53
    course.refresh_from_db()
    assert course.summary == "Texte revu par l'équipe"
    assert Category.objects.get(code="INF").objective == "Objectif revu"


def test_archives_other_courses_without_deleting(make_course):
    old = make_course(code="DW", title="Développement Web (ancien)")
    load("--publish", "--archive-others")
    old.refresh_from_db()
    assert old.publication_status == "archived"
    log = AuditLog.objects.get(action="course.archive", target_id=old.pk)
    assert log.reason == "Remplacée par le catalogue de la brochure 2026-2027"
    assert AuditLog.objects.filter(action="course.import").count() == 53


def test_filieres_are_listed_in_brochure_order(api_client):
    load("--publish")
    body = api_client.get("/api/v1/courses/categories/").json()
    assert [item["code"] for item in body["categories"]] == ["WEB", "DSN", "INF", "IAD", "MOB", "RCS"]
