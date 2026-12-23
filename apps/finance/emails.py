"""E-mails des finances (décision du 23/12/2026) : reçu en PDF, rappels de paiement.

Le destinataire est toujours l'adresse du compte de l'apprenant : aucune adresse libre n'est acceptée, pour
qu'un document ne parte jamais chez un tiers. Chaque envoi est inscrit au journal des e-mails (`EmailLog`).
"""

from django.utils import translation

from common.choices import EmailKind
from common.mail import EmailDelivery, contact_context, frontend_link, send_templated
from common.pdf import pdf_bytes

LEARNER_PAYMENTS = "/espace/apprenant/paiements"


def _amount(value) -> str:
    from apps.communications.events import amount_label

    return amount_label(value)


def send_receipt(receipt) -> str:
    """Envoie le reçu en pièce jointe. Renvoie le résultat de l'envoi (`EmailDelivery`)."""
    from .pdf import build_receipt

    payment = receipt.payment
    user = payment.enrollment.student.user
    if not user.email:
        return EmailDelivery.FAILED
    allocations = [
        {"label": item.installment.label, "amount": _amount(item.amount)}
        for item in payment.allocations.select_related("installment").order_by("installment__rank")
    ]
    with translation.override("fr"):
        return send_templated(
            subject=f"Votre reçu n° {receipt.number} — ELITE TECH ACADEMY",
            template="emails/finance/receipt",
            to=user.email,
            context={
                "user": user,
                "receipt": receipt,
                "payment": payment,
                "amount": _amount(payment.amount),
                "allocations": allocations,
                "course": payment.enrollment.session.course.title,
                "link": frontend_link(LEARNER_PAYMENTS),
                "contact": contact_context(),
            },
            kind=EmailKind.RECEIPT,
            target=receipt,
            attachments=[
                (
                    f"recu-{receipt.number}.pdf",
                    pdf_bytes(lambda b: build_receipt(b, receipt)),
                    "application/pdf",
                )
            ],
        )


def reminder_message(installment, *, remaining, overdue: bool) -> dict:
    """Message d'un rappel automatique, pour `common.mail.send_batch`."""
    user = installment.enrollment.student.user
    subject = (
        f"Paiement en retard : {installment.label}"
        if overdue
        else f"Rappel : échéance du {installment.due_date:%d/%m/%Y}"
    )
    return {
        "subject": f"{subject} — ELITE TECH ACADEMY",
        "template": "emails/finance/payment_reminder",
        "to": user.email,
        "context": {
            "user": user,
            "installment": installment,
            "remaining": _amount(remaining),
            "overdue": overdue,
            "course": installment.enrollment.session.course.title,
            "link": frontend_link(LEARNER_PAYMENTS),
            "contact": contact_context(),
        },
        "target": installment,
    }
