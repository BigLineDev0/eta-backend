"""Fichiers CSV pour un tableur (FIN-012, PIL-004), communs aux exports financiers et aux rapports.

Séparateur « ; » et encodage UTF-8 avec BOM : le fichier s'ouvre directement dans un tableur réglé en
français. Dates au format JJ/MM/AAAA. Les cellules qui commencent par `= + - @` sont neutralisées
(injection de formules). Chaque export est journalisé : il sort des données de la plateforme.
"""

import csv
import io

from django.http import HttpResponse
from django.utils import timezone

from common.audit import record_audit


def cell(value) -> str:
    text = "" if value is None else str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@") else text


def day(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "hour"):
        value = timezone.localtime(value)
    return value.strftime("%d/%m/%Y")


def percent(rate) -> str:
    """Taux (0 à 1) en pourcentage à une décimale, virgule française ; vide si non calculable."""
    if rate is None:
        return ""
    return f"{float(rate) * 100:.1f}".replace(".", ",") + " %"


def decimal_fr(value) -> str:
    return "" if value is None else str(value).replace(".", ",")


def csv_response(*, request, kind, columns, rows, action) -> HttpResponse:
    """Fichier `<kind>-AAAA-MM-JJ.csv`, inscrit au journal (`action`) avec ses lignes et ses filtres."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(columns)
    count = 0
    for row in rows:
        writer.writerow([cell(value) for value in row])
        count += 1
    filters = {key: value for key, value in request.query_params.dict().items() if value}
    record_audit(
        actor=request.user,
        action=action,
        after={"document": kind, "rows": count, "filters": filters},
        request=request,
    )
    stamp = timezone.localdate().strftime("%Y-%m-%d")
    response = HttpResponse("\ufeff" + buffer.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{kind}-{stamp}.csv"'
    response["Cache-Control"] = "private, no-store"
    return response
