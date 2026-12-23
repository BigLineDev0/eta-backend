"""Annonces, notifications (API_DOCUMENTATION §13, COM-001 à COM-003, ESP-005) et messagerie
apprenant–formateur (`conversations/`, COM-006)."""

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.cohorts.views import taught_cohorts
from common.permissions import ActionCapabilities

from . import messaging, services
from .filters import AnnouncementFilter, NotificationFilter
from .models import Conversation
from .selectors import announcement_queryset, announcements_visible_to, notifications_of
from .serializers import (
    AnnouncementCreateSerializer,
    AnnouncementSerializer,
    AnnouncementUpdateSerializer,
    ContactSerializer,
    ConversationSerializer,
    ConversationStartSerializer,
    MessageInputSerializer,
    MessageSerializer,
    NoteInputSerializer,
    NotificationSerializer,
    ReadAllResultSerializer,
    ReasonInputSerializer,
    ReportedConversationSerializer,
    ThreadSerializer,
)

OUT_OF_SCOPE = "Session inconnue ou hors de votre périmètre."


def check_announcement_scope(user, cohort):
    """Un formateur écrit à l'une de ses promotions ; la pédagogie et l'administration à une promotion
    ou à toute l'académie ; les finances, des annonces générales seulement."""
    if user.kind == "trainer":
        if cohort is None:
            raise ValidationError({"cohort": ["Choisissez l'une de vos sessions."]})
        if not taught_cohorts(user).filter(cohort=cohort.pk).exists():
            raise ValidationError({"cohort": [OUT_OF_SCOPE]})
    elif cohort is not None and not user.has_capability("announcement.publish"):
        raise PermissionDenied("Vous publiez des annonces générales seulement.")
    elif cohort is None and not user.has_capability("announcement.publish_general"):
        raise PermissionDenied("Vous n'avez pas les droits nécessaires pour cette action.")


WRITERS = ("announcement.publish", "announcement.publish_general", "kind:trainer")


@extend_schema(tags=["Communication"])
class AnnouncementViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet
):
    """Lecture filtrée par construction : un apprenant ne voit que les annonces publiées générales et
    celles de ses promotions qui lui sont destinées ; un formateur, celles de ses promotions et les
    générales destinées aux formateurs ; l'équipe, toutes les annonces publiées. Un brouillon n'est
    visible que de son auteur."""

    serializer_class = AnnouncementSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("announcement.view", "kind:trainer", "kind:student"),
        "retrieve": ("announcement.view", "kind:trainer", "kind:student"),
        "create": WRITERS,
        "partial_update": WRITERS,
        "destroy": WRITERS,
        "publish": WRITERS,
    }
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    filterset_class = AnnouncementFilter
    search_fields = ["title", "body"]
    ordering_fields = ["published_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return announcement_queryset().none()
        return announcements_visible_to(self.request.user)

    def _result(self, announcement, code=status.HTTP_200_OK):
        return Response(
            AnnouncementSerializer(announcement_queryset().get(pk=announcement.pk)).data, status=code
        )

    @extend_schema(
        summary="Écrire une annonce",
        description="`publish` vrai (par défaut) : publiée aussitôt et notifiée à ses destinataires "
        "(`audience` : `students`, `trainers` ou `all`). `publish` faux : brouillon, visible de son seul "
        "auteur. Sans `cohort`, l'annonce est générale. Un formateur écrit à l'une de ses promotions ; la "
        "pédagogie et l'administration à une promotion ou à toute l'académie ; les finances, des annonces "
        "générales seulement. Promotion clôturée : 400.",
        request=AnnouncementCreateSerializer,
        responses={201: AnnouncementSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = AnnouncementCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        check_announcement_scope(request.user, data.get("cohort"))
        announcement = services.create_announcement(
            actor=request.user,
            cohort=data.get("cohort"),
            title=data["title"],
            body=data["body"],
            audience=data["audience"],
            publish=data["publish"],
        )
        return self._result(announcement, status.HTTP_201_CREATED)

    @extend_schema(
        summary="Modifier une annonce",
        description="Par son auteur seulement. Brouillon : tout se modifie. Annonce publiée : titre et "
        "message seulement, sans nouvelle notification ; `edited_at` est renseigné et la modification "
        "est journalisée (`announcement.edit`).",
        request=AnnouncementUpdateSerializer,
        responses=AnnouncementSerializer,
    )
    def partial_update(self, request, *args, **kwargs):
        announcement = self.get_object()
        serializer = AnnouncementUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if "cohort" in data and data["cohort"] != announcement.cohort:
            check_announcement_scope(request.user, data["cohort"])
        announcement = services.update_announcement(
            actor=request.user, announcement=announcement, data=data, request=request
        )
        return self._result(announcement)

    @extend_schema(summary="Publier un brouillon", request=None, responses=AnnouncementSerializer)
    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        announcement = self.get_object()
        check_announcement_scope(request.user, announcement.cohort)
        return self._result(services.publish_draft(actor=request.user, announcement=announcement))

    @extend_schema(summary="Supprimer un brouillon", description="Une annonce publiée ne se supprime pas.")
    def destroy(self, request, *args, **kwargs):
        services.delete_draft(actor=request.user, announcement=self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(tags=["Communication"])
class NotificationViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Les notifications de l'utilisateur connecté, les plus récentes d'abord (`?unread=true`)."""

    serializer_class = NotificationSerializer
    permission_classes = [IsAuthenticated]
    filterset_class = NotificationFilter
    search_fields = []
    ordering_fields = ["created_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return notifications_of(None).none()
        return notifications_of(self.request.user)

    @extend_schema(
        summary="Marquer une notification comme lue", request=None, responses=NotificationSerializer
    )
    @action(detail=True, methods=["post"])
    def read(self, request, pk=None):
        notification = services.mark_read(notification=self.get_object())
        return Response(NotificationSerializer(notification).data)

    @extend_schema(summary="Tout marquer comme lu", request=None, responses=ReadAllResultSerializer)
    @action(detail=False, methods=["post"], url_path="read-all")
    def read_all(self, request):
        return Response({"updated": services.mark_all_read(user=request.user)})


TAG_MESSAGES = "Messagerie"
PARTICIPANTS_ONLY = "Réservé aux participants de la conversation."


@extend_schema(tags=[TAG_MESSAGES])
class ConversationViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Conversations de l'utilisateur connecté (apprenant ou formateur). Un fil hors de ses
    conversations répond 404 ; la pédagogie ne lit qu'un fil signalé (`reported/`)."""

    serializer_class = ConversationSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "head", "options"]
    throttle_scope = "message_send"
    filter_backends = []

    def get_throttles(self):
        return [ScopedRateThrottle()] if self.action == "send" else super().get_throttles()

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Conversation.objects.none()
        return messaging.conversations_of(self.request.user)

    def _readable(self, pk):
        conversation = get_object_or_404(
            Conversation.objects.select_related("cohort", "student", "trainer"), pk=pk
        )
        access = messaging.readable_by(self.request.user, conversation)
        if access is None:
            raise NotFound("Conversation introuvable.")
        return conversation, access

    def _participant(self, pk):
        conversation, access = self._readable(pk)
        if access != "participant":
            raise PermissionDenied(PARTICIPANTS_ONLY)
        return conversation

    def _row(self, conversation):
        return messaging.conversations_of(self.request.user).get(pk=conversation.pk)

    @extend_schema(summary="Mes conversations")
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(
        summary="Ouvrir une conversation",
        description="Avec un formateur de sa session (apprenant) ou un apprenant de sa session "
        "(formateur). Renvoie le fil existant s'il y en a déjà un (200), sinon le crée (201).",
        request=ConversationStartSerializer,
        responses={200: ConversationSerializer, 201: ConversationSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = ConversationStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        person = messaging.User.objects.filter(pk=serializer.validated_data["person"]).first()
        if person is None:
            raise ValidationError(
                {"person": ["Vous ne pouvez pas écrire à cette personne pour cette session."]}
            )
        conversation, created = messaging.start_conversation(
            user=request.user, cohort=serializer.validated_data["cohort"], person=person
        )
        data = ConversationSerializer(self._row(conversation), context={"request": request}).data
        return Response(data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(
        summary="Personnes à qui écrire",
        description="Par session : formateurs (apprenant) ou apprenants (formateur), avec le fil existant.",
        responses=ContactSerializer(many=True),
    )
    @action(detail=False, methods=["get"], pagination_class=None)
    def contacts(self, request):
        existing = {
            (row["cohort"], row["other"]): row["pk"]
            for row in (
                {"cohort": c.cohort_id, "other": c.other(request.user).pk, "pk": c.pk}
                for c in messaging.conversations_of(request.user)
            )
        }
        rows = [
            {**row, "conversation": existing.get((row["cohort"].pk, row["person"].pk))}
            for row in messaging.contacts_of(request.user)
        ]
        return Response(ContactSerializer(rows, many=True).data)

    @extend_schema(
        summary="Messages d'une conversation",
        description="Un participant marque ainsi comme lus les messages reçus. La pédagogie lit un fil "
        "signalé, consultation journalisée, sans pouvoir écrire.",
        responses=ThreadSerializer,
    )
    @action(detail=True, methods=["get"], pagination_class=None)
    def messages(self, request, pk=None):
        conversation, access = self._readable(pk)
        if access == "participant":
            messaging.mark_read(user=request.user, conversation=conversation)
        else:
            messaging.log_moderator_view(user=request.user, conversation=conversation, request=request)
        data = {
            "conversation": conversation.pk,
            "access": access,
            "can_write": access == "participant" and messaging.is_open(conversation),
            "messages": conversation.messages.select_related("author"),
        }
        return Response(ThreadSerializer(data).data)

    @extend_schema(
        summary="Envoyer un message",
        description="Texte seul, 2 000 caractères au plus ; le destinataire est notifié. "
        "409 `conversation_closed` si l'inscription ou l'affectation a pris fin.",
        request=MessageInputSerializer,
        responses={201: MessageSerializer},
    )
    @messages.mapping.post
    def send(self, request, pk=None):
        conversation = self._participant(pk)
        serializer = MessageInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        message = messaging.send_message(
            user=request.user, conversation=conversation, body=serializer.validated_data["body"]
        )
        return Response(MessageSerializer(message).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Signaler une conversation",
        description="Par un participant, motif obligatoire : la pédagogie est notifiée et peut lire le fil.",
        request=ReasonInputSerializer,
        responses=ConversationSerializer,
    )
    @action(detail=True, methods=["post"])
    def report(self, request, pk=None):
        conversation = self._participant(pk)
        serializer = ReasonInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        messaging.report_conversation(
            user=request.user,
            conversation=conversation,
            reason=serializer.validated_data["reason"],
            request=request,
        )
        return Response(ConversationSerializer(self._row(conversation), context={"request": request}).data)

    @extend_schema(
        summary="Conversations signalées",
        description="Pédagogie (`message.moderate`) : signalements en cours d'abord.",
        responses=ReportedConversationSerializer(many=True),
    )
    @action(detail=False, methods=["get"], pagination_class=None)
    def reported(self, request):
        if not request.user.has_capability("message.moderate"):
            raise PermissionDenied("Réservé à la pédagogie.")
        return Response(ReportedConversationSerializer(messaging.reported_conversations(), many=True).data)

    @extend_schema(
        summary="Clore un signalement",
        description="Pédagogie : le signalement est marqué traité (note facultative, journalisée).",
        request=NoteInputSerializer,
        responses=ReportedConversationSerializer,
    )
    @action(detail=True, methods=["post"])
    def resolve(self, request, pk=None):
        if not request.user.has_capability("message.moderate"):
            raise PermissionDenied("Réservé à la pédagogie.")
        conversation, access = self._readable(pk)
        serializer = NoteInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        messaging.resolve_report(
            user=request.user,
            conversation=conversation,
            note=serializer.validated_data["note"],
            request=request,
        )
        conversation.refresh_from_db()
        return Response(ReportedConversationSerializer(conversation).data)
