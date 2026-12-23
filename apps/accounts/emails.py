"""E-mails de compte : activation et mot de passe oublié. Chaque envoi renvoie un `EmailDelivery`."""

from django.conf import settings

from common.choices import EmailKind
from common.mail import send_templated

from .tokens import encode_uid, invitation_token, password_reset_token

# Nature du compte dans la phrase « Un compte … vient d'être créé pour vous ».
ROLE_WORDING = {
    "admin": "administrateur",
    "manager": "responsable financier et pédagogique",
    "trainer": "formateur",
    "student": "apprenant",
}


def _validity(seconds: int) -> str:
    if seconds % 86400 == 0:
        days = seconds // 86400
        return f"{days} jour{'s' if days > 1 else ''}"
    hours = max(1, seconds // 3600)
    return f"{hours} heure{'s' if hours > 1 else ''}"


def _link(path: str, user, generator) -> str:
    return (
        f"{settings.FRONTEND_URL.rstrip('/')}{path}?uid={encode_uid(user)}&token={generator.make_token(user)}"
    )


def send_password_reset(user) -> str:
    return send_templated(
        subject="Réinitialisation de votre mot de passe — ELITE TECH ACADEMY",
        template="emails/accounts/password_reset",
        to=user.email,
        kind=EmailKind.PASSWORD_RESET,
        target=user,
        context={
            "user": user,
            "link": _link(settings.FRONTEND_PASSWORD_RESET_PATH, user, password_reset_token),
            "validity": _validity(settings.PASSWORD_RESET_TIMEOUT),
        },
    )


def invitation_link(user) -> str:
    """Lien d'activation du compte (définition du premier mot de passe)."""
    return _link(settings.FRONTEND_SET_PASSWORD_PATH, user, invitation_token)


def invitation_validity() -> str:
    return _validity(settings.INVITATION_TOKEN_TIMEOUT)


def send_invitation(user, *, enrollment=None) -> str:
    """`enrollment` : inscription qui vient d'être enregistrée (conversion d'une demande), rappelée."""
    return send_templated(
        subject="Activez votre compte — ELITE TECH ACADEMY",
        template="emails/accounts/invitation",
        to=user.email,
        kind=EmailKind.INVITATION,
        target=user,
        context={
            "user": user,
            "role": ROLE_WORDING.get(user.role, ""),
            "link": invitation_link(user),
            "validity": invitation_validity(),
            "session": enrollment.session if enrollment is not None else None,
        },
    )
