"""Pièces des candidatures (ADM-005) et documents des dossiers (APP-006). Données et fichiers fictifs."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.admissions.models import Lead
from apps.students import services
from apps.students.models import StudentDocument
from common.models import AuditLog

pytestmark = pytest.mark.django_db

URL = "/api/v1/documents/"


@pytest.fixture(autouse=True)
def _private_media(settings, tmp_path):
    settings.PRIVATE_MEDIA_ROOT = tmp_path


def body(content=b"%PDF-1.4\n% test\n", **extra):
    upload = SimpleUploadedFile("piece.pdf", content, content_type="application/pdf")
    return {"kind": "identity", "title": "Pièce d'identité", "file": upload, **extra}


@pytest.fixture
def lead(db):
    return Lead.objects.create(
        reference="DEM-TEST-1",
        source="application",
        first_name="Awa",
        last_name="Test",
        email="awa@exemple.sn",
    )


def test_staff_adds_shares_and_removes(client_for, staff, make_student):
    student = make_student()
    finance, learner = client_for(staff("finance")), client_for(student.user)
    created = finance.post(URL, body(student=student.pk), format="multipart")
    assert created.status_code == 201, created.data
    pk = created.data["id"]
    assert created.data["file_type"] == "PDF" and "file" not in created.data
    assert [d["id"] for d in finance.get(URL, {"student": student.pk}).data] == [pk]
    # Invisible de l'apprenant tant qu'il n'est pas partagé.
    assert learner.get("/api/v1/me/documents/").data == []
    assert learner.get(f"{URL}{pk}/download/").status_code == 404
    assert finance.patch(f"{URL}{pk}/", {"shared_with_student": True}, format="json").status_code == 200
    assert len(learner.get("/api/v1/me/documents/").data) == 1
    assert learner.get(f"{URL}{pk}/download/").status_code == 200
    # Retrait motivé : plus proposé, mais conservé.
    assert finance.post(f"{URL}{pk}/remove/", {}, format="json").status_code == 400
    assert finance.post(f"{URL}{pk}/remove/", {"reason": "Pièce illisible"}).status_code == 204
    assert finance.get(URL, {"student": student.pk}).data == []
    assert learner.get(f"{URL}{pk}/download/").status_code == 404
    assert StudentDocument.objects.get(pk=pk).removed_at is not None
    assert list(AuditLog.objects.values_list("action", flat=True).filter(action__startswith="document.")) == [
        "document.remove", "document.add",
    ]  # fmt: skip


def test_rights(client_for, staff, make_student, make_trainer):
    student, other = make_student(), make_student()
    finance = client_for(staff("finance"))
    created = finance.post(URL, body(student=student.pk, shared_with_student=True), format="multipart")
    pk = created.data["id"]
    pedagogy = client_for(staff("pedagogy"))
    assert pedagogy.get(URL, {"student": student.pk}).status_code == 200
    assert pedagogy.post(URL, body(student=student.pk), format="multipart").status_code == 403
    assert pedagogy.post(f"{URL}{pk}/remove/", {"reason": "Essai de retrait"}).status_code == 403
    for client in (client_for(make_trainer().user), client_for(other.user)):
        assert client.get(URL, {"student": student.pk}).status_code == 403
        assert client.get(f"{URL}{pk}/download/").status_code in (403, 404)


def test_file_and_owner_are_checked(client_for, staff, make_student, lead):
    student, finance = make_student(), client_for(staff("finance"))
    fake = finance.post(URL, body(content=b"MZ programme", student=student.pk), format="multipart")
    assert fake.status_code == 400 and "file" in fake.data
    assert finance.post(URL, body(), format="multipart").status_code == 400
    both = body(student=student.pk, lead=lead.pk)
    assert finance.post(URL, both, format="multipart").status_code == 400
    assert finance.get(URL).status_code == 400
    assert not StudentDocument.objects.exists()


def test_lead_documents_follow_the_student(client_for, staff, lead, make_session):
    finance = client_for(staff("finance"))
    assert finance.post(URL, body(lead=lead.pk), format="multipart").status_code == 201
    Lead.objects.filter(pk=lead.pk).update(status="accepted")
    converted = finance.post(
        f"/api/v1/admissions/leads/{lead.pk}/convert/", {"session": make_session().pk}, format="json"
    )
    assert converted.status_code in (200, 201), converted.data
    document = StudentDocument.objects.get()
    assert document.student is not None and document.student.origin_lead_id == lead.pk
    assert len(finance.get(URL, {"student": document.student_id}).data) == 1
    assert services.StudentProfile.objects.count() == 1
