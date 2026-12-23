"""Énumérations partagées entre plusieurs applications."""

from django.db import models


class DeliveryMode(models.TextChoices):
    """Modalités de formation (cahier des charges §2.2), codes identiques au frontend."""

    PRESENTIAL = "presentiel", "Présentiel"
    ONLINE = "en-ligne", "En ligne"
    HYBRID = "hybride", "Hybride"


class ContactChannel(models.TextChoices):
    """Canaux d'une prise de contact avec un apprenant : relance de paiement (FIN-008), suivi (DEC-005)."""

    CALL = "call", "Appel"
    WHATSAPP = "whatsapp", "WhatsApp"
    SMS = "sms", "SMS"
    EMAIL = "email", "E-mail"
    IN_PERSON = "in_person", "En personne"


class EmailKind(models.TextChoices):
    """Nature d'un e-mail du journal des envois (COM-005)."""

    TEST = "test", "Message de contrôle"
    INVITATION = "invitation", "Activation du compte"
    PASSWORD_RESET = "password_reset", "Mot de passe oublié"
    LEAD_RECEIVED = "lead_received", "Accusé de réception de préinscription"
    LEAD_ALERT = "lead_alert", "Nouvelle préinscription (équipe)"
    ADMISSION_ACCEPTED = "admission_accepted", "Demande acceptée"
    ADMISSION_WAITING = "admission_waiting", "Demande en liste d'attente"
    ADMISSION_REFUSED = "admission_refused", "Demande non retenue"
    ENROLLMENT_REGISTERED = "enrollment_registered", "Inscription enregistrée"
    ENROLLMENT_CONFIRMED = "enrollment_confirmed", "Inscription confirmée"
    NOTIFICATION = "notification", "Notification de la plateforme"
    RECEIPT = "receipt", "Reçu de paiement"
    CERTIFICATE = "certificate", "Attestation"
    PAYMENT_REMINDER = "payment_reminder", "Rappel avant échéance"
    PAYMENT_OVERDUE = "payment_overdue", "Rappel de retard de paiement"
