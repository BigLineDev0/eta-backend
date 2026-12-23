"""E-mails des demandes (COM-005) : accusé de réception, alerte de l'équipe, décision d'admission.

Envoyés après la validation de la transaction, selon les réglages de l'administration
(`AcademySettings`). Chaque envoi automatique au candidat est rappelé dans l'historique de la demande.
"""

from django.utils import timezone, translation

from common.choices import EmailKind
from common.mail import EmailDelivery, contact_context, frontend_link, send_templated
from common.models import AcademySettings

from .choices import ActivityKind, LeadStatus

DECISION_EMAILS = {
    LeadStatus.ACCEPTED: (EmailKind.ADMISSION_ACCEPTED, "Votre demande {ref} est acceptée"),
    LeadStatus.WAITING: (EmailKind.ADMISSION_WAITING, "Votre demande {ref} est en liste d'attente"),
    LeadStatus.REFUSED: (EmailKind.ADMISSION_REFUSED, "Réponse à votre demande {ref}"),
}
OUTCOMES = {
    EmailDelivery.SENT: "envoyé",
    EmailDelivery.NOT_CONFIGURED: "non envoyé, aucun serveur d'envoi configuré",
    EmailDelivery.FAILED: "échec de l'envoi",
}
TEAM_LEAD_LINK = "/espace/equipe/demandes?demande={id}"


def _record(lead, label, delivery):
    from .models import LeadActivity

    LeadActivity.objects.create(
        lead=lead,
        kind=ActivityKind.EMAIL,
        occurred_at=timezone.now(),
        outcome=f"E-mail automatique : {OUTCOMES[delivery]}",
        text=label,
    )


def _send(*, lead, kind, subject, template, to, context):
    with translation.override("fr"):
        return send_templated(
            subject=f"{subject} — ELITE TECH ACADEMY",
            template=template,
            to=to,
            context={"lead": lead, "contact": contact_context(), **context},
            kind=kind,
            target=lead,
        )


def send_lead_received(lead) -> str | None:
    """Accusé de réception au candidat, puis alerte à l'adresse de l'équipe si elle est renseignée."""
    config = AcademySettings.load()
    delivery = None
    if config.email_lead_acknowledgment and lead.email:
        delivery = _send(
            lead=lead,
            kind=EmailKind.LEAD_RECEIVED,
            subject=f"Préinscription reçue ({lead.reference})",
            template="emails/admissions/lead_received",
            to=lead.email,
            context={},
        )
        _record(lead, "Accusé de réception de la préinscription", delivery)
    if config.lead_alert_email:
        _send(
            lead=lead,
            kind=EmailKind.LEAD_ALERT,
            subject=f"Nouvelle préinscription {lead.reference}",
            template="emails/admissions/lead_alert",
            to=config.lead_alert_email,
            context={"link": frontend_link(TEAM_LEAD_LINK.format(id=lead.pk))},
        )
    return delivery


def send_decision(lead) -> str | None:
    """Décision explicite au candidat. Le commentaire de la décision reste interne."""
    if lead.status not in DECISION_EMAILS or not lead.email:
        return None
    if not AcademySettings.load().email_admission_decisions:
        return None
    kind, subject = DECISION_EMAILS[lead.status]
    delivery = _send(
        lead=lead,
        kind=kind,
        subject=subject.format(ref=lead.reference),
        template="emails/admissions/decision",
        to=lead.email,
        context={"decision": lead.status},
    )
    _record(lead, EmailKind(kind).label, delivery)
    return delivery
