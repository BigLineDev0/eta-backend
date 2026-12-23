"""Notifications des événements métier (COM-002, PLN-005) : destinataires, texte et lien.

Chaque fonction est appelée explicitement par le service métier concerné, dans sa transaction.
Règles retenues [à confirmer, REGLES_METIER §11] :

- séances : création, modification d'horaire, de lieu, de modalité ou de formateur, annulation et
  report d'une séance **à venir** → apprenants de la promotion et formateurs concernés. Le motif
  d'une annulation ou d'un report n'est jamais repris (l'apprenant ne le voit pas) ;
- devoir publié → apprenants attendus ; note publiée ou modifiée après publication → l'apprenant ;
- échéance à régler bientôt → l'apprenant (commande `notify_due_installments`, une fois par échéance) ;
- annonce → ses destinataires ;
- alerte qui passe « à traiter » → fonction pédagogie ; alerte ou action confiée → son responsable ;
  demande d'admission confiée → son responsable. L'apprenant n'est jamais notifié d'une alerte ;
- place libérée dans une session complète qui a des demandes en attente → responsables de ces
  demandes ou, à défaut, l'équipe qui convertit ;
- proposition de contenu d'un formateur → l'équipe qui publie le catalogue ; décision → le formateur.
"""

import datetime

from django.utils import formats, timezone, translation

from .choices import NotificationKind as K
from .services import (
    announcement_recipients,
    cohort_students,
    notify,
    staff_holding,
)

# Routes de l'interface (frontend/src/config/routes.js).
LEARNER = {
    "home": "/espace/apprenant",
    "planning": "/espace/apprenant/planning",
    "assignments": "/espace/apprenant/devoirs",
    "results": "/espace/apprenant/resultats",
    "payments": "/espace/apprenant/paiements",
}
TRAINER = {
    "sessions": "/espace/formateur/seances",
    "promotion": "/espace/formateur/promotions/{id}",
    "follow_up": "/espace/formateur/suivi",
    "course": "/espace/formateur/formations/{id}",
}
TEAM = {
    "follow_up": "/espace/equipe/suivi",
    "leads": "/espace/equipe/demandes",
    "course": "/espace/equipe/formations/{id}",
}

# Champs d'une séance dont la modification est annoncée (le titre ou la description seuls ne le sont pas).
NOTIFIED_SEANCE_FIELDS = ("starts_at", "ends_at", "room_id", "delivery_mode", "online_url", "trainer_id")


def _fmt(value, pattern):
    with translation.override("fr"):
        return formats.date_format(value, pattern)


def day_label(moment) -> str:
    """« mardi 12 janvier »."""
    if isinstance(moment, datetime.datetime):
        moment = timezone.localtime(moment)
    return _fmt(moment, "l j F")


def time_label(moment) -> str:
    """« 9 h 00 »."""
    local = timezone.localtime(moment)
    return f"{local.hour}\u00a0h\u00a0{local.minute:02d}"


def cohort_label(cohort) -> str:
    return (cohort.short_name or cohort.name) if cohort is not None else ""


def enrollment_label(enrollment) -> str:
    """Promotion, ou session si l'apprenant n'est pas encore affecté à une promotion."""
    return cohort_label(enrollment.cohort) if enrollment.cohort_id else enrollment.session.label


def amount_label(amount) -> str:
    return f"{int(amount):,}".replace(",", " ") + " FCFA"


# --- Séances ---


def _seance_detail(seance) -> str:
    subject = seance.title or (seance.module.title if seance.module_id else "Séance")
    place = f", salle {seance.room.name}" if seance.room_id else ""
    if seance.delivery_mode == "en-ligne":
        place = ", en ligne"
    return (
        f"{cohort_label(seance.cohort)} · {subject} · {time_label(seance.starts_at)} – "
        f"{time_label(seance.ends_at)}{place}"
    )


def _notify_seance(seance, *, kind, title, body, actor, trainers=()):
    if seance.starts_at <= timezone.now():
        return 0
    trainer_users = [t.user for t in (seance.trainer, *trainers) if t is not None]
    count = notify(
        cohort_students(seance.cohort),
        kind=kind,
        title=title,
        body=body,
        link=LEARNER["planning"],
        target=seance,
        actor=actor,
    )
    return count + notify(
        trainer_users, kind=kind, title=title, body=body, link=TRAINER["sessions"], target=seance, actor=actor
    )


def seance_scheduled(seance, *, actor):
    return _notify_seance(
        seance,
        kind=K.SEANCE_SCHEDULED,
        title=f"Nouvelle séance le {day_label(seance.starts_at)}",
        body=_seance_detail(seance),
        actor=actor,
    )


def seances_generated(cohort, seances, *, actor):
    """Génération d'un planning : une seule notification par destinataire, pas une par séance."""
    upcoming = sorted((s for s in seances if s.starts_at > timezone.now()), key=lambda s: s.starts_at)
    if not upcoming:
        return 0
    count = len(upcoming)
    title = f"Planning publié : {count} séance{'s' if count > 1 else ''}"
    first, last = day_label(upcoming[0].starts_at), day_label(upcoming[-1].starts_at)
    body = f"{cohort_label(cohort)} · du {first} au {last}."
    common = {"kind": K.SEANCE_SCHEDULED, "title": title, "body": body, "target": cohort, "actor": actor}
    trainers = {s.trainer.user for s in upcoming if s.trainer_id}
    return notify(cohort_students(cohort), link=LEARNER["planning"], **common) + notify(
        trainers, link=TRAINER["sessions"], **common
    )


def seance_changed(seance, *, before, actor):
    """`before` : valeurs de `NOTIFIED_SEANCE_FIELDS` avant la modification."""
    if all(before[field] == getattr(seance, field) for field in NOTIFIED_SEANCE_FIELDS):
        return 0
    former_trainer = before.get("trainer")
    extra = (former_trainer,) if former_trainer is not None and former_trainer != seance.trainer else ()
    return _notify_seance(
        seance,
        kind=K.SEANCE_CHANGED,
        title=f"Séance modifiée : {day_label(seance.starts_at)}",
        body=_seance_detail(seance),
        actor=actor,
        trainers=extra,
    )


def seance_cancelled(seance, *, actor):
    return _notify_seance(
        seance,
        kind=K.SEANCE_CANCELLED,
        title=f"Séance annulée : {day_label(seance.starts_at)}",
        body=f"{_seance_detail(seance)}. Cette séance n'aura pas lieu.",
        actor=actor,
    )


def seance_postponed(seance, replacement, *, actor):
    return _notify_seance(
        seance,
        kind=K.SEANCE_POSTPONED,
        title=f"Séance reportée au {day_label(replacement.starts_at)}",
        body=f"Prévue le {day_label(seance.starts_at)}, elle a lieu le {day_label(replacement.starts_at)} : "
        f"{_seance_detail(replacement)}.",
        actor=actor,
    )


# --- Devoirs et notes ---


def assignment_published(assignment, *, actor):
    due = (
        f"À rendre avant le {day_label(assignment.due_at)} à {time_label(assignment.due_at)}."
        if (assignment.due_at)
        else ""
    )
    return notify(
        cohort_students(assignment.cohort),
        kind=K.ASSIGNMENT_PUBLISHED,
        title=f"Nouveau devoir : {assignment.title}",
        body=f"{cohort_label(assignment.cohort)}. {due}".strip(),
        link=LEARNER["assignments"],
        target=assignment,
        actor=actor,
    )


def grade_published(grade, *, actor, changed=False):
    submission = grade.submission
    student = submission.enrollment.student.user
    title = submission.assignment.title
    return notify(
        [student],
        kind=K.GRADE_CHANGED if changed else K.GRADE_PUBLISHED,
        title=f"Note modifiée : {title}" if changed else f"Note disponible : {title}",
        body="Votre note a été corrigée par l'équipe pédagogique."
        if changed
        else "Votre note et le commentaire de correction sont disponibles.",
        link=LEARNER["results"],
        target=grade,
        actor=actor,
    )


# --- Échéances ---


def installment_due(installment, *, remaining):
    return notify(
        [installment.enrollment.student.user],
        kind=K.INSTALLMENT_DUE,
        title=f"Échéance du {day_label(installment.due_date)}",
        body=f"{installment.label} : {amount_label(remaining)} à régler.",
        link=LEARNER["payments"],
        target=installment,
    )


# --- Annonces ---


def announcement_published(announcement):
    body = announcement.body if len(announcement.body) <= 280 else announcement.body[:279].rstrip() + "…"
    recipients = announcement_recipients(announcement)
    students = [user for user in recipients if user.kind == "student"]
    trainers = [user for user in recipients if user.kind == "trainer"]
    common = {
        "kind": K.ANNOUNCEMENT,
        "title": announcement.title,
        "body": body,
        "target": announcement,
        "actor": announcement.author,
    }
    cohort_id = announcement.cohort_id
    trainer_link = TRAINER["promotion"].format(id=cohort_id) if cohort_id else TRAINER["sessions"]
    return notify(students, link=LEARNER["home"], **common) + notify(trainers, link=trainer_link, **common)


# --- Suivi et admissions ---


def _student_name(enrollment):
    return enrollment.student.user.get_full_name()


def alert_to_handle(alert, *, actor):
    enrollment = alert.enrollment
    return notify(
        staff_holding("alert.act"),
        kind=K.ALERT_TO_HANDLE,
        title=f"Alerte à traiter : {_student_name(enrollment)}",
        body=f"{enrollment_label(enrollment)} · {alert.get_origin_display()}",
        link=TEAM["follow_up"],
        target=alert,
        actor=actor,
    )


def _follow_up_link(user):
    return TRAINER["follow_up"] if user.kind == "trainer" else TEAM["follow_up"]


def alert_assigned(alert, *, actor):
    owner = alert.owner
    return notify(
        [owner],
        kind=K.ALERT_ASSIGNED,
        title=f"Suivi confié : {_student_name(alert.enrollment)}",
        body=f"Vous êtes responsable de cette alerte ({alert.get_state_display().lower()}).",
        link=_follow_up_link(owner),
        target=alert,
        actor=actor,
    )


def action_assigned(action, *, actor):
    owner = action.owner
    due = f" Échéance : {day_label(action.due_date)}." if action.due_date else ""
    return notify(
        [owner],
        kind=K.ACTION_ASSIGNED,
        title=f"Action confiée : {_student_name(action.alert.enrollment)}",
        body=f"{action.get_action_type_display()}.{due}",
        link=_follow_up_link(owner),
        target=action,
        actor=actor,
    )


def lead_assigned(lead, *, actor):
    course = f" · {lead.course.title}" if lead.course_id else ""
    return notify(
        [lead.owner],
        kind=K.LEAD_ASSIGNED,
        title=f"Demande confiée : {lead.full_name}",
        body=f"{lead.reference}{course}",
        link=f"{TEAM['leads']}?demande={lead.pk}",
        target=lead,
        actor=actor,
    )


def seat_available(session, *, waiting, actor):
    """ADM-010 : une place se libère dans une session complète. Aucune demande n'est acceptée d'office."""
    owners = [lead.owner for lead in waiting if lead.owner_id]
    count = len(waiting)
    return notify(
        owners or staff_holding("lead.convert"),
        kind=K.SEAT_AVAILABLE,
        title=f"Place libérée : {session.course.title}",
        body=f"{session.label} · {count} demande{'s' if count > 1 else ''} en attente.",
        link=TEAM["leads"],
        target=session,
        actor=actor,
    )


# --- Catalogue ---


def course_proposal_submitted(proposal):
    course = proposal.course
    return notify(
        staff_holding("catalog.publish"),
        kind=K.COURSE_PROPOSAL,
        title=f"Proposition de contenu : {course.title}",
        body=f"{proposal.author.get_full_name()} propose des modifications à relire.",
        link=TEAM["course"].format(id=course.pk),
        target=proposal,
        actor=proposal.author,
    )


def course_proposal_reviewed(proposal, *, actor):
    accepted = proposal.status == "accepted"
    return notify(
        [proposal.author],
        kind=K.PROPOSAL_REVIEWED,
        title=f"Proposition {'acceptée' if accepted else 'refusée'} : {proposal.course.title}",
        body=proposal.review_note[:280],
        link=TRAINER["course"].format(id=proposal.course_id),
        target=proposal,
        actor=actor,
    )
