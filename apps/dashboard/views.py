"""Tableaux de bord (API_DOCUMENTATION §14, PIL-001 à PIL-003).

Chaque route est fermée par une capacité ; le formateur n'y voit que ses promotions. Les indicateurs
sont recalculés à chaque appel à partir des données réelles : aucun chiffre stocké ni inventé.
"""

import calendar

from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from common.csv_export import csv_response
from common.permissions import ActionCapabilities

from . import reports, selectors
from .serializers import (
    DashboardQuerySerializer,
    DirectionDashboardSerializer,
    FinanceDashboardSerializer,
    PedagogyDashboardSerializer,
    TrainerDashboardSerializer,
)

TAG = "Tableaux de bord"
FILTERS = [
    OpenApiParameter("from", OpenApiTypes.DATE, description="Début ; absent : depuis l'ouverture."),
    OpenApiParameter("to", OpenApiTypes.DATE, description="Fin de période ; absent : aujourd'hui."),
    OpenApiParameter("course", OpenApiTypes.INT),
    OpenApiParameter("session", OpenApiTypes.INT),
    OpenApiParameter("cohort", OpenApiTypes.INT),
]


def read_filters(request, *, default_start=None) -> dict:
    """Filtres communs, validés côté serveur (`from` → `start`, `to` = aujourd'hui par défaut)."""
    params = {key: value for key, value in request.query_params.items() if value != ""}
    if "from" in params:
        params["start"] = params.pop("from")
    query = DashboardQuerySerializer(data=params)
    query.is_valid(raise_exception=True)
    data = query.validated_data
    start = data.get("start", default_start(data["to"]) if default_start else None)
    return {
        "start": start,
        "end": data["to"],
        "course": data.get("course"),
        "session": data.get("session"),
        "cohort": data.get("cohort"),
    }


def month_start(end):
    return end.replace(day=1)


@extend_schema(
    tags=[TAG],
    summary="Pilotage de la direction (PIL-001)",
    description="Effectifs, demandes (parcours et origines), présence, réussite, abandons (motifs agrégés), "
    "alertes, attestations délivrées, synthèse financière et évolution des six derniers mois. Chiffres "
    "agrégés uniquement, aucun nom d'apprenant. Un indicateur sans dénominateur vaut `null`.",
    parameters=FILTERS,
    responses=DirectionDashboardSerializer,
)
class DirectionDashboardView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("dashboard.global",)}

    def get(self, request):
        data = selectors.direction(**read_filters(request))
        return Response(DirectionDashboardSerializer(data).data)


@extend_schema(
    tags=[TAG],
    summary="Tableau de bord pédagogique (PIL-002)",
    description="Appels non saisis, séances du jour, alertes en cours, rendus à corriger, attestations à "
    "valider, et pour chaque promotion active : effectif, assiduité de la période, moyenne, réalisation.",
    parameters=FILTERS,
    responses=PedagogyDashboardSerializer,
)
class PedagogyDashboardView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("dashboard.pedagogy",)}

    def get(self, request):
        data = selectors.pedagogy(**read_filters(request))
        return Response(PedagogyDashboardSerializer(data).data)


@extend_schema(
    tags=[TAG],
    summary="Tableau de bord financier (PIL-002)",
    description="Synthèse de la période (mois en cours par défaut), paiements à vérifier, demandes à "
    "traiter, retards et derniers paiements. Les listes nominatives ne sont renvoyées qu'aux profils qui "
    "peuvent déjà les consulter (`finance.view`, `lead.view`) ; sinon elles valent `null`.",
    parameters=FILTERS,
    responses=FinanceDashboardSerializer,
)
class FinanceDashboardView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("dashboard.finance",)}

    def get(self, request):
        filters = read_filters(request, default_start=month_start)
        if "to" not in request.query_params and "from" not in request.query_params:
            today = timezone.localdate()
            filters["end"] = today.replace(day=calendar.monthrange(today.year, today.month)[1])
        user = request.user
        data = selectors.finance_dashboard(
            **filters,
            detailed=user.has_capability("finance.view"),
            with_leads=user.has_capability("lead.view"),
        )
        return Response(FinanceDashboardSerializer(data).data)


@extend_schema(
    tags=[TAG],
    summary="Mon tableau de bord formateur",
    description="Ses promotions actives (effectif, assiduité, moyenne, réalisation), appels à saisir, rendus "
    "à corriger, apprenants à suivre et prochaine séance. Limité aux promotions où il est affecté.",
    parameters=FILTERS[:2],
    responses=TrainerDashboardSerializer,
)
class TrainerDashboardView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("kind:trainer",)}

    def get(self, request):
        filters = read_filters(request)
        data = selectors.trainer(request.user, start=filters["start"], end=filters["end"])
        return Response(TrainerDashboardSerializer(data).data)


# --- Rapports exportables (PIL-004) ---

CSV_RESPONSE = {(200, "text/csv"): OpenApiTypes.BINARY}
CSV_FORMAT = "Séparateur « ; », UTF-8 avec BOM. Export journalisé (`report.export`)."


class ReportExportView(APIView):
    """Base des rapports CSV : filtres communs validés, fichier journalisé."""

    permission_classes = [ActionCapabilities]
    kind, columns = "", []

    def rows(self, filters):
        raise NotImplementedError

    def get(self, request):
        filters = read_filters(request)
        return csv_response(
            request=request,
            kind=self.kind,
            columns=self.columns,
            rows=self.rows(filters),
            action="report.export",
        )


@extend_schema(
    tags=[TAG],
    summary="Exporter les présences (CSV)",
    description="Une ligne par présence saisie : séance, promotion, apprenant, présence, commentaire. "
    f"Filtres : `from`, `to` (date de la séance), `course`, `session`, `cohort`. {CSV_FORMAT}",
    parameters=FILTERS,
    responses=CSV_RESPONSE,
)
class AttendanceExportView(ReportExportView):
    required_capabilities = {"get": ("attendance.view",)}
    kind, columns = "presences", reports.ATTENDANCE_COLUMNS

    def rows(self, filters):
        return reports.attendance_rows(reports.attendance_queryset(**filters))


@extend_schema(
    tags=[TAG],
    summary="Exporter les résultats (CSV)",
    description="Une ligne par apprenant de chaque promotion : présence, moyenne des notes publiées, "
    "devoirs rendus et manquants, attestation. Cumul depuis le début de la promotion : seuls `course`, "
    f"`session` et `cohort` s'appliquent. {CSV_FORMAT}",
    parameters=FILTERS[2:],
    responses=CSV_RESPONSE,
)
class ResultExportView(ReportExportView):
    required_capabilities = {"get": ("grade.view",)}
    kind, columns = "resultats", reports.RESULT_COLUMNS

    def rows(self, filters):
        scope = {key: filters[key] for key in ("course", "session", "cohort")}
        return reports.result_rows(reports.result_cohorts(**scope))


@extend_schema(
    tags=[TAG],
    summary="Exporter la vue globale (CSV)",
    description="Les indicateurs du pilotage de la direction, à plat (rubrique, indicateur, valeur), "
    f"pour la période et le périmètre demandés. Chiffres agrégés, aucun nom. {CSV_FORMAT}",
    parameters=FILTERS,
    responses=CSV_RESPONSE,
)
class OverviewExportView(ReportExportView):
    required_capabilities = {"get": ("dashboard.global",)}
    kind, columns = "vue-globale", reports.OVERVIEW_COLUMNS

    def rows(self, filters):
        return reports.overview_rows(selectors.direction(**filters))
