from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("resources", views.ResourceViewSet, basename="resource")
router.register("assignments", views.AssignmentViewSet, basename="assignment")
router.register("question-bank", views.BankQuestionViewSet, basename="bank-question")
router.register("submissions", views.SubmissionViewSet, basename="submission")

urlpatterns = [
    path("cohorts/<int:pk>/results/", views.CohortResultsView.as_view(), name="cohort-results"),
    path("me/program/", views.MyProgramView.as_view(), name="me-program"),
    path("me/assignments/", views.MyAssignmentsView.as_view(), name="me-assignments"),
    path("me/assignments/<int:pk>/submission/", views.MySubmissionView.as_view(), name="me-submission"),
    path("me/assignments/<int:pk>/quiz/", views.MyQuizView.as_view(), name="me-quiz"),
    path("me/program/lessons/", views.MyLessonView.as_view(), name="me-lessons"),
    path("me/grades/", views.MyGradesView.as_view(), name="me-grades"),
    *router.urls,
]
