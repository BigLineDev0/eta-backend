from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.accounts.models import User
from apps.admissions.serializers import PersonRefSerializer
from apps.students.models import Enrollment
from apps.students.serializers import CohortRefSerializer, StudentRefSerializer
from common.serializers import ScopeSerializer

from .choices import (
    TRANSITIONS,
    ActionStatus,
    ActionType,
    AlertState,
    ContactChannel,
    ContactResult,
    DropoutReason,
    EventKind,
    Opinion,
    ReportedSignal,
)
from .models import Alert, AlertEvent, AlertRule, SupportAction


def _confidential(context) -> bool:
    return bool(context.get("confidential"))


class AlertEnrollmentSerializer(serializers.ModelSerializer):
    student = StudentRefSerializer(read_only=True)
    cohort = CohortRefSerializer(read_only=True)

    class Meta:
        model = Enrollment
        fields = ["id", "student", "cohort", "status", "participation_status"]


class AlertListSerializer(serializers.ModelSerializer):
    enrollment = AlertEnrollmentSerializer(read_only=True)
    owner = PersonRefSerializer(read_only=True)
    signals_count = serializers.SerializerMethodField()

    class Meta:
        model = Alert
        fields = [
            "id",
            "enrollment",
            "origin",
            "state",
            "is_open",
            "facts",
            "signals_count",
            "owner",
            "opened_at",
            "closed_at",
        ]

    def get_signals_count(self, alert) -> int:
        return len(alert.facts)


class AlertExistenceSerializer(serializers.ModelSerializer):
    """Vue des finances : l'existence d'un suivi en cours, sans état ni faits (matrice : C limité)."""

    enrollment = serializers.IntegerField(source="enrollment_id")
    student = StudentRefSerializer(source="enrollment.student", read_only=True)
    cohort = CohortRefSerializer(source="enrollment.cohort", read_only=True)

    class Meta:
        model = Alert
        fields = ["id", "enrollment", "student", "cohort", "is_open", "opened_at"]


class AlertEventSerializer(serializers.ModelSerializer):
    author = PersonRefSerializer(read_only=True)
    payload = serializers.SerializerMethodField()

    class Meta:
        model = AlertEvent
        fields = ["id", "kind", "payload", "text", "author", "created_at"]

    def get_payload(self, event) -> dict:
        # Le motif consigné n'est lisible que par la pédagogie.
        if event.kind == EventKind.REASON_RECORDED and not _confidential(self.context):
            return {}
        return event.payload


class SupportActionSerializer(serializers.ModelSerializer):
    owner = PersonRefSerializer(read_only=True)
    created_by = PersonRefSerializer(read_only=True)

    class Meta:
        model = SupportAction
        fields = [
            "id",
            "alert",
            "action_type",
            "description",
            "owner",
            "due_date",
            "status",
            "outcome",
            "created_by",
            "created_at",
            "updated_at",
        ]


class AlertDetailSerializer(AlertListSerializer):
    events = AlertEventSerializer(many=True, read_only=True)
    actions = SupportActionSerializer(many=True, read_only=True)
    opened_by = PersonRefSerializer(read_only=True)
    allowed_transitions = serializers.SerializerMethodField(help_text="États accessibles par `transition/`.")
    can_confirm_dropout = serializers.SerializerMethodField()
    closure_reason = serializers.SerializerMethodField(
        help_text="Motif d'interruption : pédagogie seulement."
    )
    reason_comment = serializers.SerializerMethodField(
        help_text="Commentaire confidentiel : pédagogie seulement."
    )

    class Meta(AlertListSerializer.Meta):
        fields = [
            *AlertListSerializer.Meta.fields,
            "opened_by",
            "closing_summary",
            "closure_reason",
            "reason_comment",
            "allowed_transitions",
            "can_confirm_dropout",
            "events",
            "actions",
        ]

    @extend_schema_field(serializers.ListField(child=serializers.ChoiceField(choices=AlertState.choices)))
    def get_allowed_transitions(self, alert):
        return sorted(TRANSITIONS.get(alert.state, ()))

    def get_can_confirm_dropout(self, alert) -> bool:
        return alert.state == AlertState.INTERRUPTION_TO_CONFIRM and any(
            e.kind == EventKind.CONTACT_ATTEMPT for e in alert.events.all()
        )

    @extend_schema_field(serializers.ChoiceField(choices=DropoutReason.choices, allow_null=True))
    def get_closure_reason(self, alert):
        return (alert.closure_reason or None) if _confidential(self.context) else None

    def get_reason_comment(self, alert) -> str | None:
        return alert.reason_comment if _confidential(self.context) else None


# --- Entrées ---


class ReportSerializer(serializers.Serializer):
    enrollment = serializers.PrimaryKeyRelatedField(queryset=Enrollment.objects.select_related("cohort"))
    signals = serializers.ListField(
        child=serializers.ChoiceField(choices=ReportedSignal.choices), allow_empty=False, max_length=10
    )
    comment = serializers.CharField(max_length=2000, help_text="Ce qui a été observé.")

    def validate_signals(self, value):
        return list(dict.fromkeys(value))


class OpinionSerializer(serializers.Serializer):
    opinion = serializers.ChoiceField(choices=Opinion.choices)
    comment = serializers.CharField(max_length=2000)


class ContactAttemptSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=ContactChannel.choices)
    result = serializers.ChoiceField(choices=ContactResult.choices)
    comment = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
    occurred_at = serializers.DateTimeField(required=False, help_text="Par défaut : maintenant.")


class NoteSerializer(serializers.Serializer):
    text = serializers.CharField(max_length=2000)


def _user_field(**kwargs):
    return serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(kind__in=("staff", "trainer")), **kwargs
    )


class ActionCreateSerializer(serializers.Serializer):
    action_type = serializers.ChoiceField(choices=ActionType.choices)
    description = serializers.CharField(max_length=2000)
    owner = _user_field(help_text="Membre de l'équipe pédagogique ou formateur de la promotion.")
    due_date = serializers.DateField()


class ActionUpdateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=ActionStatus.choices, required=False)
    outcome = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    due_date = serializers.DateField(required=False)


class TransitionSerializer(serializers.Serializer):
    state = serializers.ChoiceField(
        choices=[c for c in AlertState.choices if c[0] != AlertState.DROPOUT_CONFIRMED],
        help_text="L'abandon se confirme par `confirm-dropout/`.",
    )
    reason = serializers.CharField(
        required=False, allow_blank=True, default="", help_text="Bilan obligatoire pour une clôture."
    )


class ConfirmDropoutSerializer(serializers.Serializer):
    reason_category = serializers.ChoiceField(choices=DropoutReason.choices)
    comment = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=2000,
        help_text="Facultatif et confidentiel : l'apprenant n'est jamais tenu de se justifier.",
    )  # fmt: skip


class AssignOwnerSerializer(serializers.Serializer):
    owner = _user_field()


# --- Règles et statistiques ---


class AlertRuleSerializer(serializers.ModelSerializer):
    updated_by = PersonRefSerializer(read_only=True)

    class Meta:
        model = AlertRule
        fields = ["code", "label", "description", "params", "level", "is_active", "updated_by", "updated_at"]
        read_only_fields = ["code", "label", "description", "updated_by", "updated_at"]


class RuleUpdateSerializer(serializers.Serializer):
    params = serializers.JSONField(required=False)
    level = serializers.ChoiceField(choices=AlertRule._meta.get_field("level").choices, required=False)
    is_active = serializers.BooleanField(required=False)


class PeriodScopeQuerySerializer(serializers.Serializer):
    start = serializers.DateField(required=False)
    to = serializers.DateField(required=False)
    course = serializers.IntegerField(required=False)
    session = serializers.IntegerField(required=False)
    cohort = serializers.IntegerField(required=False)

    def validate(self, attrs):
        if attrs.get("start") and attrs.get("to") and attrs["start"] > attrs["to"]:
            raise serializers.ValidationError({"from": "La date de début dépasse la date de fin."})
        return attrs


class AlertStatsSerializer(serializers.Serializer):
    period = serializers.DictField(help_text="`{from, to}` ; nuls sans filtre de période.")
    scope = ScopeSerializer()
    open_by_state = serializers.DictField(child=serializers.IntegerField())
    opened = serializers.IntegerField()
    closed_by_state = serializers.DictField(child=serializers.IntegerField())


class ReasonCountSerializer(serializers.Serializer):
    reason = serializers.ChoiceField(choices=DropoutReason.choices)
    label = serializers.CharField()
    count = serializers.IntegerField()


class DropoutReasonsSerializer(serializers.Serializer):
    period = serializers.DictField(help_text="`{from, to}` ; nuls sans filtre de période.")
    scope = ScopeSerializer()
    total = serializers.IntegerField()
    reasons = ReasonCountSerializer(many=True)
