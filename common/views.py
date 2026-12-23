import django_filters
from django.db import connection
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import generics, serializers, status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import NoAuthentication, enforce_csrf
from .choices import EmailKind
from .mail import EmailDelivery, send_templated
from .models import AcademySettings, EmailLog
from .permissions import ActionCapabilities
from .serializers import AcademySettingsSerializer, EmailLogSerializer, TestEmailSerializer
from .services import update_academy_settings


class PublicWriteView(APIView):
    """Route publique qui accepte des écritures : protégée contre la falsification de requête (CSRF).

    Le frontend appelle `GET auth/csrf/` une fois, puis envoie l'en-tête `X-CSRFToken`. Un refus
    reste un 401 (et non un 403) grâce à `NoAuthentication`.
    """

    authentication_classes = [NoAuthentication]
    permission_classes = [AllowAny]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            enforce_csrf(request._request)


@extend_schema(
    tags=["Technique"],
    summary="État du service",
    description="Vérifie que l'API répond et que la base de données est joignable. Aucune donnée métier.",
    responses={
        200: inline_serializer("Health", {"status": serializers.CharField()}),
        503: inline_serializer("HealthDown", {"status": serializers.CharField()}),
    },
)
@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:  # noqa: BLE001 — tout échec de connexion signifie « indisponible »
        return Response({"status": "unavailable"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response({"status": "ok"})


@extend_schema(tags=["Administration"])
class AcademySettingsView(APIView):
    """Paramètres de l'académie : coordonnées des documents, échéances, vérification, fichiers."""

    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("settings.manage",), "patch": ("settings.manage",)}

    @extend_schema(summary="Paramètres de l'académie", responses=AcademySettingsSerializer)
    def get(self, request):
        return Response(AcademySettingsSerializer(AcademySettings.load()).data)

    @extend_schema(
        summary="Modifier les paramètres de l'académie",
        description="Journalisé (`academy_settings.update`) avec les valeurs avant et après.",
        request=AcademySettingsSerializer,
        responses=AcademySettingsSerializer,
    )
    def patch(self, request):
        serializer = AcademySettingsSerializer(AcademySettings.load(), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        config = update_academy_settings(actor=request.user, data=serializer.validated_data, request=request)
        return Response(AcademySettingsSerializer(config).data)


@extend_schema(tags=["Administration"])
class TestEmailView(APIView):
    """Message de contrôle envoyé à l'administrateur connecté, jamais à une autre adresse."""

    permission_classes = [ActionCapabilities]
    required_capabilities = {"post": ("settings.manage",)}

    @extend_schema(
        summary="Envoyer un message de contrôle",
        description="Vérifie la configuration d'envoi (`EMAIL_URL`, `DEFAULT_FROM_EMAIL`).",
        request=None,
        responses=TestEmailSerializer,
    )
    def post(self, request):
        delivery = send_templated(
            subject="Message de contrôle — ELITE TECH ACADEMY",
            template="emails/common/test",
            to=request.user.email,
            kind=EmailKind.TEST,
            target=request.user,
            context={"user": request.user},
        )
        return Response(TestEmailSerializer({"delivery": delivery, "to": request.user.email}).data)


class EmailLogFilter(django_filters.FilterSet):
    delivery = django_filters.ChoiceFilter(choices=EmailDelivery.choices)
    kind = django_filters.ChoiceFilter(choices=EmailKind.choices)

    class Meta:
        model = EmailLog
        fields = ["delivery", "kind"]


@extend_schema(tags=["Administration"])
class EmailLogView(generics.ListAPIView):
    """Journal des e-mails (COM-005) : chaque tentative et son résultat, sans le contenu du message."""

    serializer_class = EmailLogSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("settings.manage",)}
    filterset_class = EmailLogFilter
    search_fields = ["to", "subject"]
    queryset = EmailLog.objects.order_by("-created_at", "-pk")

    @extend_schema(summary="Journal des e-mails")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)
