"""Attestation en PDF (ATT-003, ATT-004), A4 paysage, selon la charte (§10 et §20.1).

Logo couleur, encadrement bleu et orange, hiérarchie typographique institutionnelle ; nom, intitulé,
période, date, numéro et code de vérification, avec un QR code vers la page publique de vérification.
Tout le texte vient des données figées à la délivrance. Une attestation révoquée est barrée de la
mention « RÉVOQUÉE ».
"""

from urllib.parse import quote

from django.conf import settings
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph

from apps.certificates.choices import CertificateKind, CertificateStatus
from common import pdf

PAGE_WIDTH, PAGE_HEIGHT = landscape(A4)


def verification_url(code) -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/verifier-attestation?code={quote(code)}"


# Deux modèles (ATT-006) : même structure, formule et filet intérieur propres à chacun.
LEAD_IN = {
    CertificateKind.ACHIEVEMENT: "a suivi avec succès la formation",
    CertificateKind.PARTICIPATION: "a participé à la formation",
}


def _frame(canvas, kind):
    """Encadrement institutionnel : filet bleu foncé, puis filet intérieur orange (réussite) ou bleu
    (participation)."""
    canvas.setStrokeColor(pdf.BLUE_DARK)
    canvas.setLineWidth(5)
    canvas.rect(10 * mm, 10 * mm, PAGE_WIDTH - 20 * mm, PAGE_HEIGHT - 20 * mm)
    canvas.setStrokeColor(pdf.ORANGE if kind == CertificateKind.ACHIEVEMENT else pdf.BLUE)
    canvas.setLineWidth(1.2)
    canvas.rect(15 * mm, 15 * mm, PAGE_WIDTH - 30 * mm, PAGE_HEIGHT - 30 * mm)


def _centered(canvas, text, y, *, font="Helvetica", size=12, color=pdf.INK, width=PAGE_WIDTH - 80 * mm):
    """Texte centré, renvoyé à la ligne si nécessaire ; renvoie la hauteur occupée."""
    style = ParagraphStyle(
        "centered", fontName=font, fontSize=size, leading=size * 1.25, textColor=color, alignment=TA_CENTER
    )
    paragraph = Paragraph(pdf.esc(text), style)
    _, height = paragraph.wrap(width, PAGE_HEIGHT)
    paragraph.drawOn(canvas, (PAGE_WIDTH - width) / 2, y - height)
    return height


def _qr(canvas, value, x, y, size):
    widget = QrCodeWidget(value, barLevel="M")
    left, bottom, right, top = widget.getBounds()
    drawing = Drawing(size, size, transform=[size / (right - left), 0, 0, size / (top - bottom), 0, 0])
    drawing.add(widget)
    renderPDF.draw(drawing, canvas, x, y)


def build_certificate(buffer, certificate):
    canvas = Canvas(buffer, pagesize=(PAGE_WIDTH, PAGE_HEIGHT))
    canvas.setTitle(f"{certificate.document_label} {certificate.number}")
    canvas.setAuthor(pdf.ACADEMY_NAME)
    canvas.setSubject(certificate.document_label)
    _frame(canvas, certificate.kind)

    logo_width = 62 * mm
    pdf.draw_logo(canvas, (PAGE_WIDTH - logo_width) / 2, PAGE_HEIGHT - 48 * mm, logo_width)

    y = PAGE_HEIGHT - 58 * mm
    y -= _centered(
        canvas, certificate.document_label.upper(), y, font="Helvetica-Bold", size=24, color=pdf.BLUE_DARK
    )
    canvas.setStrokeColor(pdf.ORANGE)
    canvas.setLineWidth(1.6)
    canvas.line(PAGE_WIDTH / 2 - 20 * mm, y - 4 * mm, PAGE_WIDTH / 2 + 20 * mm, y - 4 * mm)
    y -= 13 * mm
    y -= _centered(canvas, f"{pdf.ACADEMY_NAME} atteste que", y, size=12, color=pdf.MUTED)
    y -= 4 * mm
    y -= _centered(canvas, certificate.holder_name, y, font="Helvetica-Bold", size=22, color=pdf.INK)
    y -= 5 * mm
    y -= _centered(canvas, LEAD_IN[certificate.kind], y, size=12, color=pdf.MUTED)
    y -= 3 * mm
    y -= _centered(canvas, certificate.course_title, y, font="Helvetica-Bold", size=16, color=pdf.BLUE)
    y -= 4 * mm
    period = f"du {pdf.day_label(certificate.period_start)} au {pdf.day_label(certificate.period_end)}"
    y -= _centered(canvas, period, y, size=12)
    if certificate.mention and certificate.kind == CertificateKind.ACHIEVEMENT:
        y -= 3 * mm
        _centered(
            canvas, f"Mention : {certificate.mention}", y, font="Helvetica-Bold", size=12, color=pdf.INK
        )

    # Bas de page : référence et vérification à gauche, signature à droite.
    left = 26 * mm
    canvas.setFillColor(pdf.INK)
    canvas.setFont("Helvetica", 9.5)
    canvas.drawString(left + 30 * mm, 46 * mm, f"Délivrée le {pdf.day_label(certificate.issued_at)}")
    canvas.drawString(left + 30 * mm, 40.5 * mm, f"N° {certificate.number}")
    canvas.setFont("Helvetica-Bold", 9.5)
    canvas.drawString(left + 30 * mm, 35 * mm, f"Code de vérification : {certificate.verification_code}")
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(pdf.MUTED)
    canvas.drawString(
        left + 30 * mm, 30 * mm, "Authenticité vérifiable en ligne, en scannant le code ci-contre"
    )
    canvas.drawString(left + 30 * mm, 26 * mm, verification_url(certificate.verification_code))
    _qr(canvas, verification_url(certificate.verification_code), left, 24 * mm, 26 * mm)

    signature_x = PAGE_WIDTH - 26 * mm - 70 * mm
    canvas.setFillColor(pdf.INK)
    canvas.setFont("Helvetica-Bold", 10)
    canvas.drawCentredString(signature_x + 35 * mm, 46 * mm, f"Pour {pdf.ACADEMY_NAME}")
    canvas.setFont("Helvetica", 8.5)
    canvas.setFillColor(pdf.MUTED)
    canvas.drawCentredString(signature_x + 35 * mm, 41 * mm, "Signature et cachet")
    canvas.setStrokeColor(pdf.LINE)
    canvas.setLineWidth(0.8)
    canvas.line(signature_x, 27 * mm, signature_x + 70 * mm, 27 * mm)

    if certificate.status == CertificateStatus.REVOKED:
        pdf.draw_watermark(canvas, PAGE_WIDTH, PAGE_HEIGHT, "RÉVOQUÉE")
    canvas.showPage()
    canvas.save()


def certificate_pdf_response(certificate):
    return pdf.pdf_response(
        lambda buffer: build_certificate(buffer, certificate), f"attestation-{certificate.number}.pdf"
    )
