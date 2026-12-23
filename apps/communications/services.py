"""Annonces et notifications (COM-001 à COM-003).

Les autres modules créent leurs notifications par un appel explicite (`events.py`, qui appelle
`notify`), dans la même transaction que l'opération : sans signal implicite, pour rester traçables.
L'auteur d'une opération n'est jamais notifié de sa propre action.
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.accounts.rights import CAPABILITIES
from apps.cohorts.choices import CohortStatus
from apps.cohorts.models import CohortTrainer
from common.audit import record_audit
from common.choices import EmailKind
from common.exceptions import Conflict
from common.mail import after_commit, frontend_link, send_batch
from common.models import AcademySettings

from .choices import FOLLOWING_ENROLLMENT_STATUSES, AnnouncementStatus, Audience
from .models import Announcement, Notification

User = get_user_model()


# --- Destinataires ---


def cohort_students(cohort):
    """Apprenants dont l'inscription dans la promotion est confirmée ou suspendue."""
    return User.objects.filter(
        is_active=True,
        student_profile__enrollments__cohort=cohort,
        student_profile__enrollments__status__in=FOLLOWING_ENROLLMENT_STATUSES,
    ).distinct()


def cohort_trainers(cohort):
    """Formateurs affectés à la promotion (affectation en cours ou à venir)."""
    return User.objects.filter(
        is_active=True, trainer_profile__assignments__in=CohortTrainer.objects.active().filter(cohort=cohort)
    ).distinct()


def all_students():
    """Apprenants qui suivent une formation (inscription confirmée ou suspendue)."""
    return User.objects.filter(
        is_active=True, student_profile__enrollments__status__in=FOLLOWING_ENROLLMENT_STATUSES
    ).distinct()


def all_trainers():
    return User.objects.filter(is_active=True, kind="trainer")


def staff_holding(capability):
    """Membres actifs de l'équipe qui détiennent la capacité (matrice des droits)."""
    return User.objects.filter(
        is_active=True, kind="staff", groups__name__in=CAPABILITIES[capability]
    ).distinct()


# --- Notifications ---


def notify(recipients, *, kind, title, body="", link="", target=None, actor=None) -> int:
    """Crée une notification par destinataire distinct (l'auteur de l'action exclu). Renvoie le nombre."""
    seen, rows = set(), []
    actor_id = getattr(actor, "pk", None)
    for user in recipients:
        if user is None or user.pk in seen or user.pk == actor_id or not user.is_active:
            continue
        seen.add(user.pk)
        rows.append(
            Notification(
                recipient=user,
                kind=kind,
                title=title[:160],
                body=body,
                link=link,
                target_type=type(target).__name__.lower() if target is not None else "",
                target_id=getattr(target, "pk", None),
            )
        )
    Notification.objects.bulk_create(rows)
    _email_copies(rows)
    return len(rows)


def _email_copies(rows):
    """Copie par e-mail des notifications dont l'administration a activé l'envoi (COM-005)."""
    if not rows or rows[0].kind not in AcademySettings.load().email_notification_kinds:
        return
    messages = [
        {
            "subject": f"{row.title} — ELITE TECH ACADEMY",
            "template": "emails/communications/notification",
            "to": row.recipient.email,
            "context": {
                "user": row.recipient,
                "title": row.title,
                "body": row.body,
                "link": frontend_link(row.link) if row.link else "",
            },
            "target": row.recipient,
        }
        for row in rows
        if row.recipient.email
    ]
    if messages:
        after_commit(lambda: send_batch(messages, kind=EmailKind.NOTIFICATION), background=True)


def mark_read(*, notification):
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=["read_at"])
    return notification


def mark_all_read(*, user) -> int:
    return Notification.objects.filter(recipient=user, read_at__isnull=True).update(read_at=timezone.now())


# --- Annonces ---


def announcement_recipients(announcement):
    """Destinataires selon la promotion (ou toute l'académie) et le public choisi."""
    students = announcement.audience in (Audience.STUDENTS, Audience.ALL)
    trainers = announcement.audience in (Audience.TRAINERS, Audience.ALL)
    cohort = announcement.cohort
    groups = []
    if students:
        groups.append(cohort_students(cohort) if cohort else all_students())
    if trainers:
        groups.append(cohort_trainers(cohort) if cohort else all_trainers())
    return [user for group in groups for user in group]


def _clean_announcement(*, cohort, title, body):
    title, body = (title or "").strip(), (body or "").strip()
    errors = {}
    if not title:
        errors["title"] = "Le titre est obligatoire."
    if not body:
        errors["body"] = "Le message est obligatoire."
    if cohort is not None and cohort.status != CohortStatus.ACTIVE:
        errors["cohort"] = "Cette session est clôturée : elle ne reçoit plus d'annonces."
    if errors:
        raise ValidationError(errors)
    return title, body


def _publish(announcement):
    from . import events

    announcement.status = AnnouncementStatus.PUBLISHED
    announcement.published_at = timezone.now()
    announcement.save(update_fields=["status", "published_at", "updated_at"])
    events.announcement_published(announcement)
    return announcement


@transaction.atomic
def create_announcement(*, actor, cohort, title, body, audience, publish=True):
    """Crée un brouillon, ou publie aussitôt (`publish`) et notifie les destinataires.
    Les droits de l'auteur sur la promotion sont vérifiés par la vue."""
    title, body = _clean_announcement(cohort=cohort, title=title, body=body)
    announcement = Announcement.objects.create(
        cohort=cohort, title=title, body=body, audience=audience, author=actor
    )
    return _publish(announcement) if publish else announcement


def publish_announcement(*, actor, cohort, title, body, audience):
    return create_announcement(actor=actor, cohort=cohort, title=title, body=body, audience=audience)


def _require_author(actor, announcement):
    if announcement.author_id != actor.pk:
        raise PermissionDenied("Seul l'auteur d'une annonce peut la modifier.")


@transaction.atomic
def update_announcement(*, actor, announcement, data, request=None):
    """Brouillon : tout se modifie. Annonce publiée : titre et message seulement (les destinataires ont
    déjà été notifiés) ; la modification est datée, visible des lecteurs et inscrite au journal."""
    announcement = Announcement.objects.select_for_update().get(pk=announcement.pk)
    _require_author(actor, announcement)
    published = announcement.status == AnnouncementStatus.PUBLISHED
    if published and ({"cohort", "audience"} & set(data)):
        changed = [
            key for key in ("cohort", "audience") if key in data and data[key] != getattr(announcement, key)
        ]
        if changed:
            raise ValidationError({changed[0]: "Les destinataires d'une annonce publiée ne changent plus."})
    cohort = data.get("cohort", announcement.cohort) if not published else announcement.cohort
    title, body = _clean_announcement(
        cohort=cohort, title=data.get("title", announcement.title), body=data.get("body", announcement.body)
    )
    before = {"title": announcement.title, "body": announcement.body}
    announcement.title, announcement.body = title, body
    if not published:
        announcement.cohort = cohort
        announcement.audience = data.get("audience", announcement.audience)
    elif before != {"title": title, "body": body}:
        announcement.edited_at = timezone.now()
        record_audit(
            actor=actor,
            action="announcement.edit",
            target=announcement,
            before=before,
            after={"title": title, "body": body},
            request=request,
        )
    announcement.save()
    return announcement


@transaction.atomic
def publish_draft(*, actor, announcement):
    announcement = Announcement.objects.select_for_update().get(pk=announcement.pk)
    _require_author(actor, announcement)
    if announcement.status != AnnouncementStatus.DRAFT:
        raise Conflict("Cette annonce est déjà publiée.", code="already_published")
    _clean_announcement(cohort=announcement.cohort, title=announcement.title, body=announcement.body)
    return _publish(announcement)


@transaction.atomic
def delete_draft(*, actor, announcement):
    """Un brouillon n'a été lu par personne : il peut être supprimé par son auteur."""
    _require_author(actor, announcement)
    if announcement.status != AnnouncementStatus.DRAFT:
        raise Conflict(
            "Une annonce publiée ne se supprime pas : modifiez-la si besoin.", code="already_published"
        )
    announcement.delete()
