"""Matrice des permissions des routes de comptes et du journal d'audit, profil par profil."""

import pytest
from django.core import mail

from apps.accounts.choices import UserKind
from apps.accounts.models import TrainerProfile, User
from common.audit import record_audit
from common.models import AuditLog

pytestmark = pytest.mark.django_db

USERS = "/api/v1/accounts/users/"
AUDIT = "/api/v1/audit-logs/"

PROFILES = {
    "student": (UserKind.STUDENT, []),
    "trainer": (UserKind.TRAINER, []),
    "staff_sans_fonction": (UserKind.STAFF, []),
    "pedagogy": (UserKind.STAFF, ["pedagogy"]),
    "finance": (UserKind.STAFF, ["finance"]),
    "admin": (UserKind.STAFF, ["admin"]),
    "manager": (UserKind.STAFF, ["finance", "pedagogy"]),
}


@pytest.fixture
def profile(make_user):
    def _profile(name):
        kind, functions = PROFILES[name]
        return make_user(kind=kind, functions=functions)

    return _profile


@pytest.fixture
def admin(profile):
    return profile("admin")


def test_anonymous_visitor_gets_401(api_client):
    assert api_client.get(USERS).status_code == 401
    assert api_client.get(AUDIT).status_code == 401


@pytest.mark.parametrize(
    ("name", "users_list", "audit_list", "create"),
    [
        ("student", 403, 403, 403),
        ("trainer", 403, 403, 403),
        ("staff_sans_fonction", 403, 403, 403),
        ("pedagogy", 200, 403, 403),
        ("finance", 200, 403, 403),
        ("admin", 200, 200, 201),
        ("manager", 200, 403, 403),
    ],
)
def test_access_matrix(client_for, profile, name, users_list, audit_list, create):
    client = client_for(profile(name))
    assert client.get(USERS).status_code == users_list
    assert client.get(AUDIT).status_code == audit_list
    payload = {"email": f"nouveau-{name}@exemple.sn", "first_name": "N", "last_name": "N", "role": "trainer"}
    assert client.post(USERS, payload).status_code == create


def test_limited_view_hides_personal_and_account_details(client_for, profile, make_user):
    make_user(phone="+221 77 000 00 00")
    row = client_for(profile("finance")).get(USERS).json()["results"][0]
    assert set(row) == {"id", "email", "first_name", "last_name", "kind", "role", "functions", "is_active"}


def test_admin_view_never_contains_password(client_for, admin):
    row = client_for(admin).get(USERS).json()["results"][0]
    assert "password" not in row
    assert "phone" in row and "must_set_password" in row


def test_unknown_account_is_404(client_for, admin):
    assert client_for(admin).get(f"{USERS}999999/").status_code == 404


def test_unknown_api_route_answers_json_404(api_client):
    response = api_client.get("/api/v1/route-inexistante/")
    assert response.status_code == 404
    assert response.json() == {"detail": "Non trouvé.", "code": "not_found"}


class TestCreate:
    def test_creates_invited_account_with_audit(self, client_for, admin, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            response = client_for(admin).post(
                USERS,
                {
                    "email": "Khady.Faye@Exemple.sn",
                    "first_name": "Khady",
                    "last_name": "Faye",
                    "role": "manager",
                },
                format="json",
            )
        assert response.status_code == 201, response.json()
        body = response.json()
        assert body["email"] == "khady.faye@exemple.sn"
        assert body["role"] == "manager"
        assert body["functions"] == ["finance", "pedagogy"]
        assert body["must_set_password"] is True

        user = User.objects.get(pk=body["id"])
        assert not user.has_usable_password()
        assert len(mail.outbox) == 1
        assert "/mot-de-passe/definir?uid=" in mail.outbox[0].body
        actions = set(AuditLog.objects.filter(actor=admin).values_list("action", flat=True))
        assert actions == {"user.create", "user.functions.change"}

    def test_trainer_gets_a_profile(self, client_for, admin):
        response = client_for(admin).post(
            USERS, {"email": "f@exemple.sn", "first_name": "F", "last_name": "F", "role": "trainer"}
        )
        assert response.json()["role"] == "trainer"
        assert TrainerProfile.objects.filter(user_id=response.json()["id"]).exists()

    def test_student_accounts_are_not_created_here(self, client_for, admin):
        response = client_for(admin).post(
            USERS, {"email": "a@exemple.sn", "first_name": "A", "last_name": "A", "role": "student"}
        )
        assert response.status_code == 400
        assert "role" in response.json()

    def test_admin_account(self, client_for, admin):
        response = client_for(admin).post(
            USERS, {"email": "d@exemple.sn", "first_name": "D", "last_name": "D", "role": "admin"}
        )
        assert response.status_code == 201
        assert response.json()["functions"] == ["admin"]
        assert response.json()["role"] == "admin"

    def test_unknown_role(self, client_for, admin):
        response = client_for(admin).post(
            USERS, {"email": "x@exemple.sn", "first_name": "X", "last_name": "X", "role": "direction"}
        )
        assert response.status_code == 400

    def test_duplicate_email(self, client_for, admin, make_user):
        make_user(email="pris@exemple.sn")
        response = client_for(admin).post(
            USERS, {"email": "PRIS@exemple.sn", "first_name": "P", "last_name": "P", "kind": "staff"}
        )
        assert response.status_code == 400
        assert "email" in response.json()


class TestUpdate:
    def test_identity_change_is_audited_and_kind_is_frozen(self, client_for, admin, make_user):
        user = make_user(kind=UserKind.STUDENT)
        response = client_for(admin).patch(
            f"{USERS}{user.pk}/", {"last_name": "Ndiaye", "kind": "staff"}, format="json"
        )
        assert response.status_code == 200
        user.refresh_from_db()
        assert user.last_name == "Ndiaye" and user.kind == UserKind.STUDENT
        entry = AuditLog.objects.get(action="user.update")
        assert entry.after == {"last_name": "Ndiaye"}

    def test_pedagogy_cannot_edit(self, client_for, profile, make_user):
        user = make_user()
        response = client_for(profile("pedagogy")).patch(
            f"{USERS}{user.pk}/", {"last_name": "X"}, format="json"
        )
        assert response.status_code == 403


class TestActivation:
    def test_deactivation_requires_reason(self, client_for, admin, make_user):
        user = make_user()
        response = client_for(admin).post(f"{USERS}{user.pk}/deactivate/", {})
        assert response.status_code == 400
        assert response.json()["code"] == "invalid"

    def test_deactivation_and_reactivation(self, client_for, admin, make_user):
        user = make_user()
        client = client_for(admin)
        response = client.post(f"{USERS}{user.pk}/deactivate/", {"reason": "Abandon confirmé par écrit"})
        assert response.status_code == 200
        assert response.json()["is_active"] is False
        assert client.post(f"{USERS}{user.pk}/activate/", {}).json()["is_active"] is True
        assert list(AuditLog.objects.values_list("action", flat=True).order_by("id")) == [
            "user.deactivate",
            "user.reactivate",
        ]

    def test_admin_cannot_deactivate_self(self, client_for, admin):
        response = client_for(admin).post(f"{USERS}{admin.pk}/deactivate/", {"reason": "Test"})
        assert response.status_code == 400
        admin.refresh_from_db()
        assert admin.is_active

    def test_technical_accounts_are_protected(self, client_for, admin, superuser):
        response = client_for(admin).post(f"{USERS}{superuser.pk}/deactivate/", {"reason": "Test"})
        assert response.status_code == 403
        superuser.refresh_from_db()
        assert superuser.is_active

    def test_technical_accounts_are_flagged_for_the_screen(self, client_for, admin, superuser):
        rows = {row["id"]: row for row in client_for(admin).get(USERS).json()["results"]}
        assert rows[superuser.pk]["is_technical"] is True
        assert rows[admin.pk]["is_technical"] is False


class TestFunctions:
    def test_change_functions(self, client_for, admin, make_user):
        user = make_user(kind=UserKind.STAFF, functions=["pedagogy"])
        response = client_for(admin).post(
            f"{USERS}{user.pk}/functions/", {"functions": ["pedagogy", "finance"], "reason": "Promotion"}
        )
        assert response.status_code == 200
        assert response.json()["functions"] == ["finance", "pedagogy"]
        assert AuditLog.objects.get(action="user.functions.change").reason == "Promotion"

    def test_unknown_function(self, client_for, admin, make_user):
        user = make_user(kind=UserKind.STAFF)
        response = client_for(admin).post(f"{USERS}{user.pk}/functions/", {"functions": ["superadmin"]})
        assert response.status_code == 400

    def test_admin_cannot_remove_own_admin_function(self, client_for, admin):
        response = client_for(admin).post(f"{USERS}{admin.pk}/functions/", {"functions": ["pedagogy"]})
        assert response.status_code == 400
        assert admin.functions == ["admin"]

    def test_role_sent_by_client_is_ignored(self, client_for, profile):
        """Le rôle n'est jamais lu dans la requête : seul le compte authentifié compte."""
        finance = profile("finance")
        response = client_for(finance).post(
            f"{USERS}{finance.pk}/functions/", {"functions": ["admin"]}, HTTP_X_ROLE="admin"
        )
        assert response.status_code == 403
        assert finance.functions == ["finance"]


def test_filters_by_role_and_activation(client_for, admin, profile, make_user):
    profile("manager")
    profile("trainer")
    make_user(kind=UserKind.TRAINER, password=None, must_set_password=True)
    client = client_for(admin)
    count = lambda **params: client.get(USERS, params).json()["count"]  # noqa: E731
    assert count(role="admin") == 1 and count(role="manager") == 1 and count(role="trainer") == 2
    assert count(role="trainer", invitation_pending="true") == 1


class TestRole:
    def test_manager_becomes_admin_and_back(self, client_for, admin, profile):
        manager = profile("manager")
        client = client_for(admin)
        response = client.post(f"{USERS}{manager.pk}/role/", {"role": "admin", "reason": "Direction"})
        assert response.status_code == 200
        assert response.json()["role"] == "admin" and response.json()["functions"] == ["admin"]
        response = client.post(f"{USERS}{manager.pk}/role/", {"role": "manager"})
        assert response.json()["functions"] == ["finance", "pedagogy"]
        changes = AuditLog.objects.filter(action="user.functions.change", target_id=manager.pk)
        assert changes.count() == 2 and changes.filter(reason="Direction").exists()

    def test_free_trainer_joins_the_team(self, client_for, admin, make_trainer):
        """Décision du 22/12/2026 : un formateur sans affectation en cours peut passer dans l'équipe."""
        trainer = make_trainer().user
        response = client_for(admin).post(
            f"{USERS}{trainer.pk}/role/", {"role": "manager", "reason": "Recrutement"}
        )
        assert response.status_code == 200
        assert response.json()["role"] == "manager"
        trainer.refresh_from_db()
        assert trainer.kind == UserKind.STAFF and trainer.functions == ["finance", "pedagogy"]
        assert TrainerProfile.objects.get(user=trainer).status == "inactive"
        assert not TrainerProfile.objects.current().filter(user=trainer).exists()
        log = AuditLog.objects.get(action="user.role.change", target_id=trainer.pk)
        assert log.before == {"role": "trainer"} and log.after == {"role": "manager"}
        assert log.reason == "Recrutement"

    def test_assigned_trainer_keeps_role(self, client_for, admin, make_trainer, make_cohort, make_seance):
        import datetime

        from django.utils import timezone

        profile_ = make_trainer()
        make_cohort(trainer=profile_)
        make_seance(trainer=profile_, starts_at=timezone.now() + datetime.timedelta(days=3))
        response = client_for(admin).post(f"{USERS}{profile_.user.pk}/role/", {"role": "admin"})
        assert response.status_code == 409
        assert response.json()["code"] == "trainer_assigned"
        assert "1 affectation en cours et 1 séance à venir" in response.json()["detail"]
        profile_.user.refresh_from_db()
        assert profile_.user.kind == UserKind.TRAINER

    def test_manager_becomes_trainer_and_back(self, client_for, admin, profile):
        manager = profile("manager")
        client = client_for(admin)
        response = client.post(f"{USERS}{manager.pk}/role/", {"role": "trainer"})
        assert response.status_code == 200 and response.json()["role"] == "trainer"
        manager.refresh_from_db()
        assert manager.kind == UserKind.TRAINER and manager.functions == []
        assert not manager.groups.exists()
        assert TrainerProfile.objects.current().get(user=manager).status == "active"
        response = client.post(f"{USERS}{manager.pk}/role/", {"role": "manager"})
        assert response.status_code == 200
        response = client.post(f"{USERS}{manager.pk}/role/", {"role": "trainer"})
        assert response.status_code == 200
        assert TrainerProfile.objects.filter(user=manager).count() == 1
        assert TrainerProfile.objects.get(user=manager).status == "active"

    def test_admin_to_trainer_keeps_one_admin(self, client_for, admin, profile):
        response = client_for(admin).post(f"{USERS}{admin.pk}/role/", {"role": "trainer"})
        assert response.status_code == 400
        other = profile("admin")
        response = client_for(admin).post(f"{USERS}{other.pk}/role/", {"role": "trainer"})
        assert response.status_code == 200

    def test_student_role_never_changes(self, client_for, admin, make_user):
        student = make_user(kind=UserKind.STUDENT)
        for role in ("manager", "trainer", "student"):
            response = client_for(admin).post(f"{USERS}{student.pk}/role/", {"role": role})
            assert response.status_code == 400
        student.refresh_from_db()
        assert student.kind == UserKind.STUDENT

    def test_former_trainer_cannot_be_assigned(self, client_for, admin, make_trainer, make_cohort):
        trainer = make_trainer().user
        client_for(admin).post(f"{USERS}{trainer.pk}/role/", {"role": "manager"})
        cohort = make_cohort()
        former = TrainerProfile.objects.get(user=trainer)
        response = client_for(admin).post(
            f"/api/v1/cohorts/{cohort.pk}/trainers/", {"trainer": former.pk, "start_date": "2027-01-11"}
        )
        assert response.status_code == 400

    def test_only_admin_changes_roles(self, client_for, profile):
        manager = profile("manager")
        response = client_for(manager).post(f"{USERS}{manager.pk}/role/", {"role": "admin"})
        assert response.status_code == 403

    def test_own_admin_role_is_kept(self, client_for, admin):
        response = client_for(admin).post(f"{USERS}{admin.pk}/role/", {"role": "manager"})
        assert response.status_code == 400
        assert admin.functions == ["admin"]

    def test_last_active_admin_is_kept(self, admin, profile):
        from django.core.exceptions import ValidationError

        from apps.accounts import services

        with pytest.raises(ValidationError):
            services.set_role(actor=None, user=admin, role="manager")
        with pytest.raises(ValidationError):
            services.deactivate(actor=None, user=admin, reason="Départ")
        other = profile("admin")
        services.deactivate(actor=other, user=admin, reason="Départ")
        admin.refresh_from_db()
        assert not admin.is_active


class TestInvitationLink:
    def test_admin_gets_a_link_that_activates_the_account(self, api_client, client_for, admin, make_user):
        import re

        invited = make_user(kind=UserKind.TRAINER, password=None, must_set_password=True)
        response = client_for(admin).post(f"{USERS}{invited.pk}/invitation-link/")
        assert response.status_code == 200
        body = response.json()
        assert "/mot-de-passe/definir?uid=" in body["link"] and body["validity"] == "7 jours"
        entry = AuditLog.objects.get(action="user.invitation.link", target_id=invited.pk)
        assert entry.actor == admin and "token" not in str(entry.after or "")

        params = dict(re.findall(r"[?&](uid|token)=([^&\s]+)", body["link"]))
        confirm = "/api/v1/auth/password/reset/confirm/"
        assert api_client.post(confirm, {**params, "new_password": "mon-premier-mot-42"}).status_code == 200
        # Le lien ne sert qu'une fois.
        assert api_client.post(confirm, {**params, "new_password": "un-autre-mot-42"}).status_code == 400

    def test_manager_only_for_students(self, client_for, profile, make_user):
        student = make_user(kind=UserKind.STUDENT, password=None, must_set_password=True)
        trainer = make_user(kind=UserKind.TRAINER, password=None, must_set_password=True)
        client = client_for(profile("manager"))
        assert client.post(f"{USERS}{student.pk}/invitation-link/").status_code == 200
        assert client.post(f"{USERS}{trainer.pk}/invitation-link/").status_code == 403
        assert client_for(profile("trainer")).post(f"{USERS}{student.pk}/invitation-link/").status_code == 403

    def test_refused_once_activated_or_inactive(self, client_for, admin, make_user):
        client = client_for(admin)
        response = client.post(f"{USERS}{make_user().pk}/invitation-link/")
        assert response.status_code == 409 and response.json()["code"] == "already_activated"
        inactive = make_user(password=None, must_set_password=True, is_active=False)
        assert client.post(f"{USERS}{inactive.pk}/invitation-link/").json()["code"] == "inactive_account"


class BrokenBackend:
    def __init__(self, *args, **kwargs):
        pass

    def send_messages(self, messages):
        raise OSError("serveur injoignable")


class TestInvitation:
    def test_finance_can_resend_invitation(
        self, client_for, profile, make_user, django_capture_on_commit_callbacks
    ):
        invited = make_user(password=None, must_set_password=True)
        with django_capture_on_commit_callbacks(execute=True):
            response = client_for(profile("finance")).post(f"{USERS}{invited.pk}/send-invitation/")
        assert response.status_code == 202
        assert len(mail.outbox) == 1
        assert response.json()["invitation_email"] == "sent"
        entry = AuditLog.objects.get(action="user.invitation.send", target_id=invited.pk)
        assert entry.after == {"delivery": "sent"}

    def test_email_has_text_and_html_versions(self, client_for, admin):
        response = client_for(admin).post(
            USERS, {"email": "f@exemple.sn", "first_name": "Fatou", "last_name": "F", "role": "trainer"}
        )
        assert response.status_code == 201, response.json()
        assert response.json()["invitation_email"] == "sent"
        message = mail.outbox[0]
        html, mimetype = message.alternatives[0]
        assert mimetype == "text/html"
        assert "compte formateur" in message.body and "compte formateur" in html
        assert "/mot-de-passe/definir?uid=" in html

    @pytest.mark.parametrize(
        ("backend", "sender", "expected"),
        [
            ("django.core.mail.backends.console.EmailBackend", "a@exemple.sn", "not_configured"),
            ("django.core.mail.backends.locmem.EmailBackend", "", "not_configured"),
            ("apps.accounts.tests.test_users_api.BrokenBackend", "a@exemple.sn", "failed"),
        ],
    )
    def test_undelivered_email_is_reported(self, client_for, admin, settings, backend, sender, expected):
        """Le compte est créé, mais l'interface sait que l'e-mail n'est pas parti."""
        settings.EMAIL_BACKEND, settings.DEFAULT_FROM_EMAIL = backend, sender
        response = client_for(admin).post(
            USERS, {"email": "g@exemple.sn", "first_name": "G", "last_name": "G", "role": "trainer"}
        )
        assert response.status_code == 201
        assert response.json()["invitation_email"] == expected
        assert User.objects.filter(email="g@exemple.sn").exists()

    def test_not_for_activated_accounts(self, client_for, admin, make_user):
        response = client_for(admin).post(f"{USERS}{make_user().pk}/send-invitation/")
        assert response.status_code == 409
        assert response.json()["code"] == "already_activated"

    def test_invitation_link_activates_account(
        self, api_client, client_for, admin, django_capture_on_commit_callbacks
    ):
        import re

        with django_capture_on_commit_callbacks(execute=True):
            client_for(admin).post(
                USERS, {"email": "inv@exemple.sn", "first_name": "I", "last_name": "I", "role": "manager"}
            )
        params = dict(re.findall(r"[?&](uid|token)=([^&\s]+)", mail.outbox[0].body))
        response = api_client.post(
            "/api/v1/auth/password/reset/confirm/", {**params, "new_password": "mon-premier-mot-42"}
        )
        assert response.status_code == 200
        user = User.objects.get(email="inv@exemple.sn")
        assert user.must_set_password is False
        assert user.check_password("mon-premier-mot-42")


class TestAuditLogApi:
    def test_filters(self, client_for, admin, make_user):
        target = make_user()
        record_audit(actor=admin, action="user.deactivate", target=target, reason="A")
        record_audit(actor=admin, action="user.reactivate", target=target)
        client = client_for(admin)
        results = client.get(AUDIT, {"action": "user.deactivate"}).json()["results"]
        assert [r["action"] for r in results] == ["user.deactivate"]
        assert results[0]["actor"] == {"id": admin.pk, "name": str(admin)}
        assert "ip_address" not in results[0]
        assert client.get(AUDIT, {"target_id": target.pk, "from": "2000-01-01"}).json()["count"] == 2
        assert client.get(AUDIT, {"to": "2000-01-01"}).json()["count"] == 0

    def test_read_only(self, client_for, admin):
        entry = record_audit(actor=None, action="system.check")
        client = client_for(admin)
        # Action non déclarée : refusée par la permission (fermé par défaut) avant même la méthode.
        assert client.delete(f"{AUDIT}{entry.pk}/").status_code == 403
        assert client.post(AUDIT, {"action": "faux"}).status_code == 403
        assert AuditLog.objects.filter(pk=entry.pk).exists()
