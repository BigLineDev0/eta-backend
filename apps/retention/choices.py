"""Énumérations du suivi du décrochage (CDC §10, REGLES_METIER §7, MODELE_DONNEES §12)."""

from django.db import models

from common.choices import ContactChannel  # noqa: F401  (liste commune, réexportée)


class AlertState(models.TextChoices):
    """États de suivi du CDC §10.3."""

    WATCH = "watch", "À surveiller"
    TO_HANDLE = "to_handle", "Alerte à traiter"
    SUPPORT = "support", "Accompagnement en cours"
    STABILIZED = "stabilized", "Situation stabilisée"
    INTERRUPTION_TO_CONFIRM = "interruption_to_confirm", "Interruption à confirmer"
    DROPOUT_CONFIRMED = "dropout_confirmed", "Abandon confirmé"
    CLOSED_NO_ACTION = "closed_no_action", "Clôturée sans suite"


S = AlertState
CLOSED_STATES = (S.STABILIZED, S.DROPOUT_CONFIRMED, S.CLOSED_NO_ACTION)
OPEN_STATES = tuple(state for state in S.values if state not in CLOSED_STATES)

# Transitions par `transition/` (REGLES_METIER §7.3). L'abandon confirmé passe par `confirm-dropout/`.
TRANSITIONS = {
    S.WATCH: {S.TO_HANDLE, S.CLOSED_NO_ACTION},
    S.TO_HANDLE: {S.SUPPORT, S.INTERRUPTION_TO_CONFIRM, S.CLOSED_NO_ACTION},
    S.SUPPORT: {S.STABILIZED, S.INTERRUPTION_TO_CONFIRM},
    S.INTERRUPTION_TO_CONFIRM: {S.SUPPORT},
}

# Statut de participation de l'inscription selon l'état de l'alerte (§7.3).
PARTICIPATION_FOR_STATE = {
    S.WATCH: "watch",
    S.TO_HANDLE: "alert",
    S.SUPPORT: "support",
    S.STABILIZED: "stabilized",
    S.INTERRUPTION_TO_CONFIRM: "interruption_to_confirm",
    S.DROPOUT_CONFIRMED: "dropout_confirmed",
    S.CLOSED_NO_ACTION: "normal",
}


class AlertOrigin(models.TextChoices):
    RULE = "rule", "Règle de suivi"
    TRAINER_REPORT = "trainer_report", "Signalement du formateur"
    STAFF = "staff", "Équipe pédagogique"


class RuleLevel(models.TextChoices):
    WATCH = "watch", "À surveiller"
    ALERT = "alert", "Alerte à traiter"


class RuleCode(models.TextChoices):
    """Règles proposées (MODELE_DONNEES §12), inactives tant que la pédagogie ne les a pas validées."""

    CONSECUTIVE_ABSENCES = "consecutive_absences", "Absences consécutives non justifiées"
    ABSENCE_RATE = "absence_rate", "Taux d'absence non justifiée sur une période"
    REPEATED_LATENESS = "repeated_lateness", "Retards répétés"
    MISSING_SUBMISSIONS = "missing_submissions", "Devoirs échus non rendus"
    GRADE_DROP = "grade_drop", "Baisse des résultats entre deux modules"


class ReportedSignal(models.TextChoices):
    """Signaux qu'un formateur ou l'équipe peut cocher (CDC §10.2, écran de signalement du prototype)."""

    REPEATED_ABSENCES = "repeated_absences", "Absences répétées"
    FREQUENT_LATENESS = "frequent_lateness", "Retards fréquents"
    MISSING_WORK = "missing_work", "Travaux non rendus"
    RESULTS_DECLINE = "results_decline", "Résultats en recul"
    PARTICIPATION_DROP = "participation_drop", "Baisse de participation"
    UNANSWERED_HELP = "unanswered_help", "Demandes d'aide non traitées"


class EventKind(models.TextChoices):
    SIGNAL = "signal", "Signal"
    TRAINER_OPINION = "trainer_opinion", "Avis du formateur"
    CONTACT_ATTEMPT = "contact_attempt", "Tentative de contact"
    NOTE = "note", "Observation"
    STATE_CHANGE = "state_change", "Changement d'état"
    OWNER_CHANGE = "owner_change", "Responsable désigné"
    REASON_RECORDED = "reason_recorded", "Motif consigné"


class Opinion(models.TextChoices):
    """DEC-004."""

    CONFIRM = "confirm", "Confirme"
    NUANCE = "nuance", "Nuance"
    CONTEST = "contest", "Conteste"


class ContactResult(models.TextChoices):
    REACHED = "reached", "Apprenant joint"
    NOT_REACHED = "not_reached", "Apprenant non joint"


class ActionType(models.TextChoices):
    """DEC-007 ; le prototype propose soutien, adaptation d'horaire, aménagement de l'échéancier, autre."""

    MEETING = "meeting", "Entretien"
    TUTORING = "tutoring", "Soutien pédagogique"
    SCHEDULE_ADJUSTMENT = "schedule_adjustment", "Adaptation d'horaire"
    PAYMENT_PLAN = "payment_plan", "Aménagement de l'échéancier"
    OTHER = "other", "Autre mesure"


class ActionStatus(models.TextChoices):
    PLANNED = "planned", "Prévue"
    DONE = "done", "Réalisée"
    CANCELLED = "cancelled", "Annulée"


class DropoutReason(models.TextChoices):
    """Motifs proposés par le CDC §10.5 : des catégories de collecte, pas des causes mesurées."""

    FINANCIAL = "financial", "Difficulté financière"
    LACK_OF_TIME = "lack_of_time", "Manque de temps"
    SCHEDULE = "schedule", "Horaires incompatibles"
    UNDERSTANDING = "understanding", "Difficulté de compréhension"
    MOTIVATION = "motivation", "Manque de motivation"
    PERSONAL = "personal", "Problème personnel"
    CONNECTIVITY = "connectivity", "Difficulté de connexion"
    EXPECTATIONS = "expectations", "Attentes non satisfaites"
    PEDAGOGY = "pedagogy", "Difficulté pédagogique"
    INSUFFICIENT_SUPPORT = "insufficient_support", "Accompagnement insuffisant"
    PROJECT_CHANGE = "project_change", "Changement de projet"
    OTHER = "other", "Autre"
    NOT_DISCLOSED = "not_disclosed", "Motif non communiqué"
