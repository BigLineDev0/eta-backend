from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("announcements", views.AnnouncementViewSet, basename="announcement")
router.register("conversations", views.ConversationViewSet, basename="conversation")
router.register("notifications", views.NotificationViewSet, basename="notification")

urlpatterns = router.urls
