"""Présences (REGLES_METIER §6.2, §6.3 ; PLN-006, PLN-007, PLN-009).

- Saisie à partir de l'heure de début, pour les inscriptions `confirmed` ou `suspended` de la
  promotion ; une présence par apprenant et par séance.
- Une modification d'une présence déjà saisie est une correction : motif facultatif le jour de la
  séance, obligatoire ensuite (et alors journalisée).
- Une absence n'est jamais traitée ici comme un abandon : le suivi relève du module dédié.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.schedules.choices import SeanceStatus
from apps.students.models import Enrollment
from common.audit import record_audit
from common.exceptions import Conflict

from .choices import EXPECTED_ENROLLMENT_STATUSES, AttendanceStatus
from .models import Attendance, AttendanceChange

A = AttendanceStatus


def expected_enrollments(seance):
    return (
        Enrollment.objects.filter(cohort=seance.cohort, status__in=EXPECTED_ENROLLMENT_STATUSES)
        .select_related("student__user")
        .order_by("student__user__last_name", "student__user__first_name", "pk")
    )


def is_late_correction(seance, now=None) -> bool:
    """Après le jour de la séance (heure de Dakar), une correction exige un motif."""
    now = now or timezone.now()
    return timezone.localdate(now) > timezone.localdate(seance.starts_at)


@transaction.atomic
def record_sheet(*, actor, seance, entries, reason=""):
    """Saisie ou correction groupée de l'appel, en une transaction. Renvoie le nombre de corrections."""
    if seance.status not in (SeanceStatus.PLANNED, SeanceStatus.HELD):
        raise Conflict(
            f"Séance « {seance.get_status_display()} » : pas d'appel possible.", code="invalid_transition"
        )
    now = timezone.now()
    if now < seance.starts_at:
        raise Conflict("L'appel se saisit à partir de l'heure de début de la séance.", code="too_early")

    expected = {enrollment.pk: enrollment for enrollment in expected_enrollments(seance)}
    seen = set()
    for entry in entries:
        enrollment_id = entry["enrollment"]
        if enrollment_id in seen:
            raise ValidationError({"entries": f"L'inscription {enrollment_id} apparaît deux fois."})
        if enrollment_id not in expected:
            raise ValidationError(
                {"entries": f"L'inscription {enrollment_id} n'est pas attendue à cette séance."}
            )
        seen.add(enrollment_id)

    reason = (reason or "").strip()
    late = is_late_correction(seance, now)
    existing = {a.enrollment_id: a for a in Attendance.objects.select_for_update().filter(seance=seance)}
    corrections = []
    for entry in entries:
        status, comment = entry["status"], (entry.get("comment") or "").strip()
        current = existing.get(entry["enrollment"])
        if current is None:
            Attendance.objects.create(
                seance=seance, enrollment=expected[entry["enrollment"]], status=status, comment=comment,
                recorded_by=actor,
            )  # fmt: skip
        elif (current.status, current.comment) != (status, comment):
            corrections.append((current, status, comment))

    if corrections and late and not reason:
        raise ValidationError(
            {"reason": "Motif obligatoire pour corriger un appel après le jour de la séance."}
        )
    for attendance, status, comment in corrections:
        AttendanceChange.objects.create(
            attendance=attendance,
            from_status=attendance.status,
            to_status=status,
            from_comment=attendance.comment,
            to_comment=comment,
            reason=reason,
            author=actor,
        )
        before = {"status": attendance.status}
        attendance.status, attendance.comment = status, comment
        attendance.save(update_fields=["status", "comment", "updated_at"])
        if late:
            record_audit(
                actor=actor,
                action="attendance.correct",
                target=attendance,
                before=before,
                after={"status": status},
                reason=reason,
            )

    if entries and seance.attendance_taken_at is None:
        # La séance est tenue dès que l'appel est saisi (séances comptées, REGLES_METIER §6.3).
        seance.status = SeanceStatus.HELD
        seance.attendance_taken_at, seance.attendance_taken_by = now, actor
        seance.save(update_fields=["status", "attendance_taken_at", "attendance_taken_by", "updated_at"])
    return len(corrections)


def attendance_summary(attendances):
    """Compteurs et taux d'assiduité (§6.3) sur les séances tenues dont l'appel est saisi.

    taux = (présent + retard) / (présent + retard + absence non justifiée) ; `None` si non calculable.
    """
    counted = attendances.filter(
        seance__status=SeanceStatus.HELD, seance__attendance_taken_at__isnull=False
    ).aggregate(**{code: Count("pk", filter=Q(status=code)) for code in A.values})
    attended = counted[A.PRESENT] + counted[A.LATE]
    denominator = attended + counted[A.ABSENT]
    rate = round(attended / denominator, 4) if denominator else None
    return {"rate": rate, "counts": counted}
