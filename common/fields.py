from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models


class AmountField(models.DecimalField):
    """Montant en francs CFA (XOF), sans décimales, jamais négatif (ARCHITECTURE_TECHNIQUE §4)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_digits", 12)
        kwargs.setdefault("decimal_places", 0)
        kwargs.setdefault("validators", [MinValueValidator(Decimal("0"))])
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        for key, default in (("max_digits", 12), ("decimal_places", 0)):
            if kwargs.get(key) == default:
                kwargs.pop(key)
        kwargs.pop("validators", None)
        return name, path, args, kwargs
