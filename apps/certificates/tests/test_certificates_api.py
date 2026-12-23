"""Registre, délivrance, révocation, vérification publique et espace apprenant (API_DOCUMENTATION §12)."""

import re

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.certificates.choices import VERIFICATION_ALPHABET
from apps.certificates.models import Certificate
from apps.students.models import Enrollment
from common.models import AuditLog

ELIGIBILITY = "/api/v1/certificates/eligibility/"
REGISTRY = "/api/v1/certificates/"
ME = "/api/v1/me/certificate/"


def verify_url(code):
    return f"/api/v1/certificates/verify/{code}/"


def issue(client, enrollment, **extra):
    return client.post(REGISTRY, {"enrollment": enrollment.pk, "confirm": True, **extra}, format="json")


@pytest.fixture
def issued(eligible, client_for):
    response = issue(client_for(eligible.pedagogy), eligible.awa_enrollment)
    assert response.status_code == 201, response.data
    return Certificate.objects.get(pk=response.data["id"])


@pytest.mark.django_db
class TestEligibilityEndpoint:
    def test_rows_and_states(self, world, client_for):
        Enrollment.objects.filter(pk=world.moussa_enrollment.pk).update(status="withdrawn")
        response = client_for(world.pedagogy).get(ELIGIBILITY, {"cohort": world.cohort.pk})
        assert response.status_code == 200
        assert response.data["document_label"] == "Attestation de réussite"
        assert response.data["course"]["code"] == "DW"
        rows = {row["student"]["full_name"]: row for row in response.data["rows"]}
        assert rows["Awa Ndiaye"]["state"] == "incomplete"
        assert rows["Awa Ndiaye"]["waiver_required"] is True
        assert rows["Awa Ndiaye"]["can_issue"] is True
        assert rows["Moussa Diop"]["state"] == "interrupted"
        assert rows["Moussa Diop"]["can_issue"] is False

    def test_eligible_and_issued_states(self, eligible, client_for):
        client = client_for(eligible.pedagogy)
        row = client.get(ELIGIBILITY, {"cohort": eligible.cohort.pk}).data["rows"][0]
        assert (row["state"], row["all_met"], row["waiver_required"]) == ("eligible", True, False)
        issue(client, eligible.awa_enrollment)
        rows = {
            r["enrollment"]: r for r in client.get(ELIGIBILITY, {"cohort": eligible.cohort.pk}).data["rows"]
        }
        awa = rows[eligible.awa_enrollment.pk]
        assert (awa["state"], awa["can_issue"]) == ("issued", False)
        assert awa["certificate"]["number"].startswith("ETA-DW-")

    def test_suspended_enrollment_cannot_be_issued(self, eligible, client_for):
        Enrollment.objects.filter(pk=eligible.awa_enrollment.pk).update(status="suspended")
        rows = client_for(eligible.pedagogy).get(ELIGIBILITY, {"cohort": eligible.cohort.pk}).data["rows"]
        awa = next(r for r in rows if r["enrollment"] == eligible.awa_enrollment.pk)
        assert (awa["state"], awa["can_issue"]) == ("eligible", False)

    @pytest.mark.parametrize("who", ["admin", "manager", "trainer"])
    def test_read_access(self, world, client_for, who):
        response = client_for(getattr(world, who)).get(ELIGIBILITY, {"cohort": world.cohort.pk})
        assert response.status_code == 200

    def test_trainer_scope(self, world, client_for):
        response = client_for(world.trainer).get(ELIGIBILITY, {"cohort": world.other_cohort.pk})
        assert response.status_code == 404

    def test_finance_and_student_denied(self, world, client_for):
        assert client_for(world.finance).get(ELIGIBILITY, {"cohort": world.cohort.pk}).status_code == 403
        assert client_for(world.awa.user).get(ELIGIBILITY, {"cohort": world.cohort.pk}).status_code == 403

    def test_cohort_required(self, world, client_for):
        assert client_for(world.pedagogy).get(ELIGIBILITY).status_code == 400


@pytest.mark.django_db
class TestIssue:
    def test_number_follows_the_filiere_code(self, eligible, client_for):
        from apps.catalog.models import Category

        Category.objects.filter(pk=eligible.awa_enrollment.cohort.session.course.category_id).update(
            code="WEB"
        )
        response = issue(client_for(eligible.pedagogy), eligible.awa_enrollment)
        assert response.data["number"] == f"ETA-WEB-{timezone.localdate().year}-0001"

    def test_issue_freezes_data(self, eligible, client_for):
        response = issue(client_for(eligible.pedagogy), eligible.awa_enrollment, mention="Projet remarqué")
        assert response.status_code == 201
        data = response.data
        year = timezone.localdate().year
        assert data["number"] == f"ETA-DW-{year}-0001"
        assert re.fullmatch(f"[{VERIFICATION_ALPHABET}]{{12}}", data["verification_code"])
        assert data["holder_name"] == "Awa Ndiaye"
        assert data["course_title"] == "Développement web"
        assert (data["period_start"], data["period_end"]) == ("2027-01-11", "2027-04-30")
        assert data["mention"] == "Projet remarqué"
        assert data["status"] == "issued"
        assert data["with_waiver"] is False
        assert data["criteria_snapshot"]["all_met"] is True
        assert [c["code"] for c in data["criteria_snapshot"]["criteria"]] == [
            "mandatory_assignments",
            "program",
        ]
        log = AuditLog.objects.get(action="certificate.issue")
        assert log.actor == eligible.pedagogy
        assert log.after["number"] == data["number"]
        # Une deuxième attestation prend le numéro suivant de la formation.
        second = issue(client_for(eligible.pedagogy), eligible.moussa_enrollment)
        assert second.data["number"] == f"ETA-DW-{year}-0002"
        # L'inscription n'est pas modifiée (la clôture de promotion la fera passer en « terminée »).
        eligible.awa_enrollment.refresh_from_db()
        assert eligible.awa_enrollment.status == "confirmed"

    def test_missing_criteria_need_a_waiver(self, world, client_for):
        client = client_for(world.pedagogy)
        response = issue(client, world.awa_enrollment)
        assert response.status_code == 409
        assert response.data["code"] == "criteria_not_met"
        assert "programme achevé" in response.data["detail"]
        assert not Certificate.objects.exists()

        response = issue(
            client, world.awa_enrollment, waiver_reason="Programme achevé en rattrapage individuel."
        )
        assert response.status_code == 201
        assert response.data["with_waiver"] is True
        assert response.data["waiver_reason"] == "Programme achevé en rattrapage individuel."
        assert response.data["criteria_snapshot"]["all_met"] is False
        assert (
            AuditLog.objects.get(action="certificate.issue").reason
            == "Programme achevé en rattrapage individuel."
        )

    def test_blank_waiver_is_refused(self, world, client_for):
        response = issue(client_for(world.pedagogy), world.awa_enrollment, waiver_reason="   ")
        assert response.status_code == 409

    @pytest.mark.parametrize("payload", [{"confirm": False}, {}])
    def test_explicit_confirmation(self, eligible, client_for, payload):
        response = client_for(eligible.pedagogy).post(
            REGISTRY, {"enrollment": eligible.awa_enrollment.pk, **payload}, format="json"
        )
        assert response.status_code == 400
        assert "confirm" in response.data

    def test_only_once(self, issued, eligible, client_for):
        response = issue(client_for(eligible.pedagogy), eligible.awa_enrollment)
        assert response.status_code == 409
        assert response.data["code"] == "certificate_exists"

    @pytest.mark.parametrize("status", ["suspended", "withdrawn", "cancelled", "pending"])
    def test_enrollment_status(self, eligible, client_for, status):
        Enrollment.objects.filter(pk=eligible.awa_enrollment.pk).update(status=status)
        response = issue(client_for(eligible.pedagogy), eligible.awa_enrollment)
        assert response.status_code == 409
        assert response.data["code"] == "enrollment_not_eligible"

    @pytest.mark.parametrize("who", ["finance", "trainer"])
    def test_pedagogy_or_admin_only(self, eligible, client_for, who):
        response = issue(client_for(getattr(eligible, who)), eligible.awa_enrollment)
        assert response.status_code == 403
        assert not Certificate.objects.exists()


@pytest.mark.django_db
class TestRevoke:
    def test_revoke(self, issued, eligible, client_for):
        client = client_for(eligible.pedagogy)
        url = f"{REGISTRY}{issued.pk}/revoke/"
        assert client.post(url, {"reason": "  "}, format="json").status_code == 400
        response = client.post(url, {"reason": "Erreur sur l'identité du titulaire."}, format="json")
        assert response.status_code == 200
        assert response.data["status"] == "revoked"
        assert response.data["revoke_reason"] == "Erreur sur l'identité du titulaire."
        assert response.data["revoked_by"]["id"] == eligible.pedagogy.pk
        log = AuditLog.objects.get(action="certificate.revoke")
        assert log.reason == "Erreur sur l'identité du titulaire."
        again = client.post(url, {"reason": "Encore"}, format="json")
        assert again.status_code == 409
        assert again.data["code"] == "invalid_transition"
        assert Certificate.objects.filter(pk=issued.pk).exists()  # rien n'est supprimé

    def test_pedagogy_or_admin_only(self, issued, eligible, client_for):
        response = client_for(eligible.finance).post(
            f"{REGISTRY}{issued.pk}/revoke/", {"reason": "x"}, format="json"
        )
        assert response.status_code == 403


@pytest.mark.django_db
class TestRegistry:
    @pytest.mark.parametrize("who", ["pedagogy", "admin", "manager"])
    def test_read(self, issued, eligible, client_for, who):
        client = client_for(getattr(eligible, who))
        listing = client.get(REGISTRY)
        assert listing.status_code == 200
        assert listing.data["count"] == 1
        assert "criteria_snapshot" not in listing.data["results"][0]
        detail = client.get(f"{REGISTRY}{issued.pk}/")
        assert detail.status_code == 200
        assert detail.data["criteria_snapshot"]["all_met"] is True

    @pytest.mark.parametrize("who", ["finance", "trainer"])
    def test_denied(self, issued, eligible, client_for, who):
        assert client_for(getattr(eligible, who)).get(REGISTRY).status_code == 403

    def test_student_denied(self, issued, eligible, client_for):
        assert client_for(eligible.awa.user).get(f"{REGISTRY}{issued.pk}/").status_code == 403

    def test_filters(self, issued, eligible, client_for):
        client = client_for(eligible.pedagogy)
        assert client.get(REGISTRY, {"status": "revoked"}).data["count"] == 0
        assert client.get(REGISTRY, {"cohort": eligible.other_cohort.pk}).data["count"] == 0
        assert client.get(REGISTRY, {"search": issued.number}).data["count"] == 1


@pytest.mark.django_db
class TestPublicVerification:
    def test_valid(self, issued):
        client = APIClient()
        client.cookies["eta_access"] = "jeton-invalide"  # un cookie périmé ne bloque pas la vérification
        response = client.get(verify_url(issued.verification_code))
        assert response.status_code == 200
        assert response.data == {
            "reference": issued.number,
            "holder_name": "Awa N.",
            "course_title": "Développement web",
            "document_label": "Attestation de réussite",
            "period": {"start": "2027-01-11", "end": "2027-04-30"},
            "issued_on": timezone.localdate(issued.issued_at).isoformat(),
            "status": "valid",
            "revoked_on": None,
        }

    def test_input_is_normalized(self, issued):
        code = issued.verification_code
        spaced = f"{code[:4]}-{code[4:8]} {code[8:]}".lower()
        assert APIClient().get(verify_url(spaced)).status_code == 200

    def test_number_alone_does_not_verify(self, issued):
        assert APIClient().get(verify_url(issued.number)).status_code == 404
        assert APIClient().get(verify_url("ABCDEFGHJKMN")).status_code == 404

    def test_revoked_stays_verifiable(self, issued, eligible, client_for):
        client_for(eligible.pedagogy).post(
            f"{REGISTRY}{issued.pk}/revoke/", {"reason": "Fraude"}, format="json"
        )
        data = APIClient().get(verify_url(issued.verification_code)).data
        assert data["status"] == "revoked"
        assert data["revoked_on"] == timezone.localdate().isoformat()
        assert "Fraude" not in str(data)

    def test_throttled(self, issued):
        client = APIClient()
        for _ in range(30):
            assert client.get(verify_url("INCONNU")).status_code == 404
        assert client.get(verify_url(issued.verification_code)).status_code == 429


@pytest.mark.django_db
class TestMyCertificate:
    def test_before_and_after_issue(self, eligible, client_for):
        client = client_for(eligible.awa.user)
        before = client.get(ME)
        assert before.status_code == 200
        assert len(before.data) == 1
        item = before.data[0]
        assert (item["state"], item["certificate"]) == ("eligible", None)
        assert item["course"]["code"] == "DW"
        assert [c["code"] for c in item["criteria"]] == ["mandatory_assignments", "program"]

        issue(client_for(eligible.pedagogy), eligible.awa_enrollment)
        document = client.get(ME).json()[0]["certificate"]
        certificate = Certificate.objects.get()
        assert document["number"] == certificate.number
        assert document["verification_code"] == certificate.verification_code
        assert document["issued_on"] == timezone.localdate().isoformat()
        assert "waiver_reason" not in document and "criteria_snapshot" not in document

    def test_only_own_enrollments(self, issued, eligible, client_for):
        data = client_for(eligible.moussa.user).get(ME).data
        assert [item["enrollment"] for item in data] == [eligible.moussa_enrollment.pk]
        assert data[0]["certificate"] is None

    def test_students_only(self, world, client_for):
        assert client_for(world.pedagogy).get(ME).status_code == 403
