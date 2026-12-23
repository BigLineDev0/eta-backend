from decimal import Decimal

from drf_spectacular.utils import extend_schema_field, extend_schema_serializer
from rest_framework import serializers

from apps.admissions.serializers import PersonRefSerializer
from apps.catalog.models import Course, Module
from apps.cohorts.models import Cohort
from apps.cohorts.serializers import CourseRefSerializer
from apps.schedules.models import Seance
from apps.schedules.serializers import ModuleRefSerializer
from apps.students.serializers import CohortRefSerializer, StudentRefSerializer
from common.uploads import DOCUMENTS, validate_upload

from .choices import ResourceKind, RubricLevel, WorkStatus
from .models import (
    Assignment,
    BankQuestion,
    Grade,
    GradeChange,
    QuizQuestion,
    Resource,
    Submission,
    validate_rubric,
)
from .selectors import grade_of


def _validate_document(upload):
    return validate_upload(upload, DOCUMENTS)


class SeanceRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Seance
        fields = ["id", "title", "starts_at"]


# --- Ressources ---


class ResourceSerializer(serializers.ModelSerializer):
    """Ressource vue par l'équipe et les formateurs. Le fichier se télécharge par `download/`."""

    course = CourseRefSerializer(read_only=True)
    cohort = CohortRefSerializer(read_only=True)
    module = ModuleRefSerializer(read_only=True)
    seance = SeanceRefSerializer(read_only=True)
    author = PersonRefSerializer(read_only=True)
    has_file = serializers.SerializerMethodField()

    class Meta:
        model = Resource
        fields = [
            "id",
            "course",
            "cohort",
            "module",
            "seance",
            "title",
            "description",
            "kind",
            "url",
            "has_file",
            "file_type",
            "file_size",
            "is_published",
            "published_at",
            "author",
            "created_at",
            "updated_at",
        ]

    def get_has_file(self, obj) -> bool:
        return bool(obj.file)


class StudentResourceSerializer(serializers.ModelSerializer):
    has_file = serializers.SerializerMethodField()
    seance = SeanceRefSerializer(read_only=True)

    class Meta:
        model = Resource
        fields = [
            "id",
            "title",
            "description",
            "kind",
            "url",
            "has_file",
            "file_type",
            "file_size",
            "seance",
            "published_at",
        ]

    def get_has_file(self, obj) -> bool:
        return bool(obj.file)


class ResourceWriteSerializer(serializers.Serializer):
    course = serializers.PrimaryKeyRelatedField(
        queryset=Course.objects.all(), required=False, allow_null=True,
        help_text="Ressource commune à toutes les promotions d'une formation (pédagogie seulement).",
    )  # fmt: skip
    cohort = serializers.PrimaryKeyRelatedField(
        queryset=Cohort.objects.select_related("session__course"), required=False, allow_null=True
    )
    module = serializers.PrimaryKeyRelatedField(
        queryset=Module.objects.all(), required=False, allow_null=True
    )
    seance = serializers.PrimaryKeyRelatedField(
        queryset=Seance.objects.all(), required=False, allow_null=True
    )
    title = serializers.CharField(max_length=200)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    kind = serializers.ChoiceField(choices=ResourceKind.choices)
    file = serializers.FileField(required=False, allow_null=True, validators=[_validate_document])
    url = serializers.URLField(required=False, allow_blank=True, max_length=500, default="")
    is_published = serializers.BooleanField(required=False, default=False)


class ResourceUpdateSerializer(serializers.Serializer):
    module = serializers.PrimaryKeyRelatedField(
        queryset=Module.objects.all(), required=False, allow_null=True
    )
    seance = serializers.PrimaryKeyRelatedField(
        queryset=Seance.objects.all(), required=False, allow_null=True
    )
    title = serializers.CharField(max_length=200, required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    kind = serializers.ChoiceField(choices=ResourceKind.choices, required=False)
    file = serializers.FileField(required=False, validators=[_validate_document])
    url = serializers.URLField(required=False, allow_blank=True, max_length=500)
    is_published = serializers.BooleanField(required=False)


# --- Devoirs ---


class RubricCriterionSerializer(serializers.Serializer):
    label = serializers.CharField(max_length=200)
    points = serializers.DecimalField(max_digits=5, decimal_places=2, required=False, allow_null=True)


@extend_schema_serializer(component_name="Coursework")
class AssignmentSerializer(serializers.ModelSerializer):
    """Devoir (« Coursework » dans le schéma, pour le distinguer de l'affectation d'un formateur)."""

    cohort = CohortRefSerializer(read_only=True)
    module = ModuleRefSerializer(read_only=True)
    author = PersonRefSerializer(read_only=True)
    rubric = RubricCriterionSerializer(many=True, read_only=True)
    submitted_count = serializers.IntegerField(read_only=True, default=None, help_text="Rendus déposés.")
    to_grade_count = serializers.IntegerField(
        read_only=True, default=None, help_text="Rendus déposés sans note publiée."
    )

    class Meta:
        model = Assignment
        fields = [
            "id",
            "cohort",
            "module",
            "title",
            "instructions",
            "kind",
            "due_at",
            "max_score",
            "submission_mode",
            "rubric",
            "is_mandatory",
            "status",
            "published_at",
            "closed_at",
            "author",
            "submitted_count",
            "to_grade_count",
            "created_at",
            "updated_at",
        ]


class AssignmentWriteSerializer(serializers.ModelSerializer):
    cohort = serializers.PrimaryKeyRelatedField(queryset=Cohort.objects.select_related("session__course"))
    module = serializers.PrimaryKeyRelatedField(
        queryset=Module.objects.all(), required=False, allow_null=True
    )
    rubric = serializers.JSONField(
        required=False, validators=[validate_rubric],
        help_text="Grille (PED-010) : liste de critères `{label, points?}`.",
    )  # fmt: skip

    class Meta:
        model = Assignment
        fields = [
            "cohort",
            "module",
            "title",
            "instructions",
            "kind",
            "due_at",
            "max_score",
            "submission_mode",
            "rubric",
            "is_mandatory",
        ]

    def validate_rubric(self, value):
        return [
            {"label": c["label"].strip(), **({"points": c["points"]} if c.get("points") is not None else {})}
            for c in value
        ]


class AssignmentUpdateSerializer(AssignmentWriteSerializer):
    class Meta(AssignmentWriteSerializer.Meta):
        fields = [f for f in AssignmentWriteSerializer.Meta.fields if f != "cohort"]
        extra_kwargs = {f: {"required": False} for f in fields}


# --- Quiz en ligne ---


class QuizChoiceSerializer(serializers.Serializer):
    text = serializers.CharField(max_length=300)
    correct = serializers.BooleanField()


class QuizQuestionSerializer(serializers.ModelSerializer):
    """Question vue par le formateur et l'équipe, bonnes réponses et réussite comprises."""

    choices = QuizChoiceSerializer(many=True, min_length=2, max_length=8)
    correct_count = serializers.SerializerMethodField(help_text="Apprenants ayant répondu juste.")

    class Meta:
        model = QuizQuestion
        fields = ["id", "order", "text", "choices", "points", "explanation", "correct_count"]
        read_only_fields = ["id", "order"]

    def get_correct_count(self, obj) -> int:
        return self.context.get("correct_counts", {}).get(obj.pk, 0)


class BankQuestionSerializer(serializers.ModelSerializer):
    """Question de la banque d'une formation (PED-008)."""

    choices = QuizChoiceSerializer(many=True, min_length=2, max_length=8)
    course = CourseRefSerializer(read_only=True)
    author = PersonRefSerializer(read_only=True, allow_null=True)
    theme = serializers.CharField(max_length=80)

    class Meta:
        model = BankQuestion
        fields = ["id", "course", "theme", "text", "choices", "points", "explanation", "author", "updated_at"]
        read_only_fields = ["id", "course", "author", "updated_at"]


class BankQuestionInputSerializer(serializers.Serializer):
    theme = serializers.CharField(max_length=80)
    text = serializers.CharField()
    choices = QuizChoiceSerializer(many=True, min_length=2, max_length=8)
    points = serializers.DecimalField(
        max_digits=5, decimal_places=2, min_value=Decimal("0.25"), default=Decimal("1")
    )
    explanation = serializers.CharField(allow_blank=True, required=False, default="")


class BankQuestionCreateSerializer(serializers.Serializer):
    """Une ou plusieurs questions pour une formation : depuis la banque ou depuis un quiz."""

    course = serializers.PrimaryKeyRelatedField(queryset=Course.objects.all())
    questions = BankQuestionInputSerializer(many=True, min_length=1, max_length=100)


class BankThemeSerializer(serializers.Serializer):
    theme = serializers.CharField()
    count = serializers.IntegerField()


class QuizSerializer(serializers.Serializer):
    questions = QuizQuestionSerializer(many=True, max_length=100)
    answers_count = serializers.IntegerField(read_only=True, help_text="Apprenants ayant répondu.")
    editable = serializers.BooleanField(read_only=True, help_text="Faux dès la première réponse.")


class QuizAnswerSerializer(serializers.Serializer):
    question = serializers.IntegerField()
    choices = serializers.ListField(
        child=serializers.IntegerField(min_value=0), max_length=8, help_text="Rang des réponses cochées."
    )


class QuizAnswersSerializer(serializers.Serializer):
    answers = QuizAnswerSerializer(many=True, max_length=100)


class MyQuizQuestionSerializer(serializers.Serializer):
    """Question vue par l'apprenant : les bonnes réponses n'arrivent qu'avec la correction."""

    id = serializers.IntegerField()
    text = serializers.CharField()
    choices = serializers.ListField(child=serializers.CharField())
    multiple = serializers.BooleanField(help_text="Plusieurs bonnes réponses.")
    points = serializers.DecimalField(max_digits=5, decimal_places=2)
    picked = serializers.ListField(child=serializers.IntegerField(), help_text="Mes réponses.")
    is_correct = serializers.BooleanField(allow_null=True, help_text="Nul avant la correction.")
    correct_choices = serializers.ListField(child=serializers.IntegerField(), allow_null=True)
    explanation = serializers.CharField(allow_null=True)


# --- Rendus et notes ---


class RubricLevelSerializer(serializers.Serializer):
    criterion = serializers.CharField(max_length=200)
    level = serializers.ChoiceField(choices=RubricLevel.choices)
    comment = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)


class GradeChangeSerializer(serializers.ModelSerializer):
    author = PersonRefSerializer(read_only=True)

    class Meta:
        model = GradeChange
        fields = [
            "id",
            "from_score",
            "to_score",
            "from_feedback",
            "after_publication",
            "reason",
            "author",
            "created_at",
        ]


class GradeSerializer(serializers.ModelSerializer):
    """Note vue par l'équipe et le formateur (brouillon compris)."""

    graded_by = PersonRefSerializer(read_only=True)
    rubric_levels = RubricLevelSerializer(many=True, read_only=True)
    is_published = serializers.SerializerMethodField()

    class Meta:
        model = Grade
        fields = [
            "score",
            "rubric_levels",
            "feedback",
            "graded_by",
            "graded_at",
            "is_published",
            "published_at",
        ]

    def get_is_published(self, obj) -> bool:
        return obj.published_at is not None


class GradeDetailSerializer(GradeSerializer):
    changes = GradeChangeSerializer(many=True, read_only=True)

    class Meta(GradeSerializer.Meta):
        fields = [*GradeSerializer.Meta.fields, "changes"]


class StudentGradeSerializer(serializers.ModelSerializer):
    """Note publiée, vue par l'apprenant : ni auteur ni historique."""

    rubric_levels = RubricLevelSerializer(many=True, read_only=True)

    class Meta:
        model = Grade
        fields = ["score", "rubric_levels", "feedback", "published_at"]


class AssignmentRefSerializer(serializers.ModelSerializer):
    cohort = CohortRefSerializer(read_only=True)
    module = ModuleRefSerializer(read_only=True)

    class Meta:
        model = Assignment
        fields = [
            "id",
            "title",
            "kind",
            "cohort",
            "module",
            "due_at",
            "max_score",
            "submission_mode",
            "status",
        ]


class SubmissionSerializer(serializers.ModelSerializer):
    """Rendu vu par l'équipe et le formateur. Le fichier se télécharge par `submissions/{id}/file/`."""

    assignment = AssignmentRefSerializer(read_only=True)
    student = StudentRefSerializer(source="enrollment.student", read_only=True)
    has_file = serializers.SerializerMethodField()
    grade = serializers.SerializerMethodField()

    class Meta:
        model = Submission
        fields = [
            "id",
            "assignment",
            "enrollment",
            "student",
            "link",
            "has_file",
            "file_size",
            "comment",
            "submitted_at",
            "is_late",
            "grade",
        ]

    def get_has_file(self, obj) -> bool:
        return bool(obj.file)

    @extend_schema_field(GradeSerializer(allow_null=True))
    def get_grade(self, obj):
        grade = grade_of(obj)
        return GradeSerializer(grade).data if grade else None


class SubmissionDetailSerializer(SubmissionSerializer):
    """Détail d'un rendu, avec l'historique des modifications de la note (PED-011)."""

    @extend_schema_field(GradeDetailSerializer(allow_null=True))
    def get_grade(self, obj):
        grade = grade_of(obj)
        return GradeDetailSerializer(grade).data if grade else None


class GradeInputSerializer(serializers.Serializer):
    score = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=0)
    rubric_levels = RubricLevelSerializer(many=True, required=False, default=list)
    feedback = serializers.CharField(required=False, allow_blank=True, default="", max_length=5000)
    publish = serializers.BooleanField(
        default=False, help_text="Publie la note : elle devient visible de l'apprenant et le reste."
    )
    reason = serializers.CharField(
        required=False, allow_blank=True, default="", help_text="Obligatoire pour modifier une note publiée."
    )


class SubmissionRowSerializer(serializers.Serializer):
    """Ligne de la liste des rendus d'un devoir : chaque apprenant attendu, rendu manquant compris."""

    enrollment = serializers.IntegerField()
    student = StudentRefSerializer()
    enrollment_status = serializers.CharField()
    work_status = serializers.ChoiceField(choices=WorkStatus.choices)
    submission = serializers.SerializerMethodField()

    @extend_schema_field(SubmissionSerializer(allow_null=True))
    def get_submission(self, row):
        submission = row["submission"]
        return SubmissionSerializer(submission).data if submission else None


class AssignmentSubmissionsSerializer(serializers.Serializer):
    assignment = AssignmentRefSerializer()
    rows = SubmissionRowSerializer(many=True)


# --- Espace apprenant ---


class StudentAssignmentDetailSerializer(serializers.ModelSerializer):
    module = ModuleRefSerializer(read_only=True)
    rubric = RubricCriterionSerializer(many=True, read_only=True)

    class Meta:
        model = Assignment
        fields = [
            "id",
            "title",
            "instructions",
            "kind",
            "module",
            "due_at",
            "max_score",
            "submission_mode",
            "rubric",
            "is_mandatory",
            "status",
        ]


class StudentSubmissionSerializer(serializers.ModelSerializer):
    has_file = serializers.SerializerMethodField()

    class Meta:
        model = Submission
        fields = ["id", "link", "has_file", "file_size", "comment", "submitted_at", "is_late"]

    def get_has_file(self, obj) -> bool:
        return bool(obj.file)


class MyAssignmentSerializer(serializers.Serializer):
    assignment = StudentAssignmentDetailSerializer()
    enrollment = serializers.IntegerField()
    work_status = serializers.ChoiceField(choices=WorkStatus.choices)
    can_submit = serializers.BooleanField(help_text="Dépôt ou remplacement possible maintenant.")
    submission = StudentSubmissionSerializer(allow_null=True)
    grade = StudentGradeSerializer(allow_null=True, help_text="Note publiée seulement.")


class MyQuizSerializer(serializers.Serializer):
    work = MyAssignmentSerializer()
    questions = MyQuizQuestionSerializer(many=True)
    correction_available = serializers.BooleanField(
        help_text="Après l'échéance ou la clôture, pour un quiz passé."
    )


class LessonDoneSerializer(serializers.Serializer):
    enrollment = serializers.IntegerField()
    module = serializers.IntegerField()
    topic = serializers.CharField(max_length=500)
    done = serializers.BooleanField()


class SubmitSerializer(serializers.Serializer):
    link = serializers.URLField(required=False, allow_blank=True, default="", max_length=500)
    file = serializers.FileField(required=False, allow_null=True, validators=[_validate_document])
    comment = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)


class MyGradeLineSerializer(serializers.Serializer):
    assignment = StudentAssignmentDetailSerializer()
    score = serializers.DecimalField(max_digits=5, decimal_places=2)
    score_on_20 = serializers.DecimalField(max_digits=5, decimal_places=2)
    feedback = serializers.CharField()
    rubric_levels = RubricLevelSerializer(many=True)
    published_at = serializers.DateTimeField()


class MyGradesSerializer(serializers.Serializer):
    enrollment = serializers.IntegerField()
    cohort = CohortRefSerializer()
    course = CourseRefSerializer()
    average = serializers.DecimalField(
        max_digits=5, decimal_places=2, allow_null=True, help_text="Sur 20 ; nulle sans note publiée."
    )
    grades = MyGradeLineSerializer(many=True)


class ProgramModuleSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    order = serializers.IntegerField()
    title = serializers.CharField()
    summary = serializers.CharField()
    topics = serializers.ListField(child=serializers.CharField())
    topics_done = serializers.ListField(
        child=serializers.CharField(), help_text="Leçons que l'apprenant a marquées comme étudiées."
    )
    duration_label = serializers.CharField()
    status = serializers.CharField(help_text="planned, in_progress ou done (avancement de la promotion).")
    resources = StudentResourceSerializer(many=True)


class ProgressSerializer(serializers.Serializer):
    modules_done = serializers.IntegerField()
    modules_total = serializers.IntegerField()
    lessons_done = serializers.IntegerField(help_text="Leçons marquées comme étudiées (PED-004).")
    lessons_total = serializers.IntegerField()
    assignments_done = serializers.IntegerField(help_text="Devoirs rendus (ou évaluations notées).")
    assignments_published = serializers.IntegerField()


class MyProgramSerializer(serializers.Serializer):
    enrollment = serializers.IntegerField()
    enrollment_status = serializers.CharField()
    course = CourseRefSerializer()
    cohort = CohortRefSerializer()
    progress = ProgressSerializer()
    modules = ProgramModuleSerializer(many=True)
    other_resources = StudentResourceSerializer(many=True, help_text="Ressources sans module.")


# --- Résultats d'une promotion (PED-009) ---


class MissingAssignmentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    title = serializers.CharField()


class StudentResultSerializer(serializers.Serializer):
    enrollment = serializers.IntegerField()
    student = StudentRefSerializer()
    enrollment_status = serializers.CharField()
    average = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    graded_count = serializers.IntegerField()
    submitted_count = serializers.IntegerField()
    late_count = serializers.IntegerField()
    missing_count = serializers.IntegerField(help_text="Devoirs échus attendant un rendu, non rendus.")
    mandatory_missing = MissingAssignmentSerializer(many=True)


class CohortResultsSerializer(serializers.Serializer):
    cohort = CohortRefSerializer()
    as_of = serializers.DateTimeField()
    students_count = serializers.IntegerField()
    assignments_published = serializers.IntegerField()
    assignments_due = serializers.IntegerField()
    average = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    completion_rate = serializers.DecimalField(
        max_digits=5, decimal_places=4, allow_null=True, help_text="Taux de réalisation des devoirs (0 à 1)."
    )
    students = StudentResultSerializer(
        many=True, allow_null=True, help_text="Nul pour une consultation agrégée (direction)."
    )
