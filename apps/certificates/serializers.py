from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.admissions.serializers import PersonRefSerializer
from apps.cohorts.serializers import CourseRefSerializer
from apps.students.choices import EnrollmentStatus
from apps.students.models import Enrollment
from apps.students.serializers import CohortRefSerializer, StudentRefSerializer

from .choices import CertificateKind, CriterionCode, EligibilityState, VerificationStatus
from .models import Certificate

# --- Critères ---


class MissingItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    title = serializers.CharField()


class CriterionSerializer(serializers.Serializer):
    code = serializers.ChoiceField(choices=CriterionCode.choices)
    label = serializers.CharField()
    met = serializers.BooleanField()
    threshold = serializers.CharField(
        allow_null=True, help_text="Seuil en décimal (taux entre 0 et 1, ou moyenne sur 20), nul sans seuil."
    )
    value = serializers.CharField(
        allow_null=True, help_text="Valeur constatée en décimal, nulle si non calculable."
    )
    done = serializers.IntegerField(allow_null=True, help_text="Devoirs rendus ou modules terminés.")
    total = serializers.IntegerField(allow_null=True)
    missing = MissingItemSerializer(many=True, help_text="Devoirs obligatoires non rendus.")
    detail = serializers.CharField()


class CertificateRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Certificate
        fields = ["id", "number", "status", "document_label", "issued_at", "revoked_at"]


class EligibilityRowSerializer(serializers.Serializer):
    enrollment = serializers.IntegerField()
    student = StudentRefSerializer()
    enrollment_status = serializers.ChoiceField(choices=EnrollmentStatus.choices)
    state = serializers.ChoiceField(choices=EligibilityState.choices)
    all_met = serializers.BooleanField(help_text="Critères de l'attestation de réussite remplis.")
    participation_met = serializers.BooleanField(
        help_text="Critères de l'attestation de participation remplis (assiduité et programme)."
    )
    waiver_required = serializers.BooleanField()
    can_issue = serializers.BooleanField()
    criteria = CriterionSerializer(many=True)
    certificate = CertificateRefSerializer(allow_null=True)
    payment_settled = serializers.BooleanField(
        allow_null=True, help_text="Échéancier soldé (null pour un formateur). Condition sans dérogation."
    )
    payment_remaining = serializers.DecimalField(
        max_digits=14, decimal_places=0, allow_null=True, help_text="Reste à payer (finances et apprenant)."
    )


class CohortEligibilitySerializer(serializers.Serializer):
    cohort = CohortRefSerializer()
    course = CourseRefSerializer()
    document_label = serializers.CharField()
    rows = EligibilityRowSerializer(many=True)


# --- Registre ---


class CertificateEnrollmentSerializer(serializers.ModelSerializer):
    student = StudentRefSerializer(read_only=True)
    cohort = CohortRefSerializer(read_only=True)

    class Meta:
        model = Enrollment
        fields = ["id", "student", "cohort", "status"]


class CertificateSerializer(serializers.ModelSerializer):
    enrollment = CertificateEnrollmentSerializer(read_only=True)
    issued_by = PersonRefSerializer(read_only=True)
    with_waiver = serializers.SerializerMethodField()
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = Certificate
        fields = [
            "id",
            "number",
            "verification_code",
            "enrollment",
            "holder_name",
            "course_title",
            "kind",
            "kind_label",
            "document_label",
            "period_start",
            "period_end",
            "mention",
            "status",
            "issued_at",
            "issued_by",
            "with_waiver",
            "revoked_at",
        ]

    def get_with_waiver(self, certificate) -> bool:
        return bool(certificate.waiver_reason)


class SnapshotSerializer(serializers.Serializer):
    evaluated_at = serializers.DateTimeField()
    all_met = serializers.BooleanField()
    criteria = CriterionSerializer(many=True)
    payment_settled = serializers.BooleanField(required=False, help_text="Échéancier soldé à la délivrance.")


class CertificateDetailSerializer(CertificateSerializer):
    criteria_snapshot = SnapshotSerializer(read_only=True)
    revoked_by = PersonRefSerializer(read_only=True)

    class Meta(CertificateSerializer.Meta):
        fields = [
            *CertificateSerializer.Meta.fields,
            "criteria_snapshot",
            "waiver_reason",
            "revoked_by",
            "revoke_reason",
        ]


# --- Écritures ---


class IssueSerializer(serializers.Serializer):
    enrollment = serializers.PrimaryKeyRelatedField(queryset=Enrollment.objects.all())
    kind = serializers.ChoiceField(
        choices=CertificateKind.choices,
        default=CertificateKind.ACHIEVEMENT,
        help_text="Modèle : réussite (tous les critères) ou participation (assiduité et programme).",
    )
    confirm = serializers.BooleanField(
        help_text="Doit valoir vrai : la délivrance est une décision explicite."
    )
    waiver_reason = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=2000,
        help_text="Obligatoire si un critère n'est pas rempli.",
    )
    mention = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=120,
        help_text="Résultat ou mention, si applicable (ATT-003).",
    )

    def validate_confirm(self, value):
        if value is not True:
            raise serializers.ValidationError("Confirmez la délivrance de l'attestation.")
        return value


class RevokeSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=2000)

    def validate_reason(self, value):
        if not value.strip():
            raise serializers.ValidationError("Le motif de la révocation est obligatoire.")
        return value.strip()


# --- Vérification publique ---


class PeriodSerializer(serializers.Serializer):
    start = serializers.DateField()
    end = serializers.DateField()


class VerificationSerializer(serializers.Serializer):
    """Le strict nécessaire (ATT-004) : ni nom complet, ni motif de révocation, ni donnée de parcours."""

    reference = serializers.CharField()
    holder_name = serializers.CharField(help_text="Prénom et initiale du nom.")
    course_title = serializers.CharField()
    document_label = serializers.CharField()
    period = PeriodSerializer()
    issued_on = serializers.DateField()
    status = serializers.ChoiceField(choices=VerificationStatus.choices)
    revoked_on = serializers.DateField(allow_null=True)


# --- Espace apprenant ---


class MyCertificateDocumentSerializer(serializers.ModelSerializer):
    issued_on = serializers.SerializerMethodField()
    revoked_on = serializers.SerializerMethodField()

    class Meta:
        model = Certificate
        fields = [
            "number",
            "verification_code",
            "document_label",
            "course_title",
            "period_start",
            "period_end",
            "mention",
            "status",
            "issued_on",
            "revoked_on",
        ]

    @extend_schema_field(serializers.DateField())
    def get_issued_on(self, certificate):
        return timezone.localdate(certificate.issued_at)

    @extend_schema_field(serializers.DateField(allow_null=True))
    def get_revoked_on(self, certificate):
        return timezone.localdate(certificate.revoked_at) if certificate.revoked_at else None


class MyCertificateSerializer(serializers.Serializer):
    enrollment = serializers.IntegerField()
    course = CourseRefSerializer()
    cohort = CohortRefSerializer()
    enrollment_status = serializers.ChoiceField(choices=EnrollmentStatus.choices)
    state = serializers.ChoiceField(choices=EligibilityState.choices)
    all_met = serializers.BooleanField()
    criteria = CriterionSerializer(many=True)
    certificate = MyCertificateDocumentSerializer(allow_null=True)
    payment_settled = serializers.BooleanField(
        allow_null=True, help_text="Échéancier soldé (null pour un formateur). Condition sans dérogation."
    )
    payment_remaining = serializers.DecimalField(
        max_digits=14, decimal_places=0, allow_null=True, help_text="Reste à payer (finances et apprenant)."
    )
