"""Routes de l'API v1. Chaque application ajoute ici ses routes au fil de l'étape 5."""

from django.urls import include, path

from common.views import AcademySettingsView, EmailLogView, TestEmailView, health

app_name = "api"

urlpatterns = [
    path("health/", health, name="health"),
    path("academy-settings/", AcademySettingsView.as_view(), name="academy-settings"),
    path("academy-settings/test-email/", TestEmailView.as_view(), name="academy-settings-test-email"),
    path("academy-settings/emails/", EmailLogView.as_view(), name="academy-settings-emails"),
    path("", include("apps.accounts.urls")),
    path("", include("apps.catalog.urls")),
    path("", include("apps.cohorts.urls")),
    path("", include("apps.admissions.urls")),
    path("", include("apps.students.urls")),
    path("", include("apps.attendance.urls")),
    path("", include("apps.schedules.urls")),
    path("", include("apps.finance.urls")),
    path("", include("apps.learning.urls")),
    path("", include("apps.retention.urls")),
    path("", include("apps.certificates.urls")),
    path("", include("apps.communications.urls")),
    path("", include("apps.content.urls")),
    path("", include("apps.dashboard.urls")),
]
