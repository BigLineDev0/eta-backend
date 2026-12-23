"""Liens à usage unique : réinitialisation du mot de passe (1 h) et invitation (7 jours par défaut).

Le jeton dépend du mot de passe et de la dernière connexion : il devient invalide dès qu'il a servi.
"""

from django.conf import settings
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.utils.crypto import constant_time_compare
from django.utils.encoding import force_bytes, force_str
from django.utils.http import base36_to_int, urlsafe_base64_decode, urlsafe_base64_encode


class TimedTokenGenerator(PasswordResetTokenGenerator):
    def __init__(self, key_salt: str, timeout_setting: str):
        self.key_salt = key_salt
        self.timeout_setting = timeout_setting
        super().__init__()

    def check_token(self, user, token):
        # Reprend PasswordResetTokenGenerator.check_token avec une durée propre à chaque usage.
        if not (user and token):
            return False
        try:
            ts_b36, _ = token.split("-")
            ts = base36_to_int(ts_b36)
        except ValueError:
            return False
        for secret in [self.secret, *self.secret_fallbacks]:
            if constant_time_compare(self._make_token_with_timestamp(user, ts, secret), token):
                break
        else:
            return False
        return (self._num_seconds(self._now()) - ts) <= getattr(settings, self.timeout_setting)


password_reset_token = TimedTokenGenerator("eta.accounts.password_reset", "PASSWORD_RESET_TIMEOUT")
invitation_token = TimedTokenGenerator("eta.accounts.invitation", "INVITATION_TOKEN_TIMEOUT")


def encode_uid(user) -> str:
    return urlsafe_base64_encode(force_bytes(user.pk))


def decode_uid(uid: str):
    try:
        return int(force_str(urlsafe_base64_decode(uid)))
    except (TypeError, ValueError, OverflowError):
        return None
