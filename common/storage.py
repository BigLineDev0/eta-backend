"""Stockage des fichiers privés (ARCHITECTURE_TECHNIQUE §7) : justificatifs, rendus, PDF.

Les fichiers sont écrits sous `PRIVATE_MEDIA_ROOT`, hors de la racine servie publiquement : ils
n'ont pas d'URL et ne sont transmis que par une vue qui vérifie les droits.
"""

import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible


@deconstructible
class PrivateStorage(FileSystemStorage):
    """Emplacement lu à chaque accès : les tests peuvent le rediriger vers un dossier temporaire."""

    def __init__(self):
        super().__init__(base_url=None)

    @property
    def base_location(self):
        return settings.PRIVATE_MEDIA_ROOT

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    def url(self, name):
        raise ValueError("Un fichier privé n'a pas d'URL publique.")


private_storage = PrivateStorage()
