import io
import os
import re

import pytest
from django.core import mail
from django.test import override_settings
from PIL import Image
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts import services
from apps.accounts.choices import UserKind
from common.models import AcademySettings

pytestmark = pytest.mark.django_db

PASSWORD = "mot-de-passe-de-test-42"
LOGIN = "/api/v1/auth/login/"
REFRESH = "/api/v1/auth/refresh/"
LOGOUT = "/api/v1/auth/logout/"
ME = "/api/v1/auth/me/"


def csrf_client():
    """Client qui applique la vérification CSRF comme un navigateur."""
    client = APIClient(enforce_csrf_checks=True)
    token = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
    client.credentials(HTTP_X_CSRFTOKEN=token)
    return client


def login(client, user, password=PASSWORD):
    return client.post(LOGIN, {"email": user.email, "password": password}, format="json")


def png(size=(10, 10), fmt="PNG"):
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, fmt)
    buffer.seek(0)
    buffer.name = f"photo.{fmt.lower()}"
    return buffer


class TestCsrf:
    def test_csrf_endpoint_sets_readable_cookie_and_returns_token(self, api_client):
        response = api_client.get("/api/v1/auth/csrf/")
        assert response.status_code == 200
        cookie = response.cookies["csrftoken"]
        assert not cookie["httponly"]
        assert response.json()["csrf_token"]

    def test_login_without_csrf_token_is_refused(self, make_user):
        user = make_user()
        client = APIClient(enforce_csrf_checks=True)
        response = login(client, user)
        assert response.status_code == 403
        assert response.json()["code"] == "csrf_failed"


class TestLogin:
    def test_success_sets_httponly_cookies_and_returns_profile(self, make_user):
        user = make_user(kind=UserKind.STAFF, functions=["finance"])
        response = login(csrf_client(), user)
        assert response.status_code == 200

        access, refresh = response.cookies["eta_access"], response.cookies["eta_refresh"]
        assert access["httponly"] and refresh["httponly"]
        assert access["path"] == "/api/"
        assert refresh["path"] == "/api/v1/auth/"
        assert access["samesite"] == refresh["samesite"] == "Lax"

        body = response.json()
        assert body["email"] == user.email
        assert body["kind"] == "staff"
        assert body["functions"] == ["finance"]
        assert "payment.record" in body["permissions"]
        assert body["home"] == "/espace/equipe"
        assert "password" not in body and "access" not in body and "refresh" not in body

    def test_email_case_is_ignored(self, make_user):
        user = make_user(email="awa@exemple.sn")
        response = csrf_client().post(LOGIN, {"email": "AWA@Exemple.sn", "password": PASSWORD})
        assert response.status_code == 200, response.json()
        assert response.json()["id"] == user.pk

    @pytest.mark.parametrize("case", ["wrong_password", "unknown_email", "inactive", "no_password_yet"])
    def test_failures_all_look_the_same(self, make_user, case):
        email, password = "compte@exemple.sn", PASSWORD
        if case == "wrong_password":
            make_user(email=email)
            password = "pas-le-bon-mot-de-passe"
        elif case == "inactive":
            make_user(email=email, is_active=False)
        elif case == "no_password_yet":
            make_user(email=email, password=None, must_set_password=True)

        response = csrf_client().post(LOGIN, {"email": email, "password": password})
        assert response.status_code == 400
        assert response.json() == {
            "detail": "Adresse e-mail ou mot de passe incorrect.",
            "code": "invalid_credentials",
        }
        assert "eta_access" not in response.cookies


class TestCookieAuthentication:
    def test_me_requires_authentication(self, api_client):
        response = api_client.get(ME)
        assert response.status_code == 401
        assert response.json()["code"] == "not_authenticated"

    def test_me_with_cookie(self, make_user):
        user = make_user()
        client = csrf_client()
        login(client, user)
        assert client.get(ME).json()["id"] == user.pk

    def test_invalid_cookie_is_treated_as_anonymous(self, api_client):
        api_client.cookies["eta_access"] = "jeton-altéré"
        assert api_client.get(ME).status_code == 401
        # Une route publique reste accessible malgré un cookie périmé.
        assert api_client.get("/api/v1/health/").status_code == 200

    def test_cookie_writes_require_csrf_header(self, make_user):
        user = make_user()
        client = csrf_client()
        login(client, user)
        client.credentials()  # retire l'en-tête X-CSRFToken
        response = client.patch(ME, {"phone": "+221 77 000 00 00"}, format="json")
        assert response.status_code == 403
        assert response.json()["code"] == "csrf_failed"

    def test_bearer_header_works_without_csrf(self, make_user):
        user = make_user()
        client = APIClient(enforce_csrf_checks=True)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
        assert client.patch(ME, {"phone": "+221 77 000 00 00"}, format="json").status_code == 200

    def test_deactivated_account_is_rejected_immediately(self, make_user):
        user, admin = make_user(), make_user(kind=UserKind.STAFF, functions=["admin"])
        client = csrf_client()
        login(client, user)
        services.deactivate(actor=admin, user=user, reason="Test")
        assert client.get(ME).status_code == 401
        assert client.post(REFRESH).status_code == 401


class TestRefreshAndLogout:
    def test_refresh_rotates_and_old_token_cannot_be_reused(self, make_user):
        user = make_user()
        client = csrf_client()
        old_refresh = login(client, user).cookies["eta_refresh"].value

        response = client.post(REFRESH)
        assert response.status_code == 204
        assert response.cookies["eta_refresh"].value != old_refresh

        thief = csrf_client()
        thief.cookies["eta_refresh"] = old_refresh
        reuse = thief.post(REFRESH)
        assert reuse.status_code == 401
        assert reuse.json()["code"] == "session_expired"
        assert reuse.cookies["eta_access"].value == ""  # cookies effacés

    def test_refresh_without_cookie(self):
        response = csrf_client().post(REFRESH)
        assert response.status_code == 401

    def test_logout_revokes_the_session(self, make_user):
        user = make_user()
        client = csrf_client()
        refresh = login(client, user).cookies["eta_refresh"].value
        response = client.post(LOGOUT)
        assert response.status_code == 204
        assert response.cookies["eta_access"].value == ""
        assert response.cookies["eta_refresh"].value == ""

        other = csrf_client()
        other.cookies["eta_refresh"] = refresh
        assert other.post(REFRESH).status_code == 401

    def test_logout_works_even_when_session_expired(self):
        assert csrf_client().post(LOGOUT).status_code == 204


class TestMe:
    def test_kind_and_email_cannot_be_changed(self, client_for, make_user):
        user = make_user(kind=UserKind.STUDENT)
        response = client_for(user).patch(
            ME,
            {"phone": "+221 70 111 22 33", "kind": "staff", "email": "pirate@exemple.sn"},
            format="json",
        )
        assert response.status_code == 200
        user.refresh_from_db()
        assert user.phone == "+221 70 111 22 33"
        assert user.kind == UserKind.STUDENT
        assert user.email != "pirate@exemple.sn"

    @pytest.mark.parametrize("kind", [UserKind.STUDENT, UserKind.TRAINER, UserKind.STAFF])
    def test_name_can_be_changed_and_is_audited(self, client_for, make_user, kind):
        from common.models import AuditLog

        user = make_user(kind=kind)
        response = client_for(user).patch(
            ME, {"first_name": "  Mame   Diarra ", "last_name": "N'Diaye-Sow"}, format="json"
        )
        assert response.status_code == 200, response.json()
        user.refresh_from_db()
        assert (user.first_name, user.last_name) == ("Mame Diarra", "N'Diaye-Sow")
        entry = AuditLog.objects.get(action="account.rename")
        assert entry.before["first_name"] == "Prénom" and entry.after["last_name"] == "N'Diaye-Sow"
        client_for(user).patch(ME, {"first_name": "Mame Diarra"}, format="json")
        assert AuditLog.objects.filter(action="account.rename").count() == 1  # rien n'a changé

    @pytest.mark.parametrize("value", ["", "   ", "Awa2", "<script>", "a" * 61, "Jean--"])
    def test_invalid_name(self, client_for, make_user, value):
        response = client_for(make_user()).patch(ME, {"first_name": value}, format="json")
        assert response.status_code == 400
        assert "first_name" in response.json()

    def test_invalid_phone(self, client_for, make_user):
        response = client_for(make_user()).patch(ME, {"phone": "abc"}, format="json")
        assert response.status_code == 400
        assert "phone" in response.json()

    def test_photo_upload(self, client_for, make_user, settings, tmp_path):
        settings.MEDIA_ROOT = tmp_path
        response = client_for(make_user()).patch(ME, {"photo": png()}, format="multipart")
        assert response.status_code == 200, response.json()
        assert response.json()["photo"].endswith(".png")

    def test_replaced_or_removed_photo_is_deleted(
        self, client_for, make_user, settings, tmp_path, django_capture_on_commit_callbacks
    ):
        settings.MEDIA_ROOT = tmp_path
        client = client_for(make_user())
        stored = lambda: [path.name for path in tmp_path.rglob("*.*")]  # noqa: E731
        for _ in range(2):
            with django_capture_on_commit_callbacks(execute=True):
                assert client.patch(ME, {"photo": png()}, format="multipart").status_code == 200
        assert len(stored()) == 1
        with django_capture_on_commit_callbacks(execute=True):
            response = client.patch(ME, {"photo": None}, format="json")
        assert response.status_code == 200, response.json()
        assert response.json()["photo"] is None
        assert stored() == []

    def test_photo_format_is_checked(self, client_for, make_user, settings, tmp_path):
        settings.MEDIA_ROOT = tmp_path
        response = client_for(make_user()).patch(ME, {"photo": png(fmt="GIF")}, format="multipart")
        assert response.status_code == 400

    def test_photo_size_is_checked(self, client_for, make_user, settings, tmp_path):
        settings.MEDIA_ROOT = tmp_path
        academy = AcademySettings.load()
        academy.max_upload_mb = 1
        academy.save()
        noise = Image.frombytes("RGB", (800, 800), os.urandom(800 * 800 * 3))
        buffer = io.BytesIO()
        noise.save(buffer, "PNG")
        buffer.seek(0)
        buffer.name = "grande.png"
        assert buffer.getbuffer().nbytes > 1024 * 1024
        response = client_for(make_user()).patch(ME, {"photo": buffer}, format="multipart")
        assert response.status_code == 400
        assert "1 Mo" in response.json()["photo"][0]


class TestPasswordChange:
    URL = "/api/v1/auth/password/change/"

    def test_wrong_current_password(self, client_for, make_user):
        response = client_for(make_user()).post(
            self.URL, {"current_password": "faux", "new_password": "nouveau-mot-de-passe-42"}
        )
        assert response.status_code == 400
        assert "current_password" in response.json()

    def test_weak_new_password(self, client_for, make_user):
        response = client_for(make_user()).post(
            self.URL, {"current_password": PASSWORD, "new_password": "123"}
        )
        assert response.status_code == 400
        assert "new_password" in response.json()

    def test_success_closes_other_sessions(self, make_user):
        user = make_user()
        other_device = csrf_client()
        login(other_device, user)

        client = csrf_client()
        login(client, user)
        response = client.post(
            self.URL, {"current_password": PASSWORD, "new_password": "nouveau-mot-de-passe-42"}
        )
        assert response.status_code == 200
        # La session courante reçoit de nouveaux cookies et continue.
        assert client.get(ME).status_code == 200
        # L'autre appareil est déconnecté : jeton d'accès et de renouvellement refusés.
        assert other_device.get(ME).status_code == 401
        assert other_device.post(REFRESH).status_code == 401


class TestPasswordReset:
    URL = "/api/v1/auth/password/reset/"
    CONFIRM = "/api/v1/auth/password/reset/confirm/"

    @staticmethod
    def link_params(message):
        return dict(re.findall(r"[?&](uid|token)=([^&\s]+)", message.body))

    def test_same_answer_whether_account_exists_or_not(self, api_client, make_user):
        make_user(email="connu@exemple.sn")
        known = api_client.post(self.URL, {"email": "connu@exemple.sn"})
        unknown = api_client.post(self.URL, {"email": "inconnu@exemple.sn"})
        assert known.status_code == unknown.status_code == 202
        assert known.json() == unknown.json()
        assert len(mail.outbox) == 1
        assert mail.outbox[0].to == ["connu@exemple.sn"]
        assert "/mot-de-passe/reinitialiser?uid=" in mail.outbox[0].body
        assert "&amp;" not in mail.outbox[0].body  # lien texte, jamais échappé en HTML

    def test_link_sets_password_once(self, api_client, make_user):
        user = make_user(email="connu@exemple.sn")
        api_client.post(self.URL, {"email": user.email})
        params = self.link_params(mail.outbox[0])

        response = api_client.post(self.CONFIRM, {**params, "new_password": "nouveau-mot-de-passe-42"})
        assert response.status_code == 200
        user.refresh_from_db()
        assert user.check_password("nouveau-mot-de-passe-42")

        reuse = api_client.post(self.CONFIRM, {**params, "new_password": "encore-un-autre-mot-42"})
        assert reuse.status_code == 400
        assert reuse.json()["code"] == "invalid_token"

    def test_expired_link(self, api_client, make_user):
        user = make_user(email="connu@exemple.sn")
        api_client.post(self.URL, {"email": user.email})
        params = self.link_params(mail.outbox[0])
        with override_settings(PASSWORD_RESET_TIMEOUT=-1):
            response = api_client.post(self.CONFIRM, {**params, "new_password": "nouveau-mot-de-passe-42"})
        assert response.status_code == 400

    def test_forged_token(self, api_client, make_user):
        from apps.accounts.tokens import encode_uid

        user = make_user()
        response = api_client.post(
            self.CONFIRM, {"uid": encode_uid(user), "token": "abc-123", "new_password": "nouveau-mot-42!"}
        )
        assert response.status_code == 400
        assert response.json()["code"] == "invalid_token"

    def test_weak_password_keeps_link_valid(self, api_client, make_user):
        user = make_user(email="connu@exemple.sn")
        api_client.post(self.URL, {"email": user.email})
        params = self.link_params(mail.outbox[0])
        weak = api_client.post(self.CONFIRM, {**params, "new_password": "123"})
        assert weak.status_code == 400
        assert "new_password" in weak.json()
        ok = api_client.post(self.CONFIRM, {**params, "new_password": "nouveau-mot-de-passe-42"})
        assert ok.status_code == 200


class TestThrottling:
    def test_login_attempts_are_limited_per_ip(self, make_user):
        user = make_user()
        client = csrf_client()
        codes = [login(client, user, "mauvais").status_code for _ in range(6)]
        assert codes[:5] == [400] * 5
        assert codes[5] == 429

    def test_forwarded_header_cannot_bypass_the_limit(self, make_user):
        user = make_user()
        client = csrf_client()
        codes = []
        for i in range(6):
            response = client.post(
                LOGIN,
                {"email": user.email, "password": "mauvais"},
                HTTP_X_FORWARDED_FOR=f"10.0.0.{i}",
            )
            codes.append(response.status_code)
        assert codes[5] == 429

    def test_login_attempts_are_limited_per_email(self, make_user):
        user = make_user()
        codes = []
        for i in range(6):
            client = csrf_client()
            response = client.post(
                LOGIN, {"email": user.email, "password": "mauvais"}, REMOTE_ADDR=f"192.0.2.{i}"
            )
            codes.append(response.status_code)
        assert codes[5] == 429
        assert csrf_client().post(LOGIN, {"email": user.email, "password": PASSWORD}).status_code == 429


SESSION = "/api/v1/auth/session/"


class TestSession:
    def test_visitor_gets_200_without_user(self, api_client):
        response = api_client.get(SESSION)
        assert response.status_code == 200
        assert response.json() == {"authenticated": False, "user": None}

    def test_logged_in_user_is_returned_without_password(self, make_user):
        user = make_user(password=PASSWORD)
        client = csrf_client()
        login(client, user)
        body = client.get(SESSION).json()
        assert body["authenticated"] is True and body["user"]["email"] == user.email
        assert "password" not in body["user"]

    def test_expired_access_is_renewed_from_the_refresh_cookie(self, make_user):
        user = make_user(password=PASSWORD)
        client = csrf_client()
        login(client, user)
        old_refresh = client.cookies["eta_refresh"].value
        del client.cookies["eta_access"]
        response = client.get(SESSION)
        assert response.json()["authenticated"] is True
        assert response.cookies["eta_access"].value and response.cookies["eta_refresh"].value != old_refresh

    def test_invalid_or_inactive_sessions_are_cleared(self, make_user):
        user = make_user(password=PASSWORD)
        client = csrf_client()
        login(client, user)
        del client.cookies["eta_access"]
        type(user).objects.filter(pk=user.pk).update(is_active=False)
        response = client.get(SESSION)
        assert response.json() == {"authenticated": False, "user": None}
        client = APIClient()
        client.cookies["eta_refresh"] = "jeton-altéré"
        assert client.get(SESSION).json()["authenticated"] is False
