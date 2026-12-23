"""Règles des contenus du site public (REGLES_METIER §4.1).

- Questions fréquentes, témoignages, actualités et événements : brouillon, puis publication explicite par
  l'administration (validation éditoriale, WEB-005). Publication, retrait et suppression sont journalisés.
- Un contenu publié se retire (retour en brouillon) avant d'être supprimé.
- Un contenu publié reste modifiable ; la modification est visible aussitôt et journalisée (avant / après).
- Textes institutionnels et référencement : enregistrés directement, journalisés avant / après.
"""

from django.db import transaction
from django.db.models.fields.files import FieldFile
from django.utils import timezone
from django.utils.text import slugify
from rest_framework.exceptions import ValidationError

from common.audit import record_audit
from common.exceptions import Conflict

from .choices import ContentStatus
from .models import NewsItem, PageSeo, SiteText

# Libellé court de chaque modèle dans le journal (`content.faq.publish`…).
AUDIT_NAMES = {"FaqEntry": "faq", "Testimonial": "testimonial", "NewsItem": "news", "HeroSlide": "slide"}
# Champs suivis dans le journal : les fichiers n'y figurent que par leur nom.
SNAPSHOT_EXCLUDE = {"id", "created_at", "updated_at", "updated_by", "published_at", "author", "status"}


def _audit_name(item) -> str:
    return f"content.{AUDIT_NAMES[type(item).__name__]}"


def _value(value):
    if isinstance(value, FieldFile):
        return value.name or ""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "pk"):
        return value.pk
    return value


def _differs(current, value) -> bool:
    if isinstance(current, FieldFile):  # fichier : `None` retire, un envoi remplace
        return bool(current) if value is None else True
    return current != value


def snapshot(item, fields=None) -> dict:
    names = fields or [f.name for f in item._meta.concrete_fields if f.name not in SNAPSHOT_EXCLUDE]
    return {name: _value(getattr(item, name)) for name in names}


def unique_slug(title: str, *, exclude_pk=None) -> str:
    base = slugify(title)[:170] or "actualite"
    slug, index = base, 2
    queryset = NewsItem.objects.exclude(pk=exclude_pk)
    while queryset.filter(slug=slug).exists():
        slug = f"{base}-{index}"
        index += 1
    return slug


@transaction.atomic
def create_item(*, actor, model, data, request=None):
    item = model(**data, updated_by=actor)
    if model is NewsItem:
        item.author = actor
        item.slug = unique_slug(item.title)
    item.full_clean(exclude=["slug"] if model is NewsItem else None)
    item.save()
    record_audit(
        actor=actor, action=f"{_audit_name(item)}.create", target=item, after=snapshot(item), request=request
    )
    return item


@transaction.atomic
def update_item(*, actor, item, data, request=None):
    item = type(item).objects.select_for_update().get(pk=item.pk)
    changed = {name: value for name, value in data.items() if _differs(getattr(item, name), value)}
    if not changed:
        return item
    before = snapshot(item, list(changed))
    for name, value in changed.items():
        setattr(item, name, value)
    if isinstance(item, NewsItem) and "title" in changed and not item.is_published:
        # L'adresse d'une actualité publiée ne change plus : les liens partagés restent valides.
        item.slug = unique_slug(item.title, exclude_pk=item.pk)
    if item.is_published:
        errors = item.publication_errors()
        if errors:
            raise ValidationError(errors)
    item.updated_by = actor
    item.full_clean()
    item.save()
    record_audit(
        actor=actor,
        action=f"{_audit_name(item)}.update",
        target=item,
        before=before,
        after=snapshot(item, list(changed)),
        request=request,
    )
    return item


@transaction.atomic
def publish_item(*, actor, item, request=None):
    item = type(item).objects.select_for_update().get(pk=item.pk)
    if item.is_published:
        raise Conflict("Ce contenu est déjà publié.", code="already_published")
    errors = item.publication_errors()
    if errors:
        raise ValidationError(errors)
    item.status = ContentStatus.PUBLISHED
    item.published_at = timezone.now()
    item.updated_by = actor
    item.save(update_fields=["status", "published_at", "updated_by", "updated_at"])
    record_audit(actor=actor, action=f"{_audit_name(item)}.publish", target=item, request=request)
    return item


@transaction.atomic
def unpublish_item(*, actor, item, request=None):
    """Retire un contenu du site : il redevient un brouillon, rien n'est effacé."""
    item = type(item).objects.select_for_update().get(pk=item.pk)
    if not item.is_published:
        raise Conflict("Ce contenu n'est pas publié.", code="not_published")
    item.status = ContentStatus.DRAFT
    item.updated_by = actor
    item.save(update_fields=["status", "updated_by", "updated_at"])
    record_audit(actor=actor, action=f"{_audit_name(item)}.unpublish", target=item, request=request)
    return item


@transaction.atomic
def delete_item(*, actor, item, request=None):
    if item.is_published:
        raise Conflict("Retirez d'abord ce contenu du site.", code="published")
    record_audit(
        actor=actor, action=f"{_audit_name(item)}.delete", target=item, before=snapshot(item), request=request
    )
    for field in ("photo", "image"):
        file = getattr(item, field, None)
        if file:
            file.delete(save=False)
    item.delete()


@transaction.atomic
def save_site_text(*, actor, key, title, body, request=None) -> SiteText:
    text = SiteText.objects.select_for_update().filter(key=key).first()
    before = {"title": text.title, "body": text.body} if text else None
    if text and before == {"title": title, "body": body}:
        return text
    text = text or SiteText(key=key)
    text.title, text.body, text.updated_by = title, body, actor
    text.full_clean()
    text.save()
    record_audit(
        actor=actor, action="content.text.update", target=text, before=before,
        after={"title": title, "body": body}, request=request,
    )  # fmt: skip
    return text


@transaction.atomic
def save_page_seo(*, actor, page, title, description, request=None) -> PageSeo:
    seo = PageSeo.objects.select_for_update().filter(page=page).first()
    before = {"title": seo.title, "description": seo.description} if seo else None
    after = {"title": title, "description": description}
    if before == after:
        return seo
    seo = seo or PageSeo(page=page)
    seo.title, seo.description, seo.updated_by = title, description, actor
    seo.full_clean()
    seo.save()
    record_audit(
        actor=actor, action="content.seo.update", target=seo, before=before, after=after, request=request
    )
    return seo
