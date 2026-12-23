"""Sérialiseurs des sessions (et de leur groupe d'apprenants) et des salles.

Un formateur ne reçoit jamais les conditions commerciales (matrice : aucune donnée financière).
"""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.accounts.models import TrainerProfile
from apps.catalog.choices import ModuleProgress
from apps.catalog.models import Course

from .choices import TrainerRole
from .models import Cohort, CohortModule, CohortTrainer, Room, Session

COMMERCIAL_FIELDS = [
    "registration_fee", "monthly_fee", "installments_count", "first_installment_date",
    "registration_fee_due", "partial_payment_allowed", "other_fees",
]  # fmt: skip


class CourseRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Course
        fields = ["id", "slug", "code", "title"]


class OtherFeeSerializer(serializers.Serializer):
    label = serializers.CharField(max_length=120)
    amount = serializers.IntegerField(min_value=0)


class SessionCohortSerializer(serializers.ModelSerializer):
    """Groupe d'apprenants de la session : organisation et statut de clôture."""

    room_name = serializers.CharField(source="room.name", read_only=True, default=None)

    class Meta:
        model = Cohort
        fields = ["id", "status", "room", "room_name", "weekdays", "start_time", "end_time"]
        read_only_fields = fields


class SessionSerializer(serializers.ModelSerializer):
    course = serializers.PrimaryKeyRelatedField(queryset=Course.objects.all(), write_only=True)
    course_detail = CourseRefSerializer(source="course", read_only=True)
    other_fees = OtherFeeSerializer(many=True, required=False)
    cohorts_count = serializers.IntegerField(read_only=True)
    cohort = serializers.SerializerMethodField(help_text="Organisation de la session (une par session).")
    # Organisation, enregistrée sur le groupe d'apprenants de la session.
    room = serializers.PrimaryKeyRelatedField(
        queryset=Room.objects.filter(is_active=True), allow_null=True, required=False, write_only=True
    )
    weekdays = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=6), required=False, write_only=True
    )
    start_time = serializers.TimeField(allow_null=True, required=False, write_only=True)
    end_time = serializers.TimeField(allow_null=True, required=False, write_only=True)
    reason = serializers.CharField(write_only=True, required=False, allow_blank=True, default="")

    class Meta:
        model = Session
        fields = [
            "id", "course", "course_detail", "label", "start_date", "end_date", "delivery_mode", "capacity",
            "status", "registration_open", *COMMERCIAL_FIELDS, "cohorts_count", "cohort", "room", "weekdays",
            "start_time", "end_time", "created_at", "updated_at", "reason",
        ]  # fmt: skip
        read_only_fields = ["status", "created_at", "updated_at"]
        validators = []  # contraintes vérifiées par le modèle (full_clean) dans le service

    def get_fields(self):
        fields = super().get_fields()
        if self.instance is not None and not isinstance(self.instance, list | tuple):
            fields["course"].read_only = True  # la formation d'une session ne change pas
            fields["course"].required = False
        return fields

    @extend_schema_field(SessionCohortSerializer(allow_null=True))
    def get_cohort(self, session):
        cohort = next(iter(session.cohorts.all()), None)
        return SessionCohortSerializer(cohort).data if cohort is not None else None

    def validate(self, attrs):
        start, end = attrs.get("start_time"), attrs.get("end_time")
        if start and end and end <= start:
            raise serializers.ValidationError({"end_time": "L'heure de fin doit suivre l'heure de début."})
        return attrs


class TrainerSessionSerializer(serializers.ModelSerializer):
    """Vue d'un formateur : sans conditions commerciales."""

    course_detail = CourseRefSerializer(source="course", read_only=True)

    class Meta:
        model = Session
        fields = ["id", "course_detail", "label", "start_date", "end_date", "delivery_mode", "status"]
        read_only_fields = fields


class PublicOpenSessionSerializer(serializers.ModelSerializer):
    course = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    course_title = serializers.CharField(source="course.title", read_only=True)

    class Meta:
        model = Session
        fields = ["id", "course", "course_title", "label", "start_date", "end_date", "delivery_mode"]


class RoomSerializer(serializers.ModelSerializer):
    class Meta:
        model = Room
        fields = ["id", "name", "capacity", "is_active"]


class AssignmentSerializer(serializers.ModelSerializer):
    trainer_name = serializers.CharField(source="trainer.user.get_full_name", read_only=True)
    is_active = serializers.SerializerMethodField()

    class Meta:
        model = CohortTrainer
        fields = ["id", "trainer", "trainer_name", "role", "start_date", "end_date", "is_active"]
        read_only_fields = fields

    def get_is_active(self, assignment) -> bool:
        from django.utils import timezone

        return assignment.end_date is None or assignment.end_date >= timezone.localdate()


class AssignTrainerSerializer(serializers.Serializer):
    trainer = serializers.PrimaryKeyRelatedField(
        queryset=TrainerProfile.objects.current().select_related("user")
    )
    role = serializers.ChoiceField(choices=TrainerRole.choices, default=TrainerRole.LEAD)
    start_date = serializers.DateField()


class EndAssignmentSerializer(serializers.Serializer):
    end_date = serializers.DateField(required=False)


class ModuleProgressSerializer(serializers.ModelSerializer):
    module = serializers.IntegerField(source="module_id", read_only=True)
    order = serializers.IntegerField(source="module.order", read_only=True)
    title = serializers.CharField(source="module.title", read_only=True)

    class Meta:
        model = CohortModule
        fields = ["module", "order", "title", "status", "started_at", "done_at"]
        read_only_fields = ["started_at", "done_at"]


class ModuleProgressUpdateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=ModuleProgress.choices)


class CohortListSerializer(serializers.ModelSerializer):
    course = CourseRefSerializer(source="session.course", read_only=True)
    session_label = serializers.CharField(source="session.label", read_only=True)
    room_name = serializers.CharField(source="room.name", read_only=True, default=None)
    lead_trainer = serializers.SerializerMethodField()
    students_count = serializers.IntegerField(
        read_only=True, help_text="Inscriptions qui occupent une place."
    )

    class Meta:
        model = Cohort
        fields = [
            "id",
            "name",
            "short_name",
            "session",
            "session_label",
            "course",
            "room_name",
            "status",
            "students_count",
            "lead_trainer",
        ]
        read_only_fields = fields

    def get_lead_trainer(self, cohort) -> str | None:
        for assignment in cohort.current_assignments:
            if assignment.role == TrainerRole.LEAD:
                return assignment.trainer.user.get_full_name()
        return None


class CohortSerializer(serializers.ModelSerializer):
    session = serializers.PrimaryKeyRelatedField(queryset=Session.objects.select_related("course"))
    session_detail = TrainerSessionSerializer(source="session", read_only=True)
    room = serializers.PrimaryKeyRelatedField(
        queryset=Room.objects.filter(is_active=True), allow_null=True, required=False
    )
    weekdays = serializers.ListField(child=serializers.IntegerField(min_value=0, max_value=6), required=False)
    assignments = AssignmentSerializer(many=True, read_only=True)
    modules = ModuleProgressSerializer(source="module_progress", many=True, read_only=True)
    students_count = serializers.IntegerField(
        read_only=True, help_text="Inscriptions qui occupent une place."
    )

    class Meta:
        model = Cohort
        fields = [
            "id", "session", "session_detail", "name", "short_name", "room", "weekdays", "start_time",
            "end_time", "capacity", "students_count", "status", "closed_at", "assignments", "modules",
            "created_at",
        ]  # fmt: skip
        read_only_fields = ["status", "closed_at", "created_at"]
        validators = []

    def get_fields(self):
        fields = super().get_fields()
        if self.instance is not None and not isinstance(self.instance, list | tuple):
            fields["session"].read_only = True
        return fields


# --- Clôture (parcours G, PIL-007) ---


class ClosureSeanceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    title = serializers.SerializerMethodField()
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()

    def get_title(self, seance) -> str:
        return seance.title or (seance.module.title if seance.module_id else "")


class ClosureEnrollmentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    student_name = serializers.CharField(source="student.user.get_full_name")


class ClosureSubmissionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    assignment_title = serializers.CharField(source="assignment.title")
    student_name = serializers.CharField(source="enrollment.student.user.get_full_name")
    submitted_at = serializers.DateTimeField()


class ClosureCheckSerializer(serializers.Serializer):
    status = serializers.CharField(source="cohort.status")
    can_close = serializers.BooleanField(
        help_text="Vrai si aucun élément bloquant ne reste ; une dérogation peut encore être exigée."
    )
    waiver_required = serializers.BooleanField(
        help_text="Des rendus restent sans note publiée : la clôture exige `waiver_reason`."
    )
    pending_roll_calls = ClosureSeanceSerializer(many=True)
    upcoming_seances = ClosureSeanceSerializer(many=True)
    pending_enrollments = ClosureEnrollmentSerializer(many=True)
    ungraded_submissions = ClosureSubmissionSerializer(many=True)
    to_complete = serializers.IntegerField(
        help_text="Inscriptions confirmées qui passeront en parcours terminé."
    )
    suspended = serializers.IntegerField(help_text="Inscriptions suspendues, inchangées par la clôture.")


class CloseCohortSerializer(serializers.Serializer):
    waiver_reason = serializers.CharField(required=False, allow_blank=True, max_length=1000)


class ArchiveCohortSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, max_length=1000)
