from django.conf import settings
from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path
from django.views import defaults
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

admin.site.site_header = "ELITE TECH ACADEMY — administration technique"
admin.site.site_title = "ELITE TECH ACADEMY"
admin.site.index_title = "Administration technique"

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path("api/v1/", include("config.api_urls")),
    # Documentation OpenAPI : publique en développement, réservée à l'administration ailleurs.
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="api-docs"),
]

if settings.DEBUG:
    from django.conf.urls.static import static

    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)


def handler404(request, exception):
    """Sous /api/, une route inconnue répond en JSON comme le reste de l'API."""
    if request.path.startswith("/api/"):
        return JsonResponse({"detail": "Non trouvé.", "code": "not_found"}, status=404)
    return defaults.page_not_found(request, exception)


def handler500(request):
    if request.path.startswith("/api/"):
        return JsonResponse(
            {"detail": "Une erreur interne est survenue.", "code": "server_error"}, status=500
        )
    return defaults.server_error(request)
