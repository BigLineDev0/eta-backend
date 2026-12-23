import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.cohorts.models import CohortModule
from apps.learning import services
from apps.learning.models import Resource
from common.models import AuditLog

pytestmark = pytest.mark.django_db


def submit_url(assignment):
    return f"/api/v1/me/assignments/{assignment.pk}/submission/"


class TestMyAssignments:
    def test_lists_published_assignments_of_my_cohort(self, client_for, world, make_assignment):
        visible = make_assignment()
        make_assignment(publish=False, title="Brouillon")
        make_assignment(cohort=world.other_cohort, title="Autre promotion")
        response = client_for(world.awa.user).get("/api/v1/me/assignments/")
        assert response.status_code == 200
        assert [row["assignment"]["id"] for row in response.data] == [visible.pk]
        row = response.data[0]
        assert row["work_status"] == "todo" and row["can_submit"] is True
        assert row["submission"] is None and row["grade"] is None
        assert "author" not in row["assignment"]

    def test_submit_link_then_replace(self, client_for, world, make_assignment):
        assignment = make_assignment()
        client = client_for(world.awa.user)
        first = client.post(submit_url(assignment), {"link": "https://github.com/exemple/v1"}, format="json")
        assert first.status_code == 201, first.data
        assert first.data["work_status"] == "submitted"
        assert first.data["submission"]["is_late"] is False
        second = client.post(
            submit_url(assignment),
            {"link": "https://github.com/exemple/v2", "comment": "Corrigé"},
            format="json",
        )
        assert second.status_code == 200
        assert second.data["submission"]["link"] == "https://github.com/exemple/v2"
        log = AuditLog.objects.get(action="submission.replace")
        assert log.before["link"] == "https://github.com/exemple/v1"

    def test_submit_file(self, client_for, world, make_assignment, pdf):
        assignment = make_assignment(submission_mode="file")
        client = client_for(world.awa.user)
        missing = client.post(submit_url(assignment), {"link": "https://exemple.sn"}, format="multipart")
        assert missing.status_code == 400
        response = client.post(submit_url(assignment), {"file": pdf("rendu.pdf")}, format="multipart")
        assert response.status_code == 201, response.data
        assert response.data["submission"]["has_file"] is True
        submission_id = response.data["submission"]["id"]
        for reader in (client, client_for(world.trainer)):
            download = reader.get(f"/api/v1/submissions/{submission_id}/file/")
            assert download.status_code == 200
            assert b"".join(download.streaming_content).startswith(b"%PDF-")
        assert (
            client_for(world.moussa.user).get(f"/api/v1/submissions/{submission_id}/file/").status_code == 404
        )
        assert (
            client_for(world.other_trainer).get(f"/api/v1/submissions/{submission_id}/file/").status_code
            == 404
        )

    def test_mode_link_refuses_file(self, client_for, world, make_assignment, pdf):
        assignment = make_assignment(submission_mode="link")
        response = client_for(world.awa.user).post(
            submit_url(assignment), {"file": pdf()}, format="multipart"
        )
        assert response.status_code == 400

    def test_rejects_disguised_file(self, client_for, world, make_assignment):
        assignment = make_assignment(submission_mode="file")
        fake = SimpleUploadedFile("rendu.pdf", b"<html>pas un pdf</html>", content_type="application/pdf")
        response = client_for(world.awa.user).post(submit_url(assignment), {"file": fake}, format="multipart")
        assert response.status_code == 400

    def test_late_submission_is_marked(self, client_for, world, make_assignment):
        assignment = make_assignment(due_in_days=-1)
        client = client_for(world.awa.user)
        assert (
            client.get("/api/v1/me/assignments/", {"status": "missing"}).data[0]["work_status"] == "missing"
        )
        response = client.post(submit_url(assignment), {"link": "https://exemple.sn/r"}, format="json")
        assert response.status_code == 201 and response.data["submission"]["is_late"] is True

    def test_closed_draft_and_in_session_refuse_submissions(self, client_for, world, make_assignment):
        client = client_for(world.awa.user)
        closed = services.close_assignment(actor=world.trainer, assignment=make_assignment())
        response = client.post(submit_url(closed), {"link": "https://exemple.sn"}, format="json")
        assert response.status_code == 409 and response.data["code"] == "assignment_closed"
        draft = make_assignment(publish=False)
        assert (
            client.post(submit_url(draft), {"link": "https://exemple.sn"}, format="json").status_code == 404
        )
        in_session = make_assignment(submission_mode="none")
        response = client.post(submit_url(in_session), {"link": "https://exemple.sn"}, format="json")
        assert response.status_code == 409 and response.data["code"] == "no_submission_expected"

    def test_graded_submission_cannot_be_replaced(self, client_for, world, submitted):
        assignment, submission = submitted()
        services.grade_submission(actor=world.trainer, submission=submission, score=10)
        client = client_for(world.awa.user)
        row = client.get("/api/v1/me/assignments/").data[0]
        assert row["can_submit"] is False
        assert row["grade"] is None  # note non publiée : invisible pour l'apprenant
        assert row["work_status"] == "submitted"
        response = client.post(submit_url(assignment), {"link": "https://exemple.sn/v3"}, format="json")
        assert response.status_code == 409 and response.data["code"] == "submission_graded"

    def test_suspended_can_submit_withdrawn_cannot(self, client_for, world, make_assignment):
        assignment = make_assignment()
        world.awa_enrollment.status = "suspended"
        world.awa_enrollment.save()
        ok = client_for(world.awa.user).post(
            submit_url(assignment), {"link": "https://exemple.sn"}, format="json"
        )
        assert ok.status_code == 201
        world.moussa_enrollment.status = "withdrawn"
        world.moussa_enrollment.save()
        refused = client_for(world.moussa.user).post(
            submit_url(assignment), {"link": "https://exemple.sn"}, format="json"
        )
        assert refused.status_code == 409 and refused.data["code"] == "enrollment_not_active"

    def test_other_cohort_assignment_is_not_found(self, client_for, world, make_assignment):
        foreign = make_assignment(cohort=world.other_cohort)
        response = client_for(world.awa.user).post(
            submit_url(foreign), {"link": "https://exemple.sn"}, format="json"
        )
        assert response.status_code == 404

    def test_reserved_to_students(self, client_for, world):
        assert client_for(world.trainer).get("/api/v1/me/assignments/").status_code == 403
        assert client_for(world.pedagogy).get("/api/v1/me/grades/").status_code == 403


class TestMyGrades:
    def test_only_published_grades_with_average(self, client_for, world, submitted, make_assignment):
        assignment, submission = submitted(max_score=10, rubric=[{"label": "Clarté"}])
        services.grade_submission(
            actor=world.trainer,
            submission=submission,
            score=7,
            feedback="Bon travail.",
            rubric_levels=[{"criterion": "Clarté", "level": "acquired"}],
            publish=True,
        )
        other, other_sub = submitted(title="Quiz")
        services.grade_submission(actor=world.trainer, submission=other_sub, score=18)  # non publiée
        response = client_for(world.awa.user).get("/api/v1/me/grades/")
        assert response.status_code == 200
        [entry] = response.data
        assert entry["enrollment"] == world.awa_enrollment.pk
        assert entry["average"] == "14.00"
        [line] = entry["grades"]
        assert line["score"] == "7.00" and line["score_on_20"] == "14.00"
        assert line["rubric_levels"] == [{"criterion": "Clarté", "level": "acquired", "comment": ""}]
        assert "graded_by" not in line

    def test_no_grade_means_null_average(self, client_for, world):
        [entry] = client_for(world.moussa.user).get("/api/v1/me/grades/").data
        assert entry["average"] is None and entry["grades"] == []


class TestMyProgram:
    def test_modules_resources_and_progress(self, client_for, world, submitted, make_assignment):
        first, second = world.modules
        CohortModule.objects.filter(cohort=world.cohort, module=first).update(status="done")
        Resource.objects.create(
            cohort=world.cohort,
            module=first,
            title="Support M1",
            kind="link",
            url="https://exemple.sn/1",
            is_published=True,
        )
        Resource.objects.create(
            cohort=world.cohort, module=first, title="Brouillon", kind="link", url="https://exemple.sn/x"
        )
        Resource.objects.create(
            course=world.course,
            title="Charte de l'apprenant",
            kind="link",
            url="https://exemple.sn/c",
            is_published=True,
        )
        Resource.objects.create(
            cohort=world.other_cohort,
            module=first,
            title="Autre",
            kind="link",
            url="https://exemple.sn/o",
            is_published=True,
        )
        submitted()
        make_assignment(title="Deuxième")
        response = client_for(world.awa.user).get("/api/v1/me/program/")
        assert response.status_code == 200
        [program] = response.data
        assert program["cohort"]["id"] == world.cohort.pk
        assert program["progress"] == {
            "modules_done": 1,
            "modules_total": 2,
            "lessons_done": 0,
            "lessons_total": 2,
            "assignments_done": 1,
            "assignments_published": 2,
        }
        modules = {m["id"]: m for m in program["modules"]}
        assert modules[first.pk]["status"] == "done"
        assert [r["title"] for r in modules[first.pk]["resources"]] == ["Support M1"]
        assert modules[second.pk]["resources"] == []
        assert [r["title"] for r in program["other_resources"]] == ["Charte de l'apprenant"]
