from django.utils import timezone
from rest_framework import serializers

from apps.catalog.models import Course
from common.uploads import validate_image

from .choices import FaqCategory, HeroSlideKind, NewsKind, SeoPage, SiteTextKey
from .models import FaqEntry, HeroSlide, NewsItem, PageSeo, SiteText, Testimonial

EDITORIAL_READ_ONLY = ["id", "status", "published_at", "created_at", "updated_at"]


class _EditorSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField(source="get_full_name")


# --- Administration -----------------------------------------------------------------------------------


class FaqEntrySerializer(serializers.ModelSerializer):
    updated_by = _EditorSerializer(read_only=True, allow_null=True)

    class Meta:
        model = FaqEntry
        fields = [
            "id", "category", "question", "answer", "position", "on_home", "on_admissions",
            "status", "published_at", "updated_by", "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = EDITORIAL_READ_ONLY

    def validate_question(self, value):
        value = value.strip()
        if len(value) < 5:
            raise serializers.ValidationError("Rédigez la question (5 caractères au moins).")
        return value

    def validate_answer(self, value):
        value = value.strip()
        if len(value) < 10:
            raise serializers.ValidationError("Rédigez la réponse (10 caractères au moins).")
        return value


class TestimonialSerializer(serializers.ModelSerializer):
    course = serializers.PrimaryKeyRelatedField(
        queryset=Course.objects.all(), allow_null=True, required=False
    )
    course_title = serializers.CharField(source="course.title", read_only=True, allow_null=True, default=None)
    photo = serializers.ImageField(allow_null=True, required=False)
    updated_by = _EditorSerializer(read_only=True, allow_null=True)

    class Meta:
        model = Testimonial
        fields = [
            "id", "name", "course", "course_title", "quote", "photo", "consent_date", "position",
            "status", "published_at", "updated_by", "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = EDITORIAL_READ_ONLY

    def validate_name(self, value):
        value = value.strip()
        if len(value) < 2:
            raise serializers.ValidationError("Indiquez le nom affiché.")
        return value

    def validate_quote(self, value):
        value = value.strip()
        if len(value) < 20:
            raise serializers.ValidationError("Le témoignage compte 20 caractères au moins.")
        return value

    def validate_consent_date(self, value):
        if value and value > timezone.localdate():
            raise serializers.ValidationError("La date de l'accord ne peut pas être dans le futur.")
        return value

    def validate_photo(self, photo):
        return validate_image(photo, noun="La photo") if photo else photo


class NewsItemSerializer(serializers.ModelSerializer):
    image = serializers.ImageField(allow_null=True, required=False)
    updated_by = _EditorSerializer(read_only=True, allow_null=True)

    class Meta:
        model = NewsItem
        fields = [
            "id", "kind", "title", "slug", "summary", "body", "image", "image_alt", "event_start",
            "event_end", "location", "status", "published_at", "updated_by", "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = [*EDITORIAL_READ_ONLY, "slug"]

    def validate_title(self, value):
        value = value.strip()
        if len(value) < 5:
            raise serializers.ValidationError("Donnez un titre (5 caractères au moins).")
        return value

    def validate_summary(self, value):
        value = value.strip()
        if len(value) < 10:
            raise serializers.ValidationError("Rédigez un chapeau (10 caractères au moins).")
        return value

    def validate_body(self, value):
        value = value.strip()
        if len(value) < 20:
            raise serializers.ValidationError("Rédigez le texte (20 caractères au moins).")
        return value

    def validate_image(self, image):
        return validate_image(image, noun="Le visuel") if image else image

    def validate(self, attrs):
        current = self.instance
        kind = attrs.get("kind", current.kind if current else NewsKind.NEWS)
        start = attrs.get("event_start", current.event_start if current else None)
        end = attrs.get("event_end", current.event_end if current else None)
        if kind == NewsKind.NEWS:
            attrs.update(event_start=None, event_end=None, location="")
        elif end and start and end < start:
            raise serializers.ValidationError({"event_end": ["La fin suit le début."]})
        elif end and not start:
            raise serializers.ValidationError({"event_start": ["Indiquez le début de l'événement."]})
        if attrs.get("image") and not (attrs.get("image_alt") or (current and current.image_alt)):
            raise serializers.ValidationError({"image_alt": ["Décrivez le visuel en quelques mots."]})
        return attrs


class SiteTextSerializer(serializers.ModelSerializer):
    label = serializers.CharField(source="get_key_display", read_only=True)
    updated_by = _EditorSerializer(read_only=True, allow_null=True)

    class Meta:
        model = SiteText
        fields = ["key", "label", "title", "body", "updated_by", "updated_at"]
        read_only_fields = ["key", "label", "updated_by", "updated_at"]


class SiteTextWriteSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200)
    body = serializers.CharField(max_length=3000)

    def validate_title(self, value):
        value = value.strip()
        if len(value) < 3:
            raise serializers.ValidationError("Donnez un titre.")
        return value

    def validate_body(self, value):
        value = value.replace("\r\n", "\n").strip()
        if len(value) < 20:
            raise serializers.ValidationError("Rédigez le texte (20 caractères au moins).")
        return value


class PageSeoSerializer(serializers.ModelSerializer):
    label = serializers.CharField(source="get_page_display", read_only=True)

    class Meta:
        model = PageSeo
        fields = ["page", "label", "title", "description", "updated_at"]
        read_only_fields = ["page", "label", "updated_at"]

    def validate_title(self, value):
        return value.strip()

    def validate_description(self, value):
        return value.strip()


# --- Site public -------------------------------------------------------------------------------------


class PublicFaqSerializer(serializers.ModelSerializer):
    class Meta:
        model = FaqEntry
        fields = ["id", "category", "question", "answer", "on_home", "on_admissions"]


class HeroSlideSerializer(serializers.ModelSerializer):
    image = serializers.ImageField(allow_null=True, required=False)
    updated_by = _EditorSerializer(read_only=True, allow_null=True)

    class Meta:
        model = HeroSlide
        fields = [
            "id", "kind", "position", "eyebrow", "title", "text", "image", "image_alt", "image_focus",
            "primary_label", "primary_link", "secondary_label", "secondary_link", "card_eyebrow",
            "card_title", "status", "published_at", "updated_by", "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = EDITORIAL_READ_ONLY

    def validate_title(self, value):
        value = value.strip()
        if len(value) < 5:
            raise serializers.ValidationError("Donnez un titre (5 caractères au moins).")
        return value

    def validate_image(self, image):
        return validate_image(image, noun="La photo") if image else image

    def validate(self, attrs):
        current = self.instance
        if attrs.get("image") and not (attrs.get("image_alt") or (current and current.image_alt)):
            raise serializers.ValidationError({"image_alt": ["Décrivez la photo en quelques mots."]})
        kind = attrs.get("kind", current.kind if current else HeroSlideKind.STANDARD)
        if kind == HeroSlideKind.APPLICATIONS:
            # Bouton principal automatique : préinscription si une session est ouverte, sinon « fermées ».
            attrs.update(primary_label="", primary_link="")
        return attrs


class PublicHeroSlideSerializer(serializers.ModelSerializer):
    class Meta:
        model = HeroSlide
        fields = [
            "id", "kind", "eyebrow", "title", "text", "image", "image_alt", "image_focus", "primary_label",
            "primary_link", "secondary_label", "secondary_link", "card_eyebrow", "card_title",
        ]  # fmt: skip


class PublicTestimonialSerializer(serializers.ModelSerializer):
    course = serializers.CharField(source="course.title", read_only=True, allow_null=True, default=None)

    class Meta:
        model = Testimonial
        fields = ["id", "name", "course", "quote", "photo"]


class PublicNewsSerializer(serializers.ModelSerializer):
    class Meta:
        model = NewsItem
        fields = [
            "id", "kind", "title", "slug", "summary", "image", "image_alt", "event_start", "event_end",
            "location", "published_at",
        ]  # fmt: skip


class PublicNewsDetailSerializer(PublicNewsSerializer):
    class Meta(PublicNewsSerializer.Meta):
        fields = [*PublicNewsSerializer.Meta.fields, "body"]


class _ChoiceSerializer(serializers.Serializer):
    id = serializers.CharField()
    label = serializers.CharField()


class _TextBlockSerializer(serializers.Serializer):
    title = serializers.CharField()
    paragraphs = serializers.ListField(child=serializers.CharField())


class _ContactSerializer(serializers.Serializer):
    address = serializers.CharField()
    phone = serializers.CharField()
    secondary_phone = serializers.CharField()
    email = serializers.CharField()
    opening_hours = serializers.CharField()


class _SocialSerializer(serializers.Serializer):
    id = serializers.ChoiceField(choices=["facebook", "instagram", "whatsapp", "youtube"])
    url = serializers.URLField()


class _SeoSerializer(serializers.Serializer):
    title = serializers.CharField()
    description = serializers.CharField()


class _ApplicationsSerializer(serializers.Serializer):
    open = serializers.BooleanField(help_text="Au moins une session publiée est ouverte à la préinscription.")
    sessions_count = serializers.IntegerField()
    next_start_date = serializers.DateField(
        allow_null=True, help_text="Début de la prochaine session ouverte."
    )


class SiteContentSerializer(serializers.Serializer):
    """Forme de `GET site/content/` (documentation du schéma)."""

    contact = _ContactSerializer()
    social = _SocialSerializer(many=True)
    presentation_video_id = serializers.CharField(allow_blank=True)
    texts = serializers.DictField(
        child=_TextBlockSerializer(), help_text=f"Clés : {', '.join(SiteTextKey.values)}"
    )
    faq_categories = _ChoiceSerializer(many=True, help_text=f"Rubriques : {', '.join(FaqCategory.values)}")
    faq = PublicFaqSerializer(many=True)
    testimonials = PublicTestimonialSerializer(many=True)
    seo = serializers.DictField(child=_SeoSerializer(), help_text=f"Pages : {', '.join(SeoPage.values)}")
    news_count = serializers.IntegerField()
    slides = PublicHeroSlideSerializer(
        many=True, help_text="Diapositives publiées ; vide : le site garde les siennes."
    )
    applications = _ApplicationsSerializer()
