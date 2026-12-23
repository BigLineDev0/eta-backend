"""Contenus du site public : validation éditoriale par l'administration, rien d'interne côté public."""

import datetime as dt
import io

import pytest
from django.utils import timezone
from PIL import Image

from apps.content.models import FaqEntry, NewsItem, SiteText
from common.models import AcademySettings, AuditLog

pytestmark = pytest.mark.django_db

PUBLIC = "/api/v1/site/content/"
FAQ = "/api/v1/content/faq/"
TESTIMONIALS = "/api/v1/content/testimonials/"
NEWS = "/api/v1/content/news/"


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(buffer, "PNG")
    buffer.seek(0)
    buffer.name = "visuel.png"
    return buffer


@pytest.fixture
def admin(staff):
    return staff("admin")


def test_initial_content_is_loaded_and_public(api_client):
    body = api_client.get(PUBLIC).json()
    assert len(body["faq"]) == FaqEntry.objects.count() == 15
    assert sum(entry["on_home"] for entry in body["faq"]) == 7
    assert sum(entry["on_admissions"] for entry in body["faq"]) == 5
    assert set(body["texts"]) == {"about_preview", "mission", "vision", "approach", "history", "engagement"}
    assert len(body["texts"]["history"]["paragraphs"]) == 2
    assert body["contact"]["phone"] == "+221 78 475 16 39"
    assert body["testimonials"] == [] and body["news_count"] == 0
    assert body["social"] == [] and body["presentation_video_id"] == ""


@pytest.mark.parametrize("who", ["manager", "trainer", "student", "anonymous"])
def test_only_admin_manages_content(client_for, api_client, staff, make_trainer, make_student, who):
    user = {
        "manager": lambda: staff("pedagogy", "finance"),
        "trainer": lambda: make_trainer().user,
        "student": lambda: make_student().user,
        "anonymous": lambda: None,
    }[who]()
    client = client_for(user) if user else api_client
    expected = 401 if user is None else 403
    assert client.get(FAQ).status_code == expected
    assert client.post(FAQ, {}, format="json").status_code == expected
    assert client.put("/api/v1/content/texts/mission/", {}, format="json").status_code == expected


def test_faq_draft_is_hidden_until_published_and_audited(client_for, api_client, admin):
    client = client_for(admin)
    created = client.post(
        FAQ,
        {
            "category": "pratique",
            "question": "Où garer ma voiture ?",
            "answer": "Un parking est disponible devant.",
        },
        format="json",
    )
    assert created.status_code == 201, created.json()
    entry = created.json()
    assert entry["status"] == "draft"
    questions = [faq["question"] for faq in api_client.get(PUBLIC).json()["faq"]]
    assert "Où garer ma voiture ?" not in questions

    assert client.post(f"{FAQ}{entry['id']}/publish/").status_code == 200
    assert client.post(f"{FAQ}{entry['id']}/publish/").status_code == 409
    assert "Où garer ma voiture ?" in [faq["question"] for faq in api_client.get(PUBLIC).json()["faq"]]

    assert client.delete(f"{FAQ}{entry['id']}/").json()["code"] == "published"
    assert client.post(f"{FAQ}{entry['id']}/unpublish/").status_code == 200
    assert client.delete(f"{FAQ}{entry['id']}/").status_code == 204
    actions = list(AuditLog.objects.filter(action__startswith="content.faq").values_list("action", flat=True))
    assert sorted(actions) == sorted(
        ["content.faq.create", "content.faq.publish", "content.faq.unpublish", "content.faq.delete"]
    )


def test_published_faq_edit_is_traced(client_for, admin):
    entry = FaqEntry.objects.filter(status="published").first()
    response = client_for(admin).patch(
        f"{FAQ}{entry.pk}/", {"answer": "Nouvelle réponse précise."}, format="json"
    )
    assert response.status_code == 200
    log = AuditLog.objects.get(action="content.faq.update")
    assert log.after == {"answer": "Nouvelle réponse précise."}


def test_validation_is_done_by_the_server(client_for, admin):
    client = client_for(admin)
    bad = client.post(FAQ, {"category": "inconnue", "question": "Q", "answer": "R"}, format="json").json()
    assert set(bad) >= {"category", "question", "answer"}
    news = client.post(
        NEWS,
        {
            "kind": "event",
            "title": "Journée portes ouvertes",
            "summary": "Venez découvrir l'académie.",
            "body": "Présentation des formations et rencontre avec les formateurs.",
            "event_start": "2027-01-10T10:00:00Z",
            "event_end": "2027-01-10T09:00:00Z",
        },
        format="json",
    )
    assert news.status_code == 400 and "event_end" in news.json()


def test_testimonial_needs_consent_to_be_published(client_for, api_client, admin, make_course):
    client = client_for(admin)
    course = make_course(status="published")
    created = client.post(
        TESTIMONIALS,
        {
            "name": "Awa N.",
            "course": course.pk,
            "quote": "Une formation concrète, des formateurs disponibles.",
        },
        format="json",
    ).json()
    refused = client.post(f"{TESTIMONIALS}{created['id']}/publish/")
    assert refused.status_code == 400 and "consent_date" in refused.json()
    future = (timezone.localdate() + dt.timedelta(days=2)).isoformat()
    assert (
        client.patch(f"{TESTIMONIALS}{created['id']}/", {"consent_date": future}, format="json").status_code
        == 400
    )
    today = timezone.localdate().isoformat()
    assert (
        client.patch(f"{TESTIMONIALS}{created['id']}/", {"consent_date": today}, format="json").status_code
        == 200
    )
    assert client.post(f"{TESTIMONIALS}{created['id']}/publish/").status_code == 200
    public = api_client.get(PUBLIC).json()["testimonials"]
    quote = "Une formation concrète, des formateurs disponibles."
    assert public == [
        {"id": created["id"], "name": "Awa N.", "course": course.title, "quote": quote, "photo": None}
    ]


def test_news_slug_is_stable_once_published_and_public_detail(client_for, api_client, admin):
    client = client_for(admin)
    payload = {
        "kind": "news",
        "title": "Rentrée de janvier",
        "summary": "Les préinscriptions sont ouvertes.",
        "body": "Les sessions de janvier accueillent de nouveaux apprenants.",
        "image": png(),
        "image_alt": "Salle de cours",
    }
    created = client.post(NEWS, payload, format="multipart")
    assert created.status_code == 201, created.json()
    item = created.json()
    assert item["slug"] == "rentree-de-janvier"
    assert api_client.get(f"/api/v1/news/{item['slug']}/").status_code == 404
    client.post(f"{NEWS}{item['id']}/publish/")
    client.patch(f"{NEWS}{item['id']}/", {"title": "Rentrée de janvier 2027"}, format="json")
    assert NewsItem.objects.get(pk=item["id"]).slug == "rentree-de-janvier"
    detail = api_client.get("/api/v1/news/rentree-de-janvier/").json()
    assert detail["title"] == "Rentrée de janvier 2027" and "body" in detail
    assert "status" not in detail and "updated_by" not in detail
    assert api_client.get(PUBLIC).json()["news_count"] == 1


def test_upcoming_events_filter(client_for, api_client, admin):
    client = client_for(admin)
    now = timezone.now()
    for title, start in (
        ("Atelier passé ici", now - dt.timedelta(days=3)),
        ("Atelier à venir", now + dt.timedelta(days=3)),
    ):
        item = client.post(
            NEWS,
            {"kind": "event", "title": title, "summary": "Atelier pratique ouvert.",
             "body": "Un atelier pour découvrir le développement web.", "event_start": start.isoformat()},
            format="json",
        ).json()  # fmt: skip
        client.post(f"{NEWS}{item['id']}/publish/")
    upcoming = api_client.get("/api/v1/news/?kind=event&upcoming=true").json()["results"]
    assert [event["title"] for event in upcoming] == ["Atelier à venir"]


def test_texts_and_seo_are_saved_and_audited(client_for, api_client, admin):
    client = client_for(admin)
    response = client.put(
        "/api/v1/content/texts/mission/",
        {"title": "Notre mission", "body": "Former les talents.\r\n\r\nAccompagner chaque apprenant."},
        format="json",
    )
    assert response.status_code == 200
    assert api_client.get(PUBLIC).json()["texts"]["mission"]["paragraphs"] == [
        "Former les talents.",
        "Accompagner chaque apprenant.",
    ]
    assert client.put("/api/v1/content/texts/inconnu/", {}, format="json").status_code == 404
    assert (
        client.put(
            "/api/v1/content/seo/about/",
            {"title": "À propos de l'académie", "description": ""},
            format="json",
        ).status_code
        == 200
    )
    assert api_client.get(PUBLIC).json()["seo"] == {
        "about": {"title": "À propos de l'académie", "description": ""}
    }
    assert (
        client.put(
            "/api/v1/content/seo/about/", {"title": "x" * 71, "description": ""}, format="json"
        ).status_code
        == 400
    )
    assert AuditLog.objects.filter(action="content.text.update").count() == 1
    assert SiteText.objects.get(key="mission").body.count("\n\n") == 1
    rows = client.get("/api/v1/content/seo/").json()
    assert len(rows) == 10


def test_public_settings_are_exposed(client_for, api_client, admin):
    client = client_for(admin)
    response = client.patch(
        "/api/v1/academy-settings/",
        {"facebook_url": "https://www.facebook.com/eliteTechAcademy", "presentation_video_id": "court"},
        format="json",
    )
    assert response.status_code == 400 and "presentation_video_id" in response.json()
    client.patch(
        "/api/v1/academy-settings/",
        {"facebook_url": "https://www.facebook.com/eliteTechAcademy"},
        format="json",
    )
    assert api_client.get(PUBLIC).json()["social"] == [
        {"id": "facebook", "url": "https://www.facebook.com/eliteTechAcademy"}
    ]
    assert AcademySettings.load().facebook_url
