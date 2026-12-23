"""Sérialiseurs des dossiers apprenants et des inscriptions.

Ce que chacun voit (REGLES_METIER §1.2) :
- équipe : dossier complet ; la note interne pour la pédagogie et les finances seulement ;
- échéancier : finances et administration, et l'apprenant pour lui-même ;
- formateur : identité réduite des apprenants de ses promotions, sans coordonnées ni finances.
"""

from rest_framework import serializers

from apps.admissions.choices import LearnerLevel, LearnerSituation
from apps.admissions.serializers import PersonRefSerializer, validate_phone
from apps.cohorts.models import Cohort, Session
from apps.cohorts.serializers import CourseRefSerializer
from apps.finance.models import Installment

from .models import Enrollment, EnrollmentStatusChange, StudentProfile

# --- Références ---


class EnrollmentSessionSerializer(serializers.ModelSerializer):
    course = CourseRefSerializer(read_only=True)

    class Meta:
        model = Session
        fields = ["id", "label", "start_date", "end_date", "status", "course"]


class CohortRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Cohort
        fields = ["id", "name", "short_name"]


class StudentRefSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source="user.get_full_name", read_only=True)

    class Meta:
        model = StudentProfile
        fields = ["id", "reference", "full_name"]


class InstallmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Installment
        fields = ["id", "kind", "rank", "label", "due_date", "amount_due", "waived_at"]
        read_only_fields = fields


# --- Inscriptions ---

FROZEN_TERMS = [
    "registration_fee", "monthly_fee", "installments_count", "first_installment_date", "registration_fee_due",
    "partial_payment_allowed", "other_fees", "discount_amount",
]  # fmt: skip


class EnrollmentSerializer(serializers.ModelSerializer):
    """Inscription vue par l'équipe ou par l'apprenant lui-même. Échéancier selon les droits."""

    student = StudentRefSerializer(read_only=True)
    session = EnrollmentSessionSerializer(read_only=True)
    cohort = CohortRefSerializer(read_only=True)
    confirmed_by = PersonRefSerializer(read_only=True)
    installments = serializers.SerializerMethodField()

    class Meta:
        model = Enrollment
        fields = [
            "id", "student", "session", "cohort", "status", "participation_status", *FROZEN_TERMS,
            "confirmed_at", "confirmed_by", "ended_at", "end_reason", "created_at", "installments",
        ]  # fmt: skip
        read_only_fields = fields

    def to_representation(self, enrollment):
        data = super().to_representation(enrollment)
        user = self.context.get("viewer") or getattr(self.context.get("request"), "user", None)
        # Motif d'interruption : réservé à la pédagogie (matrice §1.2, CDC §10.5).
        if not (user is not None and user.is_authenticated and user.has_capability("dropout.confidential")):
            data["end_reason"] = None
        # L'apprenant n'a pas accès au suivi du décrochage : son statut de participation n'est pas montré.
        if user is not None and user.is_authenticated and user.kind == "student":
            data.pop("participation_status", None)
        return data

    def get_installments(self, enrollment) -> list[dict] | None:
        """`null` si l'échéancier n'est pas visible pour l'utilisateur."""
        if not self.context.get("show_installments"):
            return None
        return InstallmentSerializer(enrollment.installments.all(), many=True).data


class StudentEnrollmentSerializer(serializers.ModelSerializer):
    """Inscription résumée, dans un dossier ou une liste."""

    session = EnrollmentSessionSerializer(read_only=True)
    cohort = CohortRefSerializer(read_only=True)

    class Meta:
        model = Enrollment
        fields = ["id", "session", "cohort", "status", "participation_status", "confirmed_at"]
        read_only_fields = fields


class EnrollmentCreateSerializer(serializers.Serializer):
    student = serializers.PrimaryKeyRelatedField(queryset=StudentProfile.objects.all())
    session = serializers.PrimaryKeyRelatedField(queryset=Session.objects.select_related("course"))
    cohort = serializers.PrimaryKeyRelatedField(
        queryset=Cohort.objects.all(), required=False, allow_null=True
    )
    force_capacity = serializers.BooleanField(required=False, default=False)
    reason = serializers.CharField(required=False, allow_blank=True, default="")


class GroupEnrollmentSerializer(serializers.Serializer):
    """Inscription groupée d'apprenants déjà enregistrés sur une session (confirmées aussitôt)."""

    session = serializers.PrimaryKeyRelatedField(queryset=Session.objects.select_related("course"))
    students = serializers.PrimaryKeyRelatedField(
        queryset=StudentProfile.objects.select_related("user"), many=True, allow_empty=False
    )
    force_capacity = serializers.BooleanField(
        required=False, default=False, help_text="Dépasser la capacité (fonction admin, motif obligatoire)."
    )
    reason = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)


class AssignCohortSerializer(serializers.Serializer):
    cohort = serializers.PrimaryKeyRelatedField(queryset=Cohort.objects.select_related("session"))
    reason = serializers.CharField(
        required=False, allow_blank=True, default="", help_text="Obligatoire pour un changement de promotion."
    )
    force_capacity = serializers.BooleanField(
        required=False, default=False, help_text="Dépasser la capacité (fonction admin, motif obligatoire)."
    )


class EnrollmentChangeSerializer(serializers.ModelSerializer):
    author = PersonRefSerializer(read_only=True)

    class Meta:
        model = EnrollmentStatusChange
        fields = ["id", "field", "from_value", "to_value", "reason", "author", "created_at"]
        read_only_fields = fields


# --- Dossiers ---


class StudentListSerializer(serializers.ModelSerializer):
    first_name = serializers.CharField(source="user.first_name", read_only=True)
    last_name = serializers.CharField(source="user.last_name", read_only=True)
    full_name = serializers.CharField(source="user.get_full_name", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    phone = serializers.CharField(source="user.phone", read_only=True)
    enrollments = StudentEnrollmentSerializer(many=True, read_only=True, source="visible_enrollments")

    class Meta:
        model = StudentProfile
        fields = [
            "id", "reference", "first_name", "last_name", "full_name", "email", "phone", "city",
            "enrollments",
        ]  # fmt: skip
        read_only_fields = fields


class TrainerStudentSerializer(serializers.ModelSerializer):
    """Vue d'un formateur : identité réduite, inscriptions de ses promotions seulement."""

    full_name = serializers.CharField(source="user.get_full_name", read_only=True)
    enrollments = StudentEnrollmentSerializer(many=True, read_only=True, source="visible_enrollments")

    class Meta:
        model = StudentProfile
        fields = ["id", "reference", "full_name", "enrollments"]
        read_only_fields = fields


class StudentSerializer(serializers.ModelSerializer):
    """Dossier (lecture) et création manuelle. La note interne n'est renvoyée qu'aux fonctions habilitées."""

    email = serializers.EmailField(source="user.email")
    first_name = serializers.CharField(source="user.first_name", max_length=150)
    last_name = serializers.CharField(source="user.last_name", max_length=150)
    full_name = serializers.CharField(source="user.get_full_name", read_only=True)
    phone = serializers.CharField(
        source="user.phone", max_length=32, required=False, allow_blank=True, validators=[validate_phone]
    )
    situation = serializers.ChoiceField(choices=LearnerSituation.choices, required=False, allow_blank=True)
    level = serializers.ChoiceField(choices=LearnerLevel.choices, required=False, allow_blank=True)
    account = serializers.SerializerMethodField()
    origin_lead = serializers.SerializerMethodField()
    enrollments = StudentEnrollmentSerializer(many=True, read_only=True, source="visible_enrollments")

    class Meta:
        model = StudentProfile
        fields = [
            "id", "reference", "email", "first_name", "last_name", "full_name", "phone", "city", "situation",
            "level", "internal_note", "account", "origin_lead", "enrollments", "created_at",
        ]  # fmt: skip
        read_only_fields = ["reference", "internal_note", "created_at"]

    def get_account(self, profile) -> dict:
        """Statut du compte, distinct des statuts d'inscription et de participation (APP-005)."""
        user = profile.user
        return {
            "id": user.pk,
            "is_active": user.is_active,
            "invitation_pending": user.must_set_password,
            "last_login": user.last_login,
        }

    def get_origin_lead(self, profile) -> dict | None:
        lead = profile.origin_lead
        return {"id": lead.pk, "reference": lead.reference} if lead else None

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self.context.get("show_note"):
            data.pop("internal_note", None)
        return data


class StudentUpdateSerializer(serializers.Serializer):
    """Champs administratifs (finances, admin.) et note interne (pédagogie) : droits vérifiés par la vue."""

    first_name = serializers.CharField(max_length=150, required=False)
    last_name = serializers.CharField(max_length=150, required=False)
    phone = serializers.CharField(
        max_length=32, required=False, allow_blank=True, validators=[validate_phone]
    )
    city = serializers.CharField(max_length=80, required=False, allow_blank=True)
    situation = serializers.ChoiceField(choices=LearnerSituation.choices, required=False, allow_blank=True)
    level = serializers.ChoiceField(choices=LearnerLevel.choices, required=False, allow_blank=True)
    internal_note = serializers.CharField(required=False, allow_blank=True, max_length=5000)

    ADMIN_FIELDS = frozenset({"first_name", "last_name", "phone", "city", "situation", "level"})
    NOTE_FIELDS = frozenset({"internal_note"})


class TimelineEventSerializer(serializers.Serializer):
    at = serializers.DateTimeField()
    type = serializers.ChoiceField(choices=["enrollment_change", "lead_activity"])
    label = serializers.CharField()
    detail = serializers.CharField(allow_blank=True)
    author = PersonRefSerializer(allow_null=True)
    enrollment = serializers.IntegerField(allow_null=True)


class CohortStudentSerializer(serializers.ModelSerializer):
    """Apprenant d'une promotion. Coordonnées retirées pour un formateur."""

    student = StudentRefSerializer(read_only=True)
    email = serializers.EmailField(source="student.user.email", read_only=True)
    phone = serializers.CharField(source="student.user.phone", read_only=True)

    class Meta:
        model = Enrollment
        fields = ["id", "student", "email", "phone", "status", "participation_status"]
        read_only_fields = fields

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if self.context.get("limited"):
            data.pop("email")
            data.pop("phone")
        return data
