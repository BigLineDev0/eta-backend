"""Tableaux de bord (API_DOCUMENTATION §14). Montants en chaînes (FCFA entiers), taux en décimaux
entre 0 et 1, `null` quand un indicateur n'est pas calculable."""

from django.utils import timezone
from rest_framework import serializers

from apps.admissions.serializers import LeadListSerializer
from apps.catalog.models import Course
from apps.cohorts.models import Cohort, Session
from apps.cohorts.serializers import CourseRefSerializer
from apps.finance.serializers import (
    FinanceSummarySerializer,
    OverdueInstallmentSerializer,
    PaymentSerializer,
    amount_field,
)
from apps.schedules.serializers import SeanceSerializer
from apps.students.serializers import CohortRefSerializer
from common.serializers import ScopeSerializer

RATE_HELP = "Entre 0 et 1 ; null si le dénominateur est nul."


def rate_field(help_text=RATE_HELP):
    return serializers.FloatField(allow_null=True, help_text=help_text)


class DashboardQuerySerializer(serializers.Serializer):
    """Filtres communs (§14) : `from` (nul = depuis l'ouverture), `to` (aujourd'hui par défaut)."""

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


class IndicatorPeriodSerializer(serializers.Serializer):
    # `from` est un mot réservé en Python : le champ est déclaré dans `get_fields`.
    to = serializers.DateField()

    def get_fields(self):
        fields = super().get_fields()
        fields["from"] = serializers.DateField(allow_null=True, help_text="Null : depuis l'ouverture.")
        return fields


class MetaSerializer(serializers.Serializer):
    period = IndicatorPeriodSerializer()
    scope = ScopeSerializer()


class AttendanceCountsSerializer(serializers.Serializer):
    present = serializers.IntegerField()
    late = serializers.IntegerField()
    absent = serializers.IntegerField()
    excused = serializers.IntegerField()


# --- Direction ---


class FunnelStepSerializer(serializers.Serializer):
    step = serializers.ChoiceField(
        choices=["received", "contacted", "pre_registered", "accepted", "converted"]
    )
    count = serializers.IntegerField()


class OriginSerializer(serializers.Serializer):
    channel = serializers.CharField()
    label = serializers.CharField()
    count = serializers.IntegerField()


class LeadsBlockSerializer(serializers.Serializer):
    received = serializers.IntegerField(help_text="Demandes créées sur la période, hors doublons annulés.")
    handled_rate = rate_field("Demandes avec un responsable et au moins un échange / reçues.")
    conversion_rate = rate_field("Converties / demandes ayant atteint « en discussion » ou au-delà.")
    funnel = FunnelStepSerializer(many=True)
    by_origin = OriginSerializer(many=True)


class CourseHeadcountSerializer(serializers.Serializer):
    course = serializers.DictField(help_text="`{id, code, title}`")
    in_training = serializers.IntegerField()


class HeadcountSerializer(serializers.Serializer):
    in_training = serializers.IntegerField(help_text="Inscriptions confirmées dans une promotion active.")
    started_total = serializers.IntegerField()
    confirmed_in_period = serializers.IntegerField()
    active_sessions = serializers.IntegerField()
    by_course = CourseHeadcountSerializer(many=True)


class CohortRateSerializer(serializers.Serializer):
    cohort = CohortRefSerializer()
    rate = rate_field()


class AttendanceBlockSerializer(serializers.Serializer):
    rate = rate_field("(présents + retards) / (présents + retards + absents), séances tenues de la période.")
    counts = AttendanceCountsSerializer()
    by_cohort = CohortRateSerializer(many=True)


class SuccessBlockSerializer(serializers.Serializer):
    cohorts = serializers.IntegerField(help_text="Promotions clôturées ou archivées du périmètre.")
    evaluated = serializers.IntegerField()
    succeeded = serializers.IntegerField()
    rate = rate_field()


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField()
    label = serializers.CharField()
    count = serializers.IntegerField()


class DropoutBlockSerializer(serializers.Serializer):
    confirmed_in_period = serializers.IntegerField()
    withdrawn_total = serializers.IntegerField()
    rate = rate_field("Interruptions confirmées / inscriptions commencées du périmètre.")
    reasons = ReasonSerializer(many=True)


class AlertsBlockSerializer(serializers.Serializer):
    open = serializers.IntegerField()
    open_by_state = serializers.DictField(child=serializers.IntegerField())
    closed_in_period = serializers.IntegerField()
    return_rate = rate_field(
        "Stabilisées / alertes passées par l'accompagnement puis clôturées sur la période."
    )


class MonthSerializer(serializers.Serializer):
    month = serializers.CharField(help_text="AAAA-MM")
    expected = amount_field()
    collected = amount_field()


class DirectionDashboardSerializer(MetaSerializer):
    headcount = HeadcountSerializer()
    leads = LeadsBlockSerializer()
    attendance = AttendanceBlockSerializer()
    success = SuccessBlockSerializer()
    dropouts = DropoutBlockSerializer()
    alerts = AlertsBlockSerializer()
    certificates_issued = serializers.IntegerField()
    finance = FinanceSummarySerializer()
    monthly = MonthSerializer(many=True)


# --- Pédagogie et formateur ---


class CohortOverviewSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    short_name = serializers.CharField()
    course = CourseRefSerializer()
    lead_trainer = serializers.CharField(allow_null=True)
    students_count = serializers.IntegerField()
    attendance_rate = rate_field()
    average = serializers.DecimalField(max_digits=4, decimal_places=2, allow_null=True)
    completion_rate = rate_field()
    modules_done = serializers.IntegerField()
    modules_total = serializers.IntegerField()
    open_alerts = serializers.IntegerField()


class OpenAlertsSerializer(serializers.Serializer):
    open = serializers.IntegerField()
    open_by_state = serializers.DictField(child=serializers.IntegerField())


class PedagogyDashboardSerializer(MetaSerializer):
    pending_roll_calls = SeanceSerializer(many=True)
    seances_today = SeanceSerializer(many=True)
    alerts = OpenAlertsSerializer()
    submissions_to_grade = serializers.IntegerField()
    certificates_to_validate = serializers.IntegerField()
    cohorts = CohortOverviewSerializer(many=True)


class SeanceAttendanceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    starts_at = serializers.DateTimeField()
    cohort = CohortRefSerializer()
    rate = rate_field()
    counts = AttendanceCountsSerializer()


class TrainerDashboardSerializer(MetaSerializer):
    cohorts = CohortOverviewSerializer(many=True)
    pending_roll_calls = serializers.IntegerField()
    submissions_to_grade = serializers.IntegerField()
    learners_to_follow = serializers.IntegerField(help_text="Alertes en cours dans ses promotions actives.")
    next_seance = SeanceSerializer(allow_null=True)
    recent_seances = SeanceAttendanceSerializer(
        many=True,
        help_text="Six dernières séances tenues dont l'appel est saisi, dans l'ordre chronologique.",
    )


# --- Finances ---


class PendingVerificationSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    amount = amount_field()


class LeadsToHandleSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    items = LeadListSerializer(
        many=True, allow_null=True, help_text="Null sans le droit de voir les demandes."
    )


class FinanceDashboardSerializer(MetaSerializer):
    summary = FinanceSummarySerializer()
    monthly = MonthSerializer(many=True, help_text="Six derniers mois, jusqu'à aujourd'hui au plus tard.")
    pending_verification = PendingVerificationSerializer()
    leads_to_handle = LeadsToHandleSerializer()
    overdue_items = OverdueInstallmentSerializer(
        many=True, allow_null=True, help_text="Dix plus anciennes ; null sans le droit `finance.view`."
    )
    recent_payments = PaymentSerializer(
        many=True, allow_null=True, help_text="Cinq derniers ; null sans le droit `finance.view`."
    )
