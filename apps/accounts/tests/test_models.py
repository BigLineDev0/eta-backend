import pytest
from django.contrib.auth import authenticate
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError

from apps.accounts.choices import StaffFunction, UserKind
from apps.accounts.models import TrainerProfile, User

pytestmark = pytest.mark.django_db


def test_staff_functions_are_created_by_migration():
    names = set(Group.objects.values_list("name", flat=True))
    assert set(StaffFunction.values) <= names


class TestUser:
    def test_email_is_stored_in_lowercase(self, make_user):
        user = make_user(email="Awa.Diop@Exemple.SN")
        assert user.email == "awa.diop@exemple.sn"

    def test_email_is_unique_regardless_of_case(self, make_user):
        make_user(email="awa@exemple.sn")
        with pytest.raises(ValidationError):
            make_user(email="AWA@exemple.sn")

    def test_login_ignores_email_case(self, make_user):
        user = make_user(email="moussa@exemple.sn", password="un-mot-de-passe-solide")
        assert authenticate(username="MOUSSA@exemple.sn", password="un-mot-de-passe-solide") == user

    def test_kind_is_required(self):
        with pytest.raises(ValueError, match="type de compte"):
            User.objects.create_user(email="x@exemple.sn", password="un-mot-de-passe-solide")

    def test_account_without_password_cannot_log_in(self, make_user):
        user = make_user(password=None)
        assert not user.has_usable_password()

    def test_phone_format_is_validated(self, make_user):
        with pytest.raises(ValidationError):
            make_user(phone="abc")
        assert make_user(phone="+221 77 000 00 00").phone == "+221 77 000 00 00"

    def test_password_is_hashed(self, make_user):
        user = make_user(password="un-mot-de-passe-solide")
        assert "un-mot-de-passe-solide" not in user.password

    def test_superuser_is_technical_staff_without_functions(self, superuser):
        assert superuser.kind == UserKind.STAFF
        assert superuser.is_staff and superuser.is_superuser
        assert superuser.functions == []


class TestFunctions:
    def test_staff_functions_are_cumulative(self, make_user):
        user = make_user(kind=UserKind.STAFF, functions=["finance", "pedagogy"])
        assert user.functions == ["finance", "pedagogy"]
        assert user.has_function("finance")
        assert not user.has_function("admin")

    def test_no_function_by_default(self, make_user):
        assert make_user(kind=UserKind.STAFF).functions == []

    def test_non_staff_accounts_never_have_functions(self, make_user):
        user = make_user(kind=UserKind.STUDENT)
        user.groups.add(Group.objects.get(name="admin"))
        assert user.functions == []


def test_trainer_profile_requires_a_trainer_account(make_user):
    profile = TrainerProfile(user=make_user(kind=UserKind.STUDENT))
    with pytest.raises(ValidationError):
        profile.full_clean()
    TrainerProfile(user=make_user(kind=UserKind.TRAINER)).full_clean()
