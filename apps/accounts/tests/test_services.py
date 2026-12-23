import pytest
from django.core.exceptions import ValidationError

from apps.accounts import services
from apps.accounts.choices import UserKind
from common.models import AuditLog

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_actor(make_user):
    return make_user(kind=UserKind.STAFF, functions=["admin"])


class TestSetFunctions:
    def test_change_is_applied_and_audited(self, admin_actor, make_user):
        user = make_user(kind=UserKind.STAFF, functions=["pedagogy"])
        assert services.set_functions(actor=admin_actor, user=user, codes=["finance", "pedagogy"])
        assert user.functions == ["finance", "pedagogy"]
        entry = AuditLog.objects.get(action="user.functions.change")
        assert entry.actor == admin_actor
        assert entry.before == {"functions": ["pedagogy"]}
        assert entry.after == {"functions": ["finance", "pedagogy"]}

    def test_unchanged_functions_write_nothing(self, admin_actor, make_user):
        user = make_user(kind=UserKind.STAFF, functions=["finance"])
        assert not services.set_functions(actor=admin_actor, user=user, codes=["finance"])
        assert not AuditLog.objects.exists()

    def test_functions_are_refused_for_students_and_trainers(self, admin_actor, make_user):
        for kind in (UserKind.STUDENT, UserKind.TRAINER):
            with pytest.raises(ValidationError):
                services.set_functions(actor=admin_actor, user=make_user(kind=kind), codes=["admin"])

    def test_unknown_function_is_refused(self, admin_actor, make_user):
        with pytest.raises(ValidationError):
            services.set_functions(actor=admin_actor, user=make_user(kind=UserKind.STAFF), codes=["root"])


class TestActivation:
    def test_deactivation_requires_a_reason(self, admin_actor, make_user):
        user = make_user()
        with pytest.raises(ValidationError):
            services.deactivate(actor=admin_actor, user=user, reason="  ")
        user.refresh_from_db()
        assert user.is_active

    def test_deactivation_is_traced(self, admin_actor, make_user):
        user = make_user()
        services.deactivate(actor=admin_actor, user=user, reason="Demande de l'apprenant")
        user.refresh_from_db()
        assert not user.is_active
        assert user.deactivated_by == admin_actor
        assert user.deactivated_at is not None
        entry = AuditLog.objects.get(action="user.deactivate")
        assert entry.reason == "Demande de l'apprenant"

    def test_reactivation_clears_deactivation_fields(self, admin_actor, make_user):
        user = make_user()
        services.deactivate(actor=admin_actor, user=user, reason="Erreur de saisie")
        services.reactivate(actor=admin_actor, user=user)
        user.refresh_from_db()
        assert user.is_active
        assert user.deactivated_at is None and user.deactivated_by is None
        assert AuditLog.objects.filter(action="user.reactivate").exists()
