"""Demandes et admissions (REGLES_METIER §2).

Toute écriture passe par ces fonctions : elles appliquent les transitions autorisées (409 sinon),
écrivent l'historique des échanges (`LeadActivity`) et, pour les opérations sensibles (décision,
annulation), le journal d'audit, dans la même transaction.
"""

import datetime

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts import services as accounts
from apps.accounts.emails import send_invitation
from apps.accounts.models import User
from apps.communications import events
from apps.students import emails as student_emails
from apps.students import services as students
from common.audit import record_audit
from common.exceptions import Conflict
from common.mail import after_commit
from common.sequences import next_reference
from common.transitions import require_status

from . import emails
from .choices import (
    CANCELLABLE,
    CLOSED_STATUSES,
    DECISION_FROM,
    DECISIONS,
    DECISIONS_REQUIRING_COMMENT,
    ENROLLABLE_FROM,
    FOLLOW_UP_TRANSITIONS,
    MANUAL_ACTIVITY_KINDS,
    ActivityKind,
    ContactStatus,
    LeadSource,
    LeadStatus,
)
from .models import ContactMessage, Lead, LeadActivity, phone_key

S = LeadStatus

LEAD_FIELDS = (
    "origin_channel", "first_name", "last_name", "email", "phone", "course", "preferred_session",
    "preferred_mode", "situation", "level", "message", "owner", "next_follow_up_at",
)  # fmt: skip
CONTACT_FIELDS = ("full_name", "email", "phone", "subject", "message")


def _save(obj):
    obj.full_clean()
    obj.save()
    return obj


def current_consent():
    """Le consentement est horodaté par le serveur, avec la version du texte en vigueur."""
    return timezone.now(), settings.CONSENT_TEXT_VERSION


def _log(lead, *, actor, kind, text="", from_status="", to_status=""):
    return LeadActivity.objects.create(
        lead=lead,
        kind=kind,
        text=text,
        occurred_at=timezone.now(),
        author=actor if getattr(actor, "is_authenticated", False) else None,
        from_status=from_status,
        to_status=to_status,
    )


def find_possible_duplicate(lead):
    """Plus ancienne demande ayant le même e-mail ou le même numéro (ADM-004). Aucune fusion."""
    match = Q()
    if lead.email:
        match |= Q(email=lead.email.strip().lower())
    key = phone_key(lead.phone)
    if len(key) >= 8:
        match |= Q(phone_key=key)
    if not match:
        return None
    return Lead.objects.filter(match).exclude(pk=lead.pk).order_by("created_at", "pk").first()


def can_own_leads(user):
    """Peut suivre une demande : membre actif de l'équipe qui traite les demandes (`lead.update`).
    Les comptes techniques (superutilisateurs Django) n'en font pas partie."""
    return (
        user.is_active
        and user.kind == "staff"
        and not user.is_superuser
        and user.has_capability("lead.update")
    )


def lead_owner_candidates():
    """Personnes à qui une demande peut être attribuée (ADM-003), par nom."""
    staff = User.objects.filter(kind="staff", is_active=True, is_superuser=False).prefetch_related("groups")
    return [user for user in staff.order_by("last_name", "first_name", "pk") if can_own_leads(user)]


def validate_owner(owner):
    if owner is None:
        return
    if not can_own_leads(owner):
        raise ValidationError(
            {"owner": "Le responsable doit être un membre actif de l'équipe chargé du suivi des demandes."}
        )


def validate_course_choices(*, course, preferred_session, preferred_mode):
    """La session et la modalité souhaitées doivent correspondre à la formation visée."""
    errors = {}
    if preferred_session is not None:
        if course is None:
            errors["preferred_session"] = "Choisissez d'abord la formation."
        elif preferred_session.course_id != course.pk:
            errors["preferred_session"] = "Cette session ne correspond pas à la formation choisie."
    if preferred_mode and course is not None and preferred_mode not in course.delivery_modes:
        errors["preferred_mode"] = "Cette modalité n'est pas proposée pour la formation choisie."
    if errors:
        raise ValidationError(errors)


def _create_lead(*, actor, data, source, consent=None):
    author = actor if getattr(actor, "is_authenticated", False) else None
    lead = Lead(source=source, status=S.NEW, created_by=author)
    for field in LEAD_FIELDS:
        if field in data:
            setattr(lead, field, data[field])
    validate_owner(lead.owner)
    validate_course_choices(
        course=lead.course, preferred_session=lead.preferred_session, preferred_mode=lead.preferred_mode
    )
    if consent is not None:
        lead.consent_at, lead.consent_version = consent
    lead.reference = next_reference("DEM", "lead")
    lead.full_clean()
    lead.possible_duplicate_of = find_possible_duplicate(lead)
    lead.save()
    if lead.owner_id:
        _log(
            lead,
            actor=actor,
            kind=ActivityKind.ASSIGNMENT,
            text=f"Responsable : {lead.owner.get_full_name()}",
        )
        events.lead_assigned(lead, actor=actor)
    return lead


# --- Formulaires publics ---


def submit_application(*, data):
    """Préinscription du site : arrive en `new`, consentement horodaté (REGLES_METIER §2.2).

    L'accusé de réception part une fois la demande enregistrée ; son résultat (`acknowledgment`) est
    renvoyé au formulaire pour qu'il n'annonce pas un e-mail qui n'est pas parti.
    """
    with transaction.atomic():
        lead = _create_lead(
            actor=None, data=data, source=LeadSource.PRE_REGISTRATION_FORM, consent=current_consent()
        )
    lead.acknowledgment = emails.send_lead_received(lead)
    return lead


@transaction.atomic
def submit_contact_message(*, data):
    message = ContactMessage(**{field: data[field] for field in CONTACT_FIELDS if field in data})
    message.consent_at, message.consent_version = current_consent()
    return _save(message)


# --- Messages de contact ---


@transaction.atomic
def handle_contact_message(*, actor, message):
    require_status(message, {ContactStatus.NEW}, action="marquer comme traité")
    message.status = ContactStatus.HANDLED
    message.handled_by, message.handled_at = actor, timezone.now()
    return _save(message)


@transaction.atomic
def contact_message_to_lead(*, actor, message, data):
    """Crée une demande à partir d'un message (consentement repris du message)."""
    require_status(message, {ContactStatus.NEW, ContactStatus.HANDLED}, action="créer une demande")
    names = message.full_name.split()
    values = {
        "first_name": names[0] if names else message.full_name,
        "last_name": " ".join(names[1:]),
        "email": message.email,
        "phone": message.phone,
        "message": message.message,
        **data,
    }
    consent = (message.consent_at, message.consent_version)
    lead = _create_lead(actor=actor, data=values, source=LeadSource.CONTACT_FORM, consent=consent)
    message.status, message.lead = ContactStatus.CONVERTED, lead
    if message.handled_at is None:
        message.handled_by, message.handled_at = actor, timezone.now()
    _save(message)
    return lead


# --- Demandes ---


@transaction.atomic
def create_lead(*, actor, data):
    """Saisie manuelle par l'équipe (appel, visite) : pas de consentement en ligne à enregistrer."""
    return _create_lead(actor=actor, data=data, source=LeadSource.MANUAL)


@transaction.atomic
def update_lead(*, actor, lead, data):
    if lead.status in CLOSED_STATUSES:
        raise Conflict(
            f"Demande « {lead.get_status_display()} » : ses informations ne sont plus modifiables.",
            code="invalid_transition",
        )
    changed = [f for f in LEAD_FIELDS if f in data and getattr(lead, f) != data[f]]
    if not changed:
        return lead
    previous_owner = lead.owner
    for field in changed:
        setattr(lead, field, data[field])
    if "owner" in changed:
        validate_owner(lead.owner)
    validate_course_choices(
        course=lead.course, preferred_session=lead.preferred_session, preferred_mode=lead.preferred_mode
    )
    lead.full_clean()
    if lead.possible_duplicate_of_id is None and {"email", "phone"} & set(changed):
        lead.possible_duplicate_of = find_possible_duplicate(lead)
    lead.save()
    if "owner" in changed:
        text = f"Responsable : {lead.owner.get_full_name()}" if lead.owner else "Responsable retiré"
        if previous_owner is not None and lead.owner is not None:
            text = f"Responsable : {previous_owner.get_full_name()} → {lead.owner.get_full_name()}"
        _log(lead, actor=actor, kind=ActivityKind.ASSIGNMENT, text=text)
        if lead.owner is not None:
            events.lead_assigned(lead, actor=actor)
    return lead


def _set_status(lead, *, actor, to_status, text=""):
    from_status = lead.status
    lead.status = to_status
    lead.save()
    _log(
        lead,
        actor=actor,
        kind=ActivityKind.STATUS_CHANGE,
        text=text,
        from_status=from_status,
        to_status=to_status,
    )


def _refuse_transition(lead, target):
    raise Conflict(
        f"Passage de « {lead.get_status_display()} » à « {S(target).label} » non autorisé.",
        code="invalid_transition",
    )


@transaction.atomic
def change_status(*, actor, lead, status, comment=""):
    """Suivi courant (à contacter, en échange, préinscrite), retours en arrière compris."""
    if status not in FOLLOW_UP_TRANSITIONS.get(lead.status, ()):
        _refuse_transition(lead, status)
    if lead.status == S.WAITING:
        # Retour à l'étude : la décision « en attente » reste dans l'historique et le journal.
        lead.decision_comment, lead.decided_by, lead.decided_at = "", None, None
    _set_status(lead, actor=actor, to_status=status, text=comment.strip())
    return lead


@transaction.atomic
def decide(*, actor, lead, decision, comment="", notify=True):
    """Décision d'admission explicite (ADM-006) ; une préinscription n'est jamais acceptée d'office.

    `notify=False` : « Accepter et inscrire » prévient le candidat par l'e-mail de confirmation.
    """
    if decision not in DECISIONS:
        raise ValidationError({"decision": "Décision attendue : acceptée, en attente ou refusée."})
    if decision not in DECISION_FROM.get(lead.status, ()):
        _refuse_transition(lead, decision)
    comment = comment.strip()
    if decision in DECISIONS_REQUIRING_COMMENT and not comment:
        raise ValidationError({"comment": "Commentaire obligatoire pour un refus ou une mise en attente."})
    before = {"status": lead.status}
    lead.decision_comment, lead.decided_by, lead.decided_at = comment, actor, timezone.now()
    _set_status(lead, actor=actor, to_status=decision, text=comment)
    record_audit(
        actor=actor,
        action="lead.decision",
        target=lead,
        before=before,
        after={"status": decision},
        reason=comment,
    )
    if notify:
        after_commit(lambda: emails.send_decision(lead))
    return lead


@transaction.atomic
def cancel(*, actor, lead, reason):
    reason = (reason or "").strip()
    if lead.status not in CANCELLABLE:
        _refuse_transition(lead, S.CANCELLED)
    if not reason:
        raise ValidationError({"reason": "Motif obligatoire pour annuler une demande."})
    before = {"status": lead.status}
    lead.cancel_reason = reason
    _set_status(lead, actor=actor, to_status=S.CANCELLED, text=reason)
    record_audit(
        actor=actor,
        action="lead.cancel",
        target=lead,
        before=before,
        after={"status": S.CANCELLED},
        reason=reason,
    )
    return lead


@transaction.atomic
def add_activity(*, actor, lead, kind, occurred_at=None, outcome="", text=""):
    """Échange avec le prospect (appel, message, rendez-vous, note) : ADM-003."""
    if kind not in MANUAL_ACTIVITY_KINDS:
        raise ValidationError({"kind": "Ce type d'activité est réservé au système."})
    occurred_at = occurred_at or timezone.now()
    if occurred_at > timezone.now() + datetime.timedelta(minutes=5):
        raise ValidationError(
            {"occurred_at": "Un échange futur se planifie avec la prochaine relance, pas dans l'historique."}
        )
    if not (outcome.strip() or text.strip()):
        raise ValidationError({"text": "Indiquez le résultat ou un compte rendu de l'échange."})
    return LeadActivity.objects.create(
        lead=lead,
        kind=kind,
        occurred_at=occurred_at,
        outcome=outcome.strip(),
        text=text.strip(),
        author=actor,
    )


# --- Conversion en inscription (REGLES_METIER §2.3) ---


@transaction.atomic
def convert(
    *, actor, lead, session, cohort=None, force_capacity=False, reason="", request=None, announce=True
):
    """Demande acceptée → compte, dossier et inscription `pending`, en une transaction (ADM-007, ADM-008).

    Ne confirme pas l'inscription et ne génère pas l'échéancier : c'est la confirmation (§3.1).
    `announce=False` : pas d'e-mail « inscription enregistrée » (la confirmation suit aussitôt).
    """
    require_status(lead, {S.ACCEPTED}, action="convertir en inscription")
    if not lead.email:
        raise ValidationError(
            {"email": "Une adresse e-mail est nécessaire pour créer le compte de l'apprenant."}
        )
    if lead.course_id and session.course_id != lead.course_id:
        raise ValidationError(
            {"session": "Cette session ne correspond pas à la formation visée par la demande."}
        )

    user = User.objects.filter(email__iexact=lead.email).first()
    created = user is None
    if created:
        user = accounts.create_student_account(
            actor=actor,
            email=lead.email,
            first_name=lead.first_name,
            last_name=lead.last_name,
            phone=lead.phone,
            request=request,
        )
    elif user.kind != "student":
        raise Conflict(
            "Cette adresse e-mail appartient à un compte de l'équipe ou d'un formateur.", code="email_in_use"
        )
    profile = students.ensure_profile(user, lead=lead)
    enrollment = students.create_enrollment(
        actor=actor,
        student=profile,
        session=session,
        cohort=cohort,
        force_capacity=force_capacity,
        reason=reason,
    )
    lead.enrollment = enrollment
    _set_status(lead, actor=actor, to_status=S.CONVERTED, text=f"Inscription à « {session} »")
    record_audit(
        actor=actor,
        action="lead.convert",
        target=lead,
        before={"status": S.ACCEPTED},
        after={
            "status": S.CONVERTED,
            "student": profile.reference,
            "enrollment": enrollment.pk,
            "account_created": created,
        },
        request=request,
    )
    if created:
        after_commit(lambda: send_invitation(user, enrollment=enrollment))
    elif announce:
        after_commit(lambda: student_emails.send_enrollment_registered(enrollment))
    return profile, enrollment


@transaction.atomic
def enroll(*, actor, lead, session, comment="", force_capacity=False, reason="", request=None):
    """« Accepter et inscrire » (décision du 22/12/2026), en une transaction et par une action humaine :

    décision « acceptée » (si elle n'est pas déjà prise), compte et dossier, inscription sur la session,
    puis confirmation (conditions figées, échéancier). Aucun paiement n'intervient. Le candidat reçoit
    l'e-mail d'activation (nouveau compte) et celui de la confirmation, pas l'e-mail de décision.
    """
    if lead.status not in ENROLLABLE_FROM:
        _refuse_transition(lead, S.CONVERTED)
    if lead.status != S.ACCEPTED:
        decide(actor=actor, lead=lead, decision=S.ACCEPTED, comment=comment, notify=False)
    profile, enrollment = convert(
        actor=actor,
        lead=lead,
        session=session,
        force_capacity=force_capacity,
        reason=reason,
        request=request,
        announce=False,
    )
    students.confirm(actor=actor, enrollment=enrollment, request=request)
    return profile, enrollment
