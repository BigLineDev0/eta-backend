"""Numérotation atomique des références lisibles (ARCHITECTURE_TECHNIQUE §4)."""

from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import DocumentSequence


def next_number(name: str, year: int | None = None) -> int:
    """Réserve et renvoie la valeur suivante de la séquence `name` pour l'année donnée.

    Le verrou de ligne (`select_for_update`) garantit qu'aucune valeur n'est attribuée deux
    fois, même en cas de requêtes simultanées. Une valeur réservée dans une transaction
    annulée est perdue : les numéros peuvent donc présenter des trous, jamais des doublons.
    """
    year = year or timezone.localdate().year
    with transaction.atomic():
        try:
            with transaction.atomic():
                DocumentSequence.objects.get_or_create(name=name, year=year)
        except IntegrityError:
            # Créée au même instant par une autre requête : la ligne existe désormais.
            pass
        sequence = DocumentSequence.objects.select_for_update().get(name=name, year=year)
        sequence.last_value += 1
        sequence.save(update_fields=["last_value"])
        return sequence.last_value


def next_reference(prefix: str, name: str, width: int = 4, year: int | None = None) -> str:
    """Référence complète, par exemple `next_reference("DEM", "lead")` → « DEM-2026-0001 »."""
    year = year or timezone.localdate().year
    return f"{prefix}-{year}-{next_number(name, year):0{width}d}"
