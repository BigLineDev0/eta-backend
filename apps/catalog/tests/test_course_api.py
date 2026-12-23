"""Gestion interne du catalogue : droits par fonction, cycle de publication, programme, critères."""

import datetime
import io

import pytest
from PIL import Image

from apps.catalog.models import Course
from apps.cohorts.models import CohortTrainer
from common.models import AuditLog

pytestmark = pytest.mark.django_db

URL = "/api/v1/catalog/courses/"
NEW = {
    "slug": "reseaux",
    "code": "rs",
    "title": "Réseaux",
    "category": "formation-professionnelle",
    "delivery_modes": ["presentiel"],
}


@pytest.mark.parametrize(
    ("functions", "list_status", "create_status"),
    [
        ((), 403, 403),
        (("pedagogy",), 200, 201),
        (("admin",), 200, 201),
        (("finance",), 200, 403),
        (("finance", "pedagogy"), 200, 201),
    ],
)
def test_staff_access(client_for, staff, functions, list_status, create_status):
    client = client_for(staff(*functions))
    assert client.get(URL).status_code == list_status
    assert client.post(URL, NEW, format="json").status_code == create_status


def test_each_text_list_is_stored_and_returned_separately(client_for, staff):
    """Régression : les cinq listes partageaient un même champ, seule `outcomes` était rendue (faussée)."""
    lists = {
        "objectives": ["objectif 1", "objectif 2"],
        "skills": ["compétence"],
        "audience": ["public"],
        "prerequisites": ["prérequis"],
        "outcomes": ["débouché"],
    }
    client = client_for(staff("pedagogy"))
    created = client.post(URL, NEW, format="json").json()
    saved = client.patch(f"{URL}{created['id']}/", lists, format="json")
    assert saved.status_code == 200
    detail = client.get(f"{URL}{created['id']}/").json()
    course = Course.objects.get(pk=created["id"])
    for name, value in lists.items():
        assert saved.json()[name] == detail[name] == getattr(course, name) == value


def test_students_have_no_access(client_for, make_user):
    assert client_for(make_user(kind="student")).get(URL).status_code == 403


def test_trainer_sees_only_courses_of_assigned_cohorts(
    client_for, make_course, make_session, make_trainer, make_cohort
):
    trainer = make_trainer()
    mine, other = make_course(), make_course()
    make_cohort(session=make_session(course=mine), trainer=trainer)
    client = client_for(trainer.user)
    assert [c["id"] for c in client.get(URL).json()["results"]] == [mine.pk]
    assert client.get(f"{URL}{other.pk}/").status_code == 404
    assert client.patch(f"{URL}{mine.pk}/", {"title": "X"}, format="json").status_code == 403


def test_trainer_loses_access_when_assignment_ends(client_for, make_trainer, make_cohort):
    trainer = make_trainer()
    cohort = make_cohort(trainer=trainer)
    CohortTrainer.objects.filter(cohort=cohort).update(
        start_date=datetime.date(2020, 1, 1), end_date=datetime.date(2020, 6, 30)
    )
    assert client_for(trainer.user).get(URL).json()["count"] == 0


class TestCreateAndUpdate:
    def test_new_course_is_draft_with_criteria(self, client_for, staff):
        response = client_for(staff("pedagogy")).post(URL, NEW, format="json")
        assert response.status_code == 201, response.json()
        body = response.json()
        assert body["publication_status"] == "draft"
        assert body["code"] == "RS"
        course = Course.objects.get(pk=body["id"])
        assert course.certification_criteria.min_attendance_rate is None

    def test_both_reference_fees_or_none(self, client_for, staff):
        response = client_for(staff("pedagogy")).post(
            URL, {**NEW, "reference_registration_fee": "10000"}, format="json"
        )
        assert response.status_code == 400

    def test_unknown_delivery_mode(self, client_for, staff):
        response = client_for(staff("pedagogy")).post(
            URL, {**NEW, "delivery_modes": ["distanciel"]}, format="json"
        )
        assert response.status_code == 400
        assert "delivery_modes" in response.json()

    def test_reference_price_change_is_audited(self, client_for, staff, make_course):
        course = make_course()
        response = client_for(staff("admin")).patch(
            f"{URL}{course.pk}/",
            {"reference_registration_fee": "12000", "reference_monthly_fee": "8000"},
            format="json",
        )
        assert response.status_code == 200
        entry = AuditLog.objects.get(action="course.pricing.change")
        assert entry.before == {"reference_registration_fee": "10000", "reference_monthly_fee": "7500"}
        assert entry.after == {"reference_registration_fee": "12000", "reference_monthly_fee": "8000"}

    def test_archived_course_is_frozen(self, client_for, staff, make_course):
        course = make_course(status="archived")
        response = client_for(staff("pedagogy")).patch(f"{URL}{course.pk}/", {"title": "X"}, format="json")
        assert response.status_code == 409


class TestPublication:
    def test_pedagogy_and_admin_publish(self, client_for, staff, make_course):
        course = make_course(status="draft")
        assert client_for(staff("finance")).post(f"{URL}{course.pk}/publish/").status_code == 403
        other = make_course(status="draft", slug="autre", code="au")
        assert client_for(staff("admin")).post(f"{URL}{other.pk}/publish/").status_code == 200
        response = client_for(staff("pedagogy")).post(f"{URL}{course.pk}/publish/")
        assert response.status_code == 200
        assert response.json()["publication_status"] == "published"
        assert response.json()["published_at"]
        assert AuditLog.objects.filter(action="course.publish", target_id=course.pk).exists()

    def test_short_sheet_can_be_published_without_program(self, client_for, staff, make_course):
        # Décision du 21/12/2026 : fiche courte de la brochure, programme ajouté ensuite.
        course = make_course(status="draft", modules=0)
        assert client_for(staff("pedagogy")).post(f"{URL}{course.pk}/publish/").status_code == 200

    def test_publishing_requires_summary_format_and_duration(self, client_for, staff, make_course):
        course = make_course(status="draft", format="", duration_label="")
        response = client_for(staff("pedagogy")).post(f"{URL}{course.pk}/publish/")
        assert response.status_code == 400
        assert "format et la durée" in response.json()["detail"]

    def test_invalid_transition(self, client_for, staff, make_course):
        course = make_course(status="draft")
        response = client_for(staff("pedagogy")).post(f"{URL}{course.pk}/suspend/")
        assert response.status_code == 409
        assert response.json()["code"] == "invalid_transition"

    def test_full_cycle(self, client_for, staff, make_course):
        course = make_course(status="draft")
        ped = client_for(staff("pedagogy"))
        for step, expected in (("submit", "in_review"), ("publish", "published"), ("suspend", "suspended"),
                               ("publish", "published"), ("archive", "archived")):  # fmt: skip
            assert (
                ped.post(f"{URL}{course.pk}/{step}/", {"reason": "test"}).json()["publication_status"]
                == expected
            )


class TestDeletion:
    def test_draft_without_sessions_can_be_deleted(self, client_for, staff, make_course):
        course = make_course(status="draft")
        assert client_for(staff("pedagogy")).delete(f"{URL}{course.pk}/").status_code == 204
        assert not Course.objects.filter(pk=course.pk).exists()

    def test_published_course_cannot_be_deleted(self, client_for, staff, make_course):
        course = make_course(status="published")
        assert client_for(staff("pedagogy")).delete(f"{URL}{course.pk}/").status_code == 409

    def test_draft_with_session_cannot_be_deleted(self, client_for, staff, make_course, make_session):
        course = make_course(status="draft")
        make_session(course=course, status="draft")
        response = client_for(staff("pedagogy")).delete(f"{URL}{course.pk}/")
        assert response.status_code == 409
        assert response.json()["code"] == "has_sessions"


class TestArchivedDeletion:
    """Décision du 23/12/2026 : une formation archivée sans historique peut être supprimée."""

    def test_archived_without_history_is_deleted_and_audited(self, client_for, staff, make_course):
        from common.models import AuditLog

        course = make_course(status="archived", code="ZZ", title="Ancienne formation")
        assert client_for(staff("pedagogy")).delete(f"{URL}{course.pk}/").status_code == 204
        assert not Course.objects.filter(pk=course.pk).exists()
        entry = AuditLog.objects.get(action="course.delete")
        assert entry.before["title"] == "Ancienne formation" and entry.before["status"] == "archived"

    def test_archived_with_session_is_kept(self, client_for, staff, make_course, make_session):
        course = make_course(status="archived")
        make_session(course=course, status="archived")
        response = client_for(staff("pedagogy")).delete(f"{URL}{course.pk}/")
        assert response.status_code == 409
        assert response.json()["code"] == "has_sessions"
        assert Course.objects.filter(pk=course.pk).exists()

    def test_archived_with_lead_is_kept(self, client_for, staff, make_course):
        from apps.admissions.models import Lead

        course = make_course(status="archived")
        Lead.objects.create(
            reference="DEM-ARCH",
            source="application",
            first_name="Binta",
            email="b@exemple.sn",
            course=course,
        )
        response = client_for(staff("pedagogy")).delete(f"{URL}{course.pk}/")
        assert response.status_code == 409
        assert response.json()["code"] == "has_history"
        assert "demandes d'inscription" in response.json()["detail"]

    def test_suspended_course_cannot_be_deleted(self, client_for, staff, make_course):
        course = make_course(status="suspended")
        assert client_for(staff("pedagogy")).delete(f"{URL}{course.pk}/").status_code == 409

    def test_finance_cannot_delete(self, client_for, staff, make_course):
        course = make_course(status="archived")
        assert client_for(staff("finance")).delete(f"{URL}{course.pk}/").status_code == 403


class TestProgram:
    def test_add_reorder_delete(self, client_for, staff, make_course):
        course = make_course(modules=2)
        client = client_for(staff("pedagogy"))
        modules_url = f"{URL}{course.pk}/modules/"
        added = client.post(modules_url, {"title": "Projet final", "topics": ["Cadrage"]}, format="json")
        assert added.status_code == 201
        assert added.json()["order"] == 3

        ids = [m["id"] for m in client.get(modules_url).json()]
        response = client.post(f"{modules_url}reorder/", {"modules": list(reversed(ids))}, format="json")
        assert [m["title"] for m in response.json()] == ["Projet final", "Module 2", "Module 1"]

        assert client.delete(f"{modules_url}{ids[0]}/").status_code == 204
        assert course.modules.count() == 2

    def test_reorder_must_list_every_module(self, client_for, staff, make_course):
        course = make_course(modules=2)
        client = client_for(staff("pedagogy"))
        first = course.modules.first().pk
        response = client.post(f"{URL}{course.pk}/modules/reorder/", {"modules": [first]}, format="json")
        assert response.status_code == 400

    def test_started_module_cannot_be_deleted(self, client_for, staff, make_cohort):
        cohort = make_cohort()
        progress = cohort.module_progress.first()
        progress.status = "in_progress"
        progress.save()
        course = cohort.session.course
        response = client_for(staff("pedagogy")).delete(f"{URL}{course.pk}/modules/{progress.module_id}/")
        assert response.status_code == 409

    def test_finance_cannot_edit_program(self, client_for, staff, make_course):
        course = make_course()
        response = client_for(staff("finance")).post(
            f"{URL}{course.pk}/modules/", {"title": "X"}, format="json"
        )
        assert response.status_code == 403


class TestCertificationCriteria:
    def test_read_by_staff_write_by_pedagogy_only(self, client_for, staff, make_course):
        course = make_course()
        url = f"{URL}{course.pk}/certification-criteria/"
        payload = {
            "min_attendance_rate": "0.80",
            "require_mandatory_assignments": True,
            "min_average": None,
            "require_program_completion": True,
            "document_label": "Attestation de formation",
        }
        assert client_for(staff("finance")).get(url).status_code == 200
        assert client_for(staff("finance")).put(url, payload, format="json").status_code == 403
        response = client_for(staff("pedagogy")).put(url, payload, format="json")
        assert response.status_code == 200
        assert response.json()["min_attendance_rate"] == "0.80"
        assert AuditLog.objects.filter(action="course.certification_criteria.change").exists()

    def test_document_label_cannot_say_diploma(self, client_for, staff, make_course):
        course = make_course()
        response = client_for(staff("pedagogy")).put(
            f"{URL}{course.pk}/certification-criteria/",
            {"document_label": "Diplôme de développeur", "require_mandatory_assignments": True,
             "require_program_completion": True},
            format="json",
        )  # fmt: skip
        assert response.status_code == 400


# --- Duplication (FOR-009) et visuel ---


def test_duplicate_course_copies_sheet_program_and_criteria(client_for, staff, make_course):
    course = make_course(modules=3)
    course.certification_criteria.min_average = 12
    course.certification_criteria.save()
    client = client_for(staff("pedagogy"))
    response = client.post(f"{URL}{course.pk}/duplicate/", {"title": "Copie du soir", "code": "cps"})
    assert response.status_code == 201, response.json()
    body = response.json()
    assert (body["code"], body["slug"], body["publication_status"]) == ("CPS", "copie-du-soir", "draft")
    copy = Course.objects.get(pk=body["id"])
    assert list(copy.modules.values_list("title", flat=True)) == list(
        course.modules.values_list("title", flat=True)
    )
    assert course.modules.count() == 3 and copy.certification_criteria.min_average == 12
    assert copy.sessions.count() == 0
    assert AuditLog.objects.filter(action="course.duplicate", target_id=copy.pk).exists()
    # Même intitulé : l'adresse publique reste unique ; même code : refusé.
    again = client.post(f"{URL}{course.pk}/duplicate/", {"title": "Copie du soir", "code": "cpt"})
    assert again.json()["slug"] == "copie-du-soir-2"
    refused = client.post(f"{URL}{course.pk}/duplicate/", {"title": "Autre", "code": "cps"})
    assert refused.status_code == 400 and "code" in refused.json()


def test_duplicate_requires_catalog_edit(client_for, staff, make_course):
    url = f"{URL}{make_course().pk}/duplicate/"
    assert client_for(staff("finance")).post(url, {"title": "X", "code": "xx"}).status_code == 403


def _image(fmt):
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), "#003088").save(buffer, fmt)
    buffer.seek(0)
    buffer.name = f"visuel.{fmt.lower()}"
    return buffer


def test_course_image_upload_and_removal(client_for, staff, make_course):
    course, client = make_course(), client_for(staff("pedagogy"))
    url = f"{URL}{course.pk}/"
    assert client.patch(url, {"image": _image("GIF")}, format="multipart").status_code == 400
    response = client.patch(url, {"image": _image("PNG")}, format="multipart")
    assert response.status_code == 200, response.json()
    assert response.json()["image"].endswith(".png")
    assert client.patch(url, {"image": None}, format="json").json()["image"] is None


CATEGORIES = "/api/v1/catalog/categories/"


class TestCategoryAdmin:
    def test_admin_edits_filiere_texts_and_it_is_logged(self, client_for, staff):
        admin = staff("admin")
        url = f"{CATEGORIES}formation-professionnelle/"
        data = {
            "objective": "Former des développeurs.",
            "audience": ["Débutants motivés"],
            "paths": [{"title": "Devenir développeur web", "steps": ["Initiation", "Frontend"]}],
        }
        response = client_for(admin).patch(url, data, format="json")
        assert response.status_code == 200
        assert response.json()["paths"][0]["steps"] == ["Initiation", "Frontend"]
        log = AuditLog.objects.get(action="catalog.category.update")
        assert log.after["objective"] == "Former des développeurs."

    def test_only_the_admin_edits_filieres(self, client_for, staff):
        manager = staff("finance", "pedagogy")
        url = f"{CATEGORIES}formation-professionnelle/"
        assert client_for(manager).get(url).status_code == 200
        assert client_for(manager).patch(url, {"objective": "x"}, format="json").status_code == 403

    def test_path_needs_steps(self, client_for, staff):
        url = f"{CATEGORIES}formation-professionnelle/"
        response = client_for(staff("admin")).patch(
            url, {"paths": [{"title": "Vide", "steps": []}]}, format="json"
        )
        assert response.status_code == 400

    def test_brochure_code_is_accepted(self, client_for, staff, make_course):
        course = make_course()
        response = client_for(staff("admin")).patch(
            f"{URL}{course.pk}/", {"code": "eta-web-i01", "format": "initiation", "hours": 48}, format="json"
        )
        assert response.status_code == 200
        assert (response.json()["code"], response.json()["hours"]) == ("ETA-WEB-I01", 48)
