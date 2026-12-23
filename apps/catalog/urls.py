from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("courses", views.PublicCourseViewSet, basename="public-course")
router.register("catalog/courses", views.CourseViewSet, basename="course")
router.register("catalog/proposals", views.CourseProposalViewSet, basename="course-proposal")
router.register("catalog/categories", views.CategoryAdminViewSet, basename="category")

modules = views.ModuleViewSet
urlpatterns = [
    # Déclarée avant le routeur : « categories » ne doit pas être lu comme un slug de formation.
    path(
        "courses/categories/",
        views.PublicCourseViewSet.as_view({"get": "categories"}),
        name="public-course-categories",
    ),
    path(
        "courses/categories/<slug:category_slug>/",
        views.PublicCategoryView.as_view(),
        name="public-course-category",
    ),
    path(
        "catalog/courses/<int:course_pk>/modules/",
        modules.as_view({"get": "list", "post": "create"}),
        name="module-list",
    ),
    path(
        "catalog/courses/<int:course_pk>/modules/reorder/",
        modules.as_view({"post": "reorder"}),
        name="module-reorder",
    ),
    path(
        "catalog/courses/<int:course_pk>/modules/<int:pk>/",
        modules.as_view({"patch": "partial_update", "delete": "destroy"}),
        name="module-detail",
    ),
    *router.urls,
]
