"""Contenus du site public (API_DOCUMENTATION §16, WEB-001, WEB-005, WEB-006)."""

from django.db.models import Q
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.catalog.selectors import open_sessions
from common.models import AcademySettings
from common.permissions import ActionCapabilities

from . import services
from .choices import ContentStatus, FaqCategory, NewsKind, SeoPage, SiteTextKey
from .models import FaqEntry, HeroSlide, NewsItem, PageSeo, SiteText, Testimonial
from .serializers import (
    FaqEntrySerializer,
    HeroSlideSerializer,
    NewsItemSerializer,
    PageSeoSerializer,
    PublicFaqSerializer,
    PublicHeroSlideSerializer,
    PublicNewsDetailSerializer,
    PublicNewsSerializer,
    PublicTestimonialSerializer,
    SiteContentSerializer,
    SiteTextSerializer,
    SiteTextWriteSerializer,
    TestimonialSerializer,
)

MANAGE = ("content.manage",)
SOCIAL = (
    ("facebook", "facebook_url"),
    ("instagram", "instagram_url"),
    ("whatsapp", "whatsapp_url"),
    ("youtube", "youtube_url"),
)


# --- Site public ---------------------------------------------------------------------------------------


@extend_schema(tags=["Site public"])
class SiteContentView(APIView):
    """Tout le contenu éditorial publié, en une requête : le site l'affiche à la place de ses textes par
    défaut. Rien d'interne : ni brouillon, ni auteur, ni date d'accord d'un témoignage."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(summary="Contenus publiés du site", responses=SiteContentSerializer)
    def get(self, request):
        config = AcademySettings.load()
        published = Q(status=ContentStatus.PUBLISHED)
        context = {"request": request}
        data = {
            "contact": {
                "address": config.address,
                "phone": config.official_phone,
                "secondary_phone": config.secondary_phone,
                "email": config.official_email,
                "opening_hours": config.opening_hours,
            },
            "social": [
                {"id": key, "url": getattr(config, field)} for key, field in SOCIAL if getattr(config, field)
            ],
            "presentation_video_id": config.presentation_video_id,
            "texts": {
                text.key: {"title": text.title, "paragraphs": text.paragraphs}
                for text in SiteText.objects.all()
            },
            "faq_categories": [{"id": value, "label": label} for value, label in FaqCategory.choices],
            "faq": PublicFaqSerializer(FaqEntry.objects.filter(published), many=True).data,
            "testimonials": PublicTestimonialSerializer(
                Testimonial.objects.filter(published).select_related("course"), many=True, context=context
            ).data,
            "seo": {
                seo.page: {"title": seo.title, "description": seo.description}
                for seo in PageSeo.objects.exclude(title="", description="")
            },
            "news_count": NewsItem.objects.filter(published).count(),
            "slides": PublicHeroSlideSerializer(
                HeroSlide.objects.filter(published), many=True, context=context
            ).data,
            "applications": applications_state(),
        }
        return Response(data)


def applications_state() -> dict:
    """État des candidatures, lu sur les sessions ouvertes à la préinscription d'une formation publiée
    (aucune date de campagne n'est inventée : seules les sessions comptent)."""
    sessions = open_sessions().filter(course__publication_status="published")
    upcoming = sessions.filter(start_date__gte=timezone.localdate()).values_list("start_date", flat=True)
    return {
        "open": sessions.exists(),
        "sessions_count": sessions.count(),
        "next_start_date": upcoming.first(),
    }


@extend_schema(tags=["Site public"])
class PublicNewsViewSet(viewsets.ReadOnlyModelViewSet):
    """Actualités et événements publiés. `?kind=event&upcoming=true` : événements à venir, du plus proche au
    plus lointain."""

    authentication_classes = []
    permission_classes = [AllowAny]
    lookup_field = "slug"
    filter_backends = []

    def get_queryset(self):
        queryset = NewsItem.objects.filter(status=ContentStatus.PUBLISHED)
        kind = self.request.query_params.get("kind")
        if kind in NewsKind.values:
            queryset = queryset.filter(kind=kind)
        if self.request.query_params.get("upcoming") == "true":
            now = timezone.now()
            queryset = queryset.filter(
                Q(event_end__gte=now) | Q(event_end__isnull=True, event_start__gte=now), kind=NewsKind.EVENT
            ).order_by("event_start", "pk")
        return queryset

    def get_serializer_class(self):
        return PublicNewsDetailSerializer if self.action == "retrieve" else PublicNewsSerializer

    @extend_schema(
        summary="Actualités et événements publiés",
        parameters=[
            OpenApiParameter("kind", enum=NewsKind.values),
            OpenApiParameter("upcoming", bool, description="Événements à venir seulement"),
        ],
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(summary="Détail d'une actualité ou d'un événement publié")
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)


# --- Administration du contenu ---------------------------------------------------------------------------


class EditorialViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Brouillon, publication, retrait, suppression d'un brouillon : réservé à `content.manage`."""

    model = None
    permission_classes = [ActionCapabilities]
    required_capabilities = dict.fromkeys(
        ("list", "retrieve", "create", "partial_update", "destroy", "publish", "unpublish"), MANAGE
    )
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    filterset_fields = ["status"]

    def get_queryset(self):
        return self.model.objects.select_related("updated_by")

    def perform_create(self, serializer):
        serializer.instance = services.create_item(
            actor=self.request.user, model=self.model, data=serializer.validated_data, request=self.request
        )

    def perform_update(self, serializer):
        serializer.instance = services.update_item(
            actor=self.request.user,
            item=serializer.instance,
            data=serializer.validated_data,
            request=self.request,
        )

    def perform_destroy(self, instance):
        services.delete_item(actor=self.request.user, item=instance, request=self.request)

    @extend_schema(summary="Publier sur le site", request=None)
    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        item = services.publish_item(actor=request.user, item=self.get_object(), request=request)
        return Response(self.get_serializer(item).data)

    @extend_schema(summary="Retirer du site (retour en brouillon)", request=None)
    @action(detail=True, methods=["post"])
    def unpublish(self, request, pk=None):
        item = services.unpublish_item(actor=request.user, item=self.get_object(), request=request)
        return Response(self.get_serializer(item).data)


@extend_schema(tags=["Contenus du site"])
class FaqEntryViewSet(EditorialViewSet):
    model = FaqEntry
    serializer_class = FaqEntrySerializer
    filterset_fields = ["status", "category"]
    search_fields = ["question", "answer"]
    ordering_fields = ["position", "updated_at"]


@extend_schema(tags=["Contenus du site"])
class TestimonialViewSet(EditorialViewSet):
    model = Testimonial
    serializer_class = TestimonialSerializer
    search_fields = ["name", "quote"]
    ordering_fields = ["position", "updated_at"]

    def get_queryset(self):
        return super().get_queryset().select_related("course")


@extend_schema(tags=["Contenus du site"])
class HeroSlideViewSet(EditorialViewSet):
    """Diapositives de l'accueil : brouillon, publication, retrait, ordre."""

    model = HeroSlide
    serializer_class = HeroSlideSerializer
    filterset_fields = ["status", "kind"]
    search_fields = ["title", "text"]
    ordering_fields = ["position", "updated_at"]


@extend_schema(tags=["Contenus du site"])
class NewsItemViewSet(EditorialViewSet):
    model = NewsItem
    serializer_class = NewsItemSerializer
    filterset_fields = ["status", "kind"]
    search_fields = ["title", "summary"]
    ordering_fields = ["published_at", "updated_at", "event_start"]


@extend_schema(tags=["Contenus du site"])
class SiteTextView(APIView):
    """Textes institutionnels : liste des emplacements (avec ou sans texte enregistré), modification."""

    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": MANAGE}

    @extend_schema(summary="Textes du site", responses=SiteTextSerializer(many=True))
    def get(self, request):
        saved = {text.key: text for text in SiteText.objects.select_related("updated_by")}
        rows = [
            SiteTextSerializer(saved[value]).data
            if value in saved
            else {
                "key": value,
                "label": label,
                "title": "",
                "body": "",
                "updated_by": None,
                "updated_at": None,
            }
            for value, label in SiteTextKey.choices
        ]
        return Response(rows)


@extend_schema(tags=["Contenus du site"])
class SiteTextDetailView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"put": MANAGE}

    @extend_schema(
        summary="Enregistrer un texte du site", request=SiteTextWriteSerializer, responses=SiteTextSerializer
    )
    def put(self, request, key):
        if key not in SiteTextKey.values:
            return Response(
                {"detail": "Emplacement inconnu.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND
            )
        serializer = SiteTextWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        text = services.save_site_text(
            actor=request.user, key=key, request=request, **serializer.validated_data
        )
        return Response(SiteTextSerializer(text).data)


class _SeoWriteSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=70, allow_blank=True)
    description = serializers.CharField(max_length=170, allow_blank=True)


@extend_schema(tags=["Contenus du site"])
class PageSeoView(APIView):
    """Référencement des pages publiques. Un champ vide rend à la page son texte par défaut."""

    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": MANAGE}

    @extend_schema(summary="Référencement des pages", responses=PageSeoSerializer(many=True))
    def get(self, request):
        saved = {seo.page: seo for seo in PageSeo.objects.all()}
        rows = [
            PageSeoSerializer(saved[value]).data
            if value in saved
            else {"page": value, "label": label, "title": "", "description": "", "updated_at": None}
            for value, label in SeoPage.choices
        ]
        return Response(rows)


@extend_schema(tags=["Contenus du site"])
class PageSeoDetailView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"put": MANAGE}

    @extend_schema(
        summary="Enregistrer le référencement d'une page",
        request=_SeoWriteSerializer,
        responses=PageSeoSerializer,
    )
    def put(self, request, page):
        if page not in SeoPage.values:
            return Response(
                {"detail": "Page inconnue.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND
            )
        serializer = _SeoWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        seo = services.save_page_seo(
            actor=request.user,
            page=page,
            title=serializer.validated_data["title"].strip(),
            description=serializer.validated_data["description"].strip(),
            request=request,
        )
        return Response(PageSeoSerializer(seo).data)
