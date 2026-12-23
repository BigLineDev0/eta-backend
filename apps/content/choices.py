from django.db import models


class ContentStatus(models.TextChoices):
    DRAFT = "draft", "Brouillon"
    PUBLISHED = "published", "Publié"


class FaqCategory(models.TextChoices):
    """Rubriques de la page « Questions fréquentes » (ordre d'affichage)."""

    FORMATIONS = "formations", "Les formations"
    ADMISSION = "admission", "Inscription et admission"
    TARIFS = "tarifs", "Tarifs et paiement"
    SUIVI = "suivi", "Déroulement et suivi"
    ATTESTATION = "attestation", "Attestations"
    PRATIQUE = "pratique", "Infos pratiques"


class NewsKind(models.TextChoices):
    NEWS = "news", "Actualité"
    EVENT = "event", "Événement"


class SiteTextKey(models.TextChoices):
    """Textes institutionnels modifiables (WEB-001). La mise en page, les icônes et les étapes restent
    dans l'interface."""

    ABOUT_PREVIEW = "about_preview", "Accueil — Qui sommes-nous ?"
    MISSION = "mission", "Mission"
    VISION = "vision", "Vision"
    APPROACH = "approach", "Approche"
    HISTORY = "history", "À propos — Notre histoire"
    ENGAGEMENT = "engagement", "Accueil — Notre engagement"


class SeoPage(models.TextChoices):
    """Pages publiques dont le titre et la description de référencement sont modifiables (WEB-006)."""

    HOME = "home", "Accueil"
    COURSES = "courses", "Formations"
    PEDAGOGY = "pedagogy", "Pédagogie"
    ADMISSIONS = "admissions", "Admissions"
    ABOUT = "about", "À propos"
    CONTACT = "contact", "Contact"
    FAQ = "faq", "Questions fréquentes"
    NEWS = "news", "Actualités et événements"
    PRE_REGISTRATION = "pre_registration", "Préinscription"
    CERTIFICATE = "certificate", "Vérifier une attestation"


class HeroSlideKind(models.TextChoices):
    """Diapositive de l'accueil : texte libre, ou appel à candidatures dont le bouton et la ligne d'état
    suivent les sessions ouvertes à la préinscription."""

    STANDARD = "standard", "Présentation"
    APPLICATIONS = "applications", "Candidatures"


class ImageFocus(models.TextChoices):
    CENTER = "center", "Centre"
    TOP = "top", "Haut"
    BOTTOM = "bottom", "Bas"
    LEFT = "left", "Gauche"
    RIGHT = "right", "Droite"
