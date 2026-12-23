"""Finances (API_DOCUMENTATION §10). Montants en FCFA, entiers, renvoyés en chaînes."""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.admissions.serializers import PersonRefSerializer
from apps.students.models import Enrollment
from apps.students.serializers import CohortRefSerializer, EnrollmentSessionSerializer, StudentRefSerializer
from common.serializers import ScopeSerializer

from .choices import InstallmentStatus, PaymentStatus
from .models import Installment, Payment, PaymentAllocation, PaymentMethod, PaymentReminder, Refund
from .proofs import validate_proof


def amount_field(**extra):
    return serializers.DecimalField(max_digits=12, decimal_places=0, **extra)


class PaymentMethodSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentMethod
        fields = ["code", "label", "requires_reference"]


class MethodField(serializers.SlugRelatedField):
    def __init__(self, **kwargs):
        super().__init__(
            slug_field="code",
            queryset=PaymentMethod.objects.filter(is_active=True),
            error_messages={"does_not_exist": "Moyen de paiement inconnu ou inactif."},
            **kwargs,
        )


# --- Échéances ---


class InstallmentStateSerializer(serializers.ModelSerializer):
    """Échéance avec son état calculé (REGLES_METIER §5.2)."""

    paid_amount = amount_field(read_only=True)
    pending_amount = amount_field(read_only=True)
    remaining = amount_field(read_only=True)
    status = serializers.ChoiceField(choices=InstallmentStatus.choices, read_only=True)
    days_late = serializers.IntegerField(read_only=True)

    class Meta:
        model = Installment
        fields = [
            "id", "kind", "rank", "label", "due_date", "amount_due", "paid_amount", "pending_amount",
            "remaining", "status", "days_late", "waived_at", "waived_reason",
        ]  # fmt: skip
        read_only_fields = fields


class StudentInstallmentSerializer(InstallmentStateSerializer):
    class Meta(InstallmentStateSerializer.Meta):
        fields = [
            "id", "kind", "rank", "label", "due_date", "amount_due", "paid_amount", "remaining", "status",
            "days_late", "waived_at",
        ]  # fmt: skip
        read_only_fields = fields


class InstallmentUpdateSerializer(serializers.Serializer):
    due_date = serializers.DateField(required=False)
    amount_due = amount_field(required=False, min_value=1)
    reason = serializers.CharField(allow_blank=True, required=False, default="")

    def validate(self, attrs):
        if "due_date" not in attrs and "amount_due" not in attrs:
            raise serializers.ValidationError("Indiquez une nouvelle date ou un nouveau montant.")
        return attrs


class EnrollmentRefSerializer(serializers.ModelSerializer):
    student = StudentRefSerializer(read_only=True)
    session = EnrollmentSessionSerializer(read_only=True)
    cohort = CohortRefSerializer(read_only=True)

    class Meta:
        model = Enrollment
        fields = ["id", "status", "student", "session", "cohort"]


class OverdueInstallmentSerializer(InstallmentStateSerializer):
    enrollment = EnrollmentRefSerializer(read_only=True)
    last_reminder_at = serializers.DateTimeField(read_only=True, allow_null=True)

    class Meta(InstallmentStateSerializer.Meta):
        fields = [*InstallmentStateSerializer.Meta.fields, "enrollment", "last_reminder_at"]
        read_only_fields = fields


# --- Paiements ---


class AllocationSerializer(serializers.ModelSerializer):
    label = serializers.CharField(source="installment.label", read_only=True)
    due_date = serializers.DateField(source="installment.due_date", read_only=True)

    class Meta:
        model = PaymentAllocation
        fields = ["installment", "label", "due_date", "amount"]


class AllocationInputSerializer(serializers.Serializer):
    installment = serializers.PrimaryKeyRelatedField(queryset=Installment.objects.all())
    amount = amount_field(min_value=1)


class RefundSerializer(serializers.ModelSerializer):
    payment = serializers.CharField(source="payment.reference", read_only=True)
    method = PaymentMethodSerializer(read_only=True)
    requested_by = PersonRefSerializer(read_only=True)
    decided_by = PersonRefSerializer(read_only=True)

    class Meta:
        model = Refund
        fields = [
            "id", "payment", "amount", "method", "external_reference", "refunded_on", "reason", "status",
            "requested_by", "requested_at", "decided_by", "decided_at", "decision_reason",
        ]  # fmt: skip
        read_only_fields = fields


class PaymentCancelRequestSerializer(serializers.Serializer):
    requested_by = PersonRefSerializer(source="cancel_requested_by", read_only=True)
    requested_at = serializers.DateTimeField(source="cancel_requested_at", read_only=True)
    reason = serializers.CharField(source="cancel_request_reason", read_only=True)


class PaymentSerializer(serializers.ModelSerializer):
    """Paiement vu par les finances et l'administration."""

    student = StudentRefSerializer(source="enrollment.student", read_only=True)
    method = PaymentMethodSerializer(read_only=True)
    has_proof = serializers.SerializerMethodField()
    replaces = serializers.CharField(source="replaces.reference", read_only=True, allow_null=True)
    receipt = serializers.CharField(source="receipt.number", read_only=True, allow_null=True)
    recorded_by = PersonRefSerializer(read_only=True)
    verified_by = PersonRefSerializer(read_only=True)
    cancelled_by = PersonRefSerializer(read_only=True)
    cancel_request = serializers.SerializerMethodField()
    allocations = AllocationSerializer(many=True, read_only=True)
    refunds = RefundSerializer(many=True, read_only=True)

    class Meta:
        model = Payment
        fields = [
            "id", "reference", "enrollment", "student", "amount", "paid_on", "method", "external_reference",
            "has_proof", "status", "note", "replaces", "receipt", "recorded_by", "recorded_at", "verified_by",
            "verified_at", "verification_comment", "cancel_request", "cancelled_by", "cancelled_at",
            "cancel_reason", "allocations", "refunds",
        ]  # fmt: skip
        read_only_fields = fields

    def get_has_proof(self, payment) -> bool:
        return bool(payment.proof)

    def get_cancel_request(self, payment) -> PaymentCancelRequestSerializer(allow_null=True):
        if not payment.cancel_requested_at or payment.status == PaymentStatus.CANCELLED:
            return None
        return PaymentCancelRequestSerializer(payment).data


class PaymentResultSerializer(PaymentSerializer):
    """Réponse d'une annulation : `cancellation_requested` vaut vrai si une approbation est attendue."""

    cancellation_requested = serializers.BooleanField(read_only=True)

    class Meta(PaymentSerializer.Meta):
        fields = [*PaymentSerializer.Meta.fields, "cancellation_requested"]
        read_only_fields = fields


class StudentPaymentSerializer(serializers.ModelSerializer):
    """Paiement vu par l'apprenant : sans note interne, auteur ni justificatif."""

    method = serializers.CharField(source="method.label", read_only=True)
    receipt = serializers.CharField(source="receipt.number", read_only=True, allow_null=True)
    allocations = AllocationSerializer(many=True, read_only=True)

    class Meta:
        model = Payment
        fields = ["reference", "amount", "paid_on", "method", "status", "receipt", "allocations"]
        read_only_fields = fields


class PaymentPreviewSerializer(serializers.Serializer):
    enrollment = serializers.PrimaryKeyRelatedField(queryset=Enrollment.objects.all())
    amount = amount_field(min_value=1)
    allocations = AllocationInputSerializer(many=True, required=False)


class PaymentCreateSerializer(PaymentPreviewSerializer):
    paid_on = serializers.DateField()
    method = MethodField()
    external_reference = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    note = serializers.CharField(required=False, allow_blank=True, default="")
    proof = serializers.FileField(required=False, allow_null=True)
    replaces = serializers.PrimaryKeyRelatedField(
        queryset=Payment.objects.filter(status=PaymentStatus.CANCELLED), required=False, allow_null=True
    )

    def validate_proof(self, proof):
        return validate_proof(proof)


class PreviewLineSerializer(serializers.Serializer):
    installment = serializers.IntegerField()
    label = serializers.CharField()
    due_date = serializers.DateField()
    amount_due = amount_field()
    remaining_before = amount_field()
    amount = amount_field()
    remaining_after = amount_field()


class PreviewResultSerializer(serializers.Serializer):
    amount = amount_field()
    allocations = PreviewLineSerializer(many=True)


# --- Remboursements ---


class RefundCreateSerializer(serializers.Serializer):
    payment = serializers.PrimaryKeyRelatedField(queryset=Payment.objects.all())
    amount = amount_field(min_value=1)
    method = MethodField()
    reason = serializers.CharField(allow_blank=True, required=False, default="")
    external_reference = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    refunded_on = serializers.DateField(required=False, allow_null=True)


class RefundDecisionSerializer(serializers.Serializer):
    reason = serializers.CharField(allow_blank=True, required=False, default="")
    refunded_on = serializers.DateField(required=False, allow_null=True)
    external_reference = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")


# --- Réduction et relances ---


class DiscountSerializer(serializers.Serializer):
    amount = amount_field(min_value=0)
    reason = serializers.CharField(allow_blank=True, required=False, default="")


class StudentContactSerializer(serializers.Serializer):
    email = serializers.EmailField(allow_blank=True)
    phone = serializers.CharField(allow_blank=True)


class PaymentCreatedSerializer(PaymentSerializer):
    """Réponse à la saisie : le paiement, l'envoi automatique du reçu (prévu ou non) et le contact de
    l'apprenant, pour partager le reçu sans autre requête."""

    receipt_emailed = serializers.BooleanField(read_only=True)
    contact = serializers.SerializerMethodField()

    class Meta(PaymentSerializer.Meta):
        fields = [*PaymentSerializer.Meta.fields, "receipt_emailed", "contact"]
        read_only_fields = fields

    @extend_schema_field(StudentContactSerializer)
    def get_contact(self, payment):
        user = payment.enrollment.student.user
        return {"email": user.email, "phone": user.phone}


class ReminderSerializer(serializers.ModelSerializer):
    enrollment = serializers.PrimaryKeyRelatedField(queryset=Enrollment.objects.all())
    installment = serializers.PrimaryKeyRelatedField(
        queryset=Installment.objects.all(), required=False, allow_null=True
    )
    author = PersonRefSerializer(read_only=True)
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = PaymentReminder
        fields = [
            "id", "enrollment", "installment", "kind", "kind_label", "channel", "outcome", "note",
            "occurred_at", "next_follow_up_at", "author", "created_at",
        ]  # fmt: skip
        read_only_fields = ["id", "kind", "author", "created_at"]


class ReminderRunSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    before_due = serializers.IntegerField()
    overdue = serializers.IntegerField()
    last_run_at = serializers.DateTimeField(allow_null=True)


# --- Situation d'une inscription et synthèse ---


class BalancesSerializer(serializers.Serializer):
    expected_to_date = amount_field()
    total_planned = amount_field()
    collected = amount_field()
    remaining = amount_field()
    overdue_amount = amount_field()
    overdue_count = serializers.IntegerField()
    pending_verification = amount_field()


class BillingEnrollmentSerializer(EnrollmentRefSerializer):
    class Meta(EnrollmentRefSerializer.Meta):
        fields = [
            *EnrollmentRefSerializer.Meta.fields, "partial_payment_allowed", "discount_amount",
            "discount_reason",
        ]  # fmt: skip


class BillingSerializer(serializers.Serializer):
    enrollment = BillingEnrollmentSerializer()
    balances = BalancesSerializer()
    installments = InstallmentStateSerializer(many=True)
    payments = PaymentSerializer(many=True)


class StudentBillingSerializer(serializers.Serializer):
    enrollment = EnrollmentRefSerializer()
    balances = BalancesSerializer()
    installments = StudentInstallmentSerializer(many=True)
    payments = StudentPaymentSerializer(many=True)


class ReceiptSerializer(serializers.Serializer):
    """Données du reçu ; le PDF conforme à la charte est servi par `…/pdf/`."""

    number = serializers.CharField()
    issued_at = serializers.DateTimeField()
    cancelled = serializers.BooleanField()
    payment = serializers.CharField(source="payment.reference")
    amount = amount_field(source="payment.amount")
    paid_on = serializers.DateField(source="payment.paid_on")
    method = serializers.CharField(source="payment.method.label")
    external_reference = serializers.CharField(source="payment.external_reference")
    student = StudentRefSerializer(source="payment.enrollment.student")
    session = EnrollmentSessionSerializer(source="payment.enrollment.session")
    allocations = AllocationSerializer(source="payment.allocations.all", many=True)


class OverdueSummarySerializer(serializers.Serializer):
    as_of = serializers.DateField()
    amount = amount_field()
    installments = serializers.IntegerField()
    enrollments = serializers.IntegerField()


class FinanceSummarySerializer(serializers.Serializer):
    period = serializers.DictField()
    scope = ScopeSerializer()
    expected = amount_field()
    collected = amount_field()
    refunded = amount_field()
    pending_verification = amount_field()
    total_planned = amount_field()
    remaining = amount_field()
    overdue = OverdueSummarySerializer()
    recovery_rate = serializers.FloatField(
        allow_null=True,
        help_text="Part réglée des échéances échues de la période ; null si rien n'est attendu.",
    )
