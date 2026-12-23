"""Charge le catalogue de la brochure 2026-2027 (apps/catalog/data/brochure_2026_2027.json).

Six filières, cinquante-trois formations (décisions du 21/12/2026) :

- une filière existante (même adresse) garde ses textes ; seuls les champs vides sont complétés ;
- une formation existante (même adresse ou même code) n'est jamais modifiée : les changements faits
  ensuite par l'équipe sont préservés ;
- les formations sont créées en brouillon, sauf avec --publish (fiche courte : le programme détaillé
  est ajouté ensuite dans l'écran Formations) ;
- --archive-others archive les formations absentes de la brochure (jamais de suppression) ;
- aucun tarif n'est repris : la brochure indique des frais communiqués sur demande.

Chaque création et chaque archivage sont journalisés.
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.catalog.choices import PublicationStatus
from apps.catalog.models import Category, CertificationCriteria, Course
from common.audit import record_audit
from common.models import AuditSource

DATA = Path(__file__).resolve().parents[2] / "data" / "brochure_2026_2027.json"
CATEGORY_FIELDS = (
    "code",
    "icon",
    "intro",
    "objective",
    "audience",
    "admission",
    "outcomes",
    "paths",
    "tools",
    "note",
)


class Command(BaseCommand):
    help = "Charge les 6 filières et 53 formations de la brochure 2026-2027 sans écraser l'existant."

    def add_arguments(self, parser):
        parser.add_argument("--publish", action="store_true", help="Publier les formations créées.")
        parser.add_argument(
            "--archive-others",
            action="store_true",
            help="Archiver les formations absentes de la brochure (aucune suppression).",
        )

    @transaction.atomic
    def handle(self, *args, publish=False, archive_others=False, **options):
        payload = json.loads(DATA.read_text(encoding="utf-8"))
        modes = payload["delivery_modes"]
        created = kept = 0
        brochure_codes = set()
        for position, filiere in enumerate(payload["filieres"], start=1):
            category = self._category(filiere, position)
            for index, item in enumerate(filiere["courses"], start=1):
                brochure_codes.add(item["code"])
                slug = slugify(item["title"])[:120]
                if (
                    Course.objects.filter(slug=slug).exists()
                    or Course.objects.filter(code=item["code"]).exists()
                ):
                    kept += 1
                    continue
                self._course(item, slug, category, filiere["icon"], modes, position * 100 + index, publish)
                created += 1
        self.stdout.write(self.style.SUCCESS(f"{created} formation(s) créée(s), {kept} déjà présente(s)."))

        if archive_others:
            archived = 0
            others = Course.objects.exclude(code__in=brochure_codes).exclude(
                publication_status=PublicationStatus.ARCHIVED
            )
            for course in others:
                before = course.publication_status
                course.publication_status = PublicationStatus.ARCHIVED
                course.save(update_fields=["publication_status", "updated_at"])
                record_audit(
                    actor=None,
                    action="course.archive",
                    target=course,
                    before={"publication_status": before},
                    after={"publication_status": course.publication_status},
                    reason="Remplacée par le catalogue de la brochure 2026-2027",
                    source=AuditSource.COMMAND,
                )
                archived += 1
                self.stdout.write(f"  archivée : {course.title} ({course.code})")
            self.stdout.write(self.style.SUCCESS(f"{archived} ancienne(s) formation(s) archivée(s)."))

    def _category(self, filiere, position):
        category, created = Category.objects.get_or_create(
            slug=filiere["slug"], defaults={"label": filiere["label"], "order": position}
        )
        changed = []
        for field in CATEGORY_FIELDS:
            if not getattr(category, field) and filiere.get(field):
                setattr(category, field, filiere[field])
                changed.append(field)
        if changed:
            category.full_clean()
            category.save()
        self.stdout.write(f"{'Filière créée' if created else 'Filière'} : {category.label}")
        return category

    def _course(self, item, slug, category, icon, modes, order, publish):
        course = Course(
            slug=slug,
            code=item["code"],
            title=item["title"],
            category=category,
            summary=item["summary"],
            icon=icon,
            format=item["format"],
            level=item["level"],
            duration_label=item["duration_label"],
            hours=item["hours"],
            delivery_modes=list(modes),
            order=order,
            publication_status=PublicationStatus.PUBLISHED if publish else PublicationStatus.DRAFT,
            published_at=timezone.now() if publish else None,
        )
        course.full_clean()
        course.save()
        CertificationCriteria.objects.create(course=course)
        record_audit(
            actor=None,
            action="course.import",
            target=course,
            after={"code": course.code, "publication_status": course.publication_status},
            source=AuditSource.COMMAND,
        )
        return course
