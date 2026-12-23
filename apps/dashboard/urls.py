from django.urls import path

from . import views

urlpatterns = [
    path("dashboard/direction/", views.DirectionDashboardView.as_view(), name="dashboard-direction"),
    path("dashboard/pedagogy/", views.PedagogyDashboardView.as_view(), name="dashboard-pedagogy"),
    path("dashboard/finance/", views.FinanceDashboardView.as_view(), name="dashboard-finance"),
    path("dashboard/trainer/", views.TrainerDashboardView.as_view(), name="dashboard-trainer"),
    path(
        "dashboard/export/attendance/",
        views.AttendanceExportView.as_view(),
        name="dashboard-export-attendance",
    ),
    path("dashboard/export/results/", views.ResultExportView.as_view(), name="dashboard-export-results"),
    path("dashboard/export/overview/", views.OverviewExportView.as_view(), name="dashboard-export-overview"),
]
