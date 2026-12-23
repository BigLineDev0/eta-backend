"""Socle des documents PDF de l'académie (reçus, attestations), avec ReportLab.

- Couleurs et logo officiels de la charte : le logo est le fichier couleur du pack, réduit
  proportionnellement (`assets/brand/`), jamais redessiné ni recoloré.
- Polices : Helvetica, standard des lecteurs PDF (aucun fichier à embarquer). Les polices de la charte
  (Montserrat, Inter) demandent leurs fichiers TTF : à ajouter dans `assets/fonts/` si l'académie le souhaite.
- Les coordonnées de l'académie viennent des paramètres (`AcademySettings`) et ne sont affichées que si
  elles sont renseignées : elles ne sont jamais inventées.
- Les documents sont produits à la demande à partir de données figées (reçu, attestation) : rien n'est
  stocké, le même document est donc reproduit à l'identique.
"""

from decimal import Decimal
from functools import cache
from io import BytesIO
from xml.sax.saxutils import escape

from django.conf import settings
from django.http import HttpResponse
from django.utils import formats, timezone, translation
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader

ACADEMY_NAME = "ELITE TECH ACADEMY"
LOGO_PATH = settings.BASE_DIR / "assets" / "brand" / "logo-horizontal-couleur.png"

BLUE_DARK = HexColor("#003088")
BLUE = HexColor("#0840B8")
ORANGE = HexColor("#F87800")
INK = HexColor("#1F2937")
MUTED = HexColor("#6B7280")
LINE = HexColor("#D9DEE8")
SURFACE = HexColor("#F4F6FA")
ALERT = HexColor("#B42318")

NBSP = " "


def esc(value) -> str:
    """Texte saisi par l'équipe ou l'apprenant, inséré dans un paragraphe ReportLab (balisage XML)."""
    return escape(str(value or ""))


def day_label(value) -> str:
    """« 12 janvier 2027 »."""
    if value is None:
        return ""
    if hasattr(value, "tzinfo"):
        value = timezone.localtime(value).date()
    with translation.override("fr"):
        return formats.date_format(value, "j F Y")


def amount_label(value) -> str:
    """« 7 500 FCFA » (espaces insécables, montant entier)."""
    amount = int(Decimal(value).quantize(Decimal("1")))
    return f"{amount:,}".replace(",", NBSP) + f"{NBSP}FCFA"


def academy_contact_lines() -> list[str]:
    from common.models import AcademySettings

    config = AcademySettings.load()
    lines = [" ".join(config.address.split())] if config.address.strip() else []
    contact = " · ".join(value for value in (config.official_phone, config.official_email) if value)
    return [*lines, contact] if contact else lines


@cache
def _logo():
    """Logo lu une fois ; ses proportions viennent du fichier, pour ne jamais le déformer."""
    reader = ImageReader(str(LOGO_PATH))
    width, height = reader.getSize()
    return reader, width / height


def logo_height(width) -> float:
    return width / _logo()[1]


def draw_logo(canvas, x, y, width):
    """Logo couleur, ancré en bas à gauche, à la largeur donnée et à ses proportions d'origine."""
    reader, _ = _logo()
    canvas.drawImage(reader, x, y, width=width, height=logo_height(width), mask="auto")


def draw_watermark(canvas, page_width, page_height, text):
    """Mention diagonale (« ANNULÉ », « RÉVOQUÉE ») : le document reste lisible mais ne peut pas servir."""
    canvas.saveState()
    canvas.setFillColor(ALERT)
    canvas.setFillAlpha(0.14)
    canvas.setFont("Helvetica-Bold", 96)
    canvas.translate(page_width / 2, page_height / 2)
    canvas.rotate(30)
    canvas.drawCentredString(0, -30, text)
    canvas.restoreState()


def pdf_bytes(build) -> bytes:
    """Contenu du document, pour une pièce jointe d'e-mail."""
    buffer = BytesIO()
    build(buffer)
    return buffer.getvalue()


def pdf_response(build, filename, *, inline=True) -> HttpResponse:
    """Construit le document dans un tampon mémoire et le renvoie, sans mise en cache partagée."""
    buffer = BytesIO()
    build(buffer)
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    disposition = "inline" if inline else "attachment"
    response["Content-Disposition"] = f'{disposition}; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
