"""Envoi de l'attestation en PDF à l'apprenant (décision du 23/12/2026).

Toujours à l'adresse du compte de l'apprenant, jamais à une adresse libre ; chaque envoi est inscrit au
journal des e-mails. Une attestation révoquée n'est pas envoyée.
"""

from urllib.parse import urlencode

from django.utils import translation

from common.choices import EmailKind
from common.mail import EmailDelivery, contact_context, frontend_link, send_templated
from common.pdf import pdf_bytes

LEARNER_CERTIFICATE = "/espace/apprenant/attestation"


def send_certificate(certificate) -> str:
    from .pdf import build_certificate

    user = certificate.enrollment.student.user
    if not user.email:
        return EmailDelivery.FAILED
    with translation.override("fr"):
        return send_templated(
            subject=f"{certificate.document_label} n° {certificate.number} — ELITE TECH ACADEMY",
            template="emails/certificates/certificate",
            to=user.email,
            context={
                "user": user,
                "certificate": certificate,
                "link": frontend_link(LEARNER_CERTIFICATE),
                "verify_link": frontend_link(
                    "/verifier-attestation?" + urlencode({"code": certificate.verification_code})
                ),
                "contact": contact_context(),
            },
            kind=EmailKind.CERTIFICATE,
            target=certificate,
            attachments=[
                (
                    f"attestation-{certificate.number}.pdf",
                    pdf_bytes(lambda b: build_certificate(b, certificate)),
                    "application/pdf",
                )
            ],
        )
