"""Droits du personnel : quatre rôles (décision du 17 décembre 2026), REGLES_METIER §1.2.

Source unique des droits de l'équipe. Les vues les vérifient (`common.permissions.ActionCapabilities`)
et `GET auth/me/` renvoie au frontend la liste calculée (`permissions`), pour afficher ou masquer
les actions : le serveur reste l'autorité.

- **Administrateur (Direction)** — bloc `admin` : toutes les capacités ci-dessous, sans exception.
- **Responsable financier et pédagogique** — blocs `pedagogy` + `finance` : l'union des deux colonnes.
  Les deux blocs restent distincts pour pouvoir confier un jour ces domaines à deux personnes.
- Formateurs et apprenants : aucune capacité d'équipe ; leurs droits se limitent à leurs promotions
  ou à leurs propres données (périmètre appliqué par le jeu de requêtes de chaque vue).

Une capacité donne le droit de faire une action ; le **périmètre** (quelles données) est appliqué
en plus par chaque vue. Les garde-fous métier restent dans les services, quel que soit le rôle :
personne n'approuve sa propre demande d'annulation ou de remboursement (double contrôle).

Codes : `domaine.verbe`. `view` = consulter, `edit` = créer ou modifier, `validate` / `decide` =
valider ; `summary` / `stats` = données agrégées seulement. `frozenset()` = administrateur seul.
"""

from .choices import StaffFunction

PED = StaffFunction.PEDAGOGY
FIN = StaffFunction.FINANCE
ADM = StaffFunction.ADMIN

BOTH = frozenset({PED, FIN})
ADMIN_ONLY = frozenset()

CAPABILITIES: dict[str, frozenset[str]] = {
    # Catalogue (formations, programmes) : la pédagogie le rédige et le publie.
    "catalog.view": BOTH,
    "catalog.edit": frozenset({PED}),
    "catalog.publish": frozenset({PED}),
    # Tarifs et conditions des sessions : les finances.
    "pricing.view": BOTH,
    "pricing.edit": frozenset({FIN}),
    # Sessions et promotions : la pédagogie (organisation), les finances (volet administratif).
    "session.view": BOTH,
    "session.edit": frozenset({PED}),
    "session.edit_admin": frozenset({FIN}),
    "session.validate": frozenset({PED}),
    # Affectation des formateurs aux promotions.
    "assignment.view": BOTH,
    "assignment.edit": frozenset({PED}),
    # Messages de contact, demandes, décision d'admission, conversion en inscription.
    "lead.view": BOTH,
    "lead.update": frozenset({FIN}),
    "lead.stats": BOTH,
    "admission.decide": BOTH,
    "lead.convert": frozenset({FIN}),
    # Dossier apprenant : volet pédagogique, volet administratif, note interne, historique.
    "student.view": BOTH,
    "student.edit_pedagogy": frozenset({PED}),
    "student.edit_admin": frozenset({FIN}),
    "student.note_view": BOTH,
    "student.note_edit": frozenset({PED}),
    "student.timeline": BOTH,
    # Inscriptions (REGLES_METIER §3.1) : la création manuelle, hors conversion d'une demande, et le
    # dépassement de capacité (FOR-008, avec motif) restent à l'administrateur.
    "enrollment.confirm": frozenset({FIN}),
    "enrollment.manage": BOTH,
    "enrollment.create": ADMIN_ONLY,
    "capacity.override": ADMIN_ONLY,
    # Séances et présences.
    "seance.view": BOTH,
    "seance.edit": frozenset({PED}),
    "attendance.view": frozenset({PED}),
    "attendance.rate_view": BOTH,
    "attendance.edit": frozenset({PED}),
    "attendance.validate": frozenset({PED}),
    "attendance.stats": BOTH,
    # Ressources, devoirs et notes.
    "learning.view": frozenset({PED}),
    "learning.edit": frozenset({PED}),
    "grade.view": frozenset({PED}),
    "grade.edit": frozenset({PED}),
    "grade.validate": frozenset({PED}),
    "grade.stats": frozenset({PED}),
    # Échéanciers, paiements, reçus, relances.
    "finance.view": frozenset({FIN}),
    "finance.summary": BOTH,
    "payment.record": frozenset({FIN}),
    "payment.validate": frozenset({FIN}),
    "installment.edit": frozenset({FIN}),
    "payment.remind": frozenset({FIN}),
    # Annulation et remboursement : les finances demandent, l'administrateur approuve (double contrôle).
    "payment.cancel_request": frozenset({FIN}),
    "payment.cancel_approve": ADMIN_ONLY,
    # Alertes de décrochage, règles de signal (DEC-002), motifs d'interruption (DEC-008).
    "alert.view": frozenset({PED}),
    "alert.exists_view": BOTH,
    "alert.act": frozenset({PED}),
    "alert.stats": BOTH,
    "retention.rules": frozenset({PED}),
    "dropout.confidential": frozenset({PED}),
    "dropout.stats": frozenset({PED}),
    # Attestations : registre, délivrance et révocation, PDF.
    "certificate.view": frozenset({PED}),
    "certificate.validate": frozenset({PED}),
    "certificate.download": frozenset({PED}),
    # Annonces : la pédagogie publie partout, les finances des annonces générales.
    "announcement.view": BOTH,
    "announcement.publish": frozenset({PED}),
    "announcement.publish_general": BOTH,
    # Messagerie apprenant–formateur : la pédagogie ne lit qu'une conversation signalée (COM-006).
    "message.moderate": frozenset({PED}),
    # Comptes : consultation limitée pour le responsable ; lien d'activation des apprenants (finances).
    "user.view_limited": BOTH,
    "user.invite": frozenset({FIN}),
    "user.manage": ADMIN_ONLY,
    "user.stats": ADMIN_ONLY,
    # Paramètres de l'académie, journal d'audit.
    "settings.manage": ADMIN_ONLY,
    "content.manage": ADMIN_ONLY,
    "audit.view": ADMIN_ONLY,
    # Tableaux de bord : pédagogique, financier, global (vue de la direction).
    "dashboard.pedagogy": frozenset({PED}),
    "dashboard.finance": frozenset({FIN}),
    "dashboard.global": ADMIN_ONLY,
}

ALL_CAPABILITIES = frozenset(CAPABILITIES)


def capabilities_for(functions) -> frozenset[str]:
    """Union des capacités des blocs détenus ; l'administrateur les détient toutes."""
    held = set(functions)
    if ADM in held:
        return ALL_CAPABILITIES
    return frozenset(code for code, allowed in CAPABILITIES.items() if held & allowed)
