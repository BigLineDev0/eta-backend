"""Banque de questions par formation et par thème (PED-008, décision du 23/12/2026)."""

import pytest

from apps.learning.models import BankQuestion
from common.models import AuditLog

BANK = "/api/v1/question-bank/"

QUESTION = {
    "theme": "  HTML   sémantique ",
    "text": "Quelle balise porte le titre principal ?",
    "choices": [{"text": "<h1>", "correct": True}, {"text": "<p>", "correct": False}],
    "points": "2",
    "explanation": "Un seul h1 par page.",
}


@pytest.fixture
def outsider(make_course, make_session, make_cohort, make_trainer):
    """Formateur d'une autre formation."""
    trainer = make_trainer()
    make_cohort(session=make_session(course=make_course()), trainer=trainer)
    return trainer.user


def add(client, course, *questions):
    return client.post(BANK, {"course": course.pk, "questions": list(questions or [QUESTION])}, format="json")


def test_trainer_adds_and_colleague_of_same_course_sees_it(world, client_for):
    response = add(client_for(world.trainer), world.course)
    assert response.status_code == 201, response.json()
    [row] = response.json()
    assert row["theme"] == "HTML sémantique"
    assert row["author"]["id"] == world.trainer.pk
    listed = client_for(world.other_trainer).get(BANK, {"course": world.course.pk}).json()
    assert [item["id"] for item in listed["results"]] == [row["id"]]
    themes = client_for(world.pedagogy).get(BANK + "themes/", {"course": world.course.pk}).json()
    assert themes == [{"theme": "HTML sémantique", "count": 1}]


def test_bank_is_scoped_to_the_trainers_courses(world, client_for, outsider):
    [row] = add(client_for(world.trainer), world.course).json()
    other = client_for(outsider)
    assert other.get(BANK).json()["results"] == []
    assert other.get(BANK + "themes/").json() == []
    assert other.patch(f"{BANK}{row['id']}/", {"theme": "X"}, format="json").status_code == 404
    assert other.delete(f"{BANK}{row['id']}/").status_code == 404
    response = add(other, world.course)
    assert response.status_code == 400 and "course" in response.json()


@pytest.mark.parametrize("role", ["finance", "student"])
def test_finance_and_students_have_no_access(world, client_for, role):
    user = world.finance if role == "finance" else world.awa.user
    assert client_for(user).get(BANK).status_code == 403


def test_pedagogy_edits_and_deletes_with_audit(world, client_for):
    [row] = add(client_for(world.trainer), world.course).json()
    pedagogy = client_for(world.pedagogy)
    response = pedagogy.patch(f"{BANK}{row['id']}/", {"theme": "Balises", "points": "1.5"}, format="json")
    assert response.status_code == 200
    assert (response.json()["theme"], response.json()["points"]) == ("Balises", "1.50")
    assert pedagogy.delete(f"{BANK}{row['id']}/").status_code == 204
    assert not BankQuestion.objects.exists()
    assert AuditLog.objects.filter(action="bank_question.delete", actor=world.pedagogy).exists()


@pytest.mark.parametrize(
    "choices",
    [
        [{"text": "A", "correct": False}, {"text": "B", "correct": False}],
        [{"text": "A", "correct": True}],
        [{"text": "A", "correct": True}, {"text": "A", "correct": False}],
    ],
)
def test_invalid_choices_are_refused(world, client_for, choices):
    response = add(client_for(world.trainer), world.course, {**QUESTION, "choices": choices})
    assert response.status_code == 400
    assert not BankQuestion.objects.exists()


def test_batch_is_all_or_nothing(world, client_for):
    bad = {**QUESTION, "choices": [{"text": "A", "correct": False}, {"text": "B", "correct": False}]}
    assert add(client_for(world.trainer), world.course, QUESTION, bad).status_code == 400
    assert not BankQuestion.objects.exists()


def test_quiz_copy_is_independent_from_the_bank(world, client_for, make_assignment):
    """Une question reprise dans un quiz y est copiée : la modifier dans la banque ne change pas le quiz."""
    trainer = client_for(world.trainer)
    [row] = add(trainer, world.course).json()
    quiz = make_assignment(publish=False, kind="quiz", submission_mode="quiz")
    payload = {"questions": [{k: row[k] for k in ("text", "choices", "points", "explanation")}]}
    assert trainer.put(f"/api/v1/assignments/{quiz.pk}/questions/", payload, format="json").status_code == 200
    trainer.patch(f"{BANK}{row['id']}/", {"text": "Autre libellé"}, format="json")
    assert quiz.questions.get().text == QUESTION["text"]


def test_archived_course_with_a_bank_cannot_be_deleted(world, make_course):
    from apps.catalog import services
    from common.exceptions import Conflict

    course = make_course(status="archived")
    BankQuestion.objects.create(course=course, theme="T", text="Q", choices=QUESTION["choices"])
    with pytest.raises(Conflict) as error:
        services.delete_draft_course(actor=world.admin, course=course)
    assert error.value.get_codes() == "has_history"
    assert "banque de questions" in str(error.value.detail)
