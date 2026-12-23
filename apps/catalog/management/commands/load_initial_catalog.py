"""Charge le catalogue affiché aujourd'hui par le site (apps/catalog/data/initial_catalog.json).

- N'écrase jamais une formation existante (même slug) : les modifications faites ensuite par
  l'équipe sont préservées.
- Les formations sont créées en brouillon, sauf avec --publish.
- --images-dir : dossier contenant les visuels (par exemple frontend/src/assets/images/photos).

Les tarifs repris sont des références indicatives à vérifier par l'académie.
"""

import json
from pathlib import Path

from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.catalog.choices import PublicationStatus
from apps.catalog.models import Category, CertificationCriteria, Course, Module
from common.audit import record_audit
from common.models import AuditSource

DATA = Path(__file__).resolve().parents[2] / "data" / "initial_catalog.json"


class Command(BaseCommand):
    help = "Charge le catalogue initial (contenu du site) sans écraser l'existant."

    def add_arguments(self, parser):
        parser.add_argument("--publish", action="store_true", help="Publier les formations créées.")
        parser.add_argument("--images-dir", type=Path, help="Dossier des visuels des formations.")

    @transaction.atomic
    def handle(self, *args, publish=False, images_dir=None, **options):
        if images_dir is not None and not images_dir.is_dir():
            raise CommandError(f"Dossier introuvable : {images_dir}")
        payload = json.loads(DATA.read_text(encoding="utf-8"))
        created = skipped = 0
        for item in payload["courses"]:
            if Course.objects.filter(slug=item["slug"]).exists():
                skipped += 1
                self.stdout.write(f"  déjà présente, conservée : {item['slug']}")
                continue
            course = self._create(item, publish, images_dir)
            created += 1
            self.stdout.write(f"  créée : {course.slug} ({course.get_publication_status_display()})")

        self.stdout.write(self.style.SUCCESS(f"{created} formation(s) créée(s), {skipped} conservée(s)."))
        if created:
            self.stdout.write(
                self.style.WARNING(
                    "Tarifs de référence repris du site : à vérifier par l'académie. "
                    "Critères d'attestation : aucun seuil fixé, à définir par formation."
                )
            )

    def _create(self, item, publish, images_dir):
        image = item.pop("image")
        program = item.pop("program")
        item["category"] = Category.objects.get(slug=item["category"])
        course = Course(
            **item,
            image_alt=image["alt"],
            image_position=image["position"],
            publication_status=PublicationStatus.PUBLISHED if publish else PublicationStatus.DRAFT,
        )
        if publish:
            from django.utils import timezone

            course.published_at = timezone.now()
        if images_dir is not None and (images_dir / image["file"]).is_file():
            with (images_dir / image["file"]).open("rb") as handle:
                course.image.save(image["file"], File(handle), save=False)
        course.full_clean()
        course.save()
        Module.objects.bulk_create(
            Module(course=course, order=index, title=module["title"], topics=module["topics"])
            for index, module in enumerate(program, start=1)
        )
        CertificationCriteria.objects.create(course=course)
        record_audit(
            actor=None,
            action="course.import",
            target=course,
            after={"publication_status": course.publication_status},
            source=AuditSource.COMMAND,
        )
        return course
