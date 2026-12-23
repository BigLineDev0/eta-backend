"""Contenus éditoriaux du site public (WEB-001, WEB-005, WEB-006).

Les formations, sessions et coordonnées viennent d'ailleurs (catalogue, `AcademySettings`). Ici : questions
fréquentes, témoignages, actualités et événements (brouillon puis publication par l'administration), textes
institutionnels et référencement des pages.
"""

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models

from common.models import TimeStampedModel

from .choices import ContentStatus, FaqCategory, HeroSlideKind, ImageFocus, NewsKind, SeoPage, SiteTextKey


class EditorialContent(TimeStampedModel):
    """Contenu soumis à validation éditoriale : invisible du public tant qu'il n'est pas publié."""

    status = models.CharField(
        "statut", max_length=12, choices=ContentStatus.choices, default=ContentStatus.DRAFT, db_index=True
    )
    published_at = models.DateTimeField("publié le", null=True, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="modifié par",
    )

    class Meta:
        abstract = True

    @property
    def is_published(self) -> bool:
        return self.status == ContentStatus.PUBLISHED

    def publication_errors(self) -> dict:
        """Champs manquants pour publier ; vide si le contenu peut l'être."""
        return {}


class FaqEntry(EditorialContent):
    category = models.CharField("rubrique", max_length=20, choices=FaqCategory.choices)
    question = models.CharField("question", max_length=200)
    answer = models.TextField("réponse", max_length=2000)
    position = models.PositiveSmallIntegerField("ordre", default=0)
    on_home = models.BooleanField("sur l'accueil", default=False)
    on_admissions = models.BooleanField("sur la page Admissions", default=False)

    class Meta:
        verbose_name = "question fréquente"
        verbose_name_plural = "questions fréquentes"
        ordering = ["position", "pk"]

    def __str__(self):
        return self.question


class Testimonial(EditorialContent):
    """Témoignage d'un apprenant, publié seulement avec son accord (date de l'accord obligatoire)."""

    name = models.CharField("nom affiché", max_length=120)
    course = models.ForeignKey(
        "catalog.Course",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="testimonials",
        verbose_name="formation suivie",
    )
    quote = models.TextField("témoignage", max_length=600)
    photo = models.ImageField("photo", upload_to="content/testimonials/", blank=True)
    consent_date = models.DateField("accord recueilli le", null=True, blank=True)
    position = models.PositiveSmallIntegerField("ordre", default=0)

    class Meta:
        verbose_name = "témoignage"
        verbose_name_plural = "témoignages"
        ordering = ["position", "-pk"]

    def __str__(self):
        return self.name

    def publication_errors(self) -> dict:
        if not self.consent_date:
            return {"consent_date": ["Indiquez la date de l'accord de la personne avant de publier."]}
        return {}


class NewsItem(EditorialContent):
    kind = models.CharField("type", max_length=8, choices=NewsKind.choices, default=NewsKind.NEWS)
    title = models.CharField("titre", max_length=160)
    slug = models.SlugField("adresse", max_length=180, unique=True)
    summary = models.CharField("chapeau", max_length=300)
    body = models.TextField("texte", max_length=10000)
    image = models.ImageField("visuel", upload_to="content/news/", blank=True)
    image_alt = models.CharField("description du visuel", max_length=160, blank=True)
    event_start = models.DateTimeField("début", null=True, blank=True)
    event_end = models.DateTimeField("fin", null=True, blank=True)
    location = models.CharField("lieu", max_length=200, blank=True)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", verbose_name="auteur"
    )

    class Meta:
        verbose_name = "actualité ou événement"
        verbose_name_plural = "actualités et événements"
        ordering = [models.F("published_at").desc(nulls_first=True), "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(event_end__isnull=True)
                | models.Q(event_start__isnull=False, event_end__gte=models.F("event_start")),
                name="news_event_end_after_start",
            )
        ]

    def __str__(self):
        return self.title

    def publication_errors(self) -> dict:
        if self.kind == NewsKind.EVENT and not self.event_start:
            return {"event_start": ["Un événement a une date de début."]}
        return {}


# Lien d'un bouton : une page du site (« /formations ») ou une ancre de l'accueil (« #formations »),
# jamais une adresse externe.
internal_link = RegexValidator(
    r"^(/(?!/)[A-Za-z0-9/_\-?=&.]*|#[A-Za-z0-9_\-]+)$",
    "Indiquez une page du site, par exemple /formations, ou une ancre comme #formations.",
)


class HeroSlide(EditorialContent):
    """Diapositive du diaporama de l'accueil (décision du 21/12/2026). Sans visuel envoyé, le site
    utilise une photo de l'académie."""

    kind = models.CharField(
        "type", max_length=12, choices=HeroSlideKind.choices, default=HeroSlideKind.STANDARD
    )
    position = models.PositiveSmallIntegerField("ordre", default=0)
    eyebrow = models.CharField("surtitre", max_length=60, blank=True)
    title = models.CharField("titre", max_length=120)
    text = models.CharField("texte", max_length=300, blank=True)
    image = models.ImageField("photo", upload_to="content/hero/", blank=True)
    image_alt = models.CharField("description de la photo", max_length=160, blank=True)
    image_focus = models.CharField(
        "cadrage", max_length=6, choices=ImageFocus.choices, default=ImageFocus.CENTER
    )
    primary_label = models.CharField("bouton principal", max_length=40, blank=True)
    primary_link = models.CharField(
        "lien du bouton principal", max_length=200, blank=True, validators=[internal_link]
    )
    secondary_label = models.CharField("lien secondaire", max_length=40, blank=True)
    secondary_link = models.CharField(
        "adresse du lien secondaire", max_length=200, blank=True, validators=[internal_link]
    )
    card_eyebrow = models.CharField("carte : surtitre", max_length=40, blank=True)
    card_title = models.CharField("carte : titre", max_length=60, blank=True)

    class Meta:
        verbose_name = "diapositive de l'accueil"
        verbose_name_plural = "diapositives de l'accueil"
        ordering = ["position", "pk"]

    def __str__(self):
        return self.title

    def publication_errors(self) -> dict:
        errors = {}
        if self.kind == HeroSlideKind.STANDARD and not (self.primary_label and self.primary_link):
            errors["primary_label"] = ["Donnez un bouton principal et sa page."]
        if bool(self.secondary_label) != bool(self.secondary_link):
            errors["secondary_link"] = [
                "Renseignez le texte et l'adresse du lien secondaire, ou aucun des deux."
            ]
        if self.image and not self.image_alt:
            errors["image_alt"] = ["Décrivez la photo en quelques mots."]
        return errors


class SiteText(TimeStampedModel):
    """Texte institutionnel : un titre et des paragraphes séparés par une ligne vide."""

    key = models.CharField("emplacement", max_length=20, choices=SiteTextKey.choices, unique=True)
    title = models.CharField("titre", max_length=200)
    body = models.TextField("texte", max_length=3000)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name = "texte du site"
        verbose_name_plural = "textes du site"
        ordering = ["key"]

    def __str__(self):
        return self.get_key_display()

    @property
    def paragraphs(self) -> list[str]:
        return [part.strip() for part in self.body.replace("\r\n", "\n").split("\n\n") if part.strip()]


class PageSeo(TimeStampedModel):
    """Titre et description d'une page publique. Vides : l'interface garde ses textes par défaut."""

    page = models.CharField("page", max_length=20, choices=SeoPage.choices, unique=True)
    title = models.CharField("titre", max_length=70, blank=True)
    description = models.CharField("description", max_length=170, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name = "référencement d'une page"
        verbose_name_plural = "référencement des pages"
        ordering = ["page"]

    def __str__(self):
        return self.get_page_display()
