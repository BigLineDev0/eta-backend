from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views
from .document_views import DocumentViewSet, MyDocumentsView

router = SimpleRouter()
router.register("students", views.StudentViewSet, basename="student")
router.register("documents", DocumentViewSet, basename="document")
router.register("enrollments", views.EnrollmentViewSet, basename="enrollment")

urlpatterns = [
    path("cohorts/<int:pk>/students/", views.CohortStudentsView.as_view(), name="cohort-students"),
    path("me/enrollments/", views.MyEnrollmentsView.as_view(), name="me-enrollments"),
    path("me/documents/", MyDocumentsView.as_view(), name="me-documents"),
    *router.urls,
]
