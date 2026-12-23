from django.db import models


class UserKind(models.TextChoices):
    """Type de compte : détermine l'espace ouvert dans le frontend (REGLES_METIER §1.1)."""

    STUDENT = "student", "Apprenant"
    TRAINER = "trainer", "Formateur"
    STAFF = "staff", "Équipe"


class StaffFunction(models.TextChoices):
    """Blocs de droits du personnel, cumulables. Chaque code est le nom d'un groupe Django.

    Ce ne sont pas des rôles : un rôle (`Role`) en réunit un ou plusieurs. Les blocs pédagogie et
    finances restent séparés pour pouvoir confier un jour ces deux domaines à deux personnes.
    """

    PEDAGOGY = "pedagogy", "Pédagogie"
    FINANCE = "finance", "Finances"
    ADMIN = "admin", "Administration"


class Role(models.TextChoices):
    """Les quatre rôles de la plateforme (décision du 17 décembre 2026)."""

    ADMIN = "admin", "Administrateur (Direction)"
    MANAGER = "manager", "Responsable financier et pédagogique"
    TRAINER = "trainer", "Formateur"
    STUDENT = "student", "Apprenant"


# Rôles du personnel → blocs de droits détenus. L'administrateur a tous les droits (`rights.py`).
STAFF_ROLE_FUNCTIONS = {
    Role.ADMIN.value: (StaffFunction.ADMIN.value,),
    Role.MANAGER.value: (StaffFunction.PEDAGOGY.value, StaffFunction.FINANCE.value),
}

# Rôles qu'un administrateur attribue en créant un compte (les apprenants naissent d'une inscription).
CREATABLE_ROLES = [(code, label) for code, label in Role.choices if code != Role.STUDENT]
# Rôles entre lesquels passent les comptes de l'équipe et les formateurs (décision du 22/12/2026).
ROLE_CHANGE_CHOICES = CREATABLE_ROLES
ROLE_CHANGE_TARGETS = frozenset(code for code, _label in ROLE_CHANGE_CHOICES)


class TrainerStatus(models.TextChoices):
    ACTIVE = "active", "Actif"
    INACTIVE = "inactive", "Inactif"
