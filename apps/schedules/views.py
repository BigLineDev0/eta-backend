"""Séances (`seances/`) et planning de l'apprenant (`me/seances/`). Contrat : API_DOCUMENTATION §7, §8.

Périmètre : l'équipe consulte tout et la pédagogie planifie toutes les promotions ; un formateur
consulte et planifie ses promotions (affectation en cours) ; tout objet hors périmètre répond 404.
"""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.cohorts.views import taught_cohorts
from common.permissions import ActionCapabilities, IsStudent
from common.serializers import ReasonSerializer

from . import services
from .filters import SeanceFilter
from .selectors import seance_queryset, seances_of_student, seances_visible_to
from .serializers import (
    GenerateResultSerializer,
    GenerateSerializer,
    PostponeSerializer,
    SeanceResultSerializer,
    SeanceSerializer,
    SeanceUpdateSerializer,
    SeanceWriteSerializer,
    StudentSeanceSerializer,
)

DATE_RANGE = [
    OpenApiParameter("from", str, description="Date de début (AAAA-MM-JJ), incluse."),
    OpenApiParameter("to", str, description="Date de fin (AAAA-MM-JJ), incluse."),
]


@extend_schema(tags=["Séances et présences"])
class SeanceViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = SeanceSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("seance.view", "kind:trainer"),
        "retrieve": ("seance.view", "kind:trainer"),
        "create": ("seance.edit", "kind:trainer"),
        "partial_update": ("seance.edit", "kind:trainer"),
        "cancel": ("seance.edit", "kind:trainer"),
        "postpone": ("seance.edit", "kind:trainer"),
        "generate": ("seance.edit", "kind:trainer"),
    }
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_class = SeanceFilter
    search_fields = ["title", "module__title", "cohort__name"]
    ordering_fields = ["starts_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return seance_queryset().none()
        return seances_visible_to(self.request.user)

    def _check_cohort(self, cohort):
        """Un formateur ne planifie que pour ses promotions ; le message ne dit pas si la promotion existe."""
        user = self.request.user
        if user.kind == "trainer" and not taught_cohorts(user).filter(cohort=cohort.pk).exists():
            raise ValidationError({"cohort": ["Session inconnue ou hors de votre périmètre."]})

    def _result(self, seance, warnings, http_status=status.HTTP_200_OK):
        seance = seance_queryset().get(pk=seance.pk)
        seance.warnings = warnings
        return Response(SeanceResultSerializer(seance).data, status=http_status)

    @extend_schema(
        summary="Planifier une séance",
        description="Chevauchement pour la promotion ou le formateur : 409 `overlap`. Conflit de salle : "
        "avertissement dans `warnings`. Formateur par défaut : le formateur principal de la promotion.",
        request=SeanceWriteSerializer,
        responses={201: SeanceResultSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = SeanceWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        cohort = data.pop("cohort")
        self._check_cohort(cohort)
        seance, warnings = services.create_seance(actor=request.user, cohort=cohort, data=data)
        return self._result(seance, warnings, status.HTTP_201_CREATED)

    @extend_schema(
        summary="Modifier une séance à venir",
        request=SeanceUpdateSerializer,
        responses=SeanceResultSerializer,
    )
    def partial_update(self, request, *args, **kwargs):
        seance = self.get_object()
        serializer = SeanceUpdateSerializer(seance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        seance, warnings = services.update_seance(
            actor=request.user, seance=seance, data=serializer.validated_data
        )
        return self._result(seance, warnings)

    @extend_schema(
        summary="Annuler une séance",
        description="Motif obligatoire, journalisée. Impossible si l'appel est saisi. Les apprenants et le "
        "formateur sont notifiés (PLN-005), sans le motif.",
        request=ReasonSerializer,
        responses=SeanceSerializer,
    )
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        seance = self.get_object()
        serializer = ReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.cancel_seance(actor=request.user, seance=seance, reason=serializer.validated_data["reason"])
        return Response(SeanceSerializer(seance_queryset().get(pk=seance.pk)).data)

    @extend_schema(
        summary="Reporter une séance",
        description="Motif obligatoire, journalisé. La séance passe en « reportée » et une nouvelle séance "
        "liée est créée (réponse : la nouvelle séance).",
        request=PostponeSerializer,
        responses={201: SeanceResultSerializer},
    )
    @action(detail=True, methods=["post"])
    def postpone(self, request, pk=None):
        seance = self.get_object()
        serializer = PostponeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        replacement, warnings = services.postpone_seance(
            actor=request.user, seance=seance, **serializer.validated_data
        )
        return self._result(replacement, warnings, status.HTTP_201_CREATED)

    @extend_schema(
        summary="Générer les séances depuis le rythme de la promotion",
        description="Jours et heures habituels de la promotion, entre `from` et `to` (bornés aux dates de la "
        "session). Les créneaux en chevauchement sont écartés et listés. "
        "`dry_run=true` : aperçu sans création.",
        request=GenerateSerializer,
        responses=GenerateResultSerializer,
    )
    @action(detail=False, methods=["post"])
    def generate(self, request):
        serializer = GenerateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        self._check_cohort(data["cohort"])
        planned, skipped = services.generate_seances(
            actor=request.user,
            cohort=data["cohort"],
            start=data["from"],
            end=data["to"],
            dry_run=data["dry_run"],
        )
        result = {
            "dry_run": data["dry_run"],
            "created": 0 if data["dry_run"] else len(planned),
            "planned": [
                {"starts_at": s.starts_at, "ends_at": s.ends_at, "warnings": s.warnings} for s in planned
            ],
            "skipped": [
                {"starts_at": s.starts_at, "ends_at": s.ends_at, "reason": why} for s, why in skipped
            ],
        }
        code = status.HTTP_200_OK if data["dry_run"] else status.HTTP_201_CREATED
        return Response(GenerateResultSerializer(result).data, status=code)


@extend_schema(tags=["Espace apprenant"], parameters=DATE_RANGE)
class MySeancesView(generics.ListAPIView):
    """Planning de l'apprenant connecté : séances de ses promotions, annulées et reportées comprises."""

    serializer_class = StudentSeanceSerializer
    permission_classes = [IsStudent]
    pagination_class = None
    filter_backends = []

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return seance_queryset().none()
        queryset = seances_of_student(self.request.user)
        filterset = SeanceFilter(
            {k: v for k, v in self.request.query_params.items() if k in ("from", "to")}, queryset=queryset
        )
        if not filterset.is_valid():
            raise ValidationError(filterset.errors)
        return filterset.qs
