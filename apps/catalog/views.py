"""Catalogue : routes publiques (`courses/`) et gestion interne (`catalog/courses/`).

Contrat : docs/API_DOCUMENTATION.md §3.
"""

from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from common.choices import DeliveryMode
from common.permissions import ActionCapabilities
from common.serializers import ReasonSerializer

from . import selectors, services
from .choices import CourseFormat, PublicationStatus
from .filters import CourseFilter, PublicCourseFilter
from .models import Category, Course, CourseProposal, Module
from .serializers import (
    CategorySerializer,
    CategoryWriteSerializer,
    CertificationCriteriaSerializer,
    CourseDuplicateSerializer,
    CourseListSerializer,
    CourseProposalSerializer,
    CourseSerializer,
    ModuleSerializer,
    ProposalReviewSerializer,
    ProposalWriteSerializer,
    PublicCategoryDetailSerializer,
    PublicCourseDetailSerializer,
    PublicCourseSerializer,
    ReorderSerializer,
)

FILTERS = inline_serializer(
    "CourseFilters",
    {
        "categories": CategorySerializer(many=True),
        "delivery_modes": inline_serializer(
            "DeliveryModeOption", {"id": serializers.CharField(), "label": serializers.CharField()}, many=True
        ),
        "formats": inline_serializer(
            "CourseFormatOption", {"id": serializers.CharField(), "label": serializers.CharField()}, many=True
        ),
        "levels": inline_serializer(
            "CourseLevelOption", {"id": serializers.CharField(), "label": serializers.CharField()}, many=True
        ),
    },
)


@extend_schema(tags=["Catalogue public"])
class PublicCourseViewSet(viewsets.ReadOnlyModelViewSet):
    """Formations publiées uniquement. Liste non paginée (catalogue court), comme le frontend l'attend."""

    authentication_classes = []
    permission_classes = [AllowAny]
    pagination_class = None
    lookup_field = "slug"
    filterset_class = PublicCourseFilter
    search_fields = ["title", "summary", "description"]
    ordering_fields = None

    def get_queryset(self):
        return selectors.public_courses(with_details=self.action == "retrieve")

    def get_serializer_class(self):
        return PublicCourseDetailSerializer if self.action == "retrieve" else PublicCourseSerializer

    @extend_schema(
        summary="Formations publiées",
        description="Filtres : `category` (filière), `type` (format), `level` (beginner, intermediate, "
        "advanced), `mode`, `featured`, `search`.",
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(
        summary="Détail public d'une formation", description="Avec le programme et les sessions ouvertes."
    )
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @extend_schema(
        summary="Filières, formats, niveaux et modalités",
        description="Options des filtres du catalogue. Seules les filières ayant une formation publiée "
        "sont listées.",
        responses=FILTERS,
    )
    @action(detail=False, methods=["get"], pagination_class=None, filterset_class=None)
    def categories(self, request):
        return Response(
            {
                "categories": CategorySerializer(selectors.public_categories(), many=True).data,
                "delivery_modes": [{"id": value, "label": label} for value, label in DeliveryMode.choices],
                "formats": [{"id": value, "label": label} for value, label in CourseFormat.choices],
                "levels": [
                    {"id": "beginner", "label": "Débutant"},
                    {"id": "intermediate", "label": "Intermédiaire"},
                    {"id": "advanced", "label": "Avancé"},
                ],
            }
        )


@extend_schema(tags=["Catalogue public"])
class PublicCategoryView(APIView):
    """Page publique d'une filière."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        operation_id="courses_category_page",
        summary="Page publique d'une filière",
        description="Présentation, public, admission, débouchés, parcours conseillés et outils. 404 si la "
        "filière n'a aucune formation publiée.",
        responses=PublicCategoryDetailSerializer,
    )
    def get(self, request, category_slug):
        category = get_object_or_404(selectors.public_categories(), slug=category_slug)
        return Response(PublicCategoryDetailSerializer(category).data)


@extend_schema(tags=["Catalogue (gestion)"])
class CategoryAdminViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Filières : lecture par l'équipe, textes de la page publique modifiés par l'administrateur."""

    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("catalog.view",),
        "retrieve": ("catalog.view",),
        "partial_update": ("content.manage",),
    }
    http_method_names = ["get", "patch", "head", "options"]
    serializer_class = PublicCategoryDetailSerializer
    pagination_class = None
    lookup_field = "slug"

    def get_queryset(self):
        published = Q(courses__publication_status=PublicationStatus.PUBLISHED)
        return Category.objects.annotate(courses_count=Count("courses", filter=published)).order_by(
            "order", "label"
        )

    @extend_schema(
        summary="Modifier les textes d'une filière",
        request=CategoryWriteSerializer,
        responses=PublicCategoryDetailSerializer,
    )
    def partial_update(self, request, *args, **kwargs):
        category = self.get_object()
        serializer = CategoryWriteSerializer(category, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        services.update_category(
            actor=request.user, category=category, data=serializer.validated_data, request=request
        )
        return Response(PublicCategoryDetailSerializer(self.get_queryset().get(pk=category.pk)).data)


@extend_schema(tags=["Catalogue (gestion)"])
class CourseViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Vue interne, brouillons et archives compris.

    Les formateurs voient seulement les formations de leurs promotions, en lecture.
    """

    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("catalog.view", "kind:trainer"),
        "retrieve": ("catalog.view", "kind:trainer"),
        "create": ("catalog.edit",),
        "partial_update": ("catalog.edit",),
        "destroy": ("catalog.edit",),
        "duplicate": ("catalog.edit",),
        "submit": ("catalog.edit",),
        "publish": ("catalog.publish",),
        "suspend": ("catalog.publish",),
        "archive": ("catalog.publish",),
        "certification_criteria": ("catalog.view", "certificate.validate"),
    }
    http_method_names = ["get", "post", "patch", "put", "delete", "head", "options"]
    filterset_class = CourseFilter
    search_fields = ["title", "code", "summary"]
    ordering_fields = ["order", "title", "updated_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Course.objects.none()
        return selectors.courses_visible_to(self.request.user)

    def get_serializer_class(self):
        return CourseListSerializer if self.action == "list" else CourseSerializer

    def perform_create(self, serializer):
        serializer.instance = services.create_course(actor=self.request.user, data=serializer.validated_data)

    def perform_update(self, serializer):
        serializer.instance = services.update_course(
            actor=self.request.user, course=serializer.instance, data=serializer.validated_data
        )

    def perform_destroy(self, instance):
        services.delete_draft_course(actor=self.request.user, course=instance)

    def _transition(self, service, with_reason=False):
        course = self.get_object()
        kwargs = {}
        if with_reason:
            reason = ReasonSerializer(data=self.request.data)
            reason.is_valid(raise_exception=True)
            kwargs["reason"] = reason.validated_data["reason"]
        service(actor=self.request.user, course=course, **kwargs)
        course.refresh_from_db()
        return Response(CourseSerializer(course, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Dupliquer une formation",
        description="Crée un brouillon avec la même fiche, le même programme et les mêmes conditions "
        "d'attestation. Les sessions et les inscriptions ne sont pas copiées. Journalisé (FOR-009).",
        request=CourseDuplicateSerializer,
        responses={201: CourseSerializer},
    )
    @action(detail=True, methods=["post"])
    def duplicate(self, request, pk=None):
        serializer = CourseDuplicateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        copy = services.duplicate_course(
            actor=request.user, course=self.get_object(), **serializer.validated_data
        )
        data = CourseSerializer(copy, context=self.get_serializer_context()).data
        return Response(data, status=status.HTTP_201_CREATED)

    @extend_schema(summary="Envoyer en relecture", request=None, responses=CourseSerializer)
    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        return self._transition(services.submit_course)

    @extend_schema(summary="Publier", request=None, responses=CourseSerializer)
    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        return self._transition(services.publish_course)

    @extend_schema(summary="Suspendre", request=ReasonSerializer, responses=CourseSerializer)
    @action(detail=True, methods=["post"])
    def suspend(self, request, pk=None):
        return self._transition(services.suspend_course, with_reason=True)

    @extend_schema(summary="Archiver", request=ReasonSerializer, responses=CourseSerializer)
    @action(detail=True, methods=["post"])
    def archive(self, request, pk=None):
        return self._transition(services.archive_course, with_reason=True)

    @extend_schema(
        summary="Critères d'attestation",
        methods=["GET"],
        responses=CertificationCriteriaSerializer,
    )
    @extend_schema(
        summary="Modifier les critères d'attestation",
        methods=["PUT"],
        request=CertificationCriteriaSerializer,
        responses=CertificationCriteriaSerializer,
    )
    @action(detail=True, methods=["get", "put"], url_path="certification-criteria")
    def certification_criteria(self, request, pk=None):
        course = self.get_object()
        if request.method == "GET":
            return Response(CertificationCriteriaSerializer(course.certification_criteria).data)
        if not request.user.has_capability("certificate.validate"):
            self.permission_denied(request)
        serializer = CertificationCriteriaSerializer(course.certification_criteria, data=request.data)
        serializer.is_valid(raise_exception=True)
        criteria = services.update_criteria(actor=request.user, course=course, data=serializer.validated_data)
        return Response(CertificationCriteriaSerializer(criteria).data)


@extend_schema(tags=["Catalogue (gestion)"])
class ModuleViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Programme d'une formation : `catalog/courses/{course_id}/modules/`."""

    serializer_class = ModuleSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("catalog.view", "kind:trainer"),
        "create": ("catalog.edit",),
        "partial_update": ("catalog.edit",),
        "destroy": ("catalog.edit",),
        "reorder": ("catalog.edit",),
    }
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    pagination_class = None
    filter_backends = []

    def get_course(self):
        if not hasattr(self, "_course"):
            courses = selectors.courses_visible_to(self.request.user)
            self._course = get_object_or_404(courses, pk=self.kwargs["course_pk"])
        return self._course

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Module.objects.none()
        # Lecture fraîche : la formation chargée garde en cache ses modules préchargés.
        return Module.objects.filter(course=self.get_course()).order_by("order")

    def perform_create(self, serializer):
        serializer.instance = services.add_module(course=self.get_course(), data=serializer.validated_data)

    def perform_update(self, serializer):
        serializer.instance = services.update_module(
            module=serializer.instance, data=serializer.validated_data
        )

    def perform_destroy(self, instance):
        services.delete_module(module=instance)

    @extend_schema(
        summary="Réordonner le programme", request=ReorderSerializer, responses=ModuleSerializer(many=True)
    )
    @action(detail=False, methods=["post"])
    def reorder(self, request, course_pk=None):
        serializer = ReorderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.reorder_modules(course=self.get_course(), module_ids=serializer.validated_data["modules"])
        return Response(ModuleSerializer(self.get_queryset(), many=True).data, status=status.HTTP_200_OK)


@extend_schema(tags=["Catalogue (gestion)"])
class CourseProposalViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Propositions de contenu des formateurs (le formateur propose, l'équipe publie).

    Un formateur voit et gère ses propres propositions, pour les formations de ses promotions ;
    l'équipe qui consulte le catalogue les voit toutes ; seule celle qui publie les accepte ou refuse.
    """

    serializer_class = CourseProposalSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("catalog.view", "kind:trainer"),
        "retrieve": ("catalog.view", "kind:trainer"),
        "create": ("kind:trainer",),
        "partial_update": ("kind:trainer",),
        "withdraw": ("kind:trainer",),
        "accept": ("catalog.publish",),
        "reject": ("catalog.publish",),
    }
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_fields = ["course", "status"]
    search_fields = []
    ordering_fields = ["created_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return CourseProposal.objects.none()
        user = self.request.user
        queryset = CourseProposal.objects.select_related("course", "author", "reviewed_by")
        if user.kind == "trainer":
            return queryset.filter(author=user)
        return queryset if user.kind == "staff" else queryset.none()

    def _result(self, proposal, code=status.HTTP_200_OK):
        return Response(CourseProposalSerializer(self.get_queryset().get(pk=proposal.pk)).data, status=code)

    @extend_schema(
        summary="Proposer une modification du contenu",
        description="Formateur, pour une formation de ses promotions : champs de la fiche (`fields`) et "
        "modules (`modules`, `id` vide pour un nouveau module). Rien ne change sur la formation avant "
        "l'acceptation. Une seule proposition à relire par formateur et par formation (409 "
        "`proposal_pending`).",
        request=ProposalWriteSerializer,
        responses={201: CourseProposalSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = ProposalWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        course = data.get("course")
        if course is None or not selectors.courses_visible_to(request.user).filter(pk=course.pk).exists():
            raise ValidationError({"course": ["Formation inconnue ou hors de vos sessions."]})
        proposal = services.submit_proposal(
            actor=request.user,
            course=course,
            message=data.get("message", ""),
            fields=data["fields"],
            modules=data["modules"],
        )
        return self._result(proposal, status.HTTP_201_CREATED)

    @extend_schema(summary="Modifier sa proposition", request=ProposalWriteSerializer)
    def partial_update(self, request, *args, **kwargs):
        serializer = ProposalWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        proposal = services.update_proposal(
            actor=request.user,
            proposal=self.get_object(),
            message=data.get("message"),
            fields=data["fields"],
            modules=data["modules"],
        )
        return self._result(proposal)

    @extend_schema(summary="Retirer sa proposition", request=None)
    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        return self._result(services.withdraw_proposal(actor=request.user, proposal=self.get_object()))

    @extend_schema(
        summary="Accepter une proposition",
        description="Applique les modifications à la formation, sans changer son état de publication. "
        "409 `proposal_outdated` si la formation a changé depuis la proposition. Journalisé.",
        request=ProposalReviewSerializer,
    )
    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        note = ProposalReviewSerializer(data=request.data)
        note.is_valid(raise_exception=True)
        proposal = services.accept_proposal(
            actor=request.user, proposal=self.get_object(), note=note.validated_data["note"], request=request
        )
        return self._result(proposal)

    @extend_schema(
        summary="Refuser une proposition", description="`note` obligatoire.", request=ProposalReviewSerializer
    )
    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        note = ProposalReviewSerializer(data=request.data)
        note.is_valid(raise_exception=True)
        proposal = services.reject_proposal(
            actor=request.user, proposal=self.get_object(), note=note.validated_data["note"], request=request
        )
        return self._result(proposal)
