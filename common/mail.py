"""Envoi d'e-mails par Django (SMTP en production) : version texte et version HTML, résultat explicite.

Le résultat est renvoyé à l'appelant pour que l'interface n'annonce jamais un envoi qui n'a pas eu lieu :
tant qu'aucun serveur d'envoi n'est configuré (`EMAIL_URL`, `DEFAULT_FROM_EMAIL`), les messages
s'affichent seulement dans la console du serveur. Chaque tentative est inscrite au journal des e-mails
(`EmailLog`), sans le contenu du message.
"""

import logging
import threading

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import close_old_connections, models, transaction
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)

LOCAL_BACKENDS = (
    "django.core.mail.backends.console.EmailBackend",
    "django.core.mail.backends.dummy.EmailBackend",
    "django.core.mail.backends.filebased.EmailBackend",
)


class EmailDelivery(models.TextChoices):
    SENT = "sent", "Remis au serveur d'envoi"
    NOT_CONFIGURED = "not_configured", "Aucun serveur d'envoi configuré"
    FAILED = "failed", "Échec de l'envoi"


def delivery_configured() -> bool:
    return settings.EMAIL_BACKEND not in LOCAL_BACKENDS and bool(settings.DEFAULT_FROM_EMAIL)


def _message(*, subject, template, to, context, connection=None, attachments=()):
    text = render_to_string(f"{template}.txt", context)
    message = EmailMultiAlternatives(
        subject, text, settings.DEFAULT_FROM_EMAIL or None, [to], connection=connection
    )
    message.attach_alternative(render_to_string(f"{template}.html", context), "text/html")
    for filename, content, mimetype in attachments:
        message.attach(filename, content, mimetype)
    return message


def _log(*, kind, to, subject, delivery, error="", target=None):
    from .models import EmailLog

    EmailLog.objects.create(
        kind=kind,
        to=to,
        subject=subject[:200],
        delivery=delivery,
        error=error[:200],
        target_type=type(target).__name__.lower() if target is not None else "",
        target_id=getattr(target, "pk", None),
    )


def _error_label(exc) -> str:
    """Nature de l'erreur pour le journal (classe et message du serveur, jamais d'identifiant)."""
    return f"{type(exc).__name__}: {exc}"


def send_templated(
    *, subject: str, template: str, to: str, context: dict, kind: str, target=None, attachments=()
) -> str:
    """Envoie `<template>.txt` et `<template>.html`. Un échec est journalisé, jamais levé.

    `attachments` : tuples `(nom du fichier, contenu, type MIME)`, par exemple un reçu en PDF."""
    configured = delivery_configured()
    if not configured and settings.EMAIL_BACKEND not in LOCAL_BACKENDS:
        logger.error("E-mail non envoyé : DEFAULT_FROM_EMAIL n'est pas renseigné.")
        _log(kind=kind, to=to, subject=subject, delivery=EmailDelivery.NOT_CONFIGURED, target=target)
        return EmailDelivery.NOT_CONFIGURED
    try:
        _message(subject=subject, template=template, to=to, context=context, attachments=attachments).send()
    except Exception as exc:  # noqa: BLE001 — l'échec est renvoyé à l'appelant, le détail reste au serveur
        logger.exception("Échec de l'envoi d'un e-mail (%s)", template)
        _log(kind=kind, to=to, subject=subject, delivery=EmailDelivery.FAILED, error=_error_label(exc),
             target=target)  # fmt: skip
        return EmailDelivery.FAILED
    delivery = EmailDelivery.SENT if configured else EmailDelivery.NOT_CONFIGURED
    _log(kind=kind, to=to, subject=subject, delivery=delivery, target=target)
    return delivery


def send_batch(messages, *, kind: str) -> int:
    """Envoie une série d'e-mails sur une seule connexion. `messages` : dicts `subject`, `template`, `to`,
    `context`, `target`. Chaque message est journalisé ; renvoie le nombre remis au serveur d'envoi."""
    configured = delivery_configured()
    if not configured and settings.EMAIL_BACKEND not in LOCAL_BACKENDS:
        for item in messages:
            _log(kind=kind, to=item["to"], subject=item["subject"], delivery=EmailDelivery.NOT_CONFIGURED,
                 target=item.get("target"))  # fmt: skip
        return 0
    sent = 0
    connection = get_connection(fail_silently=False)
    try:
        connection.open()
    except Exception as exc:  # noqa: BLE001
        logger.exception("Connexion au serveur d'envoi impossible")
        for item in messages:
            _log(kind=kind, to=item["to"], subject=item["subject"], delivery=EmailDelivery.FAILED,
                 error=_error_label(exc), target=item.get("target"))  # fmt: skip
        return 0
    try:
        for item in messages:
            target = item.get("target")
            try:
                _message(
                    subject=item["subject"],
                    template=item["template"],
                    to=item["to"],
                    context=item["context"],
                    connection=connection,
                    attachments=item.get("attachments", ()),
                ).send()
            except Exception as exc:  # noqa: BLE001
                logger.exception("Échec de l'envoi d'un e-mail (%s)", item["template"])
                _log(kind=kind, to=item["to"], subject=item["subject"], delivery=EmailDelivery.FAILED,
                     error=_error_label(exc), target=target)  # fmt: skip
                continue
            delivery = EmailDelivery.SENT if configured else EmailDelivery.NOT_CONFIGURED
            sent += delivery == EmailDelivery.SENT
            _log(kind=kind, to=item["to"], subject=item["subject"], delivery=delivery, target=target)
    finally:
        connection.close()
    return sent


def _in_background(func):
    def run():
        try:
            func()
        except Exception:  # noqa: BLE001 — un envoi différé ne doit jamais faire tomber le serveur
            logger.exception("Échec d'un envoi d'e-mails différé")
        finally:
            close_old_connections()

    threading.Thread(target=run, name="eta-mail", daemon=True).start()


def after_commit(func, *, background=False):
    """Exécute l'envoi après la validation de la transaction (rien ne part si l'opération échoue).

    `background` : envoi dans un fil séparé pour ne pas faire attendre l'utilisateur (envois groupés),
    sauf si `EMAIL_SEND_IN_BACKGROUND` est désactivé (tests).
    """
    if background and settings.EMAIL_SEND_IN_BACKGROUND:
        transaction.on_commit(lambda: _in_background(func))
    else:
        transaction.on_commit(func)


def frontend_link(path: str) -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}{path}"


def contact_context() -> dict:
    """Coordonnées de l'académie rappelées en pied de message (vides tant qu'elles manquent)."""
    from .models import AcademySettings

    config = AcademySettings.load()
    phones = [phone for phone in (config.official_phone, config.secondary_phone) if phone]
    return {"phones": phones, "email": config.official_email, "hours": config.opening_hours}
