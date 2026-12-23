"""Messagerie apprenant–formateur (COM-006, décision du 23/12/2026).

Règles :
- un apprenant écrit aux formateurs de ses sessions, un formateur aux apprenants de ses sessions
  (inscription confirmée ou suspendue, affectation en cours ou à venir, comptes actifs) ;
- texte seul, 2 000 caractères au plus ; un message n'est ni modifié ni supprimé ;
- une conversation n'est lue que par ses deux participants. La pédagogie (`message.moderate`) n'y
  accède qu'après un signalement, et chaque consultation est journalisée ;
- chaque message notifie le destinataire, sans reprendre le texte (la copie e-mail n'expose rien) ;
- quand la relation prend fin (formateur désaffecté, inscription close), le fil reste lisible mais
  on ne peut plus y écrire.
"""

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import CharField, Count, F, IntegerField, OuterRef, Q, Subquery, Value
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.cohorts.models import CohortTrainer
from apps.students.models import Enrollment
from common.audit import record_audit
from common.exceptions import Conflict

from .choices import FOLLOWING_ENROLLMENT_STATUSES
from .choices import NotificationKind as K
from .models import Conversation, Message
from .services import notify, staff_holding

User = get_user_model()

MAX_MESSAGE_LENGTH = 2000
LINKS = {"student": "/espace/apprenant/messages", "trainer": "/espace/formateur/messages"}
TEAM_LINK = "/espace/equipe/messages-signales"


# --- Relations autorisées ---


def _active_enrollments():
    return Enrollment.objects.filter(status__in=FOLLOWING_ENROLLMENT_STATUSES, student__user__is_active=True)


def _active_assignments():
    return CohortTrainer.objects.active().filter(trainer__user__is_active=True)


def contacts_of(user) -> list[dict]:
    """Personnes à qui l'utilisateur peut écrire, par session : `{cohort, person}`."""
    if user.kind == "student":
        cohorts = _active_enrollments().filter(student__user=user).values("cohort")
        rows = _active_assignments().filter(cohort__in=cohorts).select_related("cohort", "trainer__user")
        pairs = [(row.cohort, row.trainer.user) for row in rows]
    elif user.kind == "trainer":
        cohorts = _active_assignments().filter(trainer__user=user).values("cohort")
        rows = _active_enrollments().filter(cohort__in=cohorts).select_related("cohort", "student__user")
        pairs = [(row.cohort, row.student.user) for row in rows]
    else:
        return []
    seen, contacts = set(), []
    for cohort, person in pairs:
        if (cohort.pk, person.pk) not in seen and person.pk != user.pk:
            seen.add((cohort.pk, person.pk))
            contacts.append({"cohort": cohort, "person": person})
    contacts.sort(key=lambda row: (row["cohort"].name, row["person"].last_name, row["person"].first_name))
    return contacts


def is_open(conversation) -> bool:
    """On écrit tant que l'apprenant suit la session et que le formateur y est affecté."""
    return (
        _active_enrollments()
        .filter(cohort=conversation.cohort_id, student__user=conversation.student_id)
        .exists()
        and _active_assignments()
        .filter(cohort=conversation.cohort_id, trainer__user=conversation.trainer_id)
        .exists()
    )


# --- Lecture ---


def conversations_of(user):
    """Conversations de l'utilisateur, avec le nombre de messages qu'il n'a pas lus."""
    unread = Count("messages", filter=Q(messages__read_at__isnull=True) & ~Q(messages__author=user))
    last = (
        Message.objects.filter(conversation=OuterRef("pk")).order_by("-created_at", "-pk").values("body")[:1]
    )
    return (
        Conversation.objects.filter(Q(student=user) | Q(trainer=user))
        .select_related("cohort", "student", "trainer")
        .annotate(unread=unread, last_body=Subquery(last))
        # Ordre explicite : le comptage regroupe et fait perdre l'ordre du modèle.
        .order_by(F("last_message_at").desc(nulls_last=True), "-pk")
    )


def reported_conversations():
    return (
        Conversation.objects.filter(reported_at__isnull=False)
        .select_related("cohort", "student", "trainer", "reported_by", "resolved_by")
        .annotate(
            unread=Value(0, output_field=IntegerField()), last_body=Value(None, output_field=CharField())
        )
        .order_by("resolved_at", "-reported_at")
    )


def readable_by(user, conversation) -> str | None:
    """`participant`, `moderator` (conversation signalée, pédagogie) ou None."""
    if user.pk in (conversation.student_id, conversation.trainer_id):
        return "participant"
    if (
        user.kind == "staff"
        and conversation.reported_at is not None
        and user.has_capability("message.moderate")
    ):
        return "moderator"
    return None


def mark_read(*, user, conversation) -> int:
    return (
        conversation.messages.filter(read_at__isnull=True).exclude(author=user).update(read_at=timezone.now())
    )


def log_moderator_view(*, user, conversation, request=None):
    record_audit(actor=user, action="conversation.moderate_view", target=conversation, request=request)


# --- Écriture ---


def start_conversation(*, user, cohort, person):
    """Ouvre (ou retrouve) le fil avec une personne de ses contacts. Hors contacts : erreur de champ."""
    allowed = any(
        row["cohort"].pk == cohort.pk and row["person"].pk == person.pk for row in contacts_of(user)
    )
    if not allowed:
        raise ValidationError({"person": ["Vous ne pouvez pas écrire à cette personne pour cette session."]})
    student, trainer = (user, person) if user.kind == "student" else (person, user)
    conversation, created = Conversation.objects.get_or_create(
        cohort=cohort, student=student, trainer=trainer
    )
    return conversation, created


@transaction.atomic
def send_message(*, user, conversation, body):
    body = body.strip()
    if not body:
        raise ValidationError({"body": ["Écrivez un message."]})
    if len(body) > MAX_MESSAGE_LENGTH:
        raise ValidationError({"body": [f"{MAX_MESSAGE_LENGTH} caractères au plus."]})
    if user.pk not in (conversation.student_id, conversation.trainer_id):
        raise ValidationError({"conversation": ["Conversation inconnue."]})
    if not is_open(conversation):
        raise Conflict(
            "Cette conversation est close : l'inscription ou l'affectation a pris fin.",
            code="conversation_closed",
        )
    message = Message.objects.create(conversation=conversation, author=user, body=body)
    Conversation.objects.filter(pk=conversation.pk).update(last_message_at=message.created_at)
    recipient = conversation.other(user)
    notify(
        [recipient],
        kind=K.MESSAGE_RECEIVED,
        title=f"Nouveau message de {user.get_full_name()}",
        body="Ouvrez la messagerie de la plateforme pour le lire et répondre.",
        link=f"{LINKS.get(recipient.kind, '')}?conversation={conversation.pk}",
        target=conversation,
        actor=user,
    )
    return message


@transaction.atomic
def report_conversation(*, user, conversation, reason, request=None):
    """Un participant signale le fil à la pédagogie, qui peut alors le lire. Motif obligatoire."""
    reason = reason.strip()
    if not reason:
        raise ValidationError({"reason": ["Indiquez le motif du signalement."]})
    if conversation.reported_at and not conversation.resolved_at:
        raise Conflict("Cette conversation est déjà signalée.", code="already_reported")
    conversation.reported_at = timezone.now()
    conversation.reported_by = user
    conversation.report_reason = reason[:1000]
    conversation.resolved_at = conversation.resolved_by = None
    conversation.save(
        update_fields=["reported_at", "reported_by", "report_reason", "resolved_at", "resolved_by"]
    )
    record_audit(
        actor=user,
        action="conversation.report",
        target=conversation,
        after={"reason": conversation.report_reason},
        request=request,
    )
    notify(
        staff_holding("message.moderate"),
        kind=K.MESSAGE_REPORTED,
        title="Conversation signalée",
        body=f"{conversation.student.get_full_name()} ↔ {conversation.trainer.get_full_name()}.",
        link=f"{TEAM_LINK}?conversation={conversation.pk}",
        target=conversation,
        actor=user,
    )
    return conversation


def resolve_report(*, user, conversation, note="", request=None):
    if conversation.reported_at is None or conversation.resolved_at is not None:
        raise Conflict("Aucun signalement en cours sur cette conversation.", code="not_reported")
    conversation.resolved_at = timezone.now()
    conversation.resolved_by = user
    conversation.save(update_fields=["resolved_at", "resolved_by"])
    record_audit(
        actor=user,
        action="conversation.resolve",
        target=conversation,
        after={"note": note.strip()[:1000]},
        request=request,
    )
    return conversation
