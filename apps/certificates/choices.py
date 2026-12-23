from django.db import models


class CertificateStatus(models.TextChoices):
    ISSUED = "issued", "Délivrée"
    REVOKED = "revoked", "Révoquée"


class CertificateKind(models.TextChoices):
    """Modèles d'attestation (ATT-006, décision du 22/12/2026)."""

    ACHIEVEMENT = "achievement", "Attestation de réussite"
    PARTICIPATION = "participation", "Attestation de participation"


class CriterionCode(models.TextChoices):
    """Critères d'une formation (ATT-001), dans l'ordre d'affichage."""

    ATTENDANCE = "attendance", "Assiduité"
    MANDATORY_ASSIGNMENTS = "mandatory_assignments", "Devoirs obligatoires rendus"
    AVERAGE = "average", "Moyenne"
    PROGRAM = "program", "Programme achevé"


class EligibilityState(models.TextChoices):
    """État affiché d'un apprenant face à l'attestation (écran « Attestations » du prototype)."""

    ISSUED = "issued", "Délivrée"
    REVOKED = "revoked", "Révoquée"
    ELIGIBLE = "eligible", "Critères remplis, à valider"
    PAYMENT_DUE = "payment_due", "Critères remplis, frais de formation à solder"
    INCOMPLETE = "incomplete", "Critères non remplis"
    INTERRUPTED = "interrupted", "Parcours interrompu"


class VerificationStatus(models.TextChoices):
    """Statut renvoyé par la vérification publique (contrat de `certificateService.js`)."""

    VALID = "valid", "Valide"
    REVOKED = "revoked", "Révoquée"


# Critères retenus pour l'attestation de participation : assiduité et programme achevé, sans moyenne ni
# devoirs obligatoires. L'attestation de réussite applique tous les critères définis pour la formation.
PARTICIPATION_CRITERIA = frozenset({CriterionCode.ATTENDANCE, CriterionCode.PROGRAM})
PARTICIPATION_LABEL = CertificateKind.PARTICIPATION.label

# Inscriptions examinées pour l'attestation : parcours en cours, terminé ou interrompu.
ELIGIBILITY_ENROLLMENT_STATUSES = ("confirmed", "suspended", "completed", "withdrawn")
# Inscriptions pour lesquelles une attestation peut être délivrée (une inscription suspendue doit
# d'abord être rétablie).
ISSUABLE_ENROLLMENT_STATUSES = ("confirmed", "completed")
# Promotion dont le programme est réputé achevé (REGLES_METIER §8.2).
FINISHED_COHORT_STATUSES = ("closed", "archived")

# Code de vérification : 12 caractères tirés au hasard, sans caractères ambigus (0/O, 1/I/L).
VERIFICATION_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
VERIFICATION_LENGTH = 12
