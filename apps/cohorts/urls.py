from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("sessions", views.SessionViewSet, basename="session")
router.register("cohorts", views.CohortViewSet, basename="cohort")
router.register("rooms", views.RoomViewSet, basename="room")

urlpatterns = [
    # Avant le routeur : « open » ne doit pas être lu comme un identifiant de session.
    path("sessions/open/", views.OpenSessionViewSet.as_view({"get": "list"}), name="session-open"),
    *router.urls,
]
