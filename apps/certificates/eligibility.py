"""Éligibilité à l'attestation (ATT-002, REGLES_METIER §8.2), calculée et jamais stockée.

Seuls les critères définis pour la formation s'appliquent :
- assiduité ≥ `min_attendance_rate` (même calcul que `me/attendance/` : retard compté présent,
  absence justifiée exclue, séances tenues dont l'appel est saisi) ;
- devoirs obligatoires publiés rendus (une évaluation sans rendu compte quand sa note est publiée) ;
- moyenne des notes publiées, sur 20, ≥ `min_average` ;
- programme achevé : promotion clôturée, ou tous les modules de la promotion terminés.

Chaque critère est renvoyé avec la valeur constatée et l'élément manquant. Le résultat n'est qu'une
aide : la délivrance reste une décision humaine (pas de délivrance automatique, CDC §5.2).
"""

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from apps.attendance.models import Attendance
from apps.attendance.services import attendance_summary
from apps.catalog.choices import ModuleProgress
from apps.catalog.models import CertificationCriteria
from apps.cohorts.models import CohortModule
from apps.learning.models import Assignment, Submission
from apps.learning.selectors import VISIBLE_TO_STUDENTS, average, is_done, published_grades_of

from .choices import FINISHED_COHORT_STATUSES, PARTICIPATION_CRITERIA, CertificateKind, CriterionCode

RATE_PLACES = Decimal("0.0001")
C = CriterionCode


@dataclass
class CohortContext:
    """Éléments communs à tous les apprenants d'une promotion, lus une seule fois."""

    cohort: object
    criteria: CertificationCriteria
    mandatory: list = field(default_factory=list)
    modules_total: int = 0
    modules_done: int = 0

    @property
    def finished(self) -> bool:
        return self.cohort.status in FINISHED_COHORT_STATUSES


def criteria_of(course) -> CertificationCriteria:
    try:
        return course.certification_criteria
    except CertificationCriteria.DoesNotExist:
        # Formation sans critères enregistrés : valeurs par défaut du modèle (aucun seuil chiffré).
        return CertificationCriteria(course=course)


def cohort_context(cohort) -> CohortContext:
    context = CohortContext(cohort=cohort, criteria=criteria_of(cohort.session.course))
    if context.criteria.require_mandatory_assignments:
        context.mandatory = list(
            Assignment.objects.filter(
                cohort=cohort, status__in=VISIBLE_TO_STUDENTS, is_mandatory=True
            ).order_by("due_at", "pk")
        )
    statuses = list(CohortModule.objects.filter(cohort=cohort).values_list("status", flat=True))
    context.modules_total = len(statuses)
    context.modules_done = sum(1 for value in statuses if value == ModuleProgress.DONE)
    return context


def _percent(rate: Decimal) -> str:
    value = (rate * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP).normalize()
    return f"{value:f}".replace(".", ",") + " %"


def _on_twenty(value: Decimal) -> str:
    return f"{value.normalize():f}".replace(".", ",") + "/20"


def _s(count: int) -> str:
    return "s" if count > 1 else ""


def _criterion(code, met, detail, *, threshold=None, value=None, done=None, total=None, missing=None):
    return {
        "code": code.value,
        "label": code.label,
        "met": met,
        "threshold": threshold,
        "value": value,
        "done": done,
        "total": total,
        "missing": missing or [],
        "detail": detail,
    }


def _attendance(enrollment, threshold):
    rate = attendance_summary(Attendance.objects.filter(enrollment=enrollment))["rate"]
    if rate is None:
        return _criterion(
            C.ATTENDANCE, False, "Assiduité non calculable : aucune séance pointée.", threshold=threshold
        )
    rate = Decimal(str(rate)).quantize(RATE_PLACES)
    met = rate >= threshold
    detail = (
        f"Assiduité de {_percent(rate)} (seuil : {_percent(threshold)})."
        if met
        else f"Assiduité de {_percent(rate)} pour un seuil de {_percent(threshold)}."
    )
    return _criterion(C.ATTENDANCE, met, detail, threshold=threshold, value=rate)


def _assignments(enrollment, mandatory):
    total = len(mandatory)
    if not total:
        return _criterion(C.MANDATORY_ASSIGNMENTS, True, "Aucun devoir obligatoire publié.", done=0, total=0)
    submissions = {
        submission.assignment_id: submission
        for submission in Submission.objects.filter(
            enrollment=enrollment, assignment__in=mandatory
        ).select_related("grade")
    }
    missing = [
        {"id": assignment.pk, "title": assignment.title}
        for assignment in mandatory
        if not is_done(submissions.get(assignment.pk))
    ]
    done = total - len(missing)
    return _criterion(
        C.MANDATORY_ASSIGNMENTS,
        not missing,
        f"{done} devoir{_s(done)} obligatoire{_s(done)} rendu{_s(done)} sur {total}.",
        done=done,
        total=total,
        missing=missing,
    )


def _average(enrollment, minimum):
    value = average(list(published_grades_of(enrollment)))
    if value is None:
        return _criterion(C.AVERAGE, False, "Aucune note publiée.", threshold=minimum)
    met = value >= minimum
    detail = (
        f"Moyenne de {_on_twenty(value)} (minimum : {_on_twenty(minimum)})."
        if met
        else f"Moyenne de {_on_twenty(value)} pour un minimum de {_on_twenty(minimum)}."
    )
    return _criterion(C.AVERAGE, met, detail, threshold=minimum, value=value)


def _program(context):
    done, total = context.modules_done, context.modules_total
    if context.finished:
        return _criterion(C.PROGRAM, True, "Session clôturée.", done=done, total=total)
    if not total:
        return _criterion(C.PROGRAM, False, "Aucun module au programme de la session.", done=0, total=0)
    met = done == total
    return _criterion(
        C.PROGRAM,
        met,
        f"{done} module{_s(done)} terminé{_s(done)} sur {total}.",
        done=done,
        total=total,
    )


def eligibility(enrollment, context: CohortContext | None = None, kind=CertificateKind.ACHIEVEMENT) -> dict:
    """Critères applicables à l'inscription, avec valeur constatée, élément manquant et synthèse.

    Attestation de réussite : tous les critères définis pour la formation. Attestation de participation :
    seulement l'assiduité et le programme achevé (`PARTICIPATION_CRITERIA`), s'ils sont définis.
    """
    context = context or cohort_context(enrollment.cohort)
    criteria = context.criteria
    results = []
    if criteria.min_attendance_rate is not None:
        results.append(_attendance(enrollment, criteria.min_attendance_rate))
    if criteria.require_mandatory_assignments:
        results.append(_assignments(enrollment, context.mandatory))
    if criteria.min_average is not None:
        results.append(_average(enrollment, criteria.min_average))
    if criteria.require_program_completion:
        results.append(_program(context))
    if kind == CertificateKind.PARTICIPATION:
        results = [item for item in results if item["code"] in PARTICIPATION_CRITERIA]
    return {"criteria": results, "all_met": all(item["met"] for item in results)}


def participation_met(result: dict) -> bool:
    """Synthèse de la participation, déduite du résultat complet (évite un second calcul)."""
    return all(item["met"] for item in result["criteria"] if item["code"] in PARTICIPATION_CRITERIA)


def snapshot(result: dict, evaluated_at) -> dict:
    """Forme JSON figée à la délivrance : valeurs décimales en texte."""

    def plain(value):
        return str(value) if isinstance(value, Decimal) else value

    return {
        "evaluated_at": evaluated_at.isoformat(),
        "all_met": result["all_met"],
        "criteria": [{key: plain(value) for key, value in item.items()} for item in result["criteria"]],
    }
