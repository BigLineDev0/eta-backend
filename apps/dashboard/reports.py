"""Rapports exportables du pilotage (PIL-004) : présences, résultats et vue globale, en CSV.

Chaque rapport réutilise les calculs des tableaux de bord et des modules métier (même formule que
l'écran) ; le format et la journalisation sont ceux des exports financiers (`common.csv_export`).
"""

from django.utils import timezone

from apps.attendance.models import Attendance
from apps.attendance.services import attendance_summary
from apps.certificates.models import Certificate
from apps.cohorts.models import Cohort
from apps.learning.selectors import cohort_results
from apps.retention.choices import AlertState
from apps.students.choices import EnrollmentStatus
from common.csv_export import day, decimal_fr, percent
from common.scopes import enrollment_scope

from . import selectors

ATTENDANCE_COLUMNS = [
    "Date", "Début", "Fin", "Formation", "Session", "Séance", "Formateur", "Apprenant",
    "Dossier", "Présence", "Commentaire", "Saisi par",
]  # fmt: skip
RESULT_COLUMNS = [
    "Formation", "Session", "Apprenant", "Dossier", "Statut de l'inscription",
    "Taux de présence", "Moyenne (sur 20)", "Notes publiées", "Devoirs rendus", "Rendus en retard",
    "Devoirs échus non rendus", "Devoirs obligatoires manquants", "Attestation",
]  # fmt: skip
OVERVIEW_COLUMNS = ["Rubrique", "Indicateur", "Valeur"]

FUNNEL_LABELS = {
    "received": "Demandes reçues",
    "contacted": "Contactées",
    "pre_registered": "Préinscrites",
    "accepted": "Acceptées",
    "converted": "Inscrites",
}


def _hour(value) -> str:
    return timezone.localtime(value).strftime("%H:%M")


def attendance_queryset(*, start, end, course=None, session=None, cohort=None):
    queryset = Attendance.objects.filter(
        enrollment_scope("enrollment__", course=course, session=session, cohort=cohort),
        seance__starts_at__date__lte=end,
    )
    if start:
        queryset = queryset.filter(seance__starts_at__date__gte=start)
    return queryset.select_related(
        "seance__cohort__session__course", "seance__module", "seance__trainer__user",
        "enrollment__student__user", "recorded_by",
    ).order_by("seance__starts_at", "seance_id", "enrollment__student__user__last_name", "pk")  # fmt: skip


def attendance_rows(attendances):
    for item in attendances:
        seance = item.seance
        cohort = seance.cohort
        student = item.enrollment.student
        yield [
            day(seance.starts_at),
            _hour(seance.starts_at),
            _hour(seance.ends_at),
            cohort.session.course.title,
            cohort.session.label,
            seance.title or (seance.module.title if seance.module_id else ""),
            seance.trainer.user.get_full_name() if seance.trainer_id else "",
            student.user.get_full_name(),
            student.reference,
            item.get_status_display(),
            item.comment,
            item.recorded_by.get_full_name() if item.recorded_by_id else "",
        ]


def result_cohorts(*, course=None, session=None, cohort=None):
    return (
        Cohort.objects.filter(selectors.cohort_scope(course=course, session=session, cohort=cohort))
        .select_related("session__course")
        .order_by("session__course__title", "session__start_date", "name")
    )


def result_rows(cohorts):
    """Une ligne par apprenant de chaque promotion (inscriptions suivies : confirmée, suspendue, terminée)."""
    for cohort in cohorts:
        results = cohort_results(cohort)
        ids = [row["enrollment"] for row in results["students"]]
        certificates = {c.enrollment_id: c for c in Certificate.objects.filter(enrollment__in=ids)}
        for row in results["students"]:
            rate = attendance_summary(Attendance.objects.filter(enrollment=row["enrollment"]))["rate"]
            certificate = certificates.get(row["enrollment"])
            yield [
                cohort.session.course.title,
                cohort.session.label,
                row["student"].user.get_full_name(),
                row["student"].reference,
                EnrollmentStatus(row["enrollment_status"]).label,
                percent(rate),
                decimal_fr(row["average"]),
                row["graded_count"],
                row["submitted_count"],
                row["late_count"],
                row["missing_count"],
                " ; ".join(item["title"] for item in row["mandatory_missing"]),
                f"{certificate.number} ({certificate.get_status_display().lower()})" if certificate else "",
            ]


def overview_rows(data):
    """Vue globale de la direction (`selectors.direction`), à plat : rubrique, indicateur, valeur."""
    period = data["period"]
    yield ["Période", "Du", day(period["from"]) or "Ouverture"]
    yield ["Période", "Au", day(period["to"])]

    headcount = data["headcount"]
    yield ["Effectifs", "En formation", headcount["in_training"]]
    yield ["Effectifs", "Inscriptions confirmées sur la période", headcount["confirmed_in_period"]]
    yield ["Effectifs", "Inscriptions commencées (total)", headcount["started_total"]]
    yield ["Effectifs", "Sessions en cours", headcount["active_sessions"]]
    for row in headcount["by_course"]:
        yield ["Effectifs par formation", row["course"]["title"], row["in_training"]]

    leads = data["leads"]
    for step in leads["funnel"]:
        yield ["Demandes", FUNNEL_LABELS.get(step["step"], step["step"]), step["count"]]
    yield ["Demandes", "Taux de prise en charge", percent(leads["handled_rate"])]
    yield ["Demandes", "Taux de conversion (contactées → inscrites)", percent(leads["conversion_rate"])]
    for row in leads["by_origin"]:
        yield ["Origine des demandes", row["label"], row["count"]]

    attendance = data["attendance"]
    yield ["Présence", "Taux de présence", percent(attendance["rate"])]
    for row in attendance["by_cohort"]:
        yield ["Présence par session", row["cohort"]["name"], percent(row["rate"])]

    success = data["success"]
    yield ["Réussite", "Sessions clôturées", success["cohorts"]]
    yield ["Réussite", "Apprenants évalués", success["evaluated"]]
    yield ["Réussite", "Taux de réussite", percent(success["rate"])]
    yield ["Attestations", "Délivrées sur la période", data["certificates_issued"]]

    dropouts = data["dropouts"]
    yield ["Abandons", "Confirmés sur la période", dropouts["confirmed_in_period"]]
    yield ["Abandons", "Taux d'abandon", percent(dropouts["rate"])]
    for row in dropouts["reasons"]:
        yield ["Motifs d'abandon", row["label"], row["count"]]

    alerts = data["alerts"]
    yield ["Suivi", "Alertes en cours", alerts["open"]]
    for state, count in alerts["open_by_state"].items():
        yield ["Alertes en cours par état", AlertState(state).label, count]
    yield ["Suivi", "Retour après accompagnement", percent(alerts["return_rate"])]

    money = data["finance"]
    yield ["Finances (FCFA)", "Attendu sur la période", int(money["expected"])]
    yield ["Finances (FCFA)", "Encaissé net sur la période", int(money["collected"])]
    yield ["Finances (FCFA)", "Remboursé", int(money["refunded"])]
    yield ["Finances (FCFA)", "En attente de vérification", int(money["pending_verification"])]
    yield ["Finances (FCFA)", "Reste dû (tous échéanciers)", int(money["remaining"])]
    yield ["Finances (FCFA)", "Retards de paiement", int(money["overdue"]["amount"])]
    for month in data["monthly"]:
        yield ["Encaissé par mois (FCFA)", month["month"], int(month["collected"])]
