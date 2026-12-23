from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("seances", views.SeanceViewSet, basename="seance")

urlpatterns = [
    path("me/seances/", views.MySeancesView.as_view(), name="me-seances"),
    *router.urls,
]
