from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("retention/alerts", views.AlertViewSet, basename="alert")
router.register("retention/actions", views.SupportActionViewSet, basename="support-action")
router.register("retention/rules", views.AlertRuleViewSet, basename="alert-rule")

urlpatterns = [
    path("retention/reasons/", views.DropoutReasonsView.as_view(), name="dropout-reasons"),
    *router.urls,
]
