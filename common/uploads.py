"""Contrôle des fichiers déposés : extension autorisée, contenu réel et taille maximale (paramètre).

L'extension seule ne suffit pas : le début du fichier doit correspondre au format annoncé. Les
fichiers texte, sans signature, doivent être du texte UTF-8 sans octet nul.
"""

from rest_framework import serializers

from common.models import AcademySettings

PDF = (b"%PDF-",)
PNG = (b"\x89PNG\r\n\x1a\n",)
JPEG = (b"\xff\xd8\xff",)
# Formats bureautiques récents (docx, xlsx, pptx, odt…) et archives : conteneur ZIP.
ZIP = (b"PK\x03\x04",)
# Anciens formats Microsoft Office (doc, xls, ppt) : conteneur OLE.
OLE = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)
TEXT = None

IMAGE_OR_PDF = {".pdf": PDF, ".png": PNG, ".jpg": JPEG, ".jpeg": JPEG}

DOCUMENTS = {
    **IMAGE_OR_PDF,
    ".doc": OLE,
    ".xls": OLE,
    ".ppt": OLE,
    ".docx": ZIP,
    ".xlsx": ZIP,
    ".pptx": ZIP,
    ".odt": ZIP,
    ".ods": ZIP,
    ".odp": ZIP,
    ".zip": ZIP,
    ".txt": TEXT,
    ".csv": TEXT,
}


def label(formats) -> str:
    return ", ".join(ext.removeprefix(".").upper() for ext in formats)


def extension_of(name: str, formats) -> str | None:
    name = name.lower()
    return next((ext for ext in formats if name.endswith(ext)), None)


def _looks_like_text(upload) -> bool:
    chunk = upload.read(64 * 1024)
    upload.seek(0)
    if b"\x00" in chunk:
        return False
    try:
        chunk.decode("utf-8")
    except UnicodeDecodeError as error:
        # Un caractère coupé en fin de bloc n'est pas une erreur.
        return error.start >= len(chunk) - 3
    return True


def validate_upload(upload, formats, *, invalid_format_message=None):
    """Lève une erreur de validation si le fichier n'est pas acceptable ; renvoie le fichier sinon."""
    if not upload:
        return None
    extension = extension_of(upload.name, formats)
    if extension is None:
        raise serializers.ValidationError(invalid_format_message or f"Formats acceptés : {label(formats)}.")
    max_mb = AcademySettings.load().max_upload_mb
    if upload.size > max_mb * 1024 * 1024:
        raise serializers.ValidationError(f"Fichier trop volumineux (maximum {max_mb} Mo).")
    if upload.size == 0:
        raise serializers.ValidationError("Le fichier est vide.")
    signatures = formats[extension]
    if signatures is TEXT:
        valid = _looks_like_text(upload)
    else:
        head = upload.read(8)
        upload.seek(0)
        valid = any(head.startswith(signature) for signature in signatures)
    if not valid:
        raise serializers.ValidationError("Le contenu du fichier ne correspond pas à son extension.")
    return upload


def file_type_label(name: str) -> str:
    """Format affiché à côté d'un fichier (« PDF », « DOCX »…)."""
    _, dot, extension = name.rpartition(".")
    return extension.upper() if dot else ""


ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}


def validate_image(image, *, noun="L'image"):
    """Image publique (photo de profil, visuel de formation) : poids et format réel du fichier."""
    if not image:
        return image
    max_mb = AcademySettings.load().max_upload_mb
    if image.size > max_mb * 1024 * 1024:
        raise serializers.ValidationError(f"{noun} ne doit pas dépasser {max_mb} Mo.")
    if getattr(getattr(image, "image", None), "format", None) not in ALLOWED_IMAGE_FORMATS:
        raise serializers.ValidationError("Formats acceptés : JPEG, PNG ou WebP.")
    return image
