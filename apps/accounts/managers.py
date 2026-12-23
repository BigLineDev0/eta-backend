from django.contrib.auth.base_user import BaseUserManager

from .choices import UserKind


class UserManager(BaseUserManager):
    """Comptes identifiés par l'e-mail (stocké en minuscules, comparé sans tenir compte de la casse)."""

    use_in_migrations = True

    def get_by_natural_key(self, email):
        return self.get(email__iexact=email)

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("L'adresse e-mail est obligatoire.")
        if not extra_fields.get("kind"):
            raise ValueError("Le type de compte est obligatoire.")
        user = self.model(email=self.normalize_email(email).lower(), **extra_fields)
        # Sans mot de passe, le compte reste inutilisable jusqu'à la définition via le lien d'invitation.
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.full_clean(exclude=["password"])
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        """Administration technique uniquement (createsuperuser, interactif). Aucune fonction attribuée."""
        extra_fields.setdefault("kind", UserKind.STAFF)
        extra_fields["is_staff"] = True
        extra_fields["is_superuser"] = True
        if not password:
            raise ValueError("Un superutilisateur doit avoir un mot de passe.")
        return self._create_user(email, password, **extra_fields)
