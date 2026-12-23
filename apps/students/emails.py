"""E-mails d'inscription (COM-005) : inscription enregistrée, inscription confirmée.

Envoyés après la validation de la transaction si l'administration les a activés (`AcademySettings`).
Un paiement ne déclenche aucun de ces e-mails : seule la confirmation par l'équipe le fait.
"""

from django.utils import translation

from common.choices import EmailKind
from common.mail import contact_context, frontend_link, send_templated
from common.models import AcademySettings

LEARNER_HOME = "/espace/apprenant"


def _send(enrollment, *, kind, subject, template, context=None):
    if not AcademySettings.load().email_enrollment_updates:
        return None
    user = enrollment.student.user
    if not user.email:
        return None
    with translation.override("fr"):
        return send_templated(
            subject=f"{subject} — ELITE TECH ACADEMY",
            template=template,
            to=user.email,
            context={
                "user": user,
                "session": enrollment.session,
                "cohort": enrollment.cohort,
                "link": frontend_link(LEARNER_HOME),
                "contact": contact_context(),
                **(context or {}),
            },
            kind=kind,
            target=enrollment,
        )


def send_enrollment_registered(enrollment):
    """Compte apprenant déjà existant : l'e-mail d'activation n'est pas renvoyé, celui-ci le remplace."""
    return _send(
        enrollment,
        kind=EmailKind.ENROLLMENT_REGISTERED,
        subject="Votre inscription est enregistrée",
        template="emails/students/enrollment_registered",
    )


def send_enrollment_confirmed(enrollment):
    user = enrollment.student.user
    return _send(
        enrollment,
        kind=EmailKind.ENROLLMENT_CONFIRMED,
        subject="Votre inscription est confirmée",
        template="emails/students/enrollment_confirmed",
        context={
            "installments": enrollment.installments.count(),
            "activated": user.has_usable_password(),
        },
    )
