"""Quiz en ligne corrigés par le serveur (PED-005) et leçons marquées comme étudiées (PED-004)."""

import datetime

import pytest
from django.utils import timezone

from apps.learning.models import Assignment, Grade, LessonCompletion, Submission

pytestmark = pytest.mark.django_db

URL = "/api/v1/assignments/"
QUESTIONS = [
    {
        "text": "Quelle balise porte le titre principal ?",
        "choices": [{"text": "h1", "correct": True}, {"text": "div", "correct": False}],
        "points": 1,
        "explanation": "Un seul h1 par page.",
    },
    {
        "text": "Quelles propriétés règlent l'espacement ?",
        "choices": [
            {"text": "margin", "correct": True},
            {"text": "color", "correct": False},
            {"text": "padding", "correct": True},
        ],
        "points": 3,
    },
]


@pytest.fixture
def quiz(client_for, world, make_assignment):
    """Quiz publié de deux questions (1 et 3 points), noté sur 20."""
    assignment = make_assignment(publish=False, kind="quiz", submission_mode="quiz", title="Quiz HTML")
    trainer = client_for(world.trainer)
    response = trainer.put(f"{URL}{assignment.pk}/questions/", {"questions": QUESTIONS}, format="json")
    assert response.status_code == 200, response.data
    assert trainer.post(f"{URL}{assignment.pk}/publish/").status_code == 200
    return Assignment.objects.get(pk=assignment.pk)


def mine(quiz):
    return f"/api/v1/me/assignments/{quiz.pk}/quiz/"


def answers(quiz, first, second):
    ids = list(quiz.questions.values_list("pk", flat=True))
    return {"answers": [{"question": ids[0], "choices": first}, {"question": ids[1], "choices": second}]}


def test_quiz_needs_a_question_before_publication(client_for, world, make_assignment):
    assignment = make_assignment(publish=False, kind="quiz", submission_mode="quiz")
    response = client_for(world.trainer).post(f"{URL}{assignment.pk}/publish/")
    assert response.status_code == 409 and response.data["code"] == "quiz_empty"


@pytest.mark.parametrize(
    "choices",
    [
        [{"text": "Seule", "correct": True}],
        [{"text": "A", "correct": False}, {"text": "B", "correct": False}],
        [{"text": "A", "correct": True}, {"text": "A", "correct": False}],
    ],
)
def test_questions_are_validated(client_for, world, make_assignment, choices):
    assignment = make_assignment(publish=False, kind="quiz", submission_mode="quiz")
    body = {"questions": [{"text": "?", "choices": choices}]}
    response = client_for(world.trainer).put(f"{URL}{assignment.pk}/questions/", body, format="json")
    assert response.status_code == 400
    assert assignment.questions.count() == 0


def test_student_never_receives_the_answers_before_the_deadline(client_for, world, quiz):
    student = client_for(world.awa.user)
    before = student.get(mine(quiz))
    assert before.status_code == 200 and before.data["work"]["can_submit"] is True
    assert [q["choices"] for q in before.data["questions"]][0] == ["h1", "div"]
    assert all(q["correct_choices"] is None and q["explanation"] is None for q in before.data["questions"])
    assert b'correct":true' not in before.content.replace(b" ", b"")

    after = student.post(mine(quiz), answers(quiz, [0], [0]), format="json")
    assert after.status_code == 201, after.data
    assert after.data["work"]["grade"]["score"] == "5.00"  # 1 point sur 4, ramené sur 20
    assert after.data["work"]["work_status"] == "graded"
    assert after.data["correction_available"] is False
    assert all(q["is_correct"] is None and q["correct_choices"] is None for q in after.data["questions"])

    Assignment.objects.filter(pk=quiz.pk).update(due_at=timezone.now() - datetime.timedelta(minutes=1))
    revealed = student.get(mine(quiz)).data
    assert revealed["correction_available"] is True
    assert [q["is_correct"] for q in revealed["questions"]] == [True, False]
    assert revealed["questions"][1]["correct_choices"] == [0, 2]


def test_full_marks_and_single_attempt(client_for, world, quiz):
    student = client_for(world.awa.user)
    response = student.post(mine(quiz), answers(quiz, [0], [2, 0]), format="json")
    assert response.data["work"]["grade"]["score"] == "20.00"
    grade = Grade.objects.get(submission__assignment=quiz)
    assert grade.published_at is not None and grade.graded_by is None
    again = student.post(mine(quiz), answers(quiz, [0], [0, 2]), format="json")
    assert again.status_code == 409 and again.data["code"] == "duplicate_submission"
    assert Submission.objects.filter(assignment=quiz).count() == 1


def test_invalid_answers_are_refused(client_for, world, quiz):
    student = client_for(world.awa.user)
    assert student.post(mine(quiz), answers(quiz, [], []), format="json").status_code == 400
    assert student.post(mine(quiz), answers(quiz, [7], []), format="json").status_code == 400
    foreign = {"answers": [{"question": 999999, "choices": [0]}]}
    assert student.post(mine(quiz), foreign, format="json").status_code == 400
    assert not Submission.objects.exists()


def test_quiz_closes_at_the_deadline_and_refuses_files(client_for, world, quiz):
    student = client_for(world.awa.user)
    link = student.post(
        f"/api/v1/me/assignments/{quiz.pk}/submission/", {"link": "https://exemple.sn/a"}, format="json"
    )
    assert link.status_code == 409 and link.data["code"] == "quiz_expected"
    Assignment.objects.filter(pk=quiz.pk).update(due_at=timezone.now() - datetime.timedelta(minutes=1))
    late = student.post(mine(quiz), answers(quiz, [0], [0, 2]), format="json")
    assert late.status_code == 409 and late.data["code"] == "quiz_expired"
    missed = student.get(mine(quiz)).data
    assert missed["work"]["can_submit"] is False and missed["correction_available"] is False


def test_questions_are_frozen_after_the_first_answer(client_for, world, quiz):
    client_for(world.awa.user).post(mine(quiz), answers(quiz, [0], [1]), format="json")
    trainer = client_for(world.trainer)
    frozen = trainer.put(f"{URL}{quiz.pk}/questions/", {"questions": QUESTIONS}, format="json")
    assert frozen.status_code == 409 and frozen.data["code"] == "quiz_has_submissions"
    view = trainer.get(f"{URL}{quiz.pk}/questions/").data
    assert view["answers_count"] == 1 and view["editable"] is False
    assert [q["correct_count"] for q in view["questions"]] == [1, 0]


def test_quiz_scope(client_for, world, quiz, make_student):
    assert client_for(world.other_trainer).get(f"{URL}{quiz.pk}/questions/").status_code == 404
    assert client_for(world.awa.user).get(f"{URL}{quiz.pk}/questions/").status_code == 403
    assert client_for(world.finance).get(f"{URL}{quiz.pk}/questions/").status_code == 403
    assert client_for(make_student().user).get(mine(quiz)).status_code == 404
    assert client_for(world.trainer).get(mine(quiz)).status_code == 403


def test_lessons_progress(client_for, world):
    module = world.modules[0]
    module.topics = ["Balises", "Formulaires"]
    module.save(update_fields=["topics"])
    student, url = client_for(world.awa.user), "/api/v1/me/program/lessons/"
    body = {"enrollment": world.awa_enrollment.pk, "module": module.pk, "topic": "Balises", "done": True}
    assert student.put(url, body, format="json").status_code == 200
    assert student.put(url, body, format="json").status_code == 200  # sans effet la seconde fois
    program = student.get("/api/v1/me/program/").data[0]
    assert program["progress"]["lessons_done"] == 1
    assert program["modules"][0]["topics_done"] == ["Balises"]
    assert client_for(world.moussa.user).put(url, body, format="json").status_code == 404
    assert student.put(url, {**body, "topic": "Inconnue"}, format="json").status_code == 400
    # Une leçon retirée du programme ne compte plus.
    module.topics = ["Formulaires"]
    module.save(update_fields=["topics"])
    assert student.get("/api/v1/me/program/").data[0]["progress"]["lessons_done"] == 0
    module.topics = ["Balises"]
    module.save(update_fields=["topics"])
    assert student.put(url, {**body, "done": False}, format="json").status_code == 200
    assert not LessonCompletion.objects.exists()
