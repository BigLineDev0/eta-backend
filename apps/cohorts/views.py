"""Sessions (`sessions/`), promotions (`cohorts/`) et salles (`rooms/`). Contrat : API_DOCUMENTATION §4.

Périmètre : l'équipe voit tout ; un formateur ne voit que les sessions et promotions où il est
affecté (affectation en cours), sans conditions commerciales ; tout objet hors périmètre répond 404.
"""

from django.apps import apps
from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.catalog.selectors import open_sessions
from common.permissions import ActionCapabilities

from . import closure, services
from .filters import CohortFilter, SessionFilter
from .models import Cohort, CohortModule, CohortTrainer, Room, Session
from .serializers import (
    COMMERCIAL_FIELDS,
    ArchiveCohortSerializer,
    AssignmentSerializer,
    AssignTrainerSerializer,
    CloseCohortSerializer,
    ClosureCheckSerializer,
    CohortListSerializer,
    CohortSerializer,
    EndAssignmentSerializer,
    ModuleProgressSerializer,
    ModuleProgressUpdateSerializer,
    PublicOpenSessionSerializer,
    RoomSerializer,
    SessionSerializer,
    TrainerSessionSerializer,
)


def taught_cohorts(user):
    """Promotions où le formateur a une affectation en cours ou à venir."""
    return CohortTrainer.objects.active().filter(trainer__user=user).values("cohort")


class ReasonMixin:
    def reason(self):
        return str(self.request.data.get("reason", "") or "")


@extend_schema(tags=["Sessions"])
class SessionViewSet(
    ReasonMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("session.view", "kind:trainer"),
        "retrieve": ("session.view", "kind:trainer"),
        "create": ("session.edit",),
        # Finances : conditions commerciales seulement (contrôlé dans perform_update).
        "partial_update": ("session.edit", "session.edit_admin"),
        "destroy": ("session.edit",),
        "publish": ("session.edit",),
        "start": ("session.edit",),
        "suspend": ("session.edit",),
        "close": ("session.edit",),
        "archive": ("session.edit",),
    }
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    filterset_class = SessionFilter
    search_fields = ["label", "course__title"]
    ordering_fields = ["start_date", "created_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Session.objects.none()
        # Tri explicite : une requête agrégée (Count) ignore le tri par défaut du modèle.
        queryset = (
            Session.objects.select_related("course")
            .prefetch_related(Prefetch("cohorts", queryset=Cohort.objects.select_related("room")))
            .annotate(cohorts_count=Count("cohorts"))
            .order_by("-start_date", "course__title", "pk")
        )
        user = self.request.user
        if user.kind == "trainer":
            queryset = queryset.filter(cohorts__in=taught_cohorts(user)).distinct()
        return queryset

    def get_serializer_class(self):
        if getattr(self, "swagger_fake_view", False):
            return SessionSerializer
        return TrainerSessionSerializer if self.request.user.kind == "trainer" else SessionSerializer

    def _reload(self, session, http_status=status.HTTP_200_OK):
        session = self.get_queryset().get(pk=session.pk)
        return Response(
            SessionSerializer(session, context=self.get_serializer_context()).data, status=http_status
        )

    @extend_schema(
        summary="Créer une session",
        description="Conditions commerciales préremplies depuis la formation. Le groupe d'apprenants de la "
        "session est créé avec elle (une session = une promotion), avec l'organisation transmise "
        "(`room`, `weekdays`, `start_time`, `end_time`).",
    )
    def create(self, request, *args, **kwargs):
        serializer = SessionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        data.pop("reason", None)
        session = services.create_session(actor=request.user, course=data.pop("course"), data=data)
        return self._reload(session, status.HTTP_201_CREATED)

    @extend_schema(
        summary="Modifier une session",
        description="Après démarrage, dates et conditions exigent `reason`. "
        "Finances : conditions commerciales seulement.",
    )
    def partial_update(self, request, *args, **kwargs):
        session = self.get_object()
        serializer = SessionSerializer(session, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        data.pop("reason", None)
        if not request.user.has_capability("session.edit"):
            forbidden = set(data) - set(COMMERCIAL_FIELDS)
            if forbidden:
                fields = ", ".join(sorted(forbidden))
                raise PermissionDenied(f"Vous ne pouvez modifier que les conditions commerciales ({fields}).")
        services.update_session(actor=request.user, session=session, data=data, reason=self.reason())
        return self._reload(session)

    def perform_destroy(self, instance):
        services.delete_draft_session(actor=self.request.user, session=instance)

    def _transition(self, service, **kwargs):
        session = self.get_object()
        service(actor=self.request.user, session=session, **kwargs)
        return self._reload(session)

    @extend_schema(summary="Publier", request=None)
    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        return self._transition(services.publish_session)

    @extend_schema(summary="Démarrer", request=None)
    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        return self._transition(services.start_session)

    @extend_schema(summary="Suspendre (motif obligatoire)")
    @action(detail=True, methods=["post"])
    def suspend(self, request, pk=None):
        return self._transition(services.suspend_session, reason=self.reason())

    @extend_schema(
        summary="Terminer", description="Refusé (409) tant qu'une promotion de la session est active."
    )
    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        return self._transition(services.close_session, reason=self.reason())

    @extend_schema(summary="Archiver")
    @action(detail=True, methods=["post"])
    def archive(self, request, pk=None):
        return self._transition(services.archive_session, reason=self.reason())


@extend_schema(tags=["Sessions"])
class OpenSessionViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Sessions publiées et ouvertes à la préinscription, d'une formation publiée (formulaire public)."""

    authentication_classes = []
    permission_classes = [AllowAny]
    pagination_class = None
    serializer_class = PublicOpenSessionSerializer
    filter_backends = []

    def get_queryset(self):
        queryset = open_sessions().filter(course__publication_status="published").select_related("course")
        course = self.request.query_params.get("course")
        return queryset.filter(course__slug=course) if course else queryset

    @extend_schema(
        summary="Sessions ouvertes à la préinscription", description="Filtre facultatif `course` (slug)."
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)


@extend_schema(tags=["Sessions"])
class CohortViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("session.view", "kind:trainer"),
        "retrieve": ("session.view", "kind:trainer"),
        "partial_update": ("session.edit",),
        "assign_trainer": ("assignment.edit",),
        "end_assignment": ("assignment.edit",),
        "update_module": ("session.validate", "kind:trainer"),
        "closure": ("session.view",),
        "close": ("session.validate",),
        "archive": ("session.edit",),
    }
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_class = CohortFilter
    search_fields = ["name", "short_name", "session__course__title"]
    ordering_fields = ["name", "created_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Cohort.objects.none()
        current = Prefetch(
            "assignments",
            queryset=CohortTrainer.objects.active().select_related("trainer__user"),
            to_attr="current_assignments",
        )
        # Effectif : inscriptions qui occupent une place (le module des inscriptions en définit la liste).
        seats = apps.get_model("students", "Enrollment").SEAT_STATUSES
        queryset = (
            Cohort.objects.select_related("session__course", "room")
            .annotate(students_count=Count("enrollments", filter=Q(enrollments__status__in=seats)))
            .order_by("-session__start_date", "name", "pk")
        ).prefetch_related(
            current,
            Prefetch("assignments", queryset=CohortTrainer.objects.select_related("trainer__user")),
            Prefetch("module_progress", queryset=self._progress_queryset()),
        )
        user = self.request.user
        if user.kind == "trainer":
            queryset = queryset.filter(pk__in=taught_cohorts(user))
        return queryset

    @staticmethod
    def _progress_queryset():
        return CohortModule.objects.select_related("module").order_by("module__order")

    def get_serializer_class(self):
        return CohortListSerializer if self.action == "list" else CohortSerializer

    def _reload(self, cohort, http_status=status.HTTP_200_OK):
        cohort = self.get_queryset().get(pk=cohort.pk)
        return Response(
            CohortSerializer(cohort, context=self.get_serializer_context()).data, status=http_status
        )

    def partial_update(self, request, *args, **kwargs):
        cohort = self.get_object()
        serializer = CohortSerializer(cohort, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        services.update_cohort(actor=request.user, cohort=cohort, data=serializer.validated_data)
        return self._reload(cohort)

    @extend_schema(
        summary="Affecter un formateur",
        request=AssignTrainerSerializer,
        responses={201: AssignmentSerializer},
    )
    @action(detail=True, methods=["post"], url_path="trainers")
    def assign_trainer(self, request, pk=None):
        cohort = self.get_object()
        serializer = AssignTrainerSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        assignment = services.assign_trainer(actor=request.user, cohort=cohort, **serializer.validated_data)
        return Response(AssignmentSerializer(assignment).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Mettre fin à une affectation",
        request=EndAssignmentSerializer,
        responses=AssignmentSerializer,
    )
    @action(detail=True, methods=["post"], url_path=r"trainers/(?P<assignment_id>\d+)/end")
    def end_assignment(self, request, pk=None, assignment_id=None):
        cohort = self.get_object()
        assignment = get_object_or_404(cohort.assignments.select_related("trainer__user"), pk=assignment_id)
        serializer = EndAssignmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.end_assignment(actor=request.user, assignment=assignment, **serializer.validated_data)
        return Response(AssignmentSerializer(assignment).data)

    @extend_schema(
        summary="Avancement d'un module",
        request=ModuleProgressUpdateSerializer,
        responses=ModuleProgressSerializer,
    )
    @action(detail=True, methods=["patch"], url_path=r"modules/(?P<module_id>\d+)")
    def update_module(self, request, pk=None, module_id=None):
        cohort = self.get_object()
        progress = get_object_or_404(
            cohort.module_progress.select_related("module", "cohort"), module_id=module_id
        )
        serializer = ModuleProgressUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.set_module_progress(
            actor=request.user, progress=progress, status=serializer.validated_data["status"]
        )
        return Response(ModuleProgressSerializer(progress).data)

    @extend_schema(
        summary="État de la clôture",
        description="Éléments à régler avant de clôturer la promotion (parcours G, PIL-007) : appels non "
        "saisis, séances encore prévues, inscriptions en attente (bloquants) ; rendus sans note publiée "
        "(dérogation motivée possible). Rien n'est modifié.",
        responses=ClosureCheckSerializer,
    )
    @action(detail=True, methods=["get"])
    def closure(self, request, pk=None):
        return Response(ClosureCheckSerializer(closure.closure_check(self.get_object())).data)

    @extend_schema(
        summary="Clôturer une promotion",
        description="Refusée (409 `closure_blocked`, avec `pending`) tant qu'un élément bloquant reste ; "
        "`waiver_reason` obligatoire (400) si des rendus restent sans note publiée. Les inscriptions "
        "confirmées passent en parcours terminé ; les suspendues restent suspendues. Journalisée.",
        request=CloseCohortSerializer,
        responses=CohortSerializer,
    )
    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        cohort = self.get_object()
        serializer = CloseCohortSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        closure.close_cohort(
            actor=request.user,
            cohort=cohort,
            waiver_reason=serializer.validated_data.get("waiver_reason", ""),
        )
        return self._reload(cohort)

    @extend_schema(
        summary="Archiver une promotion clôturée",
        description="Promotion clôturée seulement ; ses données restent consultables (PIL-007).",
        request=ArchiveCohortSerializer,
        responses=CohortSerializer,
    )
    @action(detail=True, methods=["post"])
    def archive(self, request, pk=None):
        cohort = self.get_object()
        serializer = ArchiveCohortSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        closure.archive_cohort(
            actor=request.user, cohort=cohort, reason=serializer.validated_data.get("reason", "")
        )
        return self._reload(cohort)


@extend_schema(tags=["Sessions"])
class RoomViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Salles : gérées par l'administration, consultables par l'équipe."""

    serializer_class = RoomSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("session.view",),
        "retrieve": ("session.view",),
        "create": ("settings.manage",),
        "partial_update": ("settings.manage",),
    }
    http_method_names = ["get", "post", "patch", "head", "options"]
    queryset = Room.objects.all()
    pagination_class = None
    filter_backends = []
