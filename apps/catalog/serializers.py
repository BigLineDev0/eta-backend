"""Sérialiseurs du catalogue.

Les sérialiseurs publics reprennent la forme de `frontend/src/data/courses.js` (en snake_case) et
n'exposent aucun champ interne (créateur, statut de publication, dates de gestion). Le code (ETA-WEB-I01)
est une référence publique, imprimée dans la brochure.
"""

from rest_framework import serializers

from common.choices import DeliveryMode
from common.uploads import validate_image

from .models import Category, CertificationCriteria, Course, CourseProposal, Module


def text_list():
    """Liste de textes. Un champ neuf à chaque appel : DRF confond les champs déclarés avec un même objet."""
    return serializers.ListField(child=serializers.CharField(max_length=500), required=False)


class PublicModuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Module
        fields = ["title", "summary", "topics", "duration_label"]


class PublicOpenSessionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    label = serializers.CharField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    delivery_mode = serializers.CharField()


class PublicCourseSerializer(serializers.ModelSerializer):
    category = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    duration = serializers.CharField(source="duration_label", allow_null=True)
    format_label = serializers.CharField(source="get_format_display", read_only=True)
    level_label = serializers.CharField(source="get_level_display", read_only=True)
    category_label = serializers.CharField(source="category.label", read_only=True)
    pricing = serializers.SerializerMethodField()
    image = serializers.SerializerMethodField()

    class Meta:
        model = Course
        fields = [
            "id", "slug", "code", "title", "category", "category_label", "icon", "featured", "summary",
            "description", "duration", "hours", "format", "format_label", "delivery_modes", "level",
            "level_label", "audience", "prerequisites", "objectives", "skills", "outcomes", "pricing",
            "image",
        ]  # fmt: skip

    def to_representation(self, course):
        data = super().to_representation(course)
        data["duration"] = data["duration"] or None
        return data

    def get_pricing(self, course) -> dict | None:
        """Tarifs publics de référence ; `null` = « Tarif communiqué sur demande »."""
        if not course.has_reference_pricing:
            return None
        return {
            "registration_fee": str(course.reference_registration_fee),
            "monthly_fee": str(course.reference_monthly_fee),
        }

    def get_image(self, course) -> dict:
        request = self.context.get("request")
        src = None
        if course.image:
            src = request.build_absolute_uri(course.image.url) if request else course.image.url
        return {"src": src, "alt": course.image_alt, "position": course.image_position or None}


class PublicCourseDetailSerializer(PublicCourseSerializer):
    program = PublicModuleSerializer(source="modules", many=True, read_only=True)
    open_sessions = serializers.SerializerMethodField()
    filiere = serializers.SerializerMethodField(
        help_text="Filière de la formation (public, admission, débouchés…)."
    )

    class Meta(PublicCourseSerializer.Meta):
        fields = [*PublicCourseSerializer.Meta.fields, "program", "open_sessions", "filiere"]

    def get_filiere(self, course) -> dict:
        return PublicCategoryDetailSerializer(course.category).data

    def get_open_sessions(self, course) -> list[dict]:
        sessions = getattr(course, "open_sessions", None)
        if sessions is None:  # sans préchargement par la vue
            sessions = course.sessions.filter(status="published", registration_open=True).order_by(
                "start_date"
            )
        return PublicOpenSessionSerializer(sessions, many=True).data


class CategorySerializer(serializers.ModelSerializer):
    """Filière dans les listes : `courses_count` compte les formations publiées."""

    id = serializers.CharField(source="slug")
    courses_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Category
        fields = ["id", "label", "code", "icon", "objective", "courses_count"]


class PathSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=120)
    steps = serializers.ListField(child=serializers.CharField(max_length=200), min_length=1, max_length=8)


class PublicCategoryDetailSerializer(CategorySerializer):
    """Page publique d'une filière : présentation, public, admission, débouchés, parcours, outils."""

    paths = PathSerializer(many=True, read_only=True)

    class Meta(CategorySerializer.Meta):
        fields = [
            *CategorySerializer.Meta.fields,
            "intro", "audience", "admission", "outcomes", "paths", "tools", "note",
        ]  # fmt: skip


class CategoryWriteSerializer(serializers.ModelSerializer):
    """Textes d'une filière, modifiés par l'administrateur (le code et l'adresse restent fixes)."""

    audience = text_list()
    admission = text_list()
    outcomes = text_list()
    tools = text_list()
    paths = PathSerializer(many=True, required=False)

    class Meta:
        model = Category
        fields = [
            "label",
            "intro",
            "objective",
            "audience",
            "admission",
            "outcomes",
            "paths",
            "tools",
            "note",
        ]
        extra_kwargs = {"label": {"required": False}}


# --- Vue interne (équipe, formateurs) ---


class ModuleSerializer(serializers.ModelSerializer):
    topics = text_list()

    class Meta:
        model = Module
        fields = ["id", "order", "title", "summary", "topics", "duration_label"]
        read_only_fields = ["id"]
        extra_kwargs = {"order": {"required": False}}
        validators = []  # l'unicité (formation, ordre) est gérée par le service


class CertificationCriteriaSerializer(serializers.ModelSerializer):
    class Meta:
        model = CertificationCriteria
        fields = [
            "min_attendance_rate", "require_mandatory_assignments", "min_average",
            "require_program_completion", "document_label", "updated_at",
        ]  # fmt: skip
        read_only_fields = ["updated_at"]


class CourseSerializer(serializers.ModelSerializer):
    # Mis en majuscules avant la validation du modèle (ETA-WEB-I01).
    code = serializers.CharField(max_length=16)
    category = serializers.SlugRelatedField(slug_field="slug", queryset=Category.objects.all())
    delivery_modes = serializers.ListField(child=serializers.ChoiceField(choices=DeliveryMode.choices))
    objectives = text_list()
    skills = text_list()
    audience = text_list()
    prerequisites = text_list()
    outcomes = text_list()
    modules = ModuleSerializer(many=True, read_only=True)
    created_by = serializers.StringRelatedField()

    class Meta:
        model = Course
        fields = [
            "id", "slug", "code", "title", "category", "summary", "description", "icon", "format", "level",
            "duration_label", "hours", "delivery_modes", "objectives", "skills", "audience", "prerequisites",
            "outcomes", "image", "image_alt", "image_position", "featured", "order",
            "reference_registration_fee", "reference_monthly_fee", "publication_status", "published_at",
            "created_by", "created_at", "updated_at", "modules",
        ]  # fmt: skip
        read_only_fields = ["publication_status", "published_at", "created_by", "created_at", "updated_at"]
        extra_kwargs = {"image": {"allow_null": True, "help_text": "`null` retire le visuel."}}

    def validate_image(self, image):
        return validate_image(image, noun="Le visuel")

    def validate_code(self, value):
        value = value.strip().upper()
        queryset = Course.objects.filter(code=value)
        if self.instance is not None:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise serializers.ValidationError("Ce code est déjà utilisé par une autre formation.")
        return value


class CourseListSerializer(CourseSerializer):
    class Meta(CourseSerializer.Meta):
        fields = [
            "id", "slug", "code", "title", "category", "format", "level", "duration_label", "hours",
            "featured", "order", "delivery_modes", "reference_registration_fee", "reference_monthly_fee",
            "publication_status", "updated_at",
        ]  # fmt: skip


class CourseDuplicateSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=160)
    code = serializers.CharField(
        max_length=16, help_text="Par exemple ETA-WEB-I10, différent des codes existants."
    )


class ReorderSerializer(serializers.Serializer):
    modules = serializers.ListField(child=serializers.IntegerField(), allow_empty=False)


class ProposalModuleSerializer(serializers.Serializer):
    id = serializers.IntegerField(required=False, allow_null=True, help_text="Vide : nouveau module.")
    title = serializers.CharField(max_length=160)
    summary = serializers.CharField(required=False, allow_blank=True, default="")
    topics = serializers.ListField(
        child=serializers.CharField(max_length=300, allow_blank=True), required=False, default=list
    )
    duration_label = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")


class ProposalFieldsSerializer(serializers.Serializer):
    summary = serializers.CharField(required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True)
    objectives = serializers.ListField(
        child=serializers.CharField(max_length=300, allow_blank=True), required=False
    )
    skills = serializers.ListField(
        child=serializers.CharField(max_length=300, allow_blank=True), required=False
    )
    audience = serializers.ListField(
        child=serializers.CharField(max_length=300, allow_blank=True), required=False
    )
    prerequisites = serializers.ListField(
        child=serializers.CharField(max_length=300, allow_blank=True), required=False
    )
    outcomes = serializers.ListField(
        child=serializers.CharField(max_length=300, allow_blank=True), required=False
    )


class ProposalWriteSerializer(serializers.Serializer):
    course = serializers.PrimaryKeyRelatedField(queryset=Course.objects.all(), required=False)
    message = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    fields = ProposalFieldsSerializer(required=False, default=dict)
    modules = ProposalModuleSerializer(many=True, required=False, default=list)


class ProposalReviewSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")


class ProposalCourseSerializer(serializers.ModelSerializer):
    class Meta:
        model = Course
        fields = ["id", "title", "code"]


class _PersonSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField(source="get_full_name")


class CourseProposalSerializer(serializers.ModelSerializer):
    course = ProposalCourseSerializer(read_only=True)
    author = _PersonSerializer(read_only=True)
    reviewed_by = _PersonSerializer(read_only=True, allow_null=True)

    class Meta:
        model = CourseProposal
        fields = [
            "id", "course", "author", "status", "message", "changes", "original", "reviewed_by",
            "reviewed_at", "review_note", "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = fields
