"""Formulaires publics : préinscription et contact (ADM-001). Données fictives de test."""

import pytest
from rest_framework.test import APIClient

from apps.admissions.models import ContactMessage, Lead
from common.models import AuditLog

APPLY = "/api/v1/admissions/applications/"
CONTACT = "/api/v1/admissions/contact/"

pytestmark = pytest.mark.django_db


def csrf_client():
    client = APIClient(enforce_csrf_checks=True)
    token = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
    client.credentials(HTTP_X_CSRFTOKEN=token)
    return client


@pytest.fixture
def course(make_course):
    return make_course(slug="developpement-web", modes=("presentiel", "hybride"))


def application(course, **extra):
    return {
        "first_name": "Awa",
        "last_name": "Ndiaye",
        "email": "awa.ndiaye@exemple.sn",
        "phone": "77 123 45 67",
        "course": course.slug,
        "situation": "university_student",
        "level": "beginner",
        "origin_channel": "social_media",
        "message": "Je souhaite suivre la formation.",
        "consent": True,
        **extra,
    }


class TestApplication:
    def test_creates_new_lead_with_server_side_consent(self, course, settings):
        settings.CONSENT_TEXT_VERSION = "site-test-v2"
        response = csrf_client().post(APPLY, application(course), format="json")
        assert response.status_code == 201
        body = response.json()
        assert set(body) == {"reference", "acknowledgment_sent"}
        lead = Lead.objects.get(reference=body["reference"])
        assert lead.reference.startswith("DEM-") and lead.reference.endswith("-0001")
        assert lead.status == "new"
        assert lead.source == "pre_registration_form"
        assert lead.course == course
        assert lead.consent_at is not None
        assert lead.consent_version == "site-test-v2"
        assert lead.created_by is None and lead.owner is None

    def test_references_are_sequential(self, course):
        client = csrf_client()
        first = client.post(APPLY, application(course), format="json").json()["reference"]
        second = client.post(APPLY, application(course, email="autre@exemple.sn"), format="json").json()[
            "reference"
        ]
        assert int(second.rsplit("-", 1)[1]) == int(first.rsplit("-", 1)[1]) + 1

    def test_consent_is_required(self, course):
        response = csrf_client().post(APPLY, application(course, consent=False), format="json")
        assert response.status_code == 400
        assert "consent" in response.json()
        assert not Lead.objects.exists()

    def test_client_cannot_force_status_source_or_consent_date(self, course):
        payload = application(
            course, status="accepted", source="manual", consent_at="2020-01-01T00:00:00Z", owner=1
        )
        response = csrf_client().post(APPLY, payload, format="json")
        assert response.status_code == 201
        lead = Lead.objects.get()
        assert (lead.status, lead.source, lead.owner) == ("new", "pre_registration_form", None)
        assert lead.consent_at.year != 2020

    @pytest.mark.parametrize("status", ["draft", "suspended", "archived"])
    def test_unpublished_course_is_rejected(self, make_course, status):
        hidden = make_course(status=status)
        response = csrf_client().post(APPLY, application(hidden), format="json")
        assert response.status_code == 400
        assert response.json()["course"] == ["Cette formation n'est pas proposée à la préinscription."]

    def test_mode_must_be_offered_by_course(self, course):
        response = csrf_client().post(APPLY, application(course, preferred_mode="en-ligne"), format="json")
        assert response.status_code == 400
        assert "preferred_mode" in response.json()
        ok = csrf_client().post(APPLY, application(course, preferred_mode="hybride"), format="json")
        assert ok.status_code == 201

    def test_preferred_session_must_be_open_and_of_the_course(self, course, make_session, make_course):
        open_session = make_session(course=course)
        closed = make_session(course=course, registration_open=False)
        other = make_session(course=make_course())
        client = csrf_client()
        assert (
            client.post(APPLY, application(course, preferred_session=closed.pk), format="json").status_code
            == 400
        )
        response = client.post(APPLY, application(course, preferred_session=other.pk), format="json")
        assert response.status_code == 400
        assert "preferred_session" in response.json()
        response = client.post(APPLY, application(course, preferred_session=open_session.pk), format="json")
        assert response.status_code == 201
        assert Lead.objects.get().preferred_session == open_session

    @pytest.mark.parametrize(
        "phone", ["+221 77 123 45 67", "00221771234567", "33.812.34.56", "+33 6 12 34 56 78"]
    )
    def test_valid_phones(self, course, phone):
        assert csrf_client().post(APPLY, application(course, phone=phone), format="json").status_code == 201

    @pytest.mark.parametrize("phone", ["", "12345", "77 123 45", "abc"])
    def test_invalid_phones(self, course, phone):
        response = csrf_client().post(APPLY, application(course, phone=phone), format="json")
        assert response.status_code == 400
        assert "phone" in response.json()

    def test_required_fields(self, course):
        response = csrf_client().post(APPLY, {"consent": True}, format="json")
        assert response.status_code == 400
        assert {"first_name", "last_name", "email", "phone", "course", "situation"} <= set(response.json())

    def test_possible_duplicate_is_flagged_not_merged_nor_revealed(self, course):
        client = csrf_client()
        first = client.post(APPLY, application(course), format="json").json()["reference"]
        response = client.post(
            APPLY,
            application(course, email="AWA.NDIAYE@exemple.sn", phone="+221 70 000 00 00"),
            format="json",
        )
        assert set(response.json()) == {"reference", "acknowledgment_sent"}
        by_phone = client.post(
            APPLY, application(course, email="nouvelle@exemple.sn", phone="+221771234567"), format="json"
        )
        original = Lead.objects.get(reference=first)
        assert Lead.objects.count() == 3
        assert Lead.objects.get(reference=response.json()["reference"]).possible_duplicate_of == original
        assert Lead.objects.get(reference=by_phone.json()["reference"]).possible_duplicate_of == original
        assert original.possible_duplicate_of is None

    def test_csrf_is_required(self, course):
        response = APIClient(enforce_csrf_checks=True).post(APPLY, application(course), format="json")
        assert response.status_code == 403
        assert response.json()["code"] == "csrf_failed"

    def test_throttled_after_ten_submissions_per_hour(self, course):
        client = csrf_client()
        for n in range(10):
            response = client.post(APPLY, application(course, email=f"p{n}@exemple.sn"), format="json")
            assert response.status_code == 201
        assert client.post(APPLY, application(course), format="json").status_code == 429

    def test_no_audit_entry_and_get_is_not_allowed(self, course):
        csrf_client().post(APPLY, application(course), format="json")
        assert not AuditLog.objects.exists()
        assert APIClient().get(APPLY).status_code == 405


class TestContact:
    def payload(self, **extra):
        return {
            "full_name": "Moussa Diop",
            "email": "moussa@exemple.sn",
            "phone": "",
            "subject": "information",
            "message": "Bonjour, quelles sont les dates de rentrée ?",
            "consent": True,
            **extra,
        }

    def test_creates_message(self, settings):
        settings.CONSENT_TEXT_VERSION = "site-test-v2"
        response = csrf_client().post(CONTACT, self.payload(), format="json")
        assert response.status_code == 201
        message = ContactMessage.objects.get()
        assert message.status == "new"
        assert message.consent_version == "site-test-v2" and message.consent_at is not None
        assert not Lead.objects.exists()

    def test_validation(self):
        response = csrf_client().post(
            CONTACT, self.payload(consent=False, message="court", subject="spam"), format="json"
        )
        assert response.status_code == 400
        assert {"consent", "message", "subject"} <= set(response.json())

    def test_shares_the_public_form_rate_limit(self, course):
        client = csrf_client()
        for _ in range(10):
            assert client.post(CONTACT, self.payload(), format="json").status_code == 201
        assert client.post(CONTACT, self.payload(), format="json").status_code == 429
        assert client.post(APPLY, application(course), format="json").status_code == 429
