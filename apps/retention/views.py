"""Suivi du décrochage (`retention/`). Contrat : API_DOCUMENTATION §11.

Une alerte est une aide au suivi, jamais une sanction (CDC §10.6) : aucune route ne change le statut
d'une inscription, sauf la confirmation d'abandon par la pédagogie (`confirm-dropout/`).
"""

from django.core.exceptions import PermissionDenied
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.cohorts.views import taught_cohorts
from common.permissions import ActionCapabilities

from . import services
from .filters import AlertFilter
from .models import AlertRule, SupportAction
from .selectors import (
    actions_visible_to,
    alert_queryset,
    alert_stats,
    alerts_visible_to,
    detail_queryset,
    dropout_reasons,
)
from .serializers import (
    ActionCreateSerializer,
    ActionUpdateSerializer,
    AlertDetailSerializer,
    AlertEventSerializer,
    AlertExistenceSerializer,
    AlertListSerializer,
    AlertRuleSerializer,
    AlertStatsSerializer,
    AssignOwnerSerializer,
    ConfirmDropoutSerializer,
    ContactAttemptSerializer,
    DropoutReasonsSerializer,
    NoteSerializer,
    OpinionSerializer,
    PeriodScopeQuerySerializer,
    ReportSerializer,
    RuleUpdateSerializer,
    SupportActionSerializer,
    TransitionSerializer,
)

TAG = "Suivi du décrochage"
PERIOD_SCOPE = [
    OpenApiParameter("from", OpenApiTypes.DATE),
    OpenApiParameter("to", OpenApiTypes.DATE),
    OpenApiParameter("course", OpenApiTypes.INT),
    OpenApiParameter("session", OpenApiTypes.INT),
    OpenApiParameter("cohort", OpenApiTypes.INT),
]


def _period_scope(request):
    params = {key: value for key, value in request.query_params.items() if value != ""}
    if "from" in params:
        params["start"] = params.pop("from")
    query = PeriodScopeQuerySerializer(data=params)
    query.is_valid(raise_exception=True)
    data = query.validated_data
    return {
        "start": data.get("start"),
        "end": data.get("to"),
        "course": data.get("course"),
        "session": data.get("session"),
        "cohort": data.get("cohort"),
    }


@extend_schema(tags=[TAG])
class AlertViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = AlertListSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("alert.view", "alert.exists_view", "kind:trainer"),
        "retrieve": ("alert.view", "kind:trainer"),
        "create": ("alert.act", "kind:trainer"),
        "opinion": ("kind:trainer",),
        "contacts": ("alert.act", "kind:trainer"),
        "notes": ("alert.act", "kind:trainer"),
        "actions": ("alert.act", "kind:trainer"),
        "transition": ("alert.act",),
        "confirm_dropout": ("alert.act",),
        "assign": ("alert.act",),
        "stats": ("alert.stats",),
    }
    filterset_class = AlertFilter
    search_fields = ["enrollment__student__user__last_name", "enrollment__student__user__first_name"]
    ordering_fields = ["opened_at", "closed_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return alert_queryset().none()
        base = detail_queryset() if self.action != "list" else None
        return alerts_visible_to(self.request.user, base)

    def _full_view(self):
        user = self.request.user
        return user.kind == "trainer" or user.has_capability("alert.view")

    def get_serializer_class(self):
        if self.action == "list" and not self._full_view():
            return AlertExistenceSerializer
        return AlertDetailSerializer if self.action != "list" else AlertListSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        user = self.request.user
        context["confidential"] = getattr(user, "is_authenticated", False) and user.has_capability(
            "dropout.confidential"
        )
        return context

    def _detail(self, alert, code=status.HTTP_200_OK):
        fresh = detail_queryset().get(pk=alert.pk)
        return Response(AlertDetailSerializer(fresh, context=self.get_serializer_context()).data, status=code)

    @extend_schema(
        summary="Alertes de décrochage",
        description="Pédagogie, administration : toutes. Formateur : ses promotions. Finances : alertes "
        "ouvertes, sans état ni faits (existence seulement).",
        responses=AlertListSerializer(many=True),
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(
        summary="Détail d'une alerte",
        description="Faits observés, chronologie et plan d'accompagnement. Le motif d'interruption et le "
        "commentaire confidentiel ne sont renvoyés qu'à la pédagogie.",
        responses=AlertDetailSerializer,
    )
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @extend_schema(
        summary="Signaler une difficulté (ESP-006)",
        description="Crée une alerte « à traiter » (201), ou complète l'alerte ouverte de l'inscription "
        "(200) ; une alerte « à surveiller » passe alors « à traiter ». Inscription confirmée ou suspendue.",
        request=ReportSerializer,
        responses={201: AlertDetailSerializer, 200: AlertDetailSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = ReportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        enrollment = data["enrollment"]
        user = request.user
        if user.kind == "trainer" and not taught_cohorts(user).filter(cohort=enrollment.cohort_id).exists():
            raise ValidationError({"enrollment": ["Apprenant inconnu ou hors de vos sessions."]})
        alert, created = services.report(
            actor=user,
            enrollment=enrollment,
            signals=data["signals"],
            comment=data["comment"],
            request=request,
        )
        return self._detail(alert, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(
        summary="Avis du formateur (DEC-004)",
        description="Confirme, nuance ou conteste, avec un commentaire. Une contestation ne clôt pas "
        "l'alerte.",
        request=OpinionSerializer,
        responses={201: AlertEventSerializer},
    )
    @action(detail=True, methods=["post"])
    def opinion(self, request, pk=None):
        serializer = OpinionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        event = services.add_opinion(actor=request.user, alert=self.get_object(), **serializer.validated_data)
        return Response(AlertEventSerializer(event).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Tentative de contact (DEC-005)",
        description="Date, canal, résultat et auteur.",
        request=ContactAttemptSerializer,
        responses={201: AlertEventSerializer},
    )
    @action(detail=True, methods=["post"])
    def contacts(self, request, pk=None):
        serializer = ContactAttemptSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        event = services.add_contact(actor=request.user, alert=self.get_object(), **serializer.validated_data)
        return Response(AlertEventSerializer(event).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Ajouter une observation", request=NoteSerializer, responses={201: AlertEventSerializer}
    )
    @action(detail=True, methods=["post"])
    def notes(self, request, pk=None):
        serializer = NoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        event = services.add_note(actor=request.user, alert=self.get_object(), **serializer.validated_data)
        return Response(AlertEventSerializer(event).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Planifier une action d'accompagnement (DEC-007)",
        description="Action, responsable (équipe pédagogique ou formateur de la promotion), échéance.",
        request=ActionCreateSerializer,
        responses={201: SupportActionSerializer},
    )
    @action(detail=True, methods=["post"])
    def actions(self, request, pk=None):
        serializer = ActionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        created = services.add_action(
            actor=request.user, alert=self.get_object(), data=serializer.validated_data
        )
        return Response(SupportActionSerializer(created).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Changer l'état d'une alerte",
        description="Transitions du §7.3 (409 `invalid_transition` sinon). « Accompagnement » exige une "
        "action prévue (409 `no_planned_action`) ; une clôture exige un bilan (`reason`). Journalisé.",
        request=TransitionSerializer,
        responses=AlertDetailSerializer,
    )
    @action(detail=True, methods=["post"])
    def transition(self, request, pk=None):
        serializer = TransitionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        alert = services.transition(
            actor=request.user, alert=self.get_object(), request=request, **serializer.validated_data
        )
        return self._detail(alert)

    @extend_schema(
        summary="Confirmer l'abandon (§7.4)",
        description="Pédagogie seulement, depuis « Interruption à confirmer », après au moins une "
        "tentative de contact (409 `no_contact_attempt`). Motif dans la liste du CDC §10.5 (dont « motif "
        "non communiqué ») ; commentaire facultatif et confidentiel. L'inscription passe en `withdrawn` ; "
        "les échéances ne sont pas modifiées (décision des finances).",
        request=ConfirmDropoutSerializer,
        responses=AlertDetailSerializer,
    )
    @action(detail=True, methods=["post"], url_path="confirm-dropout")
    def confirm_dropout(self, request, pk=None):
        serializer = ConfirmDropoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        alert = services.confirm_dropout(
            actor=request.user, alert=self.get_object(), request=request, **serializer.validated_data
        )
        return self._detail(alert)

    @extend_schema(
        summary="Désigner le responsable", request=AssignOwnerSerializer, responses=AlertDetailSerializer
    )
    @action(detail=True, methods=["post"])
    def assign(self, request, pk=None):
        serializer = AssignOwnerSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        alert = services.assign(actor=request.user, alert=self.get_object(), **serializer.validated_data)
        return self._detail(alert)

    @extend_schema(
        summary="Synthèse des alertes (sans nom)",
        description="Alertes ouvertes par état ; alertes ouvertes et clôturées sur la période.",
        parameters=PERIOD_SCOPE,
        responses=AlertStatsSerializer,
    )
    @action(detail=False, methods=["get"], filter_backends=[], pagination_class=None)
    def stats(self, request):
        return Response(AlertStatsSerializer(alert_stats(**_period_scope(request))).data)


@extend_schema(tags=[TAG])
class SupportActionViewSet(mixins.UpdateModelMixin, viewsets.GenericViewSet):
    serializer_class = SupportActionSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {"partial_update": ("alert.act", "kind:trainer")}
    http_method_names = ["patch", "options"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return SupportAction.objects.none()
        return actions_visible_to(self.request.user)

    @extend_schema(
        summary="Mettre à jour une action d'accompagnement",
        description="Responsable de l'action ou pédagogie. Statut : prévue → réalisée ou annulée.",
        request=ActionUpdateSerializer,
        responses=SupportActionSerializer,
    )
    def partial_update(self, request, *args, **kwargs):
        support_action = self.get_object()
        user = request.user
        if not user.has_capability("alert.act") and support_action.owner_id != user.pk:
            raise PermissionDenied
        serializer = ActionUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = services.update_action(actor=user, action=support_action, data=serializer.validated_data)
        return Response(SupportActionSerializer(updated).data)


@extend_schema(tags=[TAG])
class AlertRuleViewSet(mixins.ListModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """Règles de signal (DEC-002) : inactives tant que la pédagogie n'a pas validé leurs seuils."""

    serializer_class = AlertRuleSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {"list": ("retention.rules",), "partial_update": ("retention.rules",)}
    http_method_names = ["get", "patch", "options"]
    lookup_field = "code"
    pagination_class = None
    filter_backends = []
    queryset = AlertRule.objects.select_related("updated_by").order_by("pk")

    @extend_schema(
        summary="Activer une règle ou modifier ses seuils",
        description="Paramètres contrôlés selon la règle. Journalisé (`retention_rule.update`). Les "
        "seuils se testent avant activation : "
        "`manage.py evaluate_retention_signals --dry-run --include-inactive`.",
        request=RuleUpdateSerializer,
        responses=AlertRuleSerializer,
    )
    def partial_update(self, request, *args, **kwargs):
        rule = self.get_object()
        serializer = RuleUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        rule = services.update_rule(
            actor=request.user, rule=rule, data=dict(serializer.validated_data), request=request
        )
        return Response(AlertRuleSerializer(rule).data)


@extend_schema(
    tags=[TAG],
    summary="Motifs d'abandon (DEC-008)",
    description="Répartition agrégée des motifs d'abandon confirmé, sans nom, tous les motifs listés.",
    parameters=PERIOD_SCOPE,
    responses=DropoutReasonsSerializer,
)
class DropoutReasonsView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("dropout.stats",)}

    def get(self, request):
        return Response(DropoutReasonsSerializer(dropout_reasons(**_period_scope(request))).data)
