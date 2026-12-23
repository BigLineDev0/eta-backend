"""Écriture du journal d'audit (REGLES_METIER §9).

À appeler depuis les services, dans la même transaction que l'opération tracée : si
l'opération échoue, l'entrée du journal est annulée avec elle.
"""

from django.db import models

from .models import AuditLog, AuditSource


def client_ip(request) -> str | None:
    """Adresse IP du client. Derrière un proxy, celui-ci doit fixer REMOTE_ADDR (Nginx `real_ip`)."""
    if request is None:
        return None
    return request.META.get("REMOTE_ADDR") or None


def record_audit(
    *,
    actor,
    action: str,
    target: models.Model | None = None,
    before: dict | None = None,
    after: dict | None = None,
    reason: str = "",
    source: str = AuditSource.WEB,
    request=None,
) -> AuditLog:
    """Ajoute une entrée au journal. `actor` peut être None pour une action du système."""
    return AuditLog.objects.create(
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        source=source,
        action=action,
        target_type=target._meta.label_lower if target is not None else "",
        target_id=target.pk if target is not None else None,
        target_label=str(target)[:255] if target is not None else "",
        before=before,
        after=after,
        reason=reason,
        ip_address=client_ip(request),
    )
