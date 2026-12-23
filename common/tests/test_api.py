import pytest
from django.http import Http404
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.test import APIRequestFactory

from common.exceptions import Conflict
from common.pagination import StandardPagination

factory = APIRequestFactory()


@api_view(["GET"])
def protected_view(request):
    return None  # pragma: no cover — jamais atteint sans authentification


@api_view(["POST"])
@permission_classes([AllowAny])
def failing_view(request):
    kind = request.data["kind"]
    if kind == "conflict":
        raise Conflict("Transition de statut interdite.")
    if kind == "missing":
        raise Http404
    if kind == "validation":
        raise serializers.ValidationError({"email": ["Adresse invalide."]})
    raise RuntimeError("détail interne à ne jamais exposer")


@pytest.mark.django_db
def test_health_is_public_and_checks_database(api_client):
    response = api_client.get("/api/v1/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_routes_are_closed_by_default():
    response = protected_view(factory.get("/"))
    assert response.status_code == 401
    assert response.data == {
        "detail": "Informations d'authentification non fournies.",
        "code": "not_authenticated",
    }


@pytest.mark.parametrize(
    ("kind", "status", "body"),
    [
        ("conflict", 409, {"detail": "Transition de statut interdite.", "code": "conflict"}),
        ("missing", 404, {"detail": "Non trouvé.", "code": "not_found"}),
        ("validation", 400, {"email": ["Adresse invalide."]}),
    ],
)
def test_error_format(kind, status, body):
    response = failing_view(factory.post("/", {"kind": kind}, format="json"))
    assert response.status_code == status
    assert response.data == body


def test_unexpected_error_hides_internal_details():
    response = failing_view(factory.post("/", {"kind": "boom"}, format="json"))
    assert response.status_code == 500
    assert response.data == {"detail": "Une erreur interne est survenue.", "code": "server_error"}
    assert "interne à ne jamais" not in str(response.data)


def test_page_size_is_capped():
    assert StandardPagination.max_page_size == 100
    assert StandardPagination.page_size_query_param == "page_size"


@pytest.mark.django_db
class TestApiDocumentation:
    """Hors développement, la documentation n'est ouverte qu'à l'administration technique."""

    def test_anonymous_visitor_is_refused(self, client):
        assert client.get("/api/schema/").status_code in (401, 403)

    def test_admin_session_can_read_schema(self, client, superuser):
        client.force_login(superuser)
        response = client.get("/api/schema/")
        assert response.status_code == 200
        assert b"API ELITE TECH ACADEMY" in response.content
