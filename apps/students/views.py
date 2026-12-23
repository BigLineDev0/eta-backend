"""Dossiers apprenants (`students/`), inscriptions (`enrollments/`), apprenants d'une promotion
(`cohorts/{id}/students/`) et inscriptions de l'apprenant connecté (`me/enrollments/`).

Contrat : API_DOCUMENTATION §6 et §7. Périmètre :
- équipe : tous les dossiers ; chaque consultation d'un dossier par la direction est journalisée ;
- formateur : apprenants de ses promotions (affectation en cours), identité réduite ;
- apprenant : ses propres inscriptions. Tout objet hors périmètre répond 404.
"""

from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.admissions.choices import ActivityKind, LeadStatus
from apps.admissions.models import LeadActivity
from apps.cohorts.models import Cohort
from apps.cohorts.views import taught_cohorts
from common.permissions import ActionCapabilities, IsStudent
from common.serializers import ReasonSerializer

from . import services
from .choices import ChangeField, EnrollmentStatus
from .filters import EnrollmentFilter, StudentFilter
from .models import Enrollment, EnrollmentStatusChange, StudentProfile
from .serializers import (
    AssignCohortSerializer,
    CohortStudentSerializer,
    EnrollmentCreateSerializer,
    EnrollmentSerializer,
    GroupEnrollmentSerializer,
    StudentListSerializer,
    StudentSerializer,
    StudentUpdateSerializer,
    TimelineEventSerializer,
    TrainerStudentSerializer,
)


def enrollment_queryset():
    return Enrollment.objects.select_related(
        "student__user", "session__course", "cohort", "confirmed_by"
    ).prefetch_related("installments")


def enrollment_context(user, **extra):
    """Échéancier visible par les finances et l'administration, et par l'apprenant pour lui-même."""
    return {
        "show_installments": user.kind == "student" or user.has_capability("finance.view"),
        "viewer": user,
        **extra,
    }


# --- Dossiers ---


@extend_schema(tags=["Apprenants et inscriptions"])
class StudentViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("student.view", "kind:trainer"),
        "retrieve": ("student.view", "kind:trainer"),
        "create": ("student.edit_admin",),
        "partial_update": ("student.edit_admin", "student.note_edit"),
        "timeline": ("student.timeline",),
    }
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_class = StudentFilter
    search_fields = ["reference", "user__first_name", "user__last_name", "user__email", "user__phone"]
    ordering_fields = ["created_at", "user__last_name"]

    def _is_trainer(self):
        return self.request.user.kind == "trainer"

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return StudentProfile.objects.none()
        enrollments = Enrollment.objects.select_related("session__course", "cohort").order_by(
            "-created_at", "-pk"
        )
        queryset = StudentProfile.objects.select_related("user", "origin_lead").order_by(
            "user__last_name", "user__first_name", "pk"
        )
        if self._is_trainer():
            mine = enrollments.filter(cohort__in=taught_cohorts(self.request.user)).exclude(
                status=EnrollmentStatus.CANCELLED
            )
            queryset = queryset.filter(pk__in=mine.values("student"))
            enrollments = mine
        return queryset.prefetch_related(
            Prefetch("enrollments", queryset=enrollments, to_attr="visible_enrollments")
        )

    def get_serializer_class(self):
        if not getattr(self, "swagger_fake_view", False) and self._is_trainer():
            return TrainerStudentSerializer
        return StudentListSerializer if self.action == "list" else StudentSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        user = self.request.user
        context["show_note"] = getattr(user, "is_authenticated", False) and user.has_capability(
            "student.note_view"
        )
        return context

    def _detail(self, profile, http_status=status.HTTP_200_OK):
        profile = self.get_queryset().get(pk=profile.pk)
        return Response(
            StudentSerializer(profile, context=self.get_serializer_context()).data, status=http_status
        )

    def retrieve(self, request, *args, **kwargs):
        profile = self.get_object()
        return Response(self.get_serializer(profile).data)

    @extend_schema(
        summary="Créer un dossier apprenant",
        description="Création manuelle, hors conversion d'une demande : compte sans mot de passe et "
        "lien d'invitation envoyé par e-mail. Ne crée aucune inscription.",
        request=StudentSerializer,
        responses={201: StudentSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = StudentSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        data.update(data.pop("user"))
        profile = services.create_student(actor=request.user, data=data, request=request)
        return self._detail(profile, status.HTTP_201_CREATED)

    @extend_schema(
        summary="Modifier un dossier",
        description="Finances et administration : identité, téléphone, ville, situation, niveau. "
        "Pédagogie : note interne. L'adresse e-mail (identifiant de connexion) ne se modifie pas ici.",
        request=StudentUpdateSerializer,
        responses=StudentSerializer,
    )
    def partial_update(self, request, *args, **kwargs):
        profile = self.get_object()
        serializer = StudentUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        fields = set(serializer.validated_data)
        user = request.user
        denied = set()
        if not user.has_capability("student.edit_admin"):
            denied |= fields & StudentUpdateSerializer.ADMIN_FIELDS
        if not user.has_capability("student.note_edit"):
            denied |= fields & StudentUpdateSerializer.NOTE_FIELDS
        if denied:
            raise PermissionDenied(f"Vous ne pouvez pas modifier : {', '.join(sorted(denied))}.")
        services.update_student(actor=user, profile=profile, data=serializer.validated_data)
        return self._detail(profile)

    @extend_schema(
        summary="Historique consolidé du dossier",
        description="Changements des inscriptions (statut, promotion) et échanges de la demande d'origine, "
        "du plus récent au plus ancien.",
        responses=TimelineEventSerializer(many=True),
    )
    @action(detail=True, methods=["get"])
    def timeline(self, request, pk=None):
        profile = self.get_object()
        return Response(TimelineEventSerializer(build_timeline(profile), many=True).data)


STATUS_LABELS = dict(EnrollmentStatus.choices)


def _change_label(change):
    if change.field == ChangeField.STATUS:
        before = STATUS_LABELS.get(change.from_value, change.from_value)
        after = STATUS_LABELS.get(change.to_value, change.to_value)
        return f"Inscription : {before} → {after}" if before else f"Inscription créée : {after}"
    if change.field == ChangeField.COHORT and not change.from_value:
        return f"Session : {change.to_value}"
    return f"{change.get_field_display()} : {change.from_value} → {change.to_value}"


def build_timeline(profile):
    events = []
    changes = EnrollmentStatusChange.objects.filter(enrollment__student=profile).select_related(
        "author", "enrollment"
    )
    for change in changes:
        events.append(
            {
                "at": change.created_at,
                "type": "enrollment_change",
                "label": _change_label(change),
                "detail": change.reason,
                "author": change.author,
                "enrollment": change.enrollment_id,
            }
        )
    lead_ids = set(profile.enrollments.exclude(origin_lead=None).values_list("origin_lead", flat=True))
    if profile.origin_lead_id:
        lead_ids.add(profile.origin_lead_id)
    activities = LeadActivity.objects.filter(lead_id__in=lead_ids).select_related("author", "lead")
    for activity in activities:
        label = activity.get_kind_display()
        if activity.kind == ActivityKind.STATUS_CHANGE:
            label = f"Demande {activity.lead.reference} : {LeadStatus(activity.to_status).label}"
        events.append(
            {
                "at": activity.occurred_at,
                "type": "lead_activity",
                "label": label,
                "detail": " — ".join(part for part in (activity.outcome, activity.text) if part),
                "author": activity.author,
                "enrollment": None,
            }
        )
    return sorted(events, key=lambda event: event["at"], reverse=True)


# --- Inscriptions ---


@extend_schema(tags=["Apprenants et inscriptions"])
class EnrollmentViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet
):
    serializer_class = EnrollmentSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("student.view", "kind:student"),
        "retrieve": ("student.view", "kind:student"),
        "create": ("enrollment.create",),
        "confirm": ("enrollment.confirm",),
        "group": ("enrollment.confirm",),
        "assign_cohort": ("enrollment.manage",),
        "suspend": ("enrollment.manage",),
        "resume": ("enrollment.manage",),
        "cancel": ("enrollment.manage",),
    }
    filterset_class = EnrollmentFilter
    search_fields = ["student__reference", "student__user__first_name", "student__user__last_name"]
    ordering_fields = ["created_at", "confirmed_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Enrollment.objects.none()
        queryset = enrollment_queryset().order_by("-created_at", "-pk")
        user = self.request.user
        if user.kind == "student":
            queryset = queryset.filter(student__user=user)
        return queryset

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if not getattr(self, "swagger_fake_view", False):
            context.update(enrollment_context(self.request.user))
        return context

    def _detail(self, enrollment, http_status=status.HTTP_200_OK):
        enrollment = enrollment_queryset().get(pk=enrollment.pk)
        return Response(
            EnrollmentSerializer(enrollment, context=self.get_serializer_context()).data, status=http_status
        )

    @extend_schema(
        summary="Créer une inscription (administration)",
        description="Inscription manuelle « par l'administration » (REGLES_METIER §3.1), au statut "
        "`pending`. Le parcours habituel reste la conversion d'une demande acceptée.",
        request=EnrollmentCreateSerializer,
        responses={201: EnrollmentSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = EnrollmentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        enrollment = services.create_enrollment(actor=request.user, **serializer.validated_data)
        return self._detail(enrollment, status.HTTP_201_CREATED)

    @extend_schema(
        summary="Inscrire des apprenants existants sur une session",
        description="Inscrit et confirme, en une fois, des apprenants déjà enregistrés (50 au plus). Tout "
        "ou rien : un refus (déjà inscrit, capacité, session fermée) n'en crée aucune et nomme l'apprenant. "
        "Aucun paiement n'intervient.",
        request=GroupEnrollmentSerializer,
        responses={201: EnrollmentSerializer(many=True)},
    )
    @action(detail=False, methods=["post"])
    def group(self, request):
        serializer = GroupEnrollmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        enrollments = services.enroll_students(
            actor=request.user, request=request, **serializer.validated_data
        )
        rows = enrollment_queryset().filter(pk__in=[item.pk for item in enrollments])
        data = EnrollmentSerializer(rows, many=True, context=self.get_serializer_context()).data
        return Response(data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Confirmer l'inscription",
        description="Action explicite, jamais déclenchée par un paiement. Copie les conditions de la "
        "session dans l'inscription (figées), génère l'échéancier et réactive le compte s'il le faut.",
        request=None,
    )
    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        enrollment = services.confirm(actor=request.user, enrollment=self.get_object(), request=request)
        return self._detail(enrollment)

    @extend_schema(
        summary="Affecter à une promotion",
        description="Promotion active de la même session. Un changement de promotion exige `reason`. "
        "Capacité atteinte : 409 `capacity_reached`, sauf `force_capacity` (fonction admin, avec motif).",
        request=AssignCohortSerializer,
    )
    @action(detail=True, methods=["post"], url_path="assign-cohort")
    def assign_cohort(self, request, pk=None):
        enrollment = self.get_object()
        serializer = AssignCohortSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.assign_cohort(actor=request.user, enrollment=enrollment, **serializer.validated_data)
        return self._detail(enrollment)

    def _with_reason(self, service):
        enrollment = self.get_object()
        serializer = ReasonSerializer(data=self.request.data)
        serializer.is_valid(raise_exception=True)
        service(actor=self.request.user, enrollment=enrollment, reason=serializer.validated_data["reason"])
        return self._detail(enrollment)

    @extend_schema(summary="Suspendre (motif obligatoire)", request=ReasonSerializer)
    @action(detail=True, methods=["post"])
    def suspend(self, request, pk=None):
        return self._with_reason(services.suspend)

    @extend_schema(summary="Reprendre après suspension", request=ReasonSerializer)
    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        return self._with_reason(services.resume)

    @extend_schema(
        summary="Annuler (motif obligatoire)",
        description="Avant le démarrage de la session seulement (409 `session_started` ensuite). "
        "Les échéances déjà générées ne sont pas annulées automatiquement.",
        request=ReasonSerializer,
    )
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self._with_reason(services.cancel)


# --- Apprenants d'une promotion ---


@extend_schema(tags=["Sessions"])
class CohortStudentsView(generics.ListAPIView):
    """Apprenants d'une promotion (inscriptions non annulées). Sans coordonnées pour un formateur."""

    serializer_class = CohortStudentSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("student.view", "kind:trainer")}
    pagination_class = None
    filter_backends = []

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Enrollment.objects.none()
        cohorts = Cohort.objects.all()
        if self.request.user.kind == "trainer":
            cohorts = cohorts.filter(pk__in=taught_cohorts(self.request.user))
        cohort = get_object_or_404(cohorts, pk=self.kwargs["pk"])
        return (
            Enrollment.objects.filter(cohort=cohort)
            .exclude(status=EnrollmentStatus.CANCELLED)
            .select_related("student__user")
            .order_by("student__user__last_name", "student__user__first_name", "pk")
        )

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["limited"] = getattr(self.request.user, "kind", None) == "trainer"
        return context


# --- Espace apprenant ---


@extend_schema(tags=["Espace apprenant"])
class MyEnrollmentsView(generics.ListAPIView):
    """Inscriptions de l'apprenant connecté (passées et en cours), avec conditions et échéancier."""

    serializer_class = EnrollmentSerializer
    permission_classes = [IsStudent]
    pagination_class = None
    filter_backends = []

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Enrollment.objects.none()
        return enrollment_queryset().filter(student__user=self.request.user).order_by("-created_at", "-pk")

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "show_installments": True}
