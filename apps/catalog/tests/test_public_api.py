"""Catalogue public : seules les formations publiées, sans champ interne, au format du frontend."""

import pytest
from django.core.management import call_command

from apps.catalog.models import Course

pytestmark = pytest.mark.django_db

INTERNAL_FIELDS = {"publication_status", "created_by", "published_at", "created_at", "order"}


def test_only_published_courses_are_listed(api_client, make_course):
    published = make_course(status="published")
    for status in ("draft", "in_review", "suspended", "archived"):
        make_course(status=status)
    response = api_client.get("/api/v1/courses/")
    assert response.status_code == 200
    assert [c["slug"] for c in response.json()] == [published.slug]


def test_public_shape_matches_frontend_and_hides_internal_fields(api_client, make_course):
    make_course(icon="code", level="beginner", duration_label="3 à 4 mois", image_alt="Apprenant au travail")
    course = api_client.get("/api/v1/courses/").json()[0]
    assert not INTERNAL_FIELDS & set(course)
    assert course["category"] == "formation-professionnelle"
    assert course["delivery_modes"] == ["presentiel", "hybride"]
    assert course["duration"] == "3 à 4 mois"
    assert course["pricing"] == {"registration_fee": "10000", "monthly_fee": "7500"}
    assert course["image"] == {"src": None, "alt": "Apprenant au travail", "position": None}


def test_price_on_request(api_client, make_course):
    make_course(fees=None, duration_label="")
    course = api_client.get("/api/v1/courses/").json()[0]
    assert course["pricing"] is None
    assert course["duration"] is None


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"category": "renforcement"}, ["b"]),
        ({"mode": "en-ligne"}, ["b"]),
        ({"mode": "presentiel"}, ["a", "b"]),
        ({"featured": "true"}, ["a"]),
        ({"search": "Réseaux"}, ["a"]),
    ],
)
def test_filters(api_client, make_course, params, expected):
    make_course(slug="a", title="Réseaux et systèmes", featured=True, modes=("presentiel",))
    make_course(slug="b", category="renforcement", modes=("presentiel", "en-ligne"))
    slugs = [c["slug"] for c in api_client.get("/api/v1/courses/", params).json()]
    assert sorted(slugs) == expected


def test_detail_with_program_and_open_sessions(api_client, make_course, make_session):
    course = make_course(modules=3)
    open_session = make_session(course=course, label="Ouverte")
    make_session(course=course, label="Fermée", registration_open=False)
    make_session(course=course, label="Brouillon", status="draft")
    response = api_client.get(f"/api/v1/courses/{course.slug}/")
    assert response.status_code == 200
    body = response.json()
    assert [m["title"] for m in body["program"]] == ["Module 1", "Module 2", "Module 3"]
    assert [s["id"] for s in body["open_sessions"]] == [open_session.pk]
    assert "registration_fee" not in body["open_sessions"][0]


def test_unpublished_detail_is_404(api_client, make_course):
    course = make_course(status="draft")
    assert api_client.get(f"/api/v1/courses/{course.slug}/").status_code == 404


def test_categories_and_modes(api_client, make_course):
    make_course()
    make_course(category="renforcement", status="draft")
    body = api_client.get("/api/v1/courses/categories/").json()
    # Seules les filières qui ont une formation publiée sont proposées.
    assert [c["id"] for c in body["categories"]] == ["formation-professionnelle"]
    assert body["categories"][0]["label"] == "Formation professionnelle"
    assert body["categories"][0]["courses_count"] == 1
    assert {"id": "specialized", "label": "Formation spécialisée"} in body["formats"]
    assert [level["id"] for level in body["levels"]] == ["beginner", "intermediate", "advanced"]
    assert {"id": "en-ligne", "label": "En ligne"} in body["delivery_modes"]


def test_public_routes_ignore_stale_cookie(api_client, make_course):
    make_course()
    api_client.cookies["eta_access"] = "périmé"
    assert api_client.get("/api/v1/courses/").status_code == 200


class TestInitialCatalog:
    def test_loads_site_catalog_without_overwriting(self):
        call_command("load_initial_catalog", "--publish")
        assert Course.objects.count() == 5
        web = Course.objects.get(slug="developpement-web")
        assert web.code == "DW" and web.is_public
        assert web.modules.count() == 6
        assert (web.reference_registration_fee, web.reference_monthly_fee) == (10000, 7500)
        assert Course.objects.get(slug="cours-de-renforcement").has_reference_pricing is False

        web.title = "Titre modifié par l'équipe"
        web.save()
        call_command("load_initial_catalog", "--publish")
        assert Course.objects.count() == 5
        assert Course.objects.get(slug="developpement-web").title == "Titre modifié par l'équipe"

    def test_draft_by_default(self):
        call_command("load_initial_catalog")
        assert not Course.objects.filter(publication_status="published").exists()


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"type": "initiation"}, ["a"]),
        ({"level": "beginner"}, ["a", "c"]),
        ({"level": "intermediate"}, ["b", "c"]),
        ({"level": "advanced"}, ["c"]),
    ],
)
def test_format_and_level_filters(api_client, make_course, params, expected):
    make_course(slug="a", format="initiation", level="beginner")
    make_course(slug="b", format="specialized", level="intermediate")
    make_course(slug="c", format="advanced", level="beginner_advanced")
    slugs = [c["slug"] for c in api_client.get("/api/v1/courses/", params).json()]
    assert sorted(slugs) == expected


def test_public_course_shows_brochure_fields(api_client, make_course):
    make_course(code="ETA-WEB-I01", format="initiation", level="beginner", hours=48, duration_label="2 mois")
    course = api_client.get("/api/v1/courses/").json()[0]
    assert course["code"] == "ETA-WEB-I01"
    assert (course["format_label"], course["level_label"], course["hours"]) == ("Initiation", "Débutant", 48)


def test_category_page(api_client, make_course):
    from apps.catalog.models import Category

    Category.objects.filter(slug="formation-professionnelle").update(
        code="WEB", intro="Présentation", paths=[{"title": "Devenir développeur", "steps": ["A", "B"]}]
    )
    url = "/api/v1/courses/categories/formation-professionnelle/"
    assert api_client.get(url).status_code == 404  # aucune formation publiée
    make_course()
    body = api_client.get(url).json()
    assert body["code"] == "WEB"
    assert body["paths"] == [{"title": "Devenir développeur", "steps": ["A", "B"]}]
    assert body["courses_count"] == 1
