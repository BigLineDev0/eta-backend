"""Admissions (`admissions/`) : formulaires publics, messages de contact, demandes et suivi.

Contrat : API_DOCUMENTATION §5. Droits : matrice REGLES_METIER §1.2 (`apps/accounts/rights.py`).
La direction ne consulte que les compteurs (`leads/summary/`), jamais les demandes nominatives.
"""

from django.db.models import Count
from django_filters.utils import translate_validation
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.students.serializers import EnrollmentSerializer, StudentRefSerializer
from apps.students.views import enrollment_context, enrollment_queryset
from common.permissions import ActionCapabilities
from common.views import PublicWriteView

from . import services
from .choices import LeadStatus
from .filters import ContactMessageFilter, LeadFilter
from .models import ContactMessage, Lead
from .serializers import (
    ApplicationReceiptSerializer,
    ApplicationSerializer,
    CancelSerializer,
    ContactMessageSerializer,
    ContactSerializer,
    ContactToLeadSerializer,
    ConvertSerializer,
    DecisionSerializer,
    EnrollSerializer,
    LeadActivityCreateSerializer,
    LeadActivitySerializer,
    LeadListSerializer,
    LeadSerializer,
    LeadSummarySerializer,
    PersonRefSerializer,
    StatusChangeSerializer,
)

# --- Formulaires publics (site) ---


class PublicFormView(PublicWriteView):
    """Formulaire du site : sans compte, protégé par CSRF, 10 envois par heure et par adresse IP."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "public_form"


@extend_schema(tags=["Admissions"])
class ApplicationView(PublicFormView):
    @extend_schema(
        summary="Envoyer une préinscription",
        description="Formulaire public de préinscription (ADM-001). La demande arrive au statut `new` ; "
        "le consentement est horodaté par le serveur. `course` : slug d'une formation publiée ; "
        "`preferred_session` : identifiant d'une session ouverte de cette formation.",
        request=ApplicationSerializer,
        responses={201: ApplicationReceiptSerializer},
    )
    def post(self, request):
        serializer = ApplicationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        lead = services.submit_application(data=serializer.validated_data)
        receipt = {"reference": lead.reference, "acknowledgment_sent": lead.acknowledgment == "sent"}
        return Response(receipt, status=status.HTTP_201_CREATED)


@extend_schema(tags=["Admissions"])
class ContactView(PublicFormView):
    @extend_schema(
        summary="Envoyer un message de contact",
        request=ContactSerializer,
        responses={201: inline_serializer("ContactReceipt", {"detail": serializers.CharField()})},
    )
    def post(self, request):
        serializer = ContactSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.submit_contact_message(data=serializer.validated_data)
        return Response({"detail": "Votre message a bien été reçu."}, status=status.HTTP_201_CREATED)


# --- Messages de contact (équipe) ---


@extend_schema(tags=["Admissions"])
class ContactMessageViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = ContactMessageSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("lead.view",),
        "retrieve": ("lead.view",),
        "handle": ("lead.update",),
        "to_lead": ("lead.update",),
    }
    filterset_class = ContactMessageFilter
    search_fields = ["full_name", "email", "phone"]
    ordering_fields = ["created_at"]

    def get_queryset(self):
        return ContactMessage.objects.select_related("handled_by", "lead").order_by("-created_at", "-pk")

    @extend_schema(summary="Marquer comme traité", request=None)
    @action(detail=True, methods=["post"])
    def handle(self, request, pk=None):
        message = services.handle_contact_message(actor=request.user, message=self.get_object())
        return Response(ContactMessageSerializer(message).data)

    @extend_schema(
        summary="Créer une demande à partir du message",
        description="Nom et coordonnées repris du message, consentement compris ; compléments facultatifs.",
        request=ContactToLeadSerializer,
        responses={201: LeadSerializer},
    )
    @action(detail=True, methods=["post"], url_path="to-lead")
    def to_lead(self, request, pk=None):
        message = self.get_object()
        serializer = ContactToLeadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        lead = services.contact_message_to_lead(
            actor=request.user, message=message, data=serializer.validated_data
        )
        return Response(LeadSerializer(lead_detail(lead)).data, status=status.HTTP_201_CREATED)


# --- Demandes (équipe) ---


def lead_queryset():
    return Lead.objects.select_related(
        "course", "owner", "possible_duplicate_of", "preferred_session", "decided_by", "created_by",
        "contact_message",
    ).order_by("-created_at", "-pk")  # fmt: skip


def lead_detail(lead):
    return lead_queryset().get(pk=lead.pk)


@extend_schema(tags=["Admissions"])
class LeadViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("lead.view",),
        "retrieve": ("lead.view",),
        "create": ("lead.update",),
        "partial_update": ("lead.update",),
        "activities": ("lead.view",),
        "add_activity": ("lead.update",),
        "change_status": ("lead.update",),
        "decision": ("admission.decide",),
        "cancel": ("lead.update",),
        "summary": ("lead.stats",),
        "convert": ("lead.convert",),
        "enroll": ("admission.decide",),
        "owners": ("lead.update",),
    }
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_class = LeadFilter
    search_fields = ["reference", "first_name", "last_name", "email", "phone"]
    ordering_fields = ["created_at", "next_follow_up_at"]

    def get_queryset(self):
        return lead_queryset()

    def get_serializer_class(self):
        return LeadListSerializer if self.action == "list" else LeadSerializer

    def _detail(self, lead, http_status=status.HTTP_200_OK):
        return Response(LeadSerializer(lead_detail(lead)).data, status=http_status)

    @extend_schema(
        summary="Saisir une demande", description="Saisie manuelle (appel, visite) : statut `new`."
    )
    def create(self, request, *args, **kwargs):
        serializer = LeadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        lead = services.create_lead(actor=request.user, data=serializer.validated_data)
        return self._detail(lead, status.HTTP_201_CREATED)

    @extend_schema(
        summary="Modifier une demande",
        description="Coordonnées, formation visée, responsable, prochaine relance. "
        "Refusé (409) pour une demande refusée, annulée ou convertie.",
    )
    def partial_update(self, request, *args, **kwargs):
        lead = self.get_object()
        serializer = LeadSerializer(lead, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        services.update_lead(actor=request.user, lead=lead, data=serializer.validated_data)
        return self._detail(lead)

    @extend_schema(summary="Historique des échanges", responses=LeadActivitySerializer(many=True))
    @action(detail=True, methods=["get"])
    def activities(self, request, pk=None):
        lead = self.get_object()
        activities = lead.activities.select_related("author").order_by("-occurred_at", "-pk")
        return Response(LeadActivitySerializer(activities, many=True).data)

    @extend_schema(
        summary="Ajouter un échange",
        description="Appel, message, rendez-vous ou note (ADM-003).",
        request=LeadActivityCreateSerializer,
        responses={201: LeadActivitySerializer},
    )
    @activities.mapping.post
    def add_activity(self, request, pk=None):
        lead = self.get_object()
        serializer = LeadActivityCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        activity = services.add_activity(actor=request.user, lead=lead, **serializer.validated_data)
        return Response(LeadActivitySerializer(activity).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Changer le statut (suivi)",
        description="Transitions non décisionnelles de REGLES_METIER §2.2 ; 409 `invalid_transition` sinon.",
        request=StatusChangeSerializer,
        responses=LeadSerializer,
    )
    @action(detail=True, methods=["post"], url_path="status")
    def change_status(self, request, pk=None):
        lead = self.get_object()
        serializer = StatusChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.change_status(actor=request.user, lead=lead, **serializer.validated_data)
        return self._detail(lead)

    @extend_schema(
        summary="Décision d'admission",
        description="Acceptée, en attente ou refusée (ADM-006), depuis toute demande ouverte (les étapes de "
        "suivi sont facultatives depuis le 22/12/2026) ; depuis « En attente » : acceptée ou refusée. "
        "Commentaire obligatoire pour un refus ou une attente. Journalisée.",
        request=DecisionSerializer,
        responses=LeadSerializer,
    )
    @action(detail=True, methods=["post"])
    def decision(self, request, pk=None):
        lead = self.get_object()
        serializer = DecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.decide(actor=request.user, lead=lead, **serializer.validated_data)
        return self._detail(lead)

    @extend_schema(
        summary="Annuler une demande",
        description="Motif obligatoire, avant toute décision. Journalisée.",
        request=CancelSerializer,
        responses=LeadSerializer,
    )
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        lead = self.get_object()
        serializer = CancelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.cancel(actor=request.user, lead=lead, **serializer.validated_data)
        return self._detail(lead)

    @extend_schema(
        summary="Convertir en inscription",
        description="Demande acceptée → compte apprenant (retrouvé par e-mail ou créé sans mot de passe), "
        "dossier et inscription `pending`, en une transaction (REGLES_METIER §2.3). Ne confirme pas "
        "l'inscription et ne génère pas l'échéancier. Capacité atteinte : 409 `capacity_reached`, sauf "
        "`force_capacity` par la fonction admin, avec `reason`. Invitation envoyée à un nouveau compte.",
        request=ConvertSerializer,
        responses={
            201: inline_serializer(
                "ConversionResult", {"student": StudentRefSerializer(), "enrollment": EnrollmentSerializer()}
            )
        },
    )
    @action(detail=True, methods=["post"])
    def convert(self, request, pk=None):
        lead = self.get_object()
        serializer = ConvertSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        profile, enrollment = services.convert(
            actor=request.user, lead=lead, request=request, **serializer.validated_data
        )
        enrollment = enrollment_queryset().get(pk=enrollment.pk)
        context = enrollment_context(request.user)
        return Response(
            {
                "student": StudentRefSerializer(profile).data,
                "enrollment": EnrollmentSerializer(enrollment, context=context).data,
            },
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        summary="Accepter et inscrire",
        description="En une transaction (REGLES_METIER §2.3 bis) : décision « acceptée » si elle n'est pas "
        "déjà prise, compte apprenant, dossier, inscription sur la session (et son groupe), confirmation "
        "(conditions figées, échéancier). Exige aussi `lead.convert` et `enrollment.confirm`. Refusé (409) "
        "pour une demande refusée, annulée ou convertie ; 409 `capacity_reached` sauf `force_capacity` "
        "(fonction admin, avec `reason`) ; 400 si les conditions de la session sont incomplètes.",
        request=EnrollSerializer,
        responses={
            201: inline_serializer(
                "EnrollResult", {"student": StudentRefSerializer(), "enrollment": EnrollmentSerializer()}
            )
        },
    )
    @action(detail=True, methods=["post"])
    def enroll(self, request, pk=None):
        lead = self.get_object()
        for capability in ("lead.convert", "enrollment.confirm"):
            if not request.user.has_capability(capability):
                raise PermissionDenied("Vous ne pouvez pas inscrire un candidat.")
        serializer = EnrollSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        profile, enrollment = services.enroll(
            actor=request.user, lead=lead, request=request, **serializer.validated_data
        )
        enrollment = enrollment_queryset().get(pk=enrollment.pk)
        context = enrollment_context(request.user)
        return Response(
            {
                "student": StudentRefSerializer(profile).data,
                "enrollment": EnrollmentSerializer(enrollment, context=context).data,
            },
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        summary="Responsables de suivi possibles",
        description="Membres actifs de l'équipe qui traitent les demandes (ADM-003) : administrateurs et "
        "responsables. Sert à « Prendre en charge » et « Attribuer » (`PATCH` du champ `owner`).",
        responses=PersonRefSerializer(many=True),
    )
    @action(detail=False, methods=["get"], filter_backends=[], pagination_class=None)
    def owners(self, request):
        return Response(PersonRefSerializer(services.lead_owner_candidates(), many=True).data)

    @extend_schema(
        summary="Compteurs par statut",
        description="Nombre de demandes par statut (onglets). Mêmes filtres que la liste, sauf `status`. "
        "Seule vue des demandes ouverte à la direction.",
        responses=LeadSummarySerializer,
    )
    @action(detail=False, methods=["get"], filter_backends=[], pagination_class=None)
    def summary(self, request):
        params = request.query_params.copy()
        params.pop("status", None)
        filterset = LeadFilter(params, queryset=Lead.objects.all(), request=request)
        if not filterset.is_valid():
            raise translate_validation(filterset.errors)
        queryset = filterset.qs
        counts = dict(queryset.order_by().values_list("status").annotate(n=Count("pk")))
        by_status = {code: counts.get(code, 0) for code in LeadStatus.values}
        return Response({"total": sum(by_status.values()), "by_status": by_status})
