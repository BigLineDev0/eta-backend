"""Lectures des attestations et de l'éligibilité, avec le périmètre de chaque type de compte.

- Équipe : pédagogie, administration et direction consultent le registre et l'éligibilité
  (`certificate.view`) ; seule la pédagogie délivre et révoque (`certificate.validate`).
- Formateur : éligibilité de ses promotions (affectation en cours), en lecture.
- Apprenant : ses propres inscriptions (`me/certificate/`).
"""

from django.db.models import QuerySet

from apps.cohorts.models import Cohort
from apps.cohorts.views import taught_cohorts
from apps.finance.selectors import outstanding_by_enrollment
from apps.learning.selectors import student_enrollments
from apps.students.models import Enrollment

from .choices import (
    ELIGIBILITY_ENROLLMENT_STATUSES,
    ISSUABLE_ENROLLMENT_STATUSES,
    CertificateStatus,
    EligibilityState,
)
from .eligibility import cohort_context, eligibility, participation_met
from .models import Certificate


def certificate_queryset() -> QuerySet:
    return Certificate.objects.select_related(
        "enrollment__student__user", "enrollment__cohort", "issued_by", "revoked_by"
    )


def cohorts_visible_to(user) -> QuerySet:
    cohorts = Cohort.objects.select_related("session__course")
    if user.has_capability("certificate.view"):
        return cohorts
    if user.kind == "trainer":
        return cohorts.filter(pk__in=taught_cohorts(user))
    return cohorts.none()


def state_of(enrollment, certificate, result, settled=True) -> str:
    """`settled` : échéancier soldé (None si le lecteur n'a pas à le savoir, un formateur)."""
    if certificate is not None:
        return (
            EligibilityState.ISSUED
            if certificate.status == CertificateStatus.ISSUED
            else EligibilityState.REVOKED
        )
    if enrollment.status == "withdrawn":
        return EligibilityState.INTERRUPTED
    if not result["all_met"]:
        return EligibilityState.INCOMPLETE
    return EligibilityState.PAYMENT_DUE if settled is False else EligibilityState.ELIGIBLE


def can_issue(enrollment, certificate, settled=True) -> bool:
    """Une attestation ne se délivre jamais tant que l'échéancier n'est pas soldé (23/12/2026), même
    par dérogation : la dérogation ne couvre que les critères pédagogiques."""
    return (
        certificate is None
        and enrollment.cohort_id is not None
        and enrollment.status in ISSUABLE_ENROLLMENT_STATUSES
        and settled is not False
    )


def payment_view(outstanding, viewer) -> dict:
    """Ce que le lecteur voit des paiements : un formateur rien ; la pédagogie, soldé ou non ; le
    montant restant, les finances et l'apprenant lui-même."""
    if viewer is None or viewer.kind == "trainer":
        return {"payment_settled": None, "payment_remaining": None}
    show_amount = viewer.kind == "student" or viewer.has_capability("finance.view")
    return {
        "payment_settled": outstanding <= 0,
        "payment_remaining": outstanding if show_amount else None,
    }


def _certificate_of(enrollment):
    try:
        return enrollment.certificate
    except Certificate.DoesNotExist:
        return None


def cohort_eligibility(cohort, viewer=None) -> dict:
    """Tableau « Attestations » d'une promotion : un rang par apprenant examiné (ATT-002)."""
    context = cohort_context(cohort)
    enrollments = list(
        Enrollment.objects.filter(cohort=cohort, status__in=ELIGIBILITY_ENROLLMENT_STATUSES)
        .select_related("student__user", "certificate")
        .order_by("student__user__last_name", "student__user__first_name", "pk")
    )
    outstanding = outstanding_by_enrollment([enrollment.pk for enrollment in enrollments])
    rows = []
    for enrollment in enrollments:
        certificate = _certificate_of(enrollment)
        result = eligibility(enrollment, context)
        payment = payment_view(outstanding[enrollment.pk], viewer)
        settled = payment["payment_settled"]
        rows.append(
            {
                "enrollment": enrollment.pk,
                "student": enrollment.student,
                "enrollment_status": enrollment.status,
                "state": state_of(enrollment, certificate, result, settled),
                "all_met": result["all_met"],
                "participation_met": participation_met(result),
                "waiver_required": not result["all_met"],
                "can_issue": can_issue(enrollment, certificate, settled),
                "criteria": result["criteria"],
                "certificate": certificate,
                **payment,
            }
        )
    return {
        "cohort": cohort,
        "course": cohort.session.course,
        "document_label": context.criteria.document_label,
        "rows": rows,
    }


def student_certificates(user) -> list[dict]:
    """`me/certificate/` : critères et attestation de chacune de mes inscriptions examinées."""
    result = []
    contexts = {}
    enrollments = list(
        student_enrollments(user)
        .filter(status__in=ELIGIBILITY_ENROLLMENT_STATUSES)
        .select_related("certificate")
    )
    outstanding = outstanding_by_enrollment([enrollment.pk for enrollment in enrollments])
    for enrollment in enrollments:
        if enrollment.cohort_id not in contexts:
            contexts[enrollment.cohort_id] = cohort_context(enrollment.cohort)
        certificate = _certificate_of(enrollment)
        outcome = eligibility(enrollment, contexts[enrollment.cohort_id])
        payment = payment_view(outstanding[enrollment.pk], user)
        result.append(
            {
                "enrollment": enrollment.pk,
                "course": enrollment.cohort.session.course,
                "cohort": enrollment.cohort,
                "enrollment_status": enrollment.status,
                "state": state_of(enrollment, certificate, outcome, payment["payment_settled"]),
                "all_met": outcome["all_met"],
                "criteria": outcome["criteria"],
                "certificate": certificate,
                **payment,
            }
        )
    return result
