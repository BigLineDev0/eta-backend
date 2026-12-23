"""Reçu de paiement en PDF (FIN-006), A4 portrait, aux couleurs de la charte.

Le contenu reprend exactement les données du reçu (`finance/receipts/{number}/`) ; aucune donnée
interne (note, justificatif, auteur de la saisie) n'y figure. Le reçu d'un paiement annulé reste
consultable, barré de la mention « ANNULÉ ».
"""

from django.utils import timezone
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, Table, TableStyle

from apps.finance.choices import PaymentStatus
from common import pdf

PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 18 * mm
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN

LABEL = ParagraphStyle("label", fontName="Helvetica", fontSize=8, leading=11, textColor=pdf.MUTED)
VALUE = ParagraphStyle("value", fontName="Helvetica-Bold", fontSize=10.5, leading=14, textColor=pdf.INK)
BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=9.5, leading=13, textColor=pdf.INK)
BODY_RIGHT = ParagraphStyle("body-right", parent=BODY, alignment=TA_RIGHT)
HEAD = ParagraphStyle("head", fontName="Helvetica-Bold", fontSize=8.5, leading=11, textColor=pdf.BLUE_DARK)
HEAD_RIGHT = ParagraphStyle("head-right", parent=HEAD, alignment=TA_RIGHT)
SECTION = ParagraphStyle(
    "section", fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=pdf.BLUE_DARK, spaceAfter=6
)


def _field(label, value, *, markup=False):
    """Libellé et valeur ; la valeur est échappée sauf si elle contient un balisage déjà échappé."""
    text = (value if markup else pdf.esc(value)) or "—"
    return [Paragraph(label, LABEL), Paragraph(text, VALUE)]


def _header(canvas, doc, receipt):
    canvas.saveState()
    top = PAGE_HEIGHT - MARGIN
    pdf.draw_logo(canvas, MARGIN, top - 17 * mm, 48 * mm)
    canvas.setFillColor(pdf.BLUE_DARK)
    canvas.setFont("Helvetica-Bold", 17)
    canvas.drawRightString(PAGE_WIDTH - MARGIN, top - 7 * mm, "REÇU DE PAIEMENT")
    canvas.setFillColor(pdf.INK)
    canvas.setFont("Helvetica", 9.5)
    canvas.drawRightString(PAGE_WIDTH - MARGIN, top - 13 * mm, f"N° {receipt.number}")
    canvas.drawRightString(PAGE_WIDTH - MARGIN, top - 18 * mm, f"Émis le {pdf.day_label(receipt.issued_at)}")
    # Filet orange sous l'en-tête (accent de la charte).
    canvas.setStrokeColor(pdf.ORANGE)
    canvas.setLineWidth(1.6)
    canvas.line(MARGIN, top - 23 * mm, PAGE_WIDTH - MARGIN, top - 23 * mm)

    # Pied de page : coordonnées renseignées dans les paramètres, puis référence du document.
    canvas.setStrokeColor(pdf.LINE)
    canvas.setLineWidth(0.6)
    canvas.line(MARGIN, 20 * mm, PAGE_WIDTH - MARGIN, 20 * mm)
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(pdf.MUTED)
    lines = [pdf.ACADEMY_NAME, *pdf.academy_contact_lines()]
    for index, line in enumerate(lines[:3]):
        canvas.drawString(MARGIN, 15 * mm - index * 4 * mm, line)
    canvas.drawRightString(
        PAGE_WIDTH - MARGIN,
        15 * mm,
        f"Document produit le {pdf.day_label(timezone.now())} · page {doc.page}",
    )
    if receipt.payment.status == PaymentStatus.CANCELLED:
        pdf.draw_watermark(canvas, PAGE_WIDTH, PAGE_HEIGHT, "ANNULÉ")
    canvas.restoreState()


def build_receipt(buffer, receipt):
    payment = receipt.payment
    enrollment = payment.enrollment
    student = enrollment.student
    session = enrollment.session
    story = []

    if payment.status == PaymentStatus.CANCELLED:
        story += [
            Paragraph(
                "Ce paiement a été annulé : ce reçu reste consultable mais ne vaut plus justificatif.",
                ParagraphStyle("cancelled", parent=BODY, textColor=pdf.ALERT, fontName="Helvetica-Bold"),
            ),
            Spacer(1, 6 * mm),
        ]

    small = "<font name='Helvetica' size='9'>{}</font>"
    holder = f"{pdf.esc(student.user.get_full_name())}<br/>" + small.format(
        f"Dossier {pdf.esc(student.reference)}"
    )
    course = f"{pdf.esc(session.course.title)}<br/>" + small.format(pdf.esc(session.label))
    parties = Table(
        [[_field("Reçu de", holder, markup=True), _field("Formation", course, markup=True)]],
        colWidths=[CONTENT_WIDTH / 2] * 2,
    )
    parties.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story += [parties, Spacer(1, 7 * mm)]

    details = Table(
        [
            [
                _field("Date du paiement", pdf.day_label(payment.paid_on)),
                _field("Moyen de paiement", payment.method.label),
                _field("Référence de l'opération", payment.external_reference or "—"),
                _field("Référence interne", payment.reference),
            ]
        ],
        colWidths=[CONTENT_WIDTH / 4] * 4,
    )
    details.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), pdf.SURFACE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    story += [details, Spacer(1, 8 * mm), Paragraph("Imputation du paiement", SECTION)]

    rows = [
        [Paragraph("Échéance", HEAD), Paragraph("Date prévue", HEAD), Paragraph("Montant imputé", HEAD_RIGHT)]
    ]
    for allocation in payment.allocations.all():
        rows.append(
            [
                Paragraph(pdf.esc(allocation.installment.label), BODY),
                Paragraph(pdf.day_label(allocation.installment.due_date), BODY),
                Paragraph(pdf.amount_label(allocation.amount), BODY_RIGHT),
            ]
        )
    rows.append(
        [
            Paragraph("Montant reçu", ParagraphStyle("total", parent=VALUE, textColor=pdf.BLUE_DARK)),
            "",
            Paragraph(
                pdf.amount_label(payment.amount),
                ParagraphStyle("total-amount", parent=VALUE, alignment=TA_RIGHT, fontSize=12, leading=15),
            ),
        ]
    )
    table = Table(
        rows, colWidths=[CONTENT_WIDTH * 0.5, CONTENT_WIDTH * 0.25, CONTENT_WIDTH * 0.25], repeatRows=1
    )
    table.setStyle(
        TableStyle(
            [
                ("LINEBELOW", (0, 0), (-1, 0), 0.8, pdf.BLUE_DARK),
                ("LINEBELOW", (0, 1), (-1, -2), 0.4, pdf.LINE),
                ("LINEABOVE", (0, -1), (-1, -1), 1.2, pdf.ORANGE),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    story += [
        table,
        Spacer(1, 10 * mm),
        Paragraph(
            "Ce reçu atteste l'encaissement du montant indiqué. Il ne vaut pas confirmation d'admission.",
            ParagraphStyle("note", parent=BODY, textColor=pdf.MUTED, fontSize=8.5),
        ),
    ]

    doc = BaseDocTemplate(
        buffer,
        pagesize=A4,
        title=f"Reçu {receipt.number}",
        author=pdf.ACADEMY_NAME,
        subject="Reçu de paiement",
    )
    # Cadre sans marge intérieure : titres et tableaux s'alignent sur la marge du logo.
    frame = Frame(
        MARGIN,
        28 * mm,
        CONTENT_WIDTH,
        PAGE_HEIGHT - MARGIN - 30 * mm - 28 * mm,
        leftPadding=0,
        rightPadding=0,
        topPadding=0,
        bottomPadding=0,
    )
    doc.addPageTemplates(
        [PageTemplate(id="receipt", frames=[frame], onPage=lambda c, d: _header(c, d, receipt))]
    )
    doc.build(story)


def receipt_pdf_response(receipt):
    return pdf.pdf_response(lambda buffer: build_receipt(buffer, receipt), f"recu-{receipt.number}.pdf")
