"""Règles des ressources, devoirs, rendus et notes (REGLES_METIER §8.1, §9).

Les vues vérifient les droits et le périmètre ; ces fonctions vérifient les règles métier, écrivent
dans une transaction et tiennent le journal d'audit des opérations sensibles.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Case, Value, When
from django.utils import timezone

from apps.cohorts.choices import CohortStatus
from apps.communications import events
from common.audit import record_audit
from common.exceptions import Conflict
from common.transitions import require_status
from common.uploads import file_type_label

from .choices import EXPECTED_ENROLLMENT_STATUSES, AssignmentStatus, SubmissionMode
from .models import (
    Assignment,
    BankQuestion,
    Grade,
    GradeChange,
    LessonCompletion,
    QuizQuestion,
    Resource,
    Submission,
)
from .selectors import grade_of

# --- Contrôles communs ---


def _require_active_cohort(cohort):
    if cohort.status != CohortStatus.ACTIVE:
        raise Conflict("Cette session est clôturée : elle ne reçoit plus de contenu.", code="cohort_closed")


def _check_module(module, course):
    if module is not None and module.course_id != course.pk:
        raise ValidationError({"module": "Ce module n'appartient pas au programme de cette formation."})


def _file_meta(instance, upload):
    instance.file_size = upload.size if upload else None
    instance.file_type = file_type_label(upload.name) if upload else ""


# --- Ressources (PED-001 à 003) ---


@transaction.atomic
def create_resource(*, actor, data):
    """`data` : `course` ou `cohort`, `module`, `seance`, `title`, `description`, `kind`, `file` ou `url`,
    `is_published`."""
    course, cohort = data.get("course"), data.get("cohort")
    if bool(course) == bool(cohort):
        raise ValidationError({"cohort": "Indiquez une formation ou une session, pas les deux."})
    if cohort is not None:
        _require_active_cohort(cohort)
    _check_module(data.get("module"), course or cohort.session.course)
    seance = data.get("seance")
    if seance is not None and (cohort is None or seance.cohort_id != cohort.pk):
        raise ValidationError({"seance": "Cette séance n'appartient pas à la session."})
    if bool(data.get("file")) == bool(data.get("url")):
        raise ValidationError({"file": "Joignez un fichier ou indiquez un lien (l'un des deux)."})
    if data.get("kind") == "link" and not data.get("url"):
        raise ValidationError({"url": "Une ressource de type lien doit avoir une adresse."})

    resource = Resource(author=actor, **data)
    _file_meta(resource, data.get("file"))
    if resource.is_published:
        resource.published_at = timezone.now()
    resource.save()
    return resource


@transaction.atomic
def update_resource(*, resource, data):
    resource = (
        Resource.objects.select_for_update().select_related("cohort__session__course").get(pk=resource.pk)
    )
    if "module" in data:
        _check_module(data["module"], resource.course or resource.cohort.session.course)
    if data.get("seance") is not None and (
        resource.cohort_id is None or data["seance"].cohort_id != resource.cohort_id
    ):
        raise ValidationError({"seance": "Cette séance n'appartient pas à la session."})
    if data.get("file") and data.get("url"):
        raise ValidationError({"file": "Joignez un fichier ou indiquez un lien (l'un des deux)."})

    upload = data.pop("file", None)
    for field, value in data.items():
        setattr(resource, field, value)
    if upload:
        # L'ancien fichier n'est pas effacé du stockage : il peut être cité dans un échange.
        resource.file = upload
        resource.url = ""
        _file_meta(resource, upload)
    elif data.get("url"):
        resource.file = ""
        _file_meta(resource, None)
    if bool(resource.file) == bool(resource.url):
        raise ValidationError({"file": "Joignez un fichier ou indiquez un lien (l'un des deux)."})
    if resource.kind == "link" and not resource.url:
        raise ValidationError({"url": "Une ressource de type lien doit avoir une adresse."})
    if resource.is_published and resource.published_at is None:
        resource.published_at = timezone.now()
    if not resource.is_published:
        resource.published_at = None
    resource.save()
    return resource


# --- Devoirs (PED-005, PED-010) ---


@transaction.atomic
def create_assignment(*, actor, cohort, data):
    _require_active_cohort(cohort)
    _check_module(data.get("module"), cohort.session.course)
    assignment = Assignment(cohort=cohort, author=actor, **data)
    assignment.full_clean(exclude=["author"])
    assignment.save()
    return assignment


def _graded(assignment) -> bool:
    return Grade.objects.filter(submission__assignment=assignment).exists()


@transaction.atomic
def update_assignment(*, assignment, data):
    assignment = (
        Assignment.objects.select_for_update().select_related("cohort__session__course").get(pk=assignment.pk)
    )
    require_status(assignment, {AssignmentStatus.DRAFT, AssignmentStatus.PUBLISHED}, action="modifier")
    if "module" in data:
        _check_module(data["module"], assignment.cohort.session.course)
    if (
        data.get("submission_mode") == SubmissionMode.QUIZ
        and assignment.status == AssignmentStatus.PUBLISHED
        and not assignment.questions.exists()
    ):
        raise ValidationError({"submission_mode": "Ajoutez les questions avant de choisir le quiz en ligne."})
    locked = {"max_score", "rubric"} & {f for f in data if data[f] != getattr(assignment, f)}
    if locked and _graded(assignment):
        raise Conflict(
            "Des rendus sont déjà notés : la note maximale et la grille ne peuvent plus changer.",
            code="assignment_graded",
        )
    if (
        "submission_mode" in data
        and data["submission_mode"] != assignment.submission_mode
        and assignment.submissions.exists()
    ):
        raise Conflict(
            "Des rendus existent : le mode de rendu ne peut plus changer.", code="assignment_has_submissions"
        )
    due_changed = "due_at" in data and data["due_at"] != assignment.due_at
    for field, value in data.items():
        setattr(assignment, field, value)
    assignment.full_clean(exclude=["author", "cohort"])
    assignment.save()
    if due_changed:
        # Le retard est recalculé pour les rendus déjà déposés.
        assignment.submissions.filter(submitted_at__isnull=False).update(
            is_late=Case(When(submitted_at__gt=assignment.due_at, then=Value(True)), default=Value(False))
        )
    return assignment


@transaction.atomic
def publish_assignment(*, actor, assignment):
    """Le devoir devient visible des apprenants, qui en sont notifiés."""
    assignment = Assignment.objects.select_for_update().select_related("cohort").get(pk=assignment.pk)
    require_status(assignment, {AssignmentStatus.DRAFT}, action="publier")
    _require_active_cohort(assignment.cohort)
    if assignment.submission_mode == SubmissionMode.QUIZ and not assignment.questions.exists():
        raise Conflict("Ajoutez au moins une question avant de publier ce quiz.", code="quiz_empty")
    assignment.status = AssignmentStatus.PUBLISHED
    assignment.published_at = timezone.now()
    assignment.save(update_fields=["status", "published_at", "updated_at"])
    events.assignment_published(assignment, actor=actor)
    return assignment


@transaction.atomic
def close_assignment(*, actor, assignment):
    """Plus aucun dépôt ; la correction reste possible."""
    assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
    require_status(assignment, {AssignmentStatus.PUBLISHED}, action="clore")
    assignment.status = AssignmentStatus.CLOSED
    assignment.closed_at = timezone.now()
    assignment.save(update_fields=["status", "closed_at", "updated_at"])
    return assignment


# --- Rendus (PED-006) ---


def _check_submission_content(mode, link, upload):
    if mode == SubmissionMode.LINK and not link:
        raise ValidationError({"link": "Ce devoir se rend sous forme de lien."})
    if mode == SubmissionMode.LINK and upload:
        raise ValidationError({"file": "Ce devoir se rend sous forme de lien, sans fichier."})
    if mode == SubmissionMode.FILE and not upload:
        raise ValidationError({"file": "Ce devoir se rend sous forme de fichier."})
    if mode == SubmissionMode.FILE and link:
        raise ValidationError({"link": "Ce devoir se rend sous forme de fichier, sans lien."})
    if mode == SubmissionMode.LINK_OR_FILE and not (link or upload):
        raise ValidationError({"link": "Indiquez un lien ou joignez un fichier."})


def _require_open_for(assignment, enrollment):
    if assignment.status == AssignmentStatus.CLOSED:
        raise Conflict("Ce devoir est clos : les dépôts sont fermés.", code="assignment_closed")
    require_status(assignment, {AssignmentStatus.PUBLISHED}, action="déposer un rendu")
    if enrollment.status not in EXPECTED_ENROLLMENT_STATUSES:
        raise Conflict(
            "Votre inscription ne permet pas de déposer un rendu dans cette session.",
            code="enrollment_not_active",
        )


@transaction.atomic
def submit(*, actor, assignment, enrollment, link="", upload=None, comment="", request=None):
    """Dépôt ou remplacement d'un rendu par l'apprenant. Un rendu déjà noté ne se remplace plus."""
    assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
    if assignment.submission_mode == SubmissionMode.NONE:
        raise Conflict(
            "Cette évaluation se déroule en séance : aucun rendu n'est attendu.",
            code="no_submission_expected",
        )
    if assignment.submission_mode == SubmissionMode.QUIZ:
        raise Conflict("Ce quiz se passe en ligne : aucun fichier à déposer.", code="quiz_expected")
    _require_open_for(assignment, enrollment)
    _check_submission_content(assignment.submission_mode, link, upload)

    now = timezone.now()
    submission = (
        Submission.objects.select_for_update().filter(assignment=assignment, enrollment=enrollment).first()
    )
    if submission is not None:
        if grade_of(submission) is not None:
            raise Conflict(
                "Ce rendu est déjà noté : il ne peut plus être remplacé.", code="submission_graded"
            )
        before = {
            "link": submission.link,
            "file": submission.file.name,
            "comment": submission.comment,
            "submitted_at": submission.submitted_at.isoformat() if submission.submitted_at else None,
        }
    else:
        submission = Submission(assignment=assignment, enrollment=enrollment)
        before = None

    submission.link = link
    # L'ancien fichier reste dans le stockage ; son nom est conservé dans le journal.
    submission.file = upload or ""
    submission.file_size = upload.size if upload else None
    submission.comment = comment
    submission.submitted_at = now
    submission.is_late = now > assignment.due_at
    try:
        submission.save()
    except IntegrityError as error:
        raise Conflict("Un rendu vient d'être déposé pour ce devoir.", code="duplicate_submission") from error

    if before is not None:
        record_audit(
            actor=actor,
            action="submission.replace",
            target=submission,
            before=before,
            after={"link": submission.link, "file": submission.file.name, "submitted_at": now.isoformat()},
            request=request,
        )
    return submission


# --- Quiz en ligne (PED-005) ---


@transaction.atomic
def set_quiz_questions(*, assignment, questions):
    """Remplace les questions d'un quiz. Figées dès la première réponse : chacun passe le même quiz."""
    assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
    require_status(assignment, {AssignmentStatus.DRAFT, AssignmentStatus.PUBLISHED}, action="modifier")
    if assignment.submission_mode != SubmissionMode.QUIZ:
        raise Conflict("Ce devoir n'est pas un quiz en ligne.", code="not_a_quiz")
    if assignment.submissions.exists():
        raise Conflict(
            "Des apprenants ont déjà répondu : les questions ne peuvent plus changer.",
            code="quiz_has_submissions",
        )
    if not questions and assignment.status == AssignmentStatus.PUBLISHED:
        raise ValidationError({"questions": "Un quiz publié garde au moins une question."})
    assignment.questions.all().delete()
    for order, data in enumerate(questions, start=1):
        question = QuizQuestion(assignment=assignment, order=order, **data)
        question.full_clean(exclude=["assignment"])
        question.save()
    return assignment


# --- Banque de questions (PED-008) ---

BANK_FIELDS = ("theme", "text", "choices", "points", "explanation")


def _clean_theme(data):
    if "theme" in data:
        data["theme"] = " ".join(data["theme"].split())
    return data


def create_bank_questions(*, actor, course, questions):
    """Ajoute une ou plusieurs questions à la banque d'une formation (depuis la banque ou un quiz)."""
    created = []
    with transaction.atomic():
        for data in questions:
            question = BankQuestion(course=course, author=actor, **_clean_theme(dict(data)))
            question.full_clean()
            question.save()
            created.append(question)
    return created


def update_bank_question(*, question, data):
    for field, value in _clean_theme(dict(data)).items():
        setattr(question, field, value)
    question.full_clean()
    question.save()
    return question


def delete_bank_question(*, actor, question, request=None):
    """Les quiz qui ont repris la question en gardent leur copie ; la suppression est journalisée."""
    record_audit(
        actor=actor,
        action="bank_question.delete",
        target=question,
        before={"course": question.course_id, "theme": question.theme, "text": question.text[:200]},
        request=request,
    )
    question.delete()


def _checked_answers(questions, answers):
    """Réponses par question, contrôlées : questions du quiz, sans doublon, rangs existants."""
    by_id = {question.pk: question for question in questions}
    result = {}
    for answer in answers:
        question = by_id.get(answer["question"])
        if question is None or question.pk in result:
            raise ValidationError({"answers": "Le quiz a changé : rechargez la page avant de répondre."})
        picked = sorted(set(answer["choices"]))
        if any(index >= len(question.choices) for index in picked):
            raise ValidationError({"answers": "Réponse inconnue pour une question."})
        result[question.pk] = picked
    return result


@transaction.atomic
def submit_quiz(*, actor, assignment, enrollment, answers):
    """Réponses de l'apprenant : une seule tentative, avant l'échéance, corrigée et notée aussitôt.

    Une question rapporte ses points quand toutes les bonnes réponses, et elles seules, sont cochées ;
    sans réponse, elle vaut zéro. Le total est ramené à la note maximale du devoir.
    """
    assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
    if assignment.submission_mode != SubmissionMode.QUIZ:
        raise Conflict("Ce devoir n'est pas un quiz en ligne.", code="not_a_quiz")
    _require_open_for(assignment, enrollment)
    now = timezone.now()
    if now > assignment.due_at:
        raise Conflict("L'échéance est passée : ce quiz n'accepte plus de réponse.", code="quiz_expired")
    if Submission.objects.filter(assignment=assignment, enrollment=enrollment).exists():
        raise Conflict("Vous avez déjà répondu à ce quiz.", code="duplicate_submission")

    questions = list(assignment.questions.all())
    picked = _checked_answers(questions, answers)
    if not any(picked.values()):
        raise ValidationError({"answers": "Répondez à au moins une question."})
    earned, total, details = Decimal(0), Decimal(0), []
    for question in questions:
        choices = picked.get(question.pk, [])
        correct = choices == question.correct_choices
        total += question.points
        earned += question.points if correct else 0
        details.append({"question": question.pk, "choices": choices, "correct": correct})
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, answers=details, submitted_at=now
    )
    Grade.objects.create(
        submission=submission,
        score=(earned * assignment.max_score / total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        graded_at=now,
        published_at=now,
    )
    return submission


# --- Progression par leçon (PED-004) ---


@transaction.atomic
def set_lesson_done(*, enrollment, module, topic, done):
    """Coche ou décoche une leçon du programme : repère personnel de l'apprenant."""
    if topic not in module.topics:
        raise ValidationError({"topic": "Cette leçon ne figure pas au programme du module."})
    if enrollment.status not in EXPECTED_ENROLLMENT_STATUSES:
        raise Conflict("Ce parcours n'est plus en cours.", code="enrollment_not_active")
    if done:
        LessonCompletion.objects.get_or_create(enrollment=enrollment, module=module, topic=topic)
    else:
        LessonCompletion.objects.filter(enrollment=enrollment, module=module, topic=topic).delete()


# --- Notes (PED-007, PED-010, PED-011) ---


def _check_rubric_levels(assignment, levels):
    criteria = {c["label"].strip() for c in assignment.rubric}
    if levels and not criteria:
        raise ValidationError({"rubric_levels": "Ce devoir n'a pas de grille d'évaluation."})
    seen = set()
    cleaned = []
    for entry in levels:
        criterion = entry["criterion"].strip()
        if criterion not in criteria:
            raise ValidationError({"rubric_levels": f"Critère inconnu : « {criterion} »."})
        if criterion in seen:
            raise ValidationError({"rubric_levels": f"Le critère « {criterion} » est évalué deux fois."})
        seen.add(criterion)
        cleaned.append({"criterion": criterion, "level": entry["level"], "comment": entry.get("comment", "")})
    return cleaned


def _grade_snapshot(grade):
    return {"score": str(grade.score), "feedback": grade.feedback, "rubric_levels": grade.rubric_levels}


@transaction.atomic
def grade_submission(
    *, actor, submission, score, feedback="", rubric_levels=(), publish=False, reason="", request=None
):
    """Note ou corrige un rendu. Après publication, toute modification exige un motif, crée un
    `GradeChange` et une entrée du journal (`grade.change`). Une note publiée le reste."""
    submission = Submission.objects.select_for_update().select_related("assignment").get(pk=submission.pk)
    assignment = submission.assignment
    require_status(assignment, {AssignmentStatus.PUBLISHED, AssignmentStatus.CLOSED}, action="noter")
    if score > assignment.max_score:
        raise ValidationError({"score": f"La note ne peut pas dépasser {assignment.max_score:g}."})
    levels = _check_rubric_levels(assignment, list(rubric_levels))
    now = timezone.now()
    grade = grade_of(submission)

    if grade is None:
        grade = Grade.objects.create(
            submission=submission,
            score=score,
            feedback=feedback,
            rubric_levels=levels,
            graded_by=actor,
            graded_at=now,
            published_at=now if publish else None,
        )
        if publish:
            events.grade_published(grade, actor=actor)
        return grade

    grade = Grade.objects.select_for_update().get(pk=grade.pk)
    was_published = grade.published_at is not None
    if was_published and not publish:
        raise Conflict(
            "Une note publiée reste visible de l'apprenant ; modifiez-la avec un motif.",
            code="grade_published",
        )
    before = _grade_snapshot(grade)
    changed = (grade.score, grade.feedback, grade.rubric_levels) != (score, feedback, levels)
    if not changed and (was_published or not publish):
        raise ValidationError("Aucune modification à enregistrer.")
    if changed and was_published and not reason.strip():
        raise ValidationError({"reason": "Le motif est obligatoire pour modifier une note publiée."})

    if changed:
        GradeChange.objects.create(
            grade=grade,
            from_score=grade.score,
            to_score=score,
            from_feedback=grade.feedback,
            after_publication=was_published,
            reason=reason.strip(),
            author=actor,
        )
    grade.score, grade.feedback, grade.rubric_levels = score, feedback, levels
    grade.graded_by, grade.graded_at = actor, now
    if publish and not was_published:
        grade.published_at = now
    grade.save()
    if publish and not was_published:
        events.grade_published(grade, actor=actor)
    elif changed and was_published:
        events.grade_published(grade, actor=actor, changed=True)

    if changed and was_published:
        record_audit(
            actor=actor,
            action="grade.change",
            target=grade,
            before=before,
            after=_grade_snapshot(grade),
            reason=reason.strip(),
            request=request,
        )
    return grade


@transaction.atomic
def grade_in_session(*, actor, assignment, enrollment, **grading):
    """Évaluation sans rendu (notée en séance) : un rendu vide est créé, puis noté."""
    assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
    if assignment.submission_mode != SubmissionMode.NONE:
        raise Conflict(
            "Ce devoir attend un rendu : notez le rendu déposé par l'apprenant.", code="submission_expected"
        )
    if enrollment.cohort_id != assignment.cohort_id or enrollment.status not in EXPECTED_ENROLLMENT_STATUSES:
        raise ValidationError({"enrollment": "Cet apprenant n'est pas attendu pour ce devoir."})
    submission, _ = Submission.objects.get_or_create(assignment=assignment, enrollment=enrollment)
    return grade_submission(actor=actor, submission=submission, **grading)
