"""Opérations sensibles sur les comptes, toutes inscrites au journal d'audit (REGLES_METIER §9).

Seul point d'écriture pour ces opérations : administration Django aujourd'hui, API à l'étape 4.
Chaque fonction doit être appelée dans une transaction (les vues d'administration le sont déjà).
"""

from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from common.audit import record_audit
from common.exceptions import Conflict
from common.models import AuditSource

from .choices import ROLE_CHANGE_TARGETS, STAFF_ROLE_FUNCTIONS, Role, StaffFunction, TrainerStatus, UserKind
from .emails import invitation_link
from .models import TrainerProfile, User

# Champs qu'un administrateur peut modifier sur un compte (le type de compte est figé :
# il conditionne les données rattachées).
EDITABLE_FIELDS = ("email", "first_name", "last_name", "phone")


def ensure_manageable(*, actor, user):
    """Garde-fous de l'administration des comptes par l'API."""
    if user.is_superuser:
        raise PermissionDenied("Les comptes techniques se gèrent depuis l'administration Django.")


@transaction.atomic
def create_account(*, actor, email, first_name, last_name, role, phone="", request=None):
    """Compte d'un administrateur, d'un responsable ou d'un formateur, sans mot de passe : le lien
    d'activation permet de le définir. Les comptes apprenants naissent d'une inscription.
    """
    if role == Role.TRAINER:
        kind = UserKind.TRAINER
    elif role in STAFF_ROLE_FUNCTIONS:
        kind = UserKind.STAFF
    else:
        raise ValidationError({"role": "Rôle inconnu ou non attribuable ici."})
    user = User.objects.create_user(
        email=email,
        password=None,
        first_name=first_name,
        last_name=last_name,
        phone=phone,
        kind=kind,
        must_set_password=True,
    )
    if kind == UserKind.TRAINER:
        TrainerProfile.objects.create(user=user)
    record_account_created(actor=actor, user=user, request=request)
    if kind == UserKind.STAFF:
        set_functions(actor=actor, user=user, codes=STAFF_ROLE_FUNCTIONS[role], request=request)
    return user


@transaction.atomic
def create_student_account(*, actor, email, first_name, last_name, phone="", request=None):
    """Compte apprenant sans mot de passe (conversion d'une demande ou création d'un dossier).

    Comme pour l'équipe, il reste inutilisable tant que le mot de passe n'est pas défini par le
    lien d'invitation (REGLES_METIER §2.3). Le dossier (`StudentProfile`) est créé par l'appelant.
    """
    email = User.objects.normalize_email(email).strip().lower()
    if User.objects.filter(email__iexact=email).exists():
        raise ValidationError({"email": "Un compte existe déjà avec cette adresse e-mail."})
    user = User.objects.create_user(
        email=email,
        password=None,
        first_name=first_name,
        last_name=last_name,
        phone=phone,
        kind=UserKind.STUDENT,
        must_set_password=True,
    )
    record_account_created(actor=actor, user=user, request=request)
    return user


TRAINER_PROFILE_FIELDS = ("specialties", "skills", "bio", "availability_note", "status")


@transaction.atomic
def update_trainer_profile(*, actor, profile, data):
    for field in TRAINER_PROFILE_FIELDS:
        if field in data:
            setattr(profile, field, data[field])
    profile.full_clean()
    profile.save()
    return profile


@transaction.atomic
def update_account(*, actor, user, data, request=None):
    ensure_manageable(actor=actor, user=user)
    before, after = {}, {}
    for field in EDITABLE_FIELDS:
        if field in data and data[field] != getattr(user, field):
            before[field] = getattr(user, field)
            after[field] = data[field]
            setattr(user, field, data[field])
    if not after:
        return False
    user.full_clean(exclude=["password"])
    user.save()
    record_audit(actor=actor, action="user.update", target=user, before=before, after=after, request=request)
    return True


def revoke_all_sessions(user):
    """Met en liste noire tous les jetons de renouvellement encore valides de l'utilisateur."""
    for token in OutstandingToken.objects.filter(user=user, blacklistedtoken__isnull=True):
        BlacklistedToken.objects.get_or_create(token=token)


@transaction.atomic
def set_password(*, user, new_password):
    """Nouveau mot de passe (changement, réinitialisation ou invitation). Ferme les autres sessions."""
    validate_password(new_password, user)
    user.set_password(new_password)
    user.must_set_password = False
    user.save(update_fields=["password", "must_set_password", "updated_at"])
    revoke_all_sessions(user)


@transaction.atomic
def record_invitation_sent(*, actor, user, delivery, request=None):
    """Nouvel envoi de l'e-mail d'activation, avec son résultat (`EmailDelivery`)."""
    record_audit(
        actor=actor,
        action="user.invitation.send",
        target=user,
        after={"delivery": str(delivery)},
        request=request,
    )


@transaction.atomic
def record_account_created(*, actor, user, source=AuditSource.WEB, request=None):
    record_audit(
        actor=actor,
        action="user.create",
        target=user,
        after={"email": user.email, "kind": user.kind, "is_active": user.is_active},
        source=source,
        request=request,
    )


def _ensure_another_admin(user):
    """La plateforme garde toujours au moins un administrateur actif (hors comptes techniques)."""
    others = User.objects.filter(
        is_active=True, kind=UserKind.STAFF, groups__name=StaffFunction.ADMIN
    ).exclude(pk=user.pk)
    if not others.exists():
        raise ValidationError("Il doit toujours rester au moins un administrateur actif.")


@transaction.atomic
def set_role(*, actor, user, role, reason="", source=AuditSource.WEB, request=None):
    """Change le rôle d'un compte de l'équipe ou d'un formateur (décision du 22/12/2026).

    Administrateur ↔ responsable : seuls les blocs de droits changent. Équipe ↔ formateur : le type de
    compte change aussi. Un formateur ne quitte son rôle qu'une fois retiré de ses promotions et de ses
    séances à venir ; son profil reste, inactif, pour l'historique (affectations, séances passées).
    Un apprenant ne change jamais de rôle : ses inscriptions, notes et paiements y sont rattachés.
    """
    if user.kind == UserKind.STUDENT or role not in ROLE_CHANGE_TARGETS:
        raise ValidationError({"role": "Seuls les comptes de l'équipe et les formateurs changent de rôle."})
    before = user.role
    if before == role:
        return False
    if user.kind == UserKind.STAFF and role in STAFF_ROLE_FUNCTIONS:
        return set_functions(
            actor=actor,
            user=user,
            codes=STAFF_ROLE_FUNCTIONS[role],
            reason=reason,
            source=source,
            request=request,
        )

    if user.kind == UserKind.TRAINER:
        _ensure_trainer_released(user)
        user.kind = UserKind.STAFF
        user.save(update_fields=["kind", "updated_at"])
        TrainerProfile.objects.filter(user=user).update(status=TrainerStatus.INACTIVE)
        user.groups.set(
            [
                *user.groups.exclude(name__in=StaffFunction.values),
                *Group.objects.filter(name__in=STAFF_ROLE_FUNCTIONS[role]),
            ]
        )
    else:
        if StaffFunction.ADMIN in user.functions:
            if user == actor:
                raise ValidationError("Vous ne pouvez pas retirer votre propre rôle d'administrateur.")
            _ensure_another_admin(user)
        user.groups.remove(*Group.objects.filter(name__in=StaffFunction.values))
        user.kind = UserKind.TRAINER
        user.save(update_fields=["kind", "updated_at"])
        profile, _ = TrainerProfile.objects.get_or_create(user=user)
        if profile.status != TrainerStatus.ACTIVE:
            profile.status = TrainerStatus.ACTIVE
            profile.save(update_fields=["status", "updated_at"])
    user.invalidate_rights_cache()
    record_audit(
        actor=actor,
        action="user.role.change",
        target=user,
        before={"role": before},
        after={"role": role},
        reason=reason,
        source=source,
        request=request,
    )
    return True


def _ensure_trainer_released(user):
    """Un formateur garde son rôle tant qu'il est affecté à une promotion ou à une séance à venir."""
    from apps.cohorts.models import CohortTrainer
    from apps.schedules.models import Seance

    cohorts = CohortTrainer.objects.active().filter(trainer__user=user).count()
    seances = Seance.objects.filter(trainer__user=user, starts_at__gte=timezone.now()).count()
    if cohorts or seances:
        parts = []
        if cohorts:
            parts.append(f"{cohorts} affectation{'s' if cohorts > 1 else ''} en cours")
        if seances:
            parts.append(f"{seances} séance{'s' if seances > 1 else ''} à venir")
        raise Conflict(
            f"Ce formateur a encore {' et '.join(parts)}. Retirez-le d'abord de ses sessions et séances.",
            code="trainer_assigned",
        )


@transaction.atomic
def set_functions(*, actor, user, codes, reason="", source=AuditSource.WEB, request=None):
    """Remplace les fonctions du personnel de `user` par `codes` (liste de codes StaffFunction)."""
    codes = sorted(set(codes))
    unknown = set(codes) - set(StaffFunction.values)
    if unknown:
        raise ValidationError(f"Fonctions inconnues : {', '.join(sorted(unknown))}.")
    if codes and user.kind != UserKind.STAFF:
        raise ValidationError("Seuls les comptes de l'équipe peuvent recevoir des fonctions.")

    before = user.functions
    if before == codes:
        return False
    if StaffFunction.ADMIN in before and StaffFunction.ADMIN not in codes:
        if user == actor:
            raise ValidationError("Vous ne pouvez pas retirer votre propre rôle d'administrateur.")
        _ensure_another_admin(user)

    kept = user.groups.exclude(name__in=StaffFunction.values)
    user.groups.set([*kept, *Group.objects.filter(name__in=codes)])
    user.invalidate_rights_cache()
    record_audit(
        actor=actor,
        action="user.functions.change",
        target=user,
        before={"functions": before},
        after={"functions": codes},
        reason=reason,
        source=source,
        request=request,
    )
    return True


@transaction.atomic
def deactivate(*, actor, user, reason, source=AuditSource.WEB, request=None):
    """Désactive un compte (jamais de suppression). Le motif est obligatoire."""
    if not (reason or "").strip():
        raise ValidationError("Le motif est obligatoire pour désactiver un compte.")
    if user == actor:
        raise ValidationError("Vous ne pouvez pas désactiver votre propre compte.")
    if not user.is_active:
        return False
    if StaffFunction.ADMIN in user.functions:
        _ensure_another_admin(user)
    user.mark_deactivated(by=actor if getattr(actor, "is_authenticated", False) else None)
    user.save(update_fields=["is_active", "deactivated_at", "deactivated_by", "updated_at"])
    record_audit(
        actor=actor,
        action="user.deactivate",
        target=user,
        before={"is_active": True},
        after={"is_active": False},
        reason=reason.strip(),
        source=source,
        request=request,
    )
    revoke_all_sessions(user)
    return True


@transaction.atomic
def reactivate(*, actor, user, reason="", source=AuditSource.WEB, request=None):
    if user.is_active:
        return False
    user.is_active = True
    user.deactivated_at = None
    user.deactivated_by = None
    user.save(update_fields=["is_active", "deactivated_at", "deactivated_by", "updated_at"])
    record_audit(
        actor=actor,
        action="user.reactivate",
        target=user,
        before={"is_active": False},
        after={"is_active": True},
        reason=reason,
        source=source,
        request=request,
    )
    return True


@transaction.atomic
def record_forced_password_reset(*, actor, user, source=AuditSource.ADMIN, request=None):
    """Mot de passe modifié par un administrateur à la place de l'utilisateur."""
    revoke_all_sessions(user)
    record_audit(
        actor=actor,
        action="user.password.force_reset",
        target=user,
        source=source,
        request=request,
    )


@transaction.atomic
def issue_invitation_link(*, actor, user, request=None) -> str:
    """Lien d'activation à transmettre à la personne (WhatsApp, SMS…) tant qu'aucun e-mail n'est envoyé.

    Le lien ne sert qu'une fois : il cesse d'être valable dès que le mot de passe est défini, ou à
    l'expiration (INVITATION_TOKEN_TIMEOUT). Sa remise est inscrite au journal, jamais son contenu.
    """
    ensure_manageable(actor=actor, user=user)
    if not user.is_active:
        raise ValidationError("Ce compte est désactivé.")
    if not user.must_set_password:
        raise ValidationError("Ce compte est déjà activé : utiliser « mot de passe oublié ».")
    record_audit(actor=actor, action="user.invitation.link", target=user, request=request)
    return invitation_link(user)
