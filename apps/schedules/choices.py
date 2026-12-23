from django.db import models


class SeanceStatus(models.TextChoices):
    PLANNED = "planned", "Prévue"
    HELD = "held", "Tenue"
    CANCELLED = "cancelled", "Annulée"
    POSTPONED = "postponed", "Reportée"


# Séances qui occupent un créneau (contrôle des chevauchements) et qui peuvent être comptées.
ACTIVE_STATUSES = (SeanceStatus.PLANNED, SeanceStatus.HELD)
