from django.urls import path
from rest_framework.routers import SimpleRouter

from .views import ApplicationView, ContactMessageViewSet, ContactView, LeadViewSet

router = SimpleRouter()
router.register("admissions/contact-messages", ContactMessageViewSet, basename="contact-message")
router.register("admissions/leads", LeadViewSet, basename="lead")

urlpatterns = [
    path("admissions/applications/", ApplicationView.as_view(), name="admission-application"),
    path("admissions/contact/", ContactView.as_view(), name="admission-contact"),
    *router.urls,
]
