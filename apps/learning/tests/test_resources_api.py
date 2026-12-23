import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.learning.models import Resource

pytestmark = pytest.mark.django_db

URL = "/api/v1/resources/"


def post_file(client, data):
    return client.post(URL, data, format="multipart")


class TestCreate:
    def test_trainer_publishes_a_file_for_his_cohort(self, client_for, world, pdf):
        response = post_file(
            client_for(world.trainer),
            {
                "cohort": world.cohort.pk,
                "module": world.modules[0].pk,
                "title": "Support de cours",
                "kind": "document",
                "file": pdf(),
                "is_published": True,
            },
        )
        assert response.status_code == 201, response.data
        data = response.data
        assert data["has_file"] is True
        assert data["file_type"] == "PDF"
        assert data["file_size"] > 0
        assert data["is_published"] is True and data["published_at"]
        assert data["author"]["id"] == world.trainer.pk
        assert "file" not in data  # aucune adresse directe vers le fichier privé

    def test_link_resource(self, client_for, world):
        response = client_for(world.trainer).post(
            URL,
            {"cohort": world.cohort.pk, "title": "Vidéo", "kind": "video", "url": "https://exemple.sn/video"},
            format="json",
        )
        assert response.status_code == 201
        assert response.data["url"] == "https://exemple.sn/video"
        assert response.data["is_published"] is False

    def test_file_xor_url(self, client_for, world, pdf):
        client = client_for(world.trainer)
        neither = client.post(
            URL, {"cohort": world.cohort.pk, "title": "X", "kind": "document"}, format="json"
        )
        assert neither.status_code == 400 and "file" in neither.data
        both = post_file(
            client,
            {
                "cohort": world.cohort.pk,
                "title": "X",
                "kind": "document",
                "file": pdf(),
                "url": "https://exemple.sn",
            },
        )
        assert both.status_code == 400

    def test_link_kind_needs_url(self, client_for, world, pdf):
        response = post_file(
            client_for(world.trainer),
            {"cohort": world.cohort.pk, "title": "X", "kind": "link", "file": pdf()},
        )
        assert response.status_code == 400 and "url" in response.data

    def test_rejects_fake_or_unknown_file(self, client_for, world):
        client = client_for(world.trainer)
        fake = SimpleUploadedFile("support.pdf", b"MZ\x90\x00 executable", content_type="application/pdf")
        response = post_file(
            client, {"cohort": world.cohort.pk, "title": "X", "kind": "document", "file": fake}
        )
        assert response.status_code == 400 and "file" in response.data
        exe = SimpleUploadedFile("outil.exe", b"MZ\x90\x00", content_type="application/octet-stream")
        response = post_file(
            client, {"cohort": world.cohort.pk, "title": "X", "kind": "document", "file": exe}
        )
        assert response.status_code == 400

    def test_rejects_file_above_limit(self, client_for, world):
        from common.models import AcademySettings

        settings = AcademySettings.load()
        settings.max_upload_mb = 1
        settings.save()
        big = SimpleUploadedFile("notes.txt", b"a" * (1024 * 1024 + 1), content_type="text/plain")
        response = post_file(
            client_for(world.trainer),
            {"cohort": world.cohort.pk, "title": "X", "kind": "document", "file": big},
        )
        assert response.status_code == 400
        assert "volumineux" in str(response.data["file"])

    def test_office_and_text_files_are_accepted(self, client_for, world):
        client = client_for(world.trainer)
        docx = SimpleUploadedFile("tp.docx", b"PK\x03\x04 contenu", content_type="application/octet-stream")
        txt = SimpleUploadedFile("consignes.txt", "Énoncé de l'exercice".encode(), content_type="text/plain")
        for upload in (docx, txt):
            response = post_file(
                client, {"cohort": world.cohort.pk, "title": upload.name, "kind": "exercise", "file": upload}
            )
            assert response.status_code == 201, response.data

    def test_trainer_cannot_publish_outside_his_cohorts(self, client_for, world):
        response = client_for(world.trainer).post(
            URL,
            {"cohort": world.other_cohort.pk, "title": "X", "kind": "link", "url": "https://exemple.sn"},
            format="json",
        )
        assert response.status_code == 400
        assert response.data["cohort"] == ["Session inconnue ou hors de votre périmètre."]

    def test_course_resource_is_reserved_to_pedagogy(self, client_for, world):
        body = {"course": world.course.pk, "title": "Charte", "kind": "link", "url": "https://exemple.sn"}
        assert client_for(world.trainer).post(URL, body, format="json").status_code == 400
        response = client_for(world.pedagogy).post(URL, body, format="json")
        assert response.status_code == 201
        assert response.data["course"]["id"] == world.course.pk and response.data["cohort"] is None

    def test_module_and_seance_must_match(self, client_for, world, make_course, make_seance):
        foreign_module = make_course().modules.first()
        client = client_for(world.trainer)
        body = {"cohort": world.cohort.pk, "title": "X", "kind": "link", "url": "https://exemple.sn"}
        assert client.post(URL, {**body, "module": foreign_module.pk}, format="json").status_code == 400
        other_seance = make_seance(cohort=world.other_cohort)
        assert client.post(URL, {**body, "seance": other_seance.pk}, format="json").status_code == 400
        seance = make_seance(cohort=world.cohort)
        assert client.post(URL, {**body, "seance": seance.pk}, format="json").status_code == 201

    def test_closed_cohort_receives_no_content(self, client_for, world):
        world.cohort.status = "closed"
        world.cohort.save()
        response = client_for(world.trainer).post(
            URL,
            {"cohort": world.cohort.pk, "title": "X", "kind": "link", "url": "https://exemple.sn"},
            format="json",
        )
        assert response.status_code == 409 and response.data["code"] == "cohort_closed"

    @pytest.mark.parametrize("who", ["finance"])
    def test_other_functions_cannot_publish(self, client_for, world, who):
        body = {"cohort": world.cohort.pk, "title": "X", "kind": "link", "url": "https://exemple.sn"}
        assert client_for(getattr(world, who)).post(URL, body, format="json").status_code == 403

    def test_student_cannot_publish(self, client_for, world):
        body = {"cohort": world.cohort.pk, "title": "X", "kind": "link", "url": "https://exemple.sn"}
        assert client_for(world.awa.user).post(URL, body, format="json").status_code == 403


@pytest.fixture
def resources(world):
    own = Resource.objects.create(
        cohort=world.cohort, title="Support A", kind="link", url="https://exemple.sn/a", is_published=True
    )
    other = Resource.objects.create(
        cohort=world.other_cohort,
        title="Support B",
        kind="link",
        url="https://exemple.sn/b",
        is_published=True,
    )
    common = Resource.objects.create(
        course=world.course, title="Commun", kind="link", url="https://exemple.sn/c", is_published=True
    )
    return own, other, common


class TestScope:
    def test_trainer_sees_his_cohorts_and_course_resources(self, client_for, world, resources):
        own, other, common = resources
        titles = {r["title"] for r in client_for(world.trainer).get(URL).data["results"]}
        assert titles == {"Support A", "Commun"}
        assert client_for(world.trainer).get(f"{URL}{other.pk}/").status_code == 404

    def test_pedagogy_and_admin_see_all(self, client_for, world, resources):
        for user in (world.pedagogy, world.admin):
            assert client_for(user).get(URL).data["count"] == 3

    @pytest.mark.parametrize("who", ["finance"])
    def test_finance_alone_has_no_access(self, client_for, world, resources, who):
        assert client_for(getattr(world, who)).get(URL).status_code == 403

    def test_filters(self, client_for, world, resources):
        client = client_for(world.pedagogy)
        assert client.get(URL, {"cohort": world.cohort.pk}).data["count"] == 1
        assert client.get(URL, {"course": world.course.pk}).data["count"] == 1
        assert client.get(URL, {"search": "Commun"}).data["count"] == 1


class TestUpdate:
    def test_unpublish_and_replace_file(self, client_for, world, resources, pdf):
        own, _, _ = resources
        client = client_for(world.trainer)
        response = client.patch(f"{URL}{own.pk}/", {"is_published": False}, format="json")
        assert response.status_code == 200
        assert response.data["is_published"] is False and response.data["published_at"] is None
        response = client.patch(
            f"{URL}{own.pk}/", {"file": pdf("v2.pdf"), "kind": "document"}, format="multipart"
        )
        assert response.status_code == 200, response.data
        assert response.data["has_file"] is True and response.data["url"] == ""

    def test_trainer_cannot_edit_course_resource(self, client_for, world, resources):
        _, _, common = resources
        assert (
            client_for(world.trainer).patch(f"{URL}{common.pk}/", {"title": "Y"}, format="json").status_code
            == 403
        )
        assert (
            client_for(world.pedagogy).patch(f"{URL}{common.pk}/", {"title": "Y"}, format="json").status_code
            == 200
        )

    def test_cannot_remove_both_file_and_link(self, client_for, world, resources):
        own, _, _ = resources
        response = client_for(world.trainer).patch(f"{URL}{own.pk}/", {"url": ""}, format="json")
        assert response.status_code == 400


class TestDownload:
    @pytest.fixture
    def file_resource(self, client_for, world, pdf):
        response = post_file(
            client_for(world.trainer),
            {
                "cohort": world.cohort.pk,
                "title": "Support",
                "kind": "document",
                "file": pdf(),
                "is_published": True,
            },
        )
        return Resource.objects.get(pk=response.data["id"])

    def test_enrolled_student_downloads_published_file(self, client_for, world, file_resource):
        response = client_for(world.awa.user).get(f"{URL}{file_resource.pk}/download/")
        assert response.status_code == 200
        assert b"".join(response.streaming_content).startswith(b"%PDF-")
        assert "attachment" in response["Content-Disposition"]

    def test_unpublished_file_is_hidden_from_students(self, client_for, world, file_resource):
        file_resource.is_published = False
        file_resource.save()
        assert client_for(world.awa.user).get(f"{URL}{file_resource.pk}/download/").status_code == 404
        response = client_for(world.trainer).get(f"{URL}{file_resource.pk}/download/")
        assert response.status_code == 200
        response.close()

    def test_other_cohort_student_and_trainer_get_404(
        self, client_for, world, file_resource, make_student, make_enrollment
    ):
        outsider = make_student()
        make_enrollment(student=outsider, cohort=world.other_cohort, status="confirmed")
        assert client_for(outsider.user).get(f"{URL}{file_resource.pk}/download/").status_code == 404
        assert client_for(world.other_trainer).get(f"{URL}{file_resource.pk}/download/").status_code == 404

    def test_cancelled_enrollment_loses_access(self, client_for, world, file_resource):
        world.awa_enrollment.status = "cancelled"
        world.awa_enrollment.save()
        assert client_for(world.awa.user).get(f"{URL}{file_resource.pk}/download/").status_code == 404

    def test_link_resource_has_no_file(self, client_for, world, resources):
        own, _, _ = resources
        assert client_for(world.trainer).get(f"{URL}{own.pk}/download/").status_code == 404

    def test_anonymous_is_refused(self, api_client, file_resource):
        assert api_client.get(f"{URL}{file_resource.pk}/download/").status_code in (401, 403)
