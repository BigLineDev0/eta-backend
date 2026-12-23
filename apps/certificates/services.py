"""Délivrance et révocation des attestations (REGLES_METIER §8.2, §9).

- Délivrance (ATT-003) : pédagogie seulement, confirmation explicite, dérogation motivée si un
  critère manque ; numéro, code de vérification et critères constatés figés ; journal d'audit.
- Révocation (ATT-005) : motif obligatoire ; l'attestation reste vérifiable avec le statut
  « révoquée ». Rien n'est supprimé.
"""

import secrets

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.communications.events import amount_label
from apps.finance.selectors import outstanding_by_enrollment
from apps.students.models import Enrollment
from common.audit import record_audit
from common.exceptions import Conflict
from common.mail import after_commit
from common.models import AcademySettings
from common.sequences import next_number
from common.transitions import require_status

from .choices import (
    ISSUABLE_ENROLLMENT_STATUSES,
    PARTICIPATION_LABEL,
    VERIFICATION_ALPHABET,
    VERIFICATION_LENGTH,
    CertificateKind,
    CertificateStatus,
)
from .eligibility import criteria_of, eligibility, snapshot
from .models import Certificate


def new_verification_code() -> str:
    return "".join(secrets.choice(VERIFICATION_ALPHABET) for _ in range(VERIFICATION_LENGTH))


def normalize_code(value: str) -> str:
    """Saisie publique : majuscules, sans espaces ni tirets (le code peut être imprimé par groupes)."""
    return "".join(char for char in str(value or "").upper() if char not in " -")


def short_name(first_name: str, last_name: str) -> str:
    """« Awa N. » : prénom et initiale du nom (vérification publique, ATT-004)."""
    initial = last_name.strip()[:1].upper()
    return f"{first_name.strip()} {initial}." if initial else first_name.strip()


def numbering_code(course) -> str:
    """Code qui numérote les attestations : celui de la filière (WEB), décision du 21/12/2026 ; à défaut,
    le code de la formation (anciennes formations sans filière codée)."""
    category_code = getattr(course.category, "code", "")
    if category_code:
        return category_code
    return course.code.removeprefix("ETA-")


def certificate_number(code: str, year: int) -> str:
    """`ETA-{code}-{année}-{0001}` : une séquence par code (filière) et par année."""
    return f"ETA-{code}-{year}-{next_number(f'certificate:{code}', year):04d}"


@transaction.atomic
def issue(
    *, actor, enrollment, kind=CertificateKind.ACHIEVEMENT, waiver_reason="", mention="", request=None
) -> Certificate:
    """Délivre l'attestation du modèle choisi (`kind`), après examen des critères de ce modèle.

    Une attestation de participation ne porte pas de mention : elle ne sanctionne pas un résultat.
    """
    if kind == CertificateKind.PARTICIPATION and (mention or "").strip():
        raise ValidationError({"mention": "Une attestation de participation ne porte pas de mention."})
    enrollment = (
        Enrollment.objects.select_for_update()
        .select_related("student__user", "cohort__session__course")
        .get(pk=enrollment.pk)
    )
    if Certificate.objects.filter(enrollment=enrollment).exists():
        raise Conflict(
            "Une attestation a déjà été délivrée pour cette inscription.", code="certificate_exists"
        )
    if enrollment.cohort_id is None or enrollment.status not in ISSUABLE_ENROLLMENT_STATUSES:
        raise Conflict(
            "Une attestation se délivre pour une inscription confirmée ou un parcours terminé, rattaché à "
            f"une session (statut actuel : « {enrollment.get_status_display()} »).",
            code="enrollment_not_eligible",
        )
    outstanding = outstanding_by_enrollment([enrollment.pk])[enrollment.pk]
    if outstanding > 0:
        # Décision du 23/12/2026 : tout l'échéancier soldé, sans dérogation possible.
        raise Conflict(
            f"Frais de formation non soldés (reste {amount_label(outstanding)}) : l'attestation ne peut "
            "être délivrée qu'une fois tout l'échéancier réglé.",
            code="payment_outstanding",
        )
    now = timezone.now()
    result = eligibility(enrollment, kind=kind)
    waiver_reason = (waiver_reason or "").strip()
    if not result["all_met"] and not waiver_reason:
        missing = ", ".join(item["label"].lower() for item in result["criteria"] if not item["met"])
        raise Conflict(
            f"Critères non remplis ({missing}) : une dérogation motivée est nécessaire.",
            code="criteria_not_met",
        )
    if result["all_met"]:
        waiver_reason = ""  # aucune dérogation à consigner

    user, session = enrollment.student.user, enrollment.cohort.session
    course = session.course
    certificate = Certificate(
        enrollment=enrollment,
        number=certificate_number(numbering_code(course), timezone.localdate().year),
        holder_name=user.get_full_name(),
        holder_short_name=short_name(user.first_name, user.last_name),
        course_title=course.title,
        kind=kind,
        document_label=(
            PARTICIPATION_LABEL
            if kind == CertificateKind.PARTICIPATION
            else criteria_of(course).document_label
        ),
        period_start=session.start_date,
        period_end=session.end_date,
        mention=(mention or "").strip(),
        issued_at=now,
        issued_by=actor,
        criteria_snapshot={**snapshot(result, now), "payment_settled": True},
        waiver_reason=waiver_reason,
    )
    for _attempt in range(5):
        certificate.verification_code = new_verification_code()
        try:
            with transaction.atomic():
                certificate.save()
            break
        except IntegrityError:
            if Certificate.objects.filter(enrollment=enrollment).exists():
                raise Conflict(
                    "Une attestation a déjà été délivrée pour cette inscription.", code="certificate_exists"
                ) from None
    else:  # pragma: no cover - 31^12 combinaisons : collision répétée hautement improbable
        raise Conflict("Le code de vérification n'a pas pu être attribué. Réessayez.", code="code_collision")

    record_audit(
        actor=actor,
        action="certificate.issue",
        target=certificate,
        after={
            "number": certificate.number,
            "enrollment": enrollment.pk,
            "kind": kind,
            "waiver": bool(waiver_reason),
        },
        reason=waiver_reason,
        request=request,
    )
    if AcademySettings.load().email_certificates:
        certificate_id = certificate.pk
        after_commit(lambda: _send_by_id(certificate_id), background=True)
    return certificate


def _send_by_id(certificate_id):
    from . import emails

    return emails.send_certificate(
        Certificate.objects.select_related("enrollment__student__user").get(pk=certificate_id)
    )


def email_certificate(*, actor, certificate, request=None) -> str:
    """Envoi (ou nouvel envoi) de l'attestation à l'apprenant, à l'adresse de son compte."""
    from . import emails

    if certificate.status != CertificateStatus.ISSUED:
        raise Conflict(
            "Cette attestation est révoquée : elle n'est plus envoyée.", code="certificate_revoked"
        )
    if not certificate.enrollment.student.user.email:
        raise Conflict("L'apprenant n'a pas d'adresse e-mail.", code="no_email")
    delivery = emails.send_certificate(certificate)
    record_audit(
        actor=actor,
        action="certificate.email",
        target=certificate,
        after={"delivery": delivery},
        request=request,
    )
    return delivery


@transaction.atomic
def revoke(*, actor, certificate, reason, request=None) -> Certificate:
    certificate = Certificate.objects.select_for_update().get(pk=certificate.pk)
    require_status(certificate, (CertificateStatus.ISSUED,), action="révoquer")
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Le motif de la révocation est obligatoire."})
    certificate.status = CertificateStatus.REVOKED
    certificate.revoked_at, certificate.revoked_by, certificate.revoke_reason = timezone.now(), actor, reason
    certificate.save(update_fields=["status", "revoked_at", "revoked_by", "revoke_reason", "updated_at"])
    record_audit(
        actor=actor,
        action="certificate.revoke",
        target=certificate,
        before={"status": CertificateStatus.ISSUED},
        after={"status": CertificateStatus.REVOKED},
        reason=reason,
        request=request,
    )
    return certificate
