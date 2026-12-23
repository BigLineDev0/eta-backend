from django.db import models


class AttendanceStatus(models.TextChoices):
    """PLN-006."""

    PRESENT = "present", "Présent"
    LATE = "late", "Retard"
    EXCUSED = "excused", "Absence justifiée"
    ABSENT = "absent", "Absence non justifiée"


# Inscriptions attendues à l'appel (REGLES_METIER §6.2).
EXPECTED_ENROLLMENT_STATUSES = ("confirmed", "suspended")
