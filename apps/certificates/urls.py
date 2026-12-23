from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("certificates", views.CertificateViewSet, basename="certificate")

urlpatterns = [
    # Avant le routeur : `certificates/{pk}/` capterait sinon `eligibility`.
    path("certificates/eligibility/", views.EligibilityView.as_view(), name="certificate-eligibility"),
    path("certificates/verify/<str:code>/", views.VerifyView.as_view(), name="certificate-verify"),
    path("me/certificate/", views.MyCertificateView.as_view(), name="me-certificate"),
    path(
        "me/certificates/<str:number>/pdf/", views.MyCertificatePdfView.as_view(), name="me-certificate-pdf"
    ),
    *router.urls,
]
