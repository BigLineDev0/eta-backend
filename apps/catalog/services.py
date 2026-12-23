"""Opérations sur le catalogue. Publication, suspension et archivage sont journalisés."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, ProtectedError
from django.utils import timezone
from django.utils.text import slugify

from common.audit import record_audit
from common.exceptions import Conflict
from common.transitions import require_status

from .choices import ModuleProgress, ProposalStatus
from .choices import PublicationStatus as PS
from .models import CertificationCriteria, Course, CourseProposal, Module, validate_text_list

CRITERIA_FIELDS = (
    "min_attendance_rate", "require_mandatory_assignments", "min_average", "require_program_completion",
    "document_label",
)  # fmt: skip
COURSE_FIELDS = (
    "slug", "code", "title", "category", "summary", "description", "icon", "format", "level",
    "duration_label", "hours", "delivery_modes", "objectives", "skills", "audience", "prerequisites",
    "outcomes", "image", "image_alt", "image_position", "featured", "order", "reference_registration_fee",
    "reference_monthly_fee",
)  # fmt: skip


def _save(obj):
    obj.full_clean()
    obj.save()
    return obj


@transaction.atomic
def create_course(*, actor, data):
    course = Course(created_by=actor, publication_status=PS.DRAFT)
    for field in COURSE_FIELDS:
        if field in data:
            setattr(course, field, data[field])
    _save(course)
    CertificationCriteria.objects.create(course=course)
    return course


CATEGORY_FIELDS = (
    "label",
    "intro",
    "objective",
    "audience",
    "admission",
    "outcomes",
    "paths",
    "tools",
    "note",
)


@transaction.atomic
def update_category(*, actor, category, data, request=None):
    """Textes d'une filière (page publique) ; modification journalisée avant / après."""
    before, after = {}, {}
    for field in CATEGORY_FIELDS:
        if field in data and getattr(category, field) != data[field]:
            before[field] = getattr(category, field)
            setattr(category, field, data[field])
            after[field] = data[field]
    if not after:
        return category
    _save(category)
    record_audit(
        actor=actor,
        action="catalog.category.update",
        target=category,
        before=before,
        after=after,
        request=request,
    )
    return category


@transaction.atomic
def update_course(*, actor, course, data):
    require_status(
        course,
        {PS.DRAFT, PS.IN_REVIEW, PS.PUBLISHED, PS.SUSPENDED},
        field="publication_status",
        action="modifier",
    )
    before = {}
    for field in COURSE_FIELDS:
        if field in data and getattr(course, field) != data[field]:
            before[field] = getattr(course, field)
            setattr(course, field, data[field])
    if not before:
        return course
    _save(course)
    # Les tarifs publics de référence sont tracés (ils s'affichent sur le site).
    price_fields = {"reference_registration_fee", "reference_monthly_fee"} & set(before)
    if price_fields:
        record_audit(
            actor=actor,
            action="course.pricing.change",
            target=course,
            before={f: _plain(before[f]) for f in price_fields},
            after={f: _plain(getattr(course, f)) for f in price_fields},
        )
    return course


def _available_slug(title):
    """Adresse publique libre, dérivée de l'intitulé."""
    base = slugify(title)[:70] or "formation"
    slug, rank = base, 2
    while Course.objects.filter(slug=slug).exists():
        slug, rank = f"{base}-{rank}", rank + 1
    return slug


@transaction.atomic
def duplicate_course(*, actor, course, title, code):
    """Copie en brouillon (FOR-009) : fiche, programme et conditions d'attestation, sans les sessions."""
    data = {field: getattr(course, field) for field in COURSE_FIELDS}
    data |= {"title": title, "code": code.strip().upper(), "slug": _available_slug(title), "featured": False}
    copy = create_course(actor=actor, data=data)
    for module in course.modules.order_by("order"):
        module.pk, module.course = None, copy
        module._state.adding = True
        _save(module)
    criteria = getattr(course, "certification_criteria", None)
    if criteria is not None:
        target = copy.certification_criteria
        for field in CRITERIA_FIELDS:
            setattr(target, field, getattr(criteria, field))
        _save(target)
    record_audit(
        actor=actor,
        action="course.duplicate",
        target=copy,
        after={"source": course.title, "code": copy.code},
    )
    return copy


def _plain(value):
    return None if value is None else str(value)


def _transition(*, actor, course, allowed, target, action, reason=""):
    require_status(course, allowed, field="publication_status", action=action)
    before = course.publication_status
    course.publication_status = target
    if target == PS.PUBLISHED:
        course.published_at = timezone.now()
    course.save(update_fields=["publication_status", "published_at", "updated_at"])
    record_audit(
        actor=actor,
        action=f"course.{action}",
        target=course,
        before={"publication_status": before},
        after={"publication_status": target},
        reason=reason,
    )
    return course


@transaction.atomic
def submit_course(*, actor, course):
    return _transition(actor=actor, course=course, allowed={PS.DRAFT}, target=PS.IN_REVIEW, action="submit")


@transaction.atomic
def publish_course(*, actor, course):
    # Fiche courte acceptée (décision du 21/12/2026) : le programme détaillé peut venir ensuite.
    problems = []
    if not course.summary.strip():
        problems.append("le résumé")
    if not course.format or not course.duration_label.strip():
        problems.append("le format et la durée")
    if problems:
        raise ValidationError(f"Avant publication, renseignez {' et '.join(problems)}.")
    return _transition(
        actor=actor,
        course=course,
        allowed={PS.DRAFT, PS.IN_REVIEW, PS.SUSPENDED},
        target=PS.PUBLISHED,
        action="publish",
    )


@transaction.atomic
def suspend_course(*, actor, course, reason=""):
    return _transition(
        actor=actor,
        course=course,
        allowed={PS.PUBLISHED},
        target=PS.SUSPENDED,
        action="suspend",
        reason=reason,
    )


@transaction.atomic
def archive_course(*, actor, course, reason=""):
    return _transition(
        actor=actor,
        course=course,
        allowed={PS.DRAFT, PS.IN_REVIEW, PS.PUBLISHED, PS.SUSPENDED},
        target=PS.ARCHIVED,
        action="archive",
        reason=reason,
    )


@transaction.atomic
def delete_draft_course(*, actor, course):
    """Suppression définitive : un brouillon, ou une formation archivée (décision du 23/12/2026), à
    condition qu'elle n'ait aucun historique (session, demande, proposition, ressource, banque de
    questions). Sinon elle reste
    archivée : on ne supprime jamais une trace d'inscription, de paiement ou d'attestation."""
    require_status(course, {PS.DRAFT, PS.ARCHIVED}, field="publication_status", action="supprimer")
    if course.sessions.exists():
        raise Conflict(
            "Cette formation a des sessions : elle reste archivée pour conserver l'historique.",
            code="has_sessions",
        )
    blockers = [
        label
        for label, related in (
            ("des demandes d'inscription", "leads"),
            ("des propositions de contenu", "proposals"),
            ("des ressources pédagogiques", "resources"),
            ("une banque de questions", "bank_questions"),
        )
        if getattr(course, related).exists()
    ]
    if blockers:
        raise Conflict(
            f"Cette formation est liée à {', '.join(blockers)} : elle reste archivée pour conserver "
            "l'historique.",
            code="has_history",
        )
    status = course.publication_status
    record_audit(
        actor=actor,
        action="course.delete",
        target=course,
        before={"slug": course.slug, "code": course.code, "title": course.title, "status": status},
    )
    try:
        with transaction.atomic():
            course.delete()
    except ProtectedError as exc:  # garde-fou : une relation protégée non listée ci-dessus
        raise Conflict(
            "Cette formation est encore liée à d'autres données : elle reste archivée.", code="has_history"
        ) from exc


# --- Programme ---


@transaction.atomic
def add_module(*, course, data):
    next_order = (course.modules.aggregate(m=Max("order"))["m"] or 0) + 1
    module = Module(course=course, order=data.get("order") or next_order)
    for field in ("title", "summary", "topics", "duration_label"):
        if field in data:
            setattr(module, field, data[field])
    return _save(module)


@transaction.atomic
def update_module(*, module, data):
    for field in ("title", "summary", "topics", "duration_label"):
        if field in data:
            setattr(module, field, data[field])
    return _save(module)


@transaction.atomic
def reorder_modules(*, course, module_ids):
    modules = {m.pk: m for m in course.modules.select_for_update()}
    if sorted(module_ids) != sorted(modules):
        raise ValidationError({"modules": "Donnez une seule fois chaque module de la formation."})
    # Deux passes pour ne jamais violer l'unicité (formation, ordre).
    offset = len(modules) + 1000
    for position, module_id in enumerate(module_ids, start=1):
        Module.objects.filter(pk=module_id).update(order=position + offset)
    for position, module_id in enumerate(module_ids, start=1):
        Module.objects.filter(pk=module_id).update(order=position)


@transaction.atomic
def delete_module(*, module):
    # Avancement par promotion (application cohorts), lu par la relation inverse.
    progress = module.cohort_progress.all()
    if progress.exclude(status=ModuleProgress.PLANNED).exists():
        raise Conflict("Ce module est déjà commencé dans une session.", code="module_in_use")
    progress.delete()
    module.delete()


@transaction.atomic
def update_criteria(*, actor, course, data):
    criteria, _ = CertificationCriteria.objects.get_or_create(course=course)
    before = {}
    for field in CRITERIA_FIELDS:
        if field in data and getattr(criteria, field) != data[field]:
            before[field] = _plain(getattr(criteria, field))
            setattr(criteria, field, data[field])
    if before:
        _save(criteria)
        record_audit(
            actor=actor,
            action="course.certification_criteria.change",
            target=course,
            before=before,
            after={f: _plain(getattr(criteria, f)) for f in before},
        )
    return criteria


# --- Propositions de contenu des formateurs ---

PROPOSABLE_FIELDS = (
    "summary",
    "description",
    "objectives",
    "skills",
    "audience",
    "prerequisites",
    "outcomes",
)
LIST_FIELDS = {"objectives", "skills", "audience", "prerequisites", "outcomes"}
MODULE_FIELDS = ("title", "summary", "topics", "duration_label")


def _module_values(module):
    return {"id": module.pk, **{field: getattr(module, field) for field in MODULE_FIELDS}}


def _clean_changes(course, fields, modules):
    """Contrôle la proposition et ne garde que ce qui diffère du contenu actuel."""
    errors, kept_fields, kept_modules = {}, {}, []
    for name, value in (fields or {}).items():
        if name not in PROPOSABLE_FIELDS:
            errors[name] = "Ce champ ne fait pas partie du contenu pédagogique."
            continue
        if name in LIST_FIELDS:
            value = [item.strip() for item in value or [] if isinstance(item, str) and item.strip()]
        elif not isinstance(value, str):
            errors[name] = "Texte attendu."
            continue
        else:
            value = value.strip()
        if value != getattr(course, name):
            kept_fields[name] = value
    existing = {module.pk: module for module in course.modules.all()}
    seen = set()
    for index, entry in enumerate(modules or []):
        module_id = entry.get("id")
        if module_id is not None and (module_id not in existing or module_id in seen):
            errors["modules"] = "Module inconnu pour cette formation."
            break
        seen.add(module_id)
        values = {
            "title": str(entry.get("title", "")).strip(),
            "summary": str(entry.get("summary", "")).strip(),
            "topics": [str(t).strip() for t in entry.get("topics") or [] if str(t).strip()],
            "duration_label": str(entry.get("duration_label", "")).strip()[:80],
        }
        if not values["title"] or len(values["title"]) > 160:
            errors["modules"] = f"Module {index + 1} : intitulé obligatoire (160 caractères au plus)."
            break
        if module_id is None or values != {
            k: v for k, v in _module_values(existing[module_id]).items() if k != "id"
        }:
            kept_modules.append({"id": module_id, **values})
    if errors:
        raise ValidationError(errors)
    if not kept_fields and not kept_modules:
        raise ValidationError({"changes": "Aucune modification par rapport au contenu actuel."})
    original = {
        "fields": {name: getattr(course, name) for name in kept_fields},
        "modules": [_module_values(existing[m["id"]]) for m in kept_modules if m["id"] is not None],
    }
    return {"fields": kept_fields, "modules": kept_modules}, original


@transaction.atomic
def submit_proposal(*, actor, course, message="", fields=None, modules=None):
    if course.publication_status == PS.ARCHIVED:
        raise Conflict("Cette formation est archivée.", code="course_archived")
    if CourseProposal.objects.filter(course=course, author=actor, status=ProposalStatus.PENDING).exists():
        raise Conflict(
            "Vous avez déjà une proposition à relire pour cette formation : modifiez-la ou retirez-la.",
            code="proposal_pending",
        )
    changes, original = _clean_changes(course, fields, modules)
    proposal = CourseProposal.objects.create(
        course=course, author=actor, message=(message or "").strip(), changes=changes, original=original
    )
    from apps.communications import events

    events.course_proposal_submitted(proposal)
    return proposal


def _pending(proposal):
    proposal = CourseProposal.objects.select_for_update().select_related("course").get(pk=proposal.pk)
    if proposal.status != ProposalStatus.PENDING:
        raise Conflict("Cette proposition a déjà été traitée.", code="proposal_closed")
    return proposal


@transaction.atomic
def update_proposal(*, actor, proposal, message=None, fields=None, modules=None):
    proposal = _pending(proposal)
    if proposal.author_id != actor.pk:
        raise Conflict("Seul l'auteur modifie sa proposition.", code="not_author")
    changes, original = _clean_changes(proposal.course, fields, modules)
    proposal.changes, proposal.original = changes, original
    if message is not None:
        proposal.message = message.strip()
    proposal.save()
    return proposal


@transaction.atomic
def withdraw_proposal(*, actor, proposal):
    proposal = _pending(proposal)
    if proposal.author_id != actor.pk:
        raise Conflict("Seul l'auteur retire sa proposition.", code="not_author")
    proposal.status = ProposalStatus.WITHDRAWN
    proposal.save(update_fields=["status", "updated_at"])
    return proposal


def _outdated(proposal):
    """Champs modifiés sur la formation depuis la proposition : les accepter écraserait ces changements."""
    course = proposal.course
    stale = [
        name for name, value in proposal.original.get("fields", {}).items() if getattr(course, name) != value
    ]
    modules = {module.pk: module for module in course.modules.all()}
    for before in proposal.original.get("modules", []):
        module = modules.get(before["id"])
        if module is None or _module_values(module) != before:
            stale.append("modules")
            break
    return stale


@transaction.atomic
def accept_proposal(*, actor, proposal, note="", request=None):
    """Applique la proposition à la formation (sans changer son état de publication) et la journalise."""
    proposal = _pending(proposal)
    course = Course.objects.select_for_update().get(pk=proposal.course_id)
    stale = _outdated(proposal)
    if stale:
        raise Conflict(
            "La formation a changé depuis cette proposition : demandez au formateur de la mettre à jour.",
            code="proposal_outdated",
        )
    for name, value in proposal.changes.get("fields", {}).items():
        if name in LIST_FIELDS:
            validate_text_list(value)
        setattr(course, name, value)
    _save(course)
    for entry in proposal.changes.get("modules", []):
        values = {field: entry[field] for field in MODULE_FIELDS}
        if entry["id"] is None:
            add_module(course=course, data=values)
        else:
            update_module(module=course.modules.get(pk=entry["id"]), data=values)
    proposal.status = ProposalStatus.ACCEPTED
    proposal.reviewed_by, proposal.reviewed_at, proposal.review_note = actor, timezone.now(), note.strip()
    proposal.save()
    record_audit(
        actor=actor,
        action="course.proposal.accept",
        target=course,
        before=proposal.original,
        after=proposal.changes,
        reason=proposal.review_note,
        request=request,
    )
    from apps.communications import events

    events.course_proposal_reviewed(proposal, actor=actor)
    return proposal


@transaction.atomic
def reject_proposal(*, actor, proposal, note, request=None):
    note = (note or "").strip()
    if not note:
        raise ValidationError({"note": "Expliquez au formateur pourquoi la proposition est refusée."})
    proposal = _pending(proposal)
    proposal.status = ProposalStatus.REJECTED
    proposal.reviewed_by, proposal.reviewed_at, proposal.review_note = actor, timezone.now(), note
    proposal.save()
    record_audit(
        actor=actor, action="course.proposal.reject", target=proposal.course, reason=note, request=request
    )
    from apps.communications import events

    events.course_proposal_reviewed(proposal, actor=actor)
    return proposal
