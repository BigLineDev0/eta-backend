"""Génération de l'échéancier (REGLES_METIER §5.1). Montants fictifs de test."""

import datetime

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.finance.services import add_months, generate_schedule
from common.exceptions import Conflict


@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        (datetime.date(2027, 1, 5), 1, datetime.date(2027, 2, 5)),
        (datetime.date(2027, 1, 31), 1, datetime.date(2027, 2, 28)),
        (datetime.date(2028, 1, 31), 1, datetime.date(2028, 2, 29)),
        (datetime.date(2027, 1, 31), 2, datetime.date(2027, 3, 31)),
        (datetime.date(2027, 11, 30), 3, datetime.date(2028, 2, 29)),
        (datetime.date(2027, 12, 15), 0, datetime.date(2027, 12, 15)),
    ],
)
def test_add_months(start, months, expected):
    assert add_months(start, months) == expected


class FakeSession:
    start_date = datetime.date(2027, 3, 1)


def enrollment_with(make_enrollment, **terms):
    enrollment = make_enrollment()
    defaults = {
        "registration_fee": 10000,
        "monthly_fee": 7500,
        "installments_count": 3,
        "first_installment_date": datetime.date(2027, 1, 31),
        "registration_fee_due": "on_confirmation",
        "other_fees": [],
        "discount_amount": 0,
        "confirmed_at": timezone.make_aware(datetime.datetime(2026, 12, 20, 10, 0)),
    }
    for field, value in {**defaults, **terms}.items():
        setattr(enrollment, field, value)
    enrollment.save()
    return enrollment


@pytest.mark.django_db
class TestGenerateSchedule:
    def test_registration_then_monthly_installments(self, make_enrollment):
        rows = generate_schedule(enrollment_with(make_enrollment))
        summary = [(r.rank, r.kind, r.label, r.due_date, int(r.amount_due)) for r in rows]
        assert summary == [
            (1, "registration", "Frais d'inscription", datetime.date(2026, 12, 20), 10000),
            (2, "monthly", "Mensualité 1", datetime.date(2027, 1, 31), 7500),
            (3, "monthly", "Mensualité 2", datetime.date(2027, 2, 28), 7500),
            (4, "monthly", "Mensualité 3", datetime.date(2027, 3, 31), 7500),
        ]

    def test_registration_fee_due_the_day_before_start(self, make_enrollment):
        enrollment = enrollment_with(make_enrollment, registration_fee_due="before_start")
        first = generate_schedule(enrollment)[0]
        assert first.due_date == enrollment.session.start_date - datetime.timedelta(days=1)

    def test_other_fees_and_free_registration(self, make_enrollment):
        enrollment = enrollment_with(
            make_enrollment,
            registration_fee=0,
            other_fees=[{"label": "Kit de démarrage", "amount": 5000}, {"label": "Offert", "amount": 0}],
        )
        rows = generate_schedule(enrollment)
        assert [(r.kind, r.label, int(r.amount_due)) for r in rows][:1] == [
            ("other", "Kit de démarrage", 5000)
        ]
        assert [r.kind for r in rows] == ["other", "monthly", "monthly", "monthly"]

    def test_discount_is_taken_from_the_last_installments(self, make_enrollment):
        rows = generate_schedule(enrollment_with(make_enrollment, discount_amount=9000))
        # 9 000 : la mensualité 3 (7 500) disparaît, la mensualité 2 perd les 1 500 restants.
        assert [int(r.amount_due) for r in rows if r.kind == "monthly"] == [7500, 6000]
        assert [r.label for r in rows] == ["Frais d'inscription", "Mensualité 1", "Mensualité 2"]

    def test_discount_larger_than_monthly_total_is_refused(self, make_enrollment):
        with pytest.raises(ValidationError):
            generate_schedule(enrollment_with(make_enrollment, discount_amount=30000))

    def test_no_monthly_installments_without_count(self, make_enrollment):
        rows = generate_schedule(enrollment_with(make_enrollment, installments_count=0))
        assert [r.kind for r in rows] == ["registration"]

    def test_generated_only_once(self, make_enrollment):
        enrollment = enrollment_with(make_enrollment)
        generate_schedule(enrollment)
        with pytest.raises(Conflict):
            generate_schedule(enrollment)
