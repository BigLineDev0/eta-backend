import pytest
from django.contrib.admin.sites import site
from django.contrib.auth.models import Group
from django.urls import reverse

from apps.accounts.choices import UserKind
from apps.accounts.models import User
from common.audit import record_audit
from common.models import AuditLog, AuditSource

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client, superuser):
    client.force_login(superuser)
    return client


def change_payload(user, **overrides):
    data = {
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "phone": user.phone,
        "kind": user.kind,
        "is_active": "on" if user.is_active else "",
        "functions": user.functions,
        "audit_reason": "",
    }
    data.update(overrides)
    return {key: value for key, value in data.items() if value not in ("", None)}


def test_function_groups_are_not_editable_in_admin():
    assert Group not in site._registry


def test_create_account_with_functions_is_audited(admin_client, superuser):
    response = admin_client.post(
        reverse("admin:accounts_user_add"),
        {
            "email": "Fatou.Sarr@exemple.sn",
            "first_name": "Fatou",
            "last_name": "Sarr",
            "kind": UserKind.STAFF,
            "functions": ["finance"],
            "usable_password": "false",
        },
    )
    assert response.status_code == 302, response.context["adminform"].form.errors
    user = User.objects.get(email="fatou.sarr@exemple.sn")
    assert user.functions == ["finance"]
    assert user.must_set_password is True
    assert not user.has_usable_password()
    actions = set(AuditLog.objects.filter(actor=superuser).values_list("action", flat=True))
    assert actions == {"user.create", "user.functions.change"}
    assert set(AuditLog.objects.values_list("source", flat=True)) == {AuditSource.ADMIN}


def test_functions_cannot_be_given_to_a_student(admin_client, make_user):
    student = make_user(kind=UserKind.STUDENT)
    url = reverse("admin:accounts_user_change", args=[student.pk])
    response = admin_client.post(url, change_payload(student, functions=["admin"]))
    assert response.status_code == 200
    assert "functions" in response.context["adminform"].form.errors
    assert student.functions == []


def test_deactivation_from_admin_requires_reason_and_is_audited(admin_client, make_user, superuser):
    user = make_user()
    url = reverse("admin:accounts_user_change", args=[user.pk])

    response = admin_client.post(url, change_payload(user, is_active=""))
    assert response.status_code == 200
    assert "audit_reason" in response.context["adminform"].form.errors
    user.refresh_from_db()
    assert user.is_active

    response = admin_client.post(url, change_payload(user, is_active="", audit_reason="Départ de l'académie"))
    assert response.status_code == 302
    user.refresh_from_db()
    assert not user.is_active
    assert user.deactivated_by == superuser
    assert AuditLog.objects.get(action="user.deactivate").reason == "Départ de l'académie"


def test_accounts_cannot_be_deleted(admin_client, make_user):
    user = make_user()
    response = admin_client.post(reverse("admin:accounts_user_delete", args=[user.pk]), {"post": "yes"})
    assert response.status_code == 403
    assert User.objects.filter(pk=user.pk).exists()


def test_forced_password_reset_is_audited(admin_client, make_user):
    user = make_user()
    url = reverse("admin:auth_user_password_change", args=[user.pk])
    response = admin_client.post(
        url,
        {"password1": "nouveau-mot-de-passe-42", "password2": "nouveau-mot-de-passe-42"},
    )
    assert response.status_code == 302
    assert AuditLog.objects.filter(action="user.password.force_reset", target_id=user.pk).exists()


def test_audit_log_is_read_only_in_admin(admin_client):
    entry = record_audit(actor=None, action="system.check")
    change_url = reverse("admin:common_auditlog_change", args=[entry.pk])
    assert admin_client.get(change_url).status_code == 200
    assert admin_client.post(change_url, {"reason": "modifié"}).status_code == 403
    delete_url = reverse("admin:common_auditlog_delete", args=[entry.pk])
    assert admin_client.post(delete_url, {"post": "yes"}).status_code == 403
    assert admin_client.get(reverse("admin:common_auditlog_add")).status_code == 403
