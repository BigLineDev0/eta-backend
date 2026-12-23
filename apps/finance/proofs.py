"""Contrôle des justificatifs de paiement : PDF, PNG ou JPEG, type réel et taille maximale (paramètre)."""

from common.uploads import IMAGE_OR_PDF, validate_upload


def validate_proof(proof):
    return validate_upload(proof, IMAGE_OR_PDF, invalid_format_message="Formats acceptés : PDF, PNG ou JPEG.")
