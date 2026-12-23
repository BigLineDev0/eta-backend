import pytest
from django.urls import reverse
from django.utils import timezone

from apps.finance import services
from apps.finance.models import PaymentMethod

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client, superuser):
    client.force_login(superuser)
    return client


def test_payments_read_only_and_methods_not_deletable(admin_client, confirmed_enrollment):
    enrollment = confirmed_enrollment()
    payment = services.record_payment(
        actor=None, enrollment=enrollment, amount=1000, paid_on=timezone.localdate(),
        method=PaymentMethod.objects.get(code="cash"),
    )  # fmt: skip
    for name in ("payment", "installment", "receipt", "refund", "paymentreminder", "paymentmethod"):
        assert admin_client.get(reverse(f"admin:finance_{name}_changelist")).status_code == 200
    change_url = reverse("admin:finance_payment_change", args=[payment.pk])
    assert admin_client.get(change_url).status_code == 200
    assert admin_client.post(change_url, {"amount": 5}).status_code == 403
    assert admin_client.get(reverse("admin:finance_payment_add")).status_code == 403
    cash = PaymentMethod.objects.get(code="cash")
    assert admin_client.get(reverse("admin:finance_paymentmethod_delete", args=[cash.pk])).status_code == 403
    payment.refresh_from_db()
    assert payment.amount == 1000
