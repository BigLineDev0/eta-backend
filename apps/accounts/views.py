"""Authentification (`auth/`), gestion des comptes (`accounts/users/`) et journal d'audit (`audit-logs/`).

Contrat : docs/API_DOCUMENTATION.md §2. Toutes les écritures passent par `services`.
"""

import contextlib
import logging

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import update_last_login
from django.db import transaction
from django.middleware.csrf import get_token
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import AuthenticationFailed, NotAuthenticated, PermissionDenied
from rest_framework.generics import RetrieveUpdateAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.tokens import RefreshToken

from common.authentication import CookieJWTAuthentication
from common.exceptions import Conflict, InvalidOperation
from common.mail import EmailDelivery
from common.models import AuditLog
from common.permissions import ActionCapabilities
from common.serializers import ReasonSerializer
from common.views import PublicWriteView

from . import services
from .choices import Role, UserKind
from .cookies import clear_auth_cookies, issue_tokens, set_auth_cookies
from .emails import invitation_validity, send_invitation, send_password_reset
from .filters import AuditLogFilter, UserFilter
from .models import TrainerProfile, User
from .serializers import (
    AuditLogSerializer,
    FunctionsSerializer,
    InvitationLinkSerializer,
    InvitationSentSerializer,
    LoginSerializer,
    MeSerializer,
    PasswordChangeSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetSerializer,
    RoleSerializer,
    TrainerCreateSerializer,
    TrainerSerializer,
    UserAdminSerializer,
    UserCreatedSerializer,
    UserCreateSerializer,
    UserLimitedSerializer,
    UserUpdateSerializer,
    validate_password_field,
)
from .throttles import LoginEmailThrottle
from .tokens import decode_uid, invitation_token, password_reset_token

logger = logging.getLogger("apps.accounts.auth")

DETAIL = inline_serializer("Detail", {"detail": serializers.CharField()})


class PublicAuthView(PublicWriteView):
    """Route d'authentification publique (connexion, renouvellement…), protégée par CSRF."""


# --- Authentification ---------------------------------------------------------------


@extend_schema(tags=["Authentification"])
class CsrfView(PublicAuthView):
    @extend_schema(
        summary="Obtenir le jeton CSRF",
        description="Pose le cookie `csrftoken` et renvoie sa valeur, à envoyer dans l'en-tête "
        "`X-CSRFToken` de chaque écriture.",
        responses=inline_serializer("Csrf", {"csrf_token": serializers.CharField()}),
    )
    def get(self, request):
        return Response({"csrf_token": get_token(request._request)})


@extend_schema(tags=["Authentification"])
class LoginView(PublicAuthView):
    throttle_classes = [ScopedRateThrottle, LoginEmailThrottle]
    throttle_scope = "login"

    @extend_schema(
        summary="Se connecter",
        description="Pose les cookies HttpOnly `eta_access` et `eta_refresh`, et renvoie le profil. "
        "Le message d'erreur est identique que l'adresse existe ou non.",
        request=LoginSerializer,
        responses={200: MeSerializer},
    )
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = authenticate(
            request._request,
            username=serializer.validated_data["email"],
            password=serializer.validated_data["password"],
        )
        if user is None:
            # Compte inconnu, désactivé, sans mot de passe ou mot de passe faux : même réponse.
            logger.info("Échec de connexion")
            raise InvalidOperation("Adresse e-mail ou mot de passe incorrect.", code="invalid_credentials")
        update_last_login(None, user)
        response = Response(MeSerializer(user, context={"request": request}).data)
        return set_auth_cookies(response, issue_tokens(user))


@extend_schema(tags=["Authentification"])
class RefreshView(PublicAuthView):
    @extend_schema(
        summary="Renouveler la session",
        description="Lit le cookie `eta_refresh` et pose de nouveaux cookies (l'ancien jeton est "
        "mis en liste noire). 401 si la session a expiré.",
        request=None,
        responses={204: None},
    )
    def post(self, request):
        raw = request.COOKIES.get(settings.AUTH_COOKIES["REFRESH_NAME"])
        if not raw:
            raise NotAuthenticated("Session expirée. Veuillez vous reconnecter.")
        serializer = TokenRefreshSerializer(data={"refresh": raw})
        try:
            serializer.is_valid(raise_exception=True)
        except (TokenError, AuthenticationFailed, User.DoesNotExist, serializers.ValidationError) as error:
            response = Response(
                {"detail": "Session expirée. Veuillez vous reconnecter.", "code": "session_expired"},
                status=status.HTTP_401_UNAUTHORIZED,
                headers={"WWW-Authenticate": 'Bearer realm="api"'},
            )
            logger.info("Renouvellement refusé : %s", type(error).__name__)
            return clear_auth_cookies(response)
        data = serializer.validated_data
        response = Response(status=status.HTTP_204_NO_CONTENT)
        return set_auth_cookies(response, data["refresh"], access=data["access"])


SESSION = inline_serializer(
    "SessionState",
    {"authenticated": serializers.BooleanField(), "user": MeSerializer(allow_null=True)},
)


@extend_schema(tags=["Authentification"])
class SessionView(APIView):
    """État de la session, sans erreur pour un visiteur : le site public le lit à chaque chargement.
    Lecture seule (GET) : pas de CSRF. L'authentification est faite ici, pour ne jamais répondre 401."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        summary="État de la session",
        description="Toujours 200. Avec un cookie d'accès valide : `{ authenticated: true, user }`. Sinon, "
        "si un cookie de renouvellement valide est présent, la session est renouvelée (nouveaux "
        "cookies) et l'utilisateur renvoyé. Sinon `{ authenticated: false, user: null }`.",
        responses=SESSION,
    )
    def get(self, request):
        try:
            found = CookieJWTAuthentication().authenticate(request)
        except (AuthenticationFailed, TokenError):
            found = None
        user = found[0] if found and found[0].is_active else None
        response = Response()
        raw = request.COOKIES.get(settings.AUTH_COOKIES["REFRESH_NAME"])
        if user is None and raw:
            serializer = TokenRefreshSerializer(data={"refresh": raw})
            try:
                serializer.is_valid(raise_exception=True)
                data = serializer.validated_data
                user_id = RefreshToken(data["refresh"])[jwt_settings.USER_ID_CLAIM]
                user = User.objects.filter(pk=user_id, is_active=True).first()
            except (TokenError, AuthenticationFailed, User.DoesNotExist, serializers.ValidationError):
                user = None
            if user is None:
                clear_auth_cookies(response)
            else:
                set_auth_cookies(response, data["refresh"], access=data["access"])
        response.data = {
            "authenticated": user is not None,
            "user": MeSerializer(user, context={"request": request}).data if user else None,
        }
        return response


@extend_schema(tags=["Authentification"])
class LogoutView(PublicAuthView):
    @extend_schema(
        summary="Se déconnecter",
        description="Met le jeton de renouvellement en liste noire et supprime les cookies. "
        "Fonctionne aussi quand la session a déjà expiré.",
        request=None,
        responses={204: None},
    )
    def post(self, request):
        raw = request.COOKIES.get(settings.AUTH_COOKIES["REFRESH_NAME"])
        if raw:
            with contextlib.suppress(TokenError):  # déjà expiré ou révoqué : rien à faire
                RefreshToken(raw).blacklist()
        return clear_auth_cookies(Response(status=status.HTTP_204_NO_CONTENT))


@extend_schema(tags=["Authentification"])
class MeView(RetrieveUpdateAPIView):
    """Profil de l'utilisateur connecté (APP-003) : nom, prénom, téléphone et photo modifiables."""

    serializer_class = MeSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "patch", "head", "options"]

    def get_object(self):
        return self.request.user

    @extend_schema(summary="Mon profil")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    @extend_schema(summary="Modifier mon nom, mon prénom, mon téléphone ou ma photo")
    def patch(self, request, *args, **kwargs):
        return super().patch(request, *args, **kwargs)


@extend_schema(tags=["Authentification"])
class PasswordChangeView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="Changer mon mot de passe",
        description="Ferme toutes les autres sessions et renouvelle les cookies de la session courante.",
        request=PasswordChangeSerializer,
        responses={200: DETAIL},
    )
    def post(self, request):
        serializer = PasswordChangeSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        services.set_password(user=request.user, new_password=serializer.validated_data["new_password"])
        response = Response({"detail": "Mot de passe modifié."})
        return set_auth_cookies(response, issue_tokens(request.user))


@extend_schema(tags=["Authentification"])
class PasswordResetView(PublicAuthView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "password_reset"

    @extend_schema(
        summary="Mot de passe oublié",
        description="Envoie un lien valable une heure. La réponse est identique que le compte existe "
        "ou non, pour ne pas révéler les adresses inscrites.",
        request=PasswordResetSerializer,
        responses={202: DETAIL},
    )
    def post(self, request):
        serializer = PasswordResetSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]
        user = User.objects.filter(email__iexact=email, is_active=True, is_superuser=False).first()
        if user is not None:
            send_password_reset(user)
        return Response(
            {"detail": "Si un compte actif correspond à cette adresse, un e-mail vient d'être envoyé."},
            status=status.HTTP_202_ACCEPTED,
        )


@extend_schema(tags=["Authentification"])
class PasswordResetConfirmView(PublicAuthView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "password_reset"

    @extend_schema(
        summary="Définir un nouveau mot de passe",
        description="Avec le lien reçu par e-mail : réinitialisation ou invitation (premier mot de "
        "passe). Le lien ne sert qu'une fois. L'utilisateur se connecte ensuite normalement.",
        request=PasswordResetConfirmSerializer,
        responses={200: DETAIL},
    )
    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user_id = decode_uid(data["uid"])
        user = User.objects.filter(pk=user_id, is_active=True).first() if user_id else None
        valid = user is not None and (
            password_reset_token.check_token(user, data["token"])
            or (user.must_set_password and invitation_token.check_token(user, data["token"]))
        )
        if not valid:
            raise InvalidOperation(
                "Ce lien n'est plus valable. Demandez-en un nouveau.", code="invalid_token"
            )
        validate_password_field(data["new_password"], user)
        services.set_password(user=user, new_password=data["new_password"])
        return Response({"detail": "Mot de passe enregistré. Vous pouvez vous connecter."})


# --- Gestion des comptes ----------------------------------------------------------------


@extend_schema(tags=["Comptes"])
class UserViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Comptes de l'équipe et des formateurs. Aucun compte n'est supprimé : on le désactive."""

    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("user.manage", "user.view_limited"),
        "retrieve": ("user.manage", "user.view_limited"),
        "create": ("user.manage",),
        "partial_update": ("user.manage",),
        "deactivate": ("user.manage",),
        "activate": ("user.manage",),
        "functions": ("user.manage",),
        "role": ("user.manage",),
        "send_invitation": ("user.manage", "user.invite"),
        "invitation_link": ("user.manage", "user.invite"),
    }
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_class = UserFilter
    search_fields = ["email", "first_name", "last_name", "phone"]
    ordering_fields = ["last_name", "created_at", "last_login"]
    ordering = ["last_name", "first_name"]

    def get_queryset(self):
        return User.objects.prefetch_related("groups").select_related("deactivated_by").distinct()

    def get_serializer_class(self):
        if self.action == "create":
            return UserCreateSerializer
        if self.action == "partial_update":
            return UserUpdateSerializer
        if getattr(self, "swagger_fake_view", False) or self.request.user.has_capability("user.manage"):
            return UserAdminSerializer
        return UserLimitedSerializer

    def _admin_view(self, user, http_status=status.HTTP_200_OK):
        user.refresh_from_db()
        return Response(
            UserAdminSerializer(user, context=self.get_serializer_context()).data, status=http_status
        )

    @extend_schema(
        summary="Créer un compte (administrateur, responsable ou formateur)",
        description="Le compte est créé sans mot de passe, avec le rôle choisi ; un lien d'invitation est "
        "envoyé par e-mail et peut aussi être obtenu par `invitation-link/`. Les comptes apprenants "
        "naissent de la conversion d'une demande.",
        request=UserCreateSerializer,
        responses={201: UserCreatedSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = UserCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = services.create_account(actor=request.user, request=request, **serializer.validated_data)
        # Compte déjà enregistré (transaction du service terminée) : le résultat de l'envoi est renvoyé.
        delivery = send_invitation(user)
        response = self._admin_view(user, status.HTTP_201_CREATED)
        response.data = {**response.data, "invitation_email": delivery}
        return response

    @extend_schema(
        summary="Modifier l'identité d'un compte", request=UserUpdateSerializer, responses=UserAdminSerializer
    )
    def partial_update(self, request, *args, **kwargs):
        user = self.get_object()
        serializer = UserUpdateSerializer(user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        services.update_account(
            actor=request.user, user=user, data=serializer.validated_data, request=request
        )
        return self._admin_view(user)

    @extend_schema(summary="Désactiver un compte", request=ReasonSerializer, responses=UserAdminSerializer)
    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        user = self.get_object()
        services.ensure_manageable(actor=request.user, user=user)
        serializer = ReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.deactivate(
            actor=request.user, user=user, reason=serializer.validated_data["reason"], request=request
        )
        return self._admin_view(user)

    @extend_schema(summary="Réactiver un compte", request=ReasonSerializer, responses=UserAdminSerializer)
    @action(detail=True, methods=["post"])
    def activate(self, request, pk=None):
        user = self.get_object()
        services.ensure_manageable(actor=request.user, user=user)
        serializer = ReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.reactivate(
            actor=request.user, user=user, reason=serializer.validated_data["reason"], request=request
        )
        return self._admin_view(user)

    @extend_schema(
        summary="Changer les fonctions", request=FunctionsSerializer, responses=UserAdminSerializer
    )
    @action(detail=True, methods=["post"])
    def functions(self, request, pk=None):
        user = self.get_object()
        services.ensure_manageable(actor=request.user, user=user)
        serializer = FunctionsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.set_functions(
            actor=request.user,
            user=user,
            codes=serializer.validated_data["functions"],
            reason=serializer.validated_data["reason"],
            request=request,
        )
        return self._admin_view(user)

    @extend_schema(
        summary="Changer le rôle d'un compte de l'équipe ou d'un formateur",
        description="Administrateur, responsable financier et pédagogique ou formateur. "
        "Refusé pour un apprenant, pour son propre rôle d'administrateur et s'il ne resterait aucun "
        "administrateur actif. 409 "
        "(`trainer_assigned`) si le formateur est encore affecté à une promotion ou à une séance à venir. "
        "Journalisé (`user.functions.change` ou `user.role.change`).",
        request=RoleSerializer,
        responses=UserAdminSerializer,
    )
    @action(detail=True, methods=["post"])
    def role(self, request, pk=None):
        user = self.get_object()
        services.ensure_manageable(actor=request.user, user=user)
        serializer = RoleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.set_role(actor=request.user, user=user, request=request, **serializer.validated_data)
        return self._admin_view(user)

    @extend_schema(
        summary="Obtenir le lien d'activation",
        description="Lien personnel à transmettre à la personne (WhatsApp, SMS…) pour qu'elle définisse son "
        "mot de passe. Valable une fois, jusqu'à expiration. Administrateur : tout compte ; responsable "
        "(`user.invite`) : comptes apprenants seulement. 409 si le compte est désactivé ou déjà activé. "
        "La remise est journalisée (`user.invitation.link`).",
        request=None,
        responses=InvitationLinkSerializer,
    )
    @action(detail=True, methods=["post"], url_path="invitation-link")
    def invitation_link(self, request, pk=None):
        user = self.get_object()
        if not request.user.has_capability("user.manage") and user.kind != UserKind.STUDENT:
            raise PermissionDenied("Seul un administrateur obtient le lien d'activation de ce compte.")
        if not user.is_active:
            raise Conflict("Ce compte est désactivé.", code="inactive_account")
        if not user.must_set_password:
            raise Conflict("Ce compte a déjà défini son mot de passe.", code="already_activated")
        link = services.issue_invitation_link(actor=request.user, user=user, request=request)
        return Response({"link": link, "validity": invitation_validity()})

    @extend_schema(
        summary="Renvoyer le lien d'invitation",
        description="Seulement pour un compte qui n'a pas encore défini son mot de passe (sinon 409 : "
        "utiliser « mot de passe oublié »).",
        request=None,
        responses={202: InvitationSentSerializer},
    )
    @action(detail=True, methods=["post"], url_path="send-invitation")
    def send_invitation(self, request, pk=None):
        user = self.get_object()
        services.ensure_manageable(actor=request.user, user=user)
        if not user.is_active:
            raise Conflict("Ce compte est désactivé.", code="inactive_account")
        if not user.must_set_password:
            raise Conflict("Ce compte a déjà défini son mot de passe.", code="already_activated")
        delivery = send_invitation(user)
        services.record_invitation_sent(actor=request.user, user=user, delivery=delivery, request=request)
        return Response(
            {"detail": EmailDelivery(delivery).label, "invitation_email": delivery},
            status=status.HTTP_202_ACCEPTED,
        )


@extend_schema(tags=["Comptes"])
class TrainerViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Profils formateurs (FOR-006). L'administrateur crée les comptes ; la pédagogie tient les profils."""

    serializer_class = TrainerSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("assignment.view",),
        "retrieve": ("assignment.view",),
        "create": ("user.manage",),
        "partial_update": ("assignment.edit",),
    }
    http_method_names = ["get", "post", "patch", "head", "options"]
    search_fields = ["user__first_name", "user__last_name", "user__email", "specialties"]
    filterset_fields = ["status"]
    ordering = ["user__last_name", "user__first_name"]

    def get_queryset(self):
        return TrainerProfile.objects.current().select_related("user")

    @extend_schema(
        summary="Créer un formateur",
        description="Crée le compte (sans mot de passe) et son profil ; un lien d'invitation est envoyé.",
        request=TrainerCreateSerializer,
        responses={201: TrainerSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = TrainerCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        profile_data = {key: data.pop(key) for key in ("specialties", "skills", "bio", "availability_note")}
        with transaction.atomic():
            user = services.create_account(actor=request.user, role=Role.TRAINER, request=request, **data)
            profile = services.update_trainer_profile(
                actor=request.user, profile=user.trainer_profile, data=profile_data
            )
        transaction.on_commit(lambda: send_invitation(user))
        return Response(TrainerSerializer(profile).data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer):
        serializer.instance = services.update_trainer_profile(
            actor=self.request.user, profile=serializer.instance, data=serializer.validated_data
        )


@extend_schema(
    tags=["Comptes"],
    parameters=[
        OpenApiParameter("from", str, description="Date de début (AAAA-MM-JJ)"),
        OpenApiParameter("to", str, description="Date de fin (AAAA-MM-JJ)"),
    ],
)
class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    """Journal des opérations sensibles, en lecture seule (administration et direction)."""

    serializer_class = AuditLogSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {"list": ("audit.view",), "retrieve": ("audit.view",)}
    filterset_class = AuditLogFilter
    search_fields = ["action", "target_label", "reason", "actor__first_name", "actor__last_name"]
    ordering_fields = ["created_at"]

    def get_queryset(self):
        return AuditLog.objects.select_related("actor")
