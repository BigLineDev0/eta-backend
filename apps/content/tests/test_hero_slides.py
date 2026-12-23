"""Diaporama de l'accueil : diapositives administrables et état automatique des candidatures (21/12/2026)."""

import datetime as dt
import io

import pytest
from PIL import Image

from apps.content.models import HeroSlide
from common.models import AuditLog

pytestmark = pytest.mark.django_db

PUBLIC = "/api/v1/site/content/"
SLIDES = "/api/v1/content/slides/"


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(buffer, "PNG")
    buffer.seek(0)
    buffer.name = "photo.png"
    return buffer


@pytest.fixture
def admin(staff):
    return staff("admin")


def test_no_slide_and_closed_applications_by_default(api_client):
    body = api_client.get(PUBLIC).json()
    assert body["slides"] == []
    assert body["applications"] == {"open": False, "sessions_count": 0, "next_start_date": None}


def test_applications_follow_open_sessions_of_published_courses(api_client, make_session, make_course):
    make_session(start_date=dt.date(2099, 3, 2), end_date=dt.date(2099, 6, 30))
    make_session(start_date=dt.date(2099, 1, 11), end_date=dt.date(2099, 4, 30))
    make_session(registration_open=False, start_date=dt.date(2098, 10, 5), end_date=dt.date(2098, 12, 20))
    make_session(
        course=make_course(status="draft"), start_date=dt.date(2098, 9, 1), end_date=dt.date(2098, 12, 1)
    )
    state = api_client.get(PUBLIC).json()["applications"]
    assert state == {"open": True, "sessions_count": 2, "next_start_date": "2099-01-11"}


@pytest.mark.parametrize("who", ["manager", "anonymous"])
def test_only_admin_manages_slides(client_for, api_client, staff, who):
    client = client_for(staff("pedagogy", "finance")) if who == "manager" else api_client
    assert client.get(SLIDES).status_code == (403 if who == "manager" else 401)
    assert client.post(SLIDES, {}, format="json").status_code == (403 if who == "manager" else 401)


def test_slide_draft_then_publish_with_audit(client_for, api_client, admin):
    client = client_for(admin)
    created = client.post(
        SLIDES,
        {
            "title": "Des compétences concrètes",
            "eyebrow": "Apprendre · Progresser",
            "primary_label": "Nos formations",
            "primary_link": "/formations",
            "card_eyebrow": "Votre avenir",
            "card_title": "Commence ici.",
        },
        format="json",
    )
    assert created.status_code == 201, created.json()
    slide_id = created.json()["id"]
    assert api_client.get(PUBLIC).json()["slides"] == []
    assert client.post(f"{SLIDES}{slide_id}/publish/").status_code == 200
    slides = api_client.get(PUBLIC).json()["slides"]
    assert [slide["title"] for slide in slides] == ["Des compétences concrètes"]
    assert "status" not in slides[0] and "updated_by" not in slides[0]
    actions = set(AuditLog.objects.filter(target_id=slide_id).values_list("action", flat=True))
    assert {"content.slide.create", "content.slide.publish"} <= actions


@pytest.mark.parametrize(
    "link", ["https://exemple.com", "//exemple.com", "javascript:alert(1)", "formations"]
)
def test_buttons_only_point_to_site_pages(client_for, admin, link):
    response = client_for(admin).post(
        SLIDES, {"title": "Titre valable", "primary_label": "Aller", "primary_link": link}, format="json"
    )
    assert response.status_code == 400
    assert "primary_link" in response.json()


def test_standard_slide_needs_a_button_to_be_published(client_for, admin):
    client = client_for(admin)
    slide = client.post(SLIDES, {"title": "Sans bouton"}, format="json").json()
    response = client.post(f"{SLIDES}{slide['id']}/publish/")
    assert response.status_code == 400
    assert "primary_label" in response.json()


def test_applications_slide_has_an_automatic_button(client_for, admin):
    client = client_for(admin)
    slide = client.post(
        SLIDES,
        {"kind": "applications", "title": "Rentrée d'octobre", "primary_label": "X", "primary_link": "/x"},
        format="json",
    ).json()
    assert (slide["primary_label"], slide["primary_link"]) == ("", "")
    assert client.post(f"{SLIDES}{slide['id']}/publish/").status_code == 200


def test_photo_requires_a_description(client_for, admin):
    client = client_for(admin)
    response = client.post(SLIDES, {"title": "Avec photo", "image": png()}, format="multipart")
    assert response.status_code == 400 and "image_alt" in response.json()
    response = client.post(
        SLIDES, {"title": "Avec photo", "image": png(), "image_alt": "Salle de formation"}, format="multipart"
    )
    assert response.status_code == 201
    assert HeroSlide.objects.get().image.name.startswith("content/hero/")


def test_published_slide_must_be_withdrawn_before_deletion(client_for, admin):
    client = client_for(admin)
    slide = client.post(
        SLIDES, {"title": "À retirer", "primary_label": "Voir", "primary_link": "#formations"}, format="json"
    ).json()
    client.post(f"{SLIDES}{slide['id']}/publish/")
    assert client.delete(f"{SLIDES}{slide['id']}/").status_code == 409
    client.post(f"{SLIDES}{slide['id']}/unpublish/")
    assert client.delete(f"{SLIDES}{slide['id']}/").status_code == 204
