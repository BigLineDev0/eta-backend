from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("news", views.PublicNewsViewSet, basename="public-news")
router.register("content/faq", views.FaqEntryViewSet, basename="content-faq")
router.register("content/testimonials", views.TestimonialViewSet, basename="content-testimonial")
router.register("content/news", views.NewsItemViewSet, basename="content-news")
router.register("content/slides", views.HeroSlideViewSet, basename="content-slide")

urlpatterns = [
    path("site/content/", views.SiteContentView.as_view(), name="site-content"),
    path("content/texts/", views.SiteTextView.as_view(), name="content-texts"),
    path("content/texts/<str:key>/", views.SiteTextDetailView.as_view(), name="content-text"),
    path("content/seo/", views.PageSeoView.as_view(), name="content-seo"),
    path("content/seo/<str:page>/", views.PageSeoDetailView.as_view(), name="content-seo-page"),
    *router.urls,
]
