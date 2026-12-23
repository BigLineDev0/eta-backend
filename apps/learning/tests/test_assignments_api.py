import datetime

import pytest
from django.utils import timezone

from apps.learning.models import GradeChange, Submission
from common.models import AuditLog

pytestmark = pytest.mark.django_db

URL = "/api/v1/assignments/"
SUB = "/api/v1/submissions/"
RUBRIC = [{"label": "Structure et sémantique", "points": 8}, {"label": "Accessibilité"}]


def future(days=7):
    return (timezone.now() + datetime.timedelta(days=days)).isoformat()


class TestLifecycle:
    def test_trainer_creates_draft_then_publishes_and_closes(self, client_for, world):
        client = client_for(world.trainer)
        response = client.post(
            URL,
            {
                "cohort": world.cohort.pk,
                "module": world.modules[1].pk,
                "title": "Site vitrine",
                "kind": "project",
                "due_at": future(),
                "rubric": RUBRIC,
                "is_mandatory": True,
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        data = response.data
        assert data["status"] == "draft"
        assert data["max_score"] == "20.00"
        assert data["submission_mode"] == "link_or_file"
        assert data["rubric"] == [
            {"label": "Structure et sémantique", "points": "8.00"},
            {"label": "Accessibilité", "points": None},
        ]
        pk = data["id"]
        published = client.post(f"{URL}{pk}/publish/")
        assert published.status_code == 200 and published.data["status"] == "published"
        assert client.post(f"{URL}{pk}/publish/").data["code"] == "invalid_transition"
        closed = client.post(f"{URL}{pk}/close/")
        assert closed.status_code == 200 and closed.data["status"] == "closed" and closed.data["closed_at"]
        edit = client.patch(f"{URL}{pk}/", {"title": "Autre"}, format="json")
        assert edit.status_code == 409

    def test_validation(self, client_for, world, make_course):
        client = client_for(world.trainer)
        base = {"cohort": world.cohort.pk, "title": "X", "kind": "quiz", "due_at": future()}
        bad_rubric = client.post(URL, {**base, "rubric": [{"label": "A"}, {"label": "A"}]}, format="json")
        assert bad_rubric.status_code == 400 and "rubric" in bad_rubric.data
        assert client.post(URL, {**base, "max_score": 0}, format="json").status_code == 400
        foreign = make_course().modules.first()
        assert client.post(URL, {**base, "module": foreign.pk}, format="json").status_code == 400
        assert client.post(URL, {**base, "kind": "exam"}, format="json").status_code == 400

    def test_scope(self, client_for, world, make_assignment):
        mine = make_assignment()
        other = make_assignment(cohort=world.other_cohort)
        trainer = client_for(world.trainer)
        assert [a["id"] for a in trainer.get(URL).data["results"]] == [mine.pk]
        assert trainer.get(f"{URL}{other.pk}/").status_code == 404
        body = {"cohort": world.other_cohort.pk, "title": "X", "kind": "quiz", "due_at": future()}
        assert trainer.post(URL, body, format="json").status_code == 400
        assert client_for(world.pedagogy).get(URL).data["count"] == 2
        assert client_for(world.admin).get(URL).data["count"] == 2
        assert client_for(world.admin).post(URL, body, format="json").status_code == 201
        assert client_for(world.finance).get(URL).status_code == 403

    def test_filters_and_counts(self, client_for, world, submitted, make_assignment):
        submitted()
        make_assignment(publish=False, title="Brouillon")
        client = client_for(world.pedagogy)
        drafts = client.get(URL, {"status": "draft"}).data
        assert drafts["count"] == 1 and drafts["results"][0]["title"] == "Brouillon"
        published = client.get(URL, {"status": "published"}).data["results"][0]
        assert published["submitted_count"] == 1 and published["to_grade_count"] == 1

    def test_due_date_change_recomputes_lateness(self, client_for, world, make_assignment):
        from apps.learning import services

        assignment = make_assignment(due_in_days=-1)
        submission = services.submit(
            actor=world.awa.user,
            assignment=assignment,
            enrollment=world.awa_enrollment,
            link="https://exemple.sn/r",
        )
        assert submission.is_late is True
        response = client_for(world.trainer).patch(
            f"{URL}{assignment.pk}/", {"due_at": future(2)}, format="json"
        )
        assert response.status_code == 200
        submission.refresh_from_db()
        assert submission.is_late is False

    def test_locked_fields_after_grading_and_submission(self, client_for, world, submitted):
        assignment, submission = submitted(rubric=RUBRIC)
        client = client_for(world.trainer)
        mode = client.patch(f"{URL}{assignment.pk}/", {"submission_mode": "file"}, format="json")
        assert mode.status_code == 409 and mode.data["code"] == "assignment_has_submissions"
        assert client.put(f"{SUB}{submission.pk}/grade/", {"score": 12}, format="json").status_code == 200
        locked = client.patch(f"{URL}{assignment.pk}/", {"max_score": 10}, format="json")
        assert locked.status_code == 409 and locked.data["code"] == "assignment_graded"
        assert (
            client.patch(f"{URL}{assignment.pk}/", {"title": "Nouveau titre"}, format="json").status_code
            == 200
        )


class TestSubmissionsList:
    def test_lists_expected_students_with_missing_ones(self, client_for, world, submitted):
        assignment, _ = submitted()
        response = client_for(world.trainer).get(f"{URL}{assignment.pk}/submissions/")
        assert response.status_code == 200
        rows = {row["enrollment"]: row for row in response.data["rows"]}
        assert rows[world.awa_enrollment.pk]["work_status"] == "submitted"
        assert rows[world.awa_enrollment.pk]["submission"]["link"] == "https://github.com/exemple/profil"
        assert rows[world.moussa_enrollment.pk]["work_status"] == "todo"
        assert rows[world.moussa_enrollment.pk]["submission"] is None

    def test_overdue_without_submission_is_missing(self, client_for, world, make_assignment):
        assignment = make_assignment(due_in_days=-2)
        rows = client_for(world.pedagogy).get(f"{URL}{assignment.pk}/submissions/").data["rows"]
        assert {row["work_status"] for row in rows} == {"missing"}

    def test_to_grade_queue(self, client_for, world, submitted, make_assignment):
        _, submission = submitted()
        make_assignment(cohort=world.other_cohort)
        queue = client_for(world.trainer).get(f"{SUB}to-grade/").data
        assert queue["count"] == 1 and queue["results"][0]["id"] == submission.pk
        assert client_for(world.other_trainer).get(f"{SUB}to-grade/").data["count"] == 0
        client_for(world.trainer).put(
            f"{SUB}{submission.pk}/grade/", {"score": 14, "publish": True}, format="json"
        )
        assert client_for(world.trainer).get(f"{SUB}to-grade/").data["count"] == 0


class TestGrading:
    def test_draft_grade_then_publish(self, client_for, world, submitted):
        assignment, submission = submitted(rubric=RUBRIC)
        client = client_for(world.trainer)
        body = {
            "score": "15.5",
            "feedback": "Navigation claire.",
            "rubric_levels": [
                {"criterion": "Accessibilité", "level": "acquired", "comment": "Bien étiqueté"}
            ],
        }
        response = client.put(f"{SUB}{submission.pk}/grade/", body, format="json")
        assert response.status_code == 200, response.data
        grade = response.data["grade"]
        assert grade["score"] == "15.50" and grade["is_published"] is False
        assert grade["graded_by"]["id"] == world.trainer.pk
        # Modification avant publication : historisée, sans motif ni journal.
        response = client.put(
            f"{SUB}{submission.pk}/grade/", {**body, "score": 16, "publish": True}, format="json"
        )
        assert response.status_code == 200
        assert response.data["grade"]["is_published"] is True
        assert response.data["grade"]["changes"][0]["after_publication"] is False
        assert not AuditLog.objects.filter(action="grade.change").exists()

    def test_published_grade_change_requires_reason_and_is_audited(self, client_for, world, submitted):
        _, submission = submitted()
        client = client_for(world.trainer)
        client.put(f"{SUB}{submission.pk}/grade/", {"score": 12, "publish": True}, format="json")
        no_reason = client.put(f"{SUB}{submission.pk}/grade/", {"score": 13, "publish": True}, format="json")
        assert no_reason.status_code == 400 and "reason" in no_reason.data
        response = client.put(
            f"{SUB}{submission.pk}/grade/",
            {"score": 13, "publish": True, "reason": "Erreur de report sur la grille"},
            format="json",
        )
        assert response.status_code == 200
        change = GradeChange.objects.get(after_publication=True)
        assert (change.from_score, change.to_score) == (12, 13)
        log = AuditLog.objects.get(action="grade.change")
        assert log.reason == "Erreur de report sur la grille"
        assert log.before["score"] == "12.00" and log.after["score"] == "13.00"

    def test_published_grade_cannot_be_withdrawn(self, client_for, world, submitted):
        _, submission = submitted()
        client = client_for(world.trainer)
        client.put(f"{SUB}{submission.pk}/grade/", {"score": 12, "publish": True}, format="json")
        response = client.put(f"{SUB}{submission.pk}/grade/", {"score": 12, "publish": False}, format="json")
        assert response.status_code == 409 and response.data["code"] == "grade_published"
        same = client.put(f"{SUB}{submission.pk}/grade/", {"score": 12, "publish": True}, format="json")
        assert same.status_code == 400

    def test_score_and_rubric_validation(self, client_for, world, submitted):
        _, submission = submitted(max_score=10, rubric=RUBRIC)
        client = client_for(world.trainer)
        assert client.put(f"{SUB}{submission.pk}/grade/", {"score": 11}, format="json").status_code == 400
        assert client.put(f"{SUB}{submission.pk}/grade/", {"score": -1}, format="json").status_code == 400
        unknown = [{"criterion": "Inconnu", "level": "acquired"}]
        response = client.put(
            f"{SUB}{submission.pk}/grade/", {"score": 5, "rubric_levels": unknown}, format="json"
        )
        assert response.status_code == 400 and "rubric_levels" in response.data
        bad_level = [{"criterion": "Accessibilité", "level": "parfait"}]
        assert (
            client.put(
                f"{SUB}{submission.pk}/grade/", {"score": 5, "rubric_levels": bad_level}, format="json"
            ).status_code
            == 400
        )

    def test_permissions(self, client_for, world, submitted):
        _, submission = submitted()
        body = {"score": 12}
        assert (
            client_for(world.other_trainer)
            .put(f"{SUB}{submission.pk}/grade/", body, format="json")
            .status_code
            == 404
        )
        assert (
            client_for(world.finance).put(f"{SUB}{submission.pk}/grade/", body, format="json").status_code
            == 403
        )
        assert (
            client_for(world.awa.user).put(f"{SUB}{submission.pk}/grade/", body, format="json").status_code
            == 403
        )
        assert (
            client_for(world.pedagogy).put(f"{SUB}{submission.pk}/grade/", body, format="json").status_code
            == 200
        )
        detail = client_for(world.admin).get(f"{SUB}{submission.pk}/")
        assert detail.status_code == 200 and detail.data["grade"]["score"] == "12.00"
        assert client_for(world.finance).get(f"{SUB}{submission.pk}/").status_code == 403

    def test_in_session_evaluation(self, client_for, world, make_assignment):
        assignment = make_assignment(submission_mode="none", kind="final")
        client = client_for(world.trainer)
        url = f"{URL}{assignment.pk}/grades/{world.moussa_enrollment.pk}/"
        response = client.put(url, {"score": 14, "publish": True}, format="json")
        assert response.status_code == 200, response.data
        assert response.data["submitted_at"] is None and response.data["grade"]["is_published"] is True
        other = make_assignment()
        refused = client.put(
            f"{URL}{other.pk}/grades/{world.moussa_enrollment.pk}/", {"score": 1}, format="json"
        )
        assert refused.status_code == 409 and refused.data["code"] == "submission_expected"

    def test_draft_assignment_cannot_be_graded_in_session(self, client_for, world, make_assignment):
        assignment = make_assignment(submission_mode="none", publish=False)
        url = f"{URL}{assignment.pk}/grades/{world.awa_enrollment.pk}/"
        assert client_for(world.trainer).put(url, {"score": 10}, format="json").status_code == 409


class TestResults:
    @pytest.fixture
    def graded(self, world, make_assignment):
        from apps.learning import services

        quiz = make_assignment(due_in_days=-3, is_mandatory=True, max_score=10)
        sub = services.submit(
            actor=world.awa.user,
            assignment=quiz,
            enrollment=world.awa_enrollment,
            link="https://exemple.sn/q",
        )
        services.grade_submission(actor=world.trainer, submission=sub, score=8, publish=True)
        project = make_assignment(due_in_days=-1)
        sub = services.submit(
            actor=world.awa.user,
            assignment=project,
            enrollment=world.awa_enrollment,
            link="https://exemple.sn/p",
        )
        services.grade_submission(actor=world.trainer, submission=sub, score=12, publish=True)
        hidden = Submission.objects.create(
            assignment=project, enrollment=world.moussa_enrollment, submitted_at=timezone.now()
        )
        services.grade_submission(actor=world.trainer, submission=hidden, score=5)  # non publiée
        return quiz, project

    def test_detailed_results(self, client_for, world, graded):
        response = client_for(world.trainer).get(f"/api/v1/cohorts/{world.cohort.pk}/results/")
        assert response.status_code == 200
        data = response.data
        rows = {row["enrollment"]: row for row in data["students"]}
        awa, moussa = rows[world.awa_enrollment.pk], rows[world.moussa_enrollment.pk]
        assert awa["average"] == "14.00"  # (16 + 12) / 2, notes ramenées sur 20
        assert awa["graded_count"] == 2 and awa["mandatory_missing"] == []
        assert moussa["average"] is None  # note non publiée ignorée
        assert moussa["missing_count"] == 1
        assert [m["title"] for m in moussa["mandatory_missing"]] == [graded[0].title]
        assert data["students_count"] == 2 and data["assignments_due"] == 2
        assert data["completion_rate"] == "0.7500"  # 3 rendus sur 2 devoirs × 2 apprenants
        assert data["average"] == "14.00"

    def test_access(self, client_for, world, graded):
        url = f"/api/v1/cohorts/{world.cohort.pk}/results/"
        assert client_for(world.other_trainer).get(url).status_code == 404
        assert client_for(world.finance).get(url).status_code == 403
        assert client_for(world.awa.user).get(url).status_code == 403
        assert client_for(world.pedagogy).get(url).data["students"] is not None

    def test_closed_assignment_counts_as_due(self, client_for, world, make_assignment):
        from apps.learning import services

        services.close_assignment(actor=world.trainer, assignment=make_assignment(due_in_days=5))
        data = client_for(world.pedagogy).get(f"/api/v1/cohorts/{world.cohort.pk}/results/").data
        assert data["assignments_due"] == 1 and data["completion_rate"] == "0.0000"
        assert {row["missing_count"] for row in data["students"]} == {1}

    def test_empty_cohort_has_null_indicators(self, client_for, world):
        data = client_for(world.pedagogy).get(f"/api/v1/cohorts/{world.other_cohort.pk}/results/").data
        assert data["average"] is None and data["completion_rate"] is None and data["students"] == []
