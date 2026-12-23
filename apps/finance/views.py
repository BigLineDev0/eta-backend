"""Finances (API_DOCUMENTATION §10) et espace apprenant (`me/billing/`, `me/receipts/`).

Droits (REGLES_METIER §1.2) : la fonction finances saisit et modifie, l'administration consulte et
approuve les annulations tardives et les remboursements (une autre personne que le demandeur),
la direction et la pédagogie ne voient que la synthèse. Un apprenant ne voit que ses inscriptions.
"""

import json

from django.db.models import Max, OuterRef, Prefetch, Subquery
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django_filters.utils import translate_validation
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import generics, mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.catalog.models import Course
from apps.cohorts.models import Cohort, Session
from apps.students.models import Enrollment
from common.audit import record_audit
from common.models import AcademySettings
from common.permissions import ActionCapabilities, IsStudent
from common.serializers import DeliverySerializer, ReasonSerializer

from . import export, selectors, services
from .choices import PaymentStatus
from .export import csv_response
from .filters import OverdueFilter, PaymentFilter, RefundFilter, ReminderFilter
from .models import Installment, Payment, PaymentMethod, PaymentReminder, Receipt, Refund
from .pdf import receipt_pdf_response
from .serializers import (
    BillingSerializer,
    DiscountSerializer,
    FinanceSummarySerializer,
    InstallmentStateSerializer,
    InstallmentUpdateSerializer,
    OverdueInstallmentSerializer,
    PaymentCreatedSerializer,
    PaymentCreateSerializer,
    PaymentMethodSerializer,
    PaymentPreviewSerializer,
    PaymentResultSerializer,
    PaymentSerializer,
    PreviewResultSerializer,
    ReceiptSerializer,
    RefundCreateSerializer,
    RefundDecisionSerializer,
    RefundSerializer,
    ReminderRunSerializer,
    ReminderSerializer,
    StudentBillingSerializer,
)

TAG = "Finances"


def payment_queryset():
    return Payment.objects.select_related(
        "enrollment__student__user",
        "method",
        "replaces",
        "receipt",
        "recorded_by",
        "verified_by",
        "cancelled_by",
        "cancel_requested_by",
    ).prefetch_related(
        "allocations__installment",
        Prefetch(
            "refunds",
            queryset=Refund.objects.select_related("method", "requested_by", "decided_by", "payment"),
        ),
    )


def enrollment_queryset():
    return Enrollment.objects.select_related("student__user", "session__course", "cohort")


def billing_data(enrollment, *, payments):
    installments = selectors.enrollment_installments(enrollment)
    return {
        "enrollment": enrollment,
        "balances": selectors.balances(enrollment, installments),
        "installments": installments,
        "payments": payments,
    }


def staff_billing(enrollment):
    payments = payment_queryset().filter(enrollment=enrollment).order_by("-paid_on", "-pk")
    return BillingSerializer(billing_data(enrollment, payments=payments)).data


# --- Référentiel et situation d'une inscription ---


@extend_schema(tags=[TAG], summary="Moyens de paiement actifs")
class PaymentMethodListView(generics.ListAPIView):
    serializer_class = PaymentMethodSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("finance.view",)}
    pagination_class = None
    filter_backends = []
    queryset = PaymentMethod.objects.filter(is_active=True)


@extend_schema(
    tags=[TAG],
    summary="Situation financière d'une inscription",
    description="Échéances avec leur statut calculé, soldes recalculés (FIN-005), paiements et "
    "remboursements.",
    responses=BillingSerializer,
)
class BillingView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("finance.view",)}

    def get(self, request, pk):
        return Response(staff_billing(get_object_or_404(enrollment_queryset(), pk=pk)))


@extend_schema(
    tags=[TAG],
    summary="Appliquer une réduction",
    description="`amount` = réduction totale, imputée sur les dernières mensualités, motif obligatoire. "
    "Avant la "
    "confirmation : appliquée à la génération de l'échéancier. Ensuite : seulement à la hausse "
    "(409 `discount_decrease`), sur le reste dû des dernières mensualités.",
    request=DiscountSerializer,
    responses=BillingSerializer,
)
class DiscountView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"post": ("installment.edit",)}

    def post(self, request, pk):
        enrollment = get_object_or_404(enrollment_queryset(), pk=pk)
        serializer = DiscountSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.apply_discount(
            actor=request.user, enrollment=enrollment, request=request, **serializer.validated_data
        )
        return Response(staff_billing(enrollment_queryset().get(pk=pk)))


# --- Échéances ---


@extend_schema(tags=[TAG])
class InstallmentViewSet(mixins.UpdateModelMixin, viewsets.GenericViewSet):
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "partial_update": ("installment.edit",),
        "waive": ("installment.edit",),
        "overdue": ("finance.view",),
    }
    http_method_names = ["get", "post", "patch", "head", "options"]
    serializer_class = InstallmentStateSerializer
    queryset = Installment.objects.all()

    def _state(self, installment):
        item = selectors.with_amounts(Installment.objects.filter(pk=installment.pk)).get()
        return InstallmentStateSerializer(selectors.describe([item])[0]).data

    @extend_schema(
        summary="Reporter ou modifier une échéance",
        description="Motif obligatoire. Le montant ne descend pas sous le montant déjà imputé.",
        request=InstallmentUpdateSerializer,
        responses=InstallmentStateSerializer,
    )
    def partial_update(self, request, *args, **kwargs):
        installment = self.get_object()
        serializer = InstallmentUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.update_installment(
            actor=request.user, installment=installment, request=request, **serializer.validated_data
        )
        return Response(self._state(installment))

    @extend_schema(
        summary="Remettre une échéance",
        description="Motif obligatoire ; refusé (409 `installment_has_payments`) si des paiements y sont "
        "imputés : réduire alors son montant.",
        request=ReasonSerializer,
        responses=InstallmentStateSerializer,
    )
    @action(detail=True, methods=["post"])
    def waive(self, request, pk=None):
        installment = self.get_object()
        serializer = ReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.waive_installment(
            actor=request.user,
            installment=installment,
            reason=serializer.validated_data["reason"],
            request=request,
        )
        return Response(self._state(installment))

    @extend_schema(
        summary="Impayés (FIN-008)",
        description="Échéances échues et non soldées, de la plus ancienne à la plus récente, avec la date de "
        "la "
        "dernière relance de l'inscription. Réservé aux finances et à l'administration.",
        responses=OverdueInstallmentSerializer(many=True),
        parameters=[
            OpenApiParameter(name, OpenApiTypes.INT)
            for name in ("cohort", "session", "course", "enrollment", "min_days")
        ],
    )
    @action(detail=False, methods=["get"], filter_backends=[])
    def overdue(self, request):
        last_reminder = (
            PaymentReminder.objects.filter(enrollment=OuterRef("enrollment"))
            .values("enrollment")
            .annotate(last=Max("occurred_at"))
            .values("last")
        )
        queryset = selectors.overdue_installments().annotate(last_reminder_at=Subquery(last_reminder))
        filterset = OverdueFilter(request.query_params, queryset=queryset, request=request)
        if not filterset.is_valid():
            raise translate_validation(filterset.errors)
        page = self.paginate_queryset(filterset.qs)
        items = selectors.describe(page)
        return self.get_paginated_response(OverdueInstallmentSerializer(items, many=True).data)


# --- Paiements ---


def _parse_allocations(data):
    """En multipart (justificatif joint), `allocations` arrive en texte JSON."""
    value = data.get("allocations")
    if isinstance(value, str):
        data = data.copy()
        try:
            parsed = json.loads(value) if value.strip() else []
        except ValueError as exc:
            raise serializers.ValidationError({"allocations": "Format JSON attendu."}) from exc
        data = {key: data.get(key) for key in data}
        data["allocations"] = parsed
    return data


@extend_schema(tags=[TAG])
class PaymentViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet
):
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("finance.view",),
        "retrieve": ("finance.view",),
        "proof": ("finance.view",),
        "create": ("payment.record",),
        "preview": ("payment.record",),
        "verify": ("payment.validate",),
        "cancel": ("payment.cancel_request",),
        "approve_cancel": ("payment.cancel_approve",),
        "reject_cancel": ("payment.cancel_approve",),
    }
    serializer_class = PaymentSerializer
    filterset_class = PaymentFilter
    search_fields = [
        "reference",
        "external_reference",
        "receipt__number",
        "enrollment__student__reference",
        "enrollment__student__user__last_name",
        "enrollment__student__user__first_name",
    ]
    ordering_fields = ["paid_on", "recorded_at", "amount"]

    def get_queryset(self):
        return payment_queryset().order_by("-recorded_at", "-pk")

    def _detail(self, payment, http_status=status.HTTP_200_OK, **extra):
        payment = payment_queryset().get(pk=payment.pk)
        serializer = PaymentResultSerializer if extra else PaymentSerializer
        for key, value in extra.items():
            setattr(payment, key, value)
        return Response(serializer(payment).data, status=http_status)

    @extend_schema(
        summary="Aperçu de l'imputation",
        description="Rien n'est écrit. Par défaut : échéance non soldée la plus ancienne, puis les "
        "suivantes. "
        "Mêmes contrôles que la saisie (reste dû, paiements partiels).",
        request=PaymentPreviewSerializer,
        responses=PreviewResultSerializer,
    )
    @action(detail=False, methods=["post"])
    def preview(self, request):
        serializer = PaymentPreviewSerializer(data=_parse_allocations(request.data))
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        plan = services.plan_allocation(data["enrollment"], data["amount"], data.get("allocations"))
        lines = [
            {
                "installment": item.pk,
                "label": item.label,
                "due_date": item.due_date,
                "amount_due": item.amount_due,
                "remaining_before": item.available,
                "amount": part,
                "remaining_after": item.available - part,
            }
            for item, part in plan
        ]
        return Response(PreviewResultSerializer({"amount": data["amount"], "allocations": lines}).data)

    @extend_schema(
        summary="Enregistrer un paiement",
        description="JSON, ou multipart avec `proof` (PDF, PNG, JPEG ; `allocations` en texte JSON). Validé "
        "et "
        "reçu émis aussitôt, sauf si la double vérification est activée (`pending_verification`). 409 "
        "`duplicate_reference` si la référence existe déjà pour ce moyen. N'a aucun effet sur le statut "
        "de la demande ni de l'inscription.",
        request={"application/json": PaymentCreateSerializer, "multipart/form-data": PaymentCreateSerializer},
        responses={201: PaymentCreatedSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = PaymentCreateSerializer(data=_parse_allocations(request.data))
        serializer.is_valid(raise_exception=True)
        payment = services.record_payment(actor=request.user, request=request, **serializer.validated_data)
        payment = payment_queryset().get(pk=payment.pk)
        # Même condition que `services._issue_receipt` : reçu émis, envoi automatique activé, adresse connue.
        payment.receipt_emailed = bool(
            payment.status == PaymentStatus.VALIDATED
            and AcademySettings.load().email_receipts
            and payment.enrollment.student.user.email
        )
        return Response(PaymentCreatedSerializer(payment).data, status=status.HTTP_201_CREATED)

    def _reason(self):
        serializer = ReasonSerializer(data=self.request.data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data["reason"]

    @extend_schema(
        summary="Valider un paiement à vérifier",
        description="Par une autre personne des finances que l'auteur de la saisie (403 sinon), avec un "
        "commentaire. Émet le reçu. 409 `allocation_outdated` si l'échéancier a changé depuis la saisie.",
        request=ReasonSerializer,
        responses=PaymentSerializer,
    )
    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        payment = services.verify_payment(
            actor=request.user, payment=self.get_object(), reason=self._reason(), request=request
        )
        return self._detail(payment)

    @extend_schema(
        summary="Annuler un paiement",
        description="Motif obligatoire. Le jour de la saisie : annulation immédiate. Ensuite : demande "
        "(`cancellation_requested` = vrai) soumise à l'approbation de la fonction admin. Le reçu reste "
        "consultable avec la mention « Annulé ».",
        request=ReasonSerializer,
        responses=PaymentResultSerializer,
    )
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        payment, requested = services.cancel_payment(
            actor=request.user, payment=self.get_object(), reason=self._reason(), request=request
        )
        return self._detail(payment, cancellation_requested=requested)

    @extend_schema(
        summary="Approuver une demande d'annulation",
        description="Fonction admin, autre personne que le demandeur ; `reason` obligatoire.",
        request=ReasonSerializer,
        responses=PaymentSerializer,
    )
    @action(detail=True, methods=["post"], url_path="approve-cancel")
    def approve_cancel(self, request, pk=None):
        payment = services.approve_cancellation(
            actor=request.user, payment=self.get_object(), reason=self._reason(), request=request
        )
        return self._detail(payment)

    @extend_schema(
        summary="Refuser une demande d'annulation",
        description="Fonction admin, autre personne que le demandeur ; `reason` obligatoire. La demande "
        "refusée reste dans le journal d'audit.",
        request=ReasonSerializer,
        responses=PaymentSerializer,
    )
    @action(detail=True, methods=["post"], url_path="reject-cancel")
    def reject_cancel(self, request, pk=None):
        payment = services.reject_cancellation(
            actor=request.user, payment=self.get_object(), reason=self._reason(), request=request
        )
        return self._detail(payment)

    @extend_schema(
        summary="Justificatif du paiement",
        description="Fichier privé, servi après contrôle des droits.",
        responses={(200, "application/octet-stream"): OpenApiTypes.BINARY},
    )
    @action(detail=True, methods=["get"])
    def proof(self, request, pk=None):
        payment = self.get_object()
        if not payment.proof:
            raise NotFound("Aucun justificatif pour ce paiement.")
        return FileResponse(
            payment.proof.open("rb"), as_attachment=True, filename=payment.proof.name.rsplit("/")[-1]
        )


# --- Reçus ---


def receipt_data(receipt):
    receipt.cancelled = receipt.payment.status == PaymentStatus.CANCELLED
    return ReceiptSerializer(receipt).data


def receipt_queryset():
    return Receipt.objects.select_related(
        "payment__method", "payment__enrollment__student__user", "payment__enrollment__session__course"
    ).prefetch_related("payment__allocations__installment")


@extend_schema(
    tags=[TAG],
    summary="Données d'un reçu",
    description="Le reçu d'un paiement annulé reste consultable (`cancelled` = vrai). PDF : `…/pdf/`.",
    responses=ReceiptSerializer,
)
class ReceiptView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("finance.view",)}

    def get(self, request, number):
        return Response(receipt_data(get_object_or_404(receipt_queryset(), number=number)))


@extend_schema(
    tags=[TAG],
    summary="Envoyer le reçu par e-mail",
    description="Envoi (ou nouvel envoi) du PDF à l'adresse du compte de l'apprenant, jamais à une adresse "
    "libre. `delivery` dit ce qui s'est réellement passé. 409 si le paiement est annulé ou sans adresse.",
    request=None,
    responses=DeliverySerializer,
)
class ReceiptEmailView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"post": ("payment.record",)}

    def post(self, request, number):
        receipt = get_object_or_404(receipt_queryset(), number=number)
        delivery = services.email_receipt(actor=request.user, receipt=receipt, request=request)
        return Response({"delivery": delivery, "to": receipt.payment.enrollment.student.user.email})


PDF_RESPONSE = {(200, "application/pdf"): OpenApiTypes.BINARY}


CSV_RESPONSE = {(200, "text/csv"): OpenApiTypes.BINARY}
CSV_FORMAT = "Séparateur « ; », UTF-8 avec BOM. Export journalisé (FIN-012)."


class ExportView(APIView):
    """Base des exports CSV : filtres validés, puis fichier journalisé."""

    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("finance.view",)}
    kind, columns, filterset_class = "", [], None

    def get_queryset(self):
        raise NotImplementedError

    def rows(self, queryset):
        raise NotImplementedError

    def get(self, request):
        filterset = self.filterset_class(request.query_params, queryset=self.get_queryset())
        if not filterset.is_valid():
            raise translate_validation(filterset.errors)
        return csv_response(
            request=request, kind=self.kind, columns=self.columns, rows=self.rows(filterset.qs)
        )


@extend_schema_view(
    get=extend_schema(
        tags=[TAG],
        summary="Exporter les paiements (CSV)",
        description="Mêmes filtres que le journal des paiements (`from`, `to`, `method`, `status`, "
        f"`enrollment`, `cohort`, `session`, `course`). {CSV_FORMAT}",
        responses=CSV_RESPONSE,
    )
)
class PaymentExportView(ExportView):
    kind, columns, filterset_class = "paiements", export.PAYMENT_COLUMNS, PaymentFilter

    def get_queryset(self):
        return (
            payment_queryset()
            .select_related("enrollment__session__course", "enrollment__cohort")
            .order_by("paid_on", "pk")
        )

    def rows(self, queryset):
        return export.payment_rows(queryset)


@extend_schema_view(
    get=extend_schema(
        tags=[TAG],
        summary="Exporter les échéanciers (CSV)",
        description="Toutes les échéances, avec le réglé, le reste dû et le statut du jour. Filtres : "
        f"`enrollment`, `cohort`, `session`, `course`. {CSV_FORMAT}",
        responses=CSV_RESPONSE,
    )
)
class InstallmentExportView(ExportView):
    kind, columns, filterset_class = "echeanciers", export.INSTALLMENT_COLUMNS, OverdueFilter

    def get_queryset(self):
        return selectors.with_amounts(
            Installment.objects.select_related(
                "enrollment__student__user", "enrollment__session__course", "enrollment__cohort"
            )
        ).order_by("enrollment__student__user__last_name", "enrollment_id", "rank")

    def rows(self, queryset):
        return export.installment_rows(selectors.describe(list(queryset)))


@extend_schema_view(
    get=extend_schema(
        tags=[TAG],
        summary="Exporter les remboursements (CSV)",
        description=f"Filtres : `status`, `payment`, `enrollment`, `cohort`. {CSV_FORMAT}",
        responses=CSV_RESPONSE,
    )
)
class RefundExportView(ExportView):
    kind, columns, filterset_class = "remboursements", export.REFUND_COLUMNS, RefundFilter

    def get_queryset(self):
        return Refund.objects.select_related(
            "payment__enrollment__student__user", "payment__enrollment__session__course",
            "payment__enrollment__cohort", "method", "requested_by", "decided_by",
        ).order_by("requested_at", "pk")  # fmt: skip

    def rows(self, queryset):
        return export.refund_rows(queryset)


@extend_schema(
    tags=[TAG],
    summary="Reçu en PDF",
    description="Reçu conforme à la charte (FIN-006), produit à la demande à partir des données du reçu. "
    "Celui d'un paiement annulé porte la mention « ANNULÉ ».",
    responses=PDF_RESPONSE,
)
class ReceiptPdfView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("finance.view",)}

    def get(self, request, number):
        return receipt_pdf_response(get_object_or_404(receipt_queryset(), number=number))


# --- Remboursements ---


@extend_schema(tags=[TAG])
class RefundViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("finance.view",),
        "create": ("payment.cancel_request",),
        "approve": ("payment.cancel_approve",),
        "reject": ("payment.cancel_approve",),
    }
    serializer_class = RefundSerializer
    filterset_class = RefundFilter
    ordering_fields = ["requested_at", "amount"]

    def get_queryset(self):
        return Refund.objects.select_related("payment", "method", "requested_by", "decided_by").order_by(
            "-requested_at", "-pk"
        )

    @extend_schema(
        summary="Demander un remboursement",
        description="Paiement validé seulement ; montant au plus égal au montant non encore remboursé ; "
        "motif "
        "obligatoire. Sans effet sur les soldes avant l'approbation.",
        request=RefundCreateSerializer,
        responses={201: RefundSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = RefundCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        refund = services.request_refund(actor=request.user, request=request, **serializer.validated_data)
        return Response(
            RefundSerializer(self.get_queryset().get(pk=refund.pk)).data, status=status.HTTP_201_CREATED
        )

    @extend_schema(
        summary="Approuver un remboursement",
        description="Fonction admin, autre personne que le demandeur ; `reason` obligatoire. Le montant est "
        "retiré des imputations du paiement en commençant par la dernière échéance, qui peut redevenir due.",
        request=RefundDecisionSerializer,
        responses=RefundSerializer,
    )
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        serializer = RefundDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        refund = services.approve_refund(
            actor=request.user, refund=self.get_object(), request=request, **serializer.validated_data
        )
        return Response(RefundSerializer(self.get_queryset().get(pk=refund.pk)).data)

    @extend_schema(summary="Refuser un remboursement", request=ReasonSerializer, responses=RefundSerializer)
    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        serializer = ReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        refund = services.reject_refund(
            actor=request.user,
            refund=self.get_object(),
            reason=serializer.validated_data["reason"],
            request=request,
        )
        return Response(RefundSerializer(self.get_queryset().get(pk=refund.pk)).data)


# --- Relances ---


@extend_schema(tags=[TAG])
class ReminderViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("payment.remind",),
        "create": ("payment.remind",),
        "run": ("payment.remind",),
    }
    serializer_class = ReminderSerializer
    filterset_class = ReminderFilter

    def get_queryset(self):
        return PaymentReminder.objects.select_related("author").order_by("-occurred_at", "-pk")

    @extend_schema(summary="Enregistrer une relance", responses={201: ReminderSerializer})
    def create(self, request, *args, **kwargs):
        serializer = ReminderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        enrollment = data.pop("enrollment")
        reminder = services.record_reminder(actor=request.user, enrollment=enrollment, data=data)
        return Response(ReminderSerializer(reminder).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Envoyer les rappels automatiques du jour",
        description="Même traitement que la tâche quotidienne `send_payment_reminders` : sans doublon "
        "(chaque rappel part une seule fois), utile si la tâche planifiée n'a pas tourné. Journalisé.",
        request=None,
        responses=ReminderRunSerializer,
    )
    @action(detail=False, methods=["post"])
    def run(self, request):
        result = services.send_payment_reminders()
        record_audit(
            actor=request.user, action="payment_reminders.run", target=None, after=result, request=request
        )
        return Response({**result, "last_run_at": AcademySettings.load().reminders_last_run_at})


# --- Synthèse ---


class SummaryQuerySerializer(serializers.Serializer):
    start = serializers.DateField(required=False, allow_null=True)
    to = serializers.DateField(required=False)
    course = serializers.PrimaryKeyRelatedField(queryset=Course.objects.all(), required=False)
    session = serializers.PrimaryKeyRelatedField(queryset=Session.objects.all(), required=False)
    cohort = serializers.PrimaryKeyRelatedField(queryset=Cohort.objects.all(), required=False)

    def validate(self, attrs):
        attrs.setdefault("to", timezone.localdate())
        if attrs.get("start") and attrs["start"] > attrs["to"]:
            raise serializers.ValidationError({"from": "La date de début dépasse la date de fin."})
        return attrs


@extend_schema(
    tags=[TAG],
    summary="Synthèse financière (FIN-009)",
    description="Attendu (échéances de la période, `to` = aujourd'hui par défaut), encaissé net (paiements "
    "validés reçus sur la période − remboursements approuvés), reste à payer, retards à ce jour, taux de "
    "recouvrement (null si rien n'est attendu). Montants agrégés seulement, sans nom.",
    parameters=[
        OpenApiParameter("from", OpenApiTypes.DATE),
        OpenApiParameter("to", OpenApiTypes.DATE),
        OpenApiParameter("course", OpenApiTypes.INT),
        OpenApiParameter("session", OpenApiTypes.INT),
        OpenApiParameter("cohort", OpenApiTypes.INT),
    ],
    responses=FinanceSummarySerializer,
)
class SummaryView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("finance.summary",)}

    def get(self, request):
        params = {key: value for key, value in request.query_params.items() if value != ""}
        if "from" in params:
            params["start"] = params.pop("from")
        query = SummaryQuerySerializer(data=params)
        query.is_valid(raise_exception=True)
        data = selectors.summary(
            start=query.validated_data.get("start"),
            end=query.validated_data["to"],
            course=query.validated_data.get("course"),
            session=query.validated_data.get("session"),
            cohort=query.validated_data.get("cohort"),
        )
        return Response(FinanceSummarySerializer(data).data)


# --- Espace apprenant ---


@extend_schema(
    tags=["Espace apprenant"],
    summary="Ma situation financière",
    description="Pour chaque inscription ayant un échéancier : échéances, soldes et paiements (sans note "
    "interne ni justificatif).",
    responses=StudentBillingSerializer(many=True),
)
class MyBillingView(APIView):
    permission_classes = [IsStudent]

    def get(self, request):
        enrollments = (
            enrollment_queryset()
            .filter(student__user=request.user, installments__isnull=False)
            .distinct()
            .order_by("-created_at", "-pk")
        )
        result = []
        for enrollment in enrollments:
            payments = (
                Payment.objects.filter(enrollment=enrollment)
                .select_related("method", "receipt")
                .prefetch_related("allocations__installment")
                .order_by("-paid_on", "-pk")
            )
            result.append(billing_data(enrollment, payments=payments))
        return Response(StudentBillingSerializer(result, many=True).data)


@extend_schema(
    tags=["Espace apprenant"],
    summary="Mon reçu",
    description="Données d'un reçu de l'apprenant connecté (404 pour tout autre reçu). PDF : voir Q19.",
    responses=ReceiptSerializer,
)
class MyReceiptView(APIView):
    permission_classes = [IsStudent]

    def get(self, request, number):
        receipt = get_object_or_404(
            receipt_queryset(), number=number, payment__enrollment__student__user=request.user
        )
        return Response(receipt_data(receipt))


@extend_schema(
    tags=["Espace apprenant"],
    summary="Mon reçu en PDF",
    description="404 pour le reçu d'un autre apprenant.",
    responses=PDF_RESPONSE,
)
class MyReceiptPdfView(APIView):
    permission_classes = [IsStudent]

    def get(self, request, number):
        receipt = get_object_or_404(
            receipt_queryset(), number=number, payment__enrollment__student__user=request.user
        )
        return receipt_pdf_response(receipt)
