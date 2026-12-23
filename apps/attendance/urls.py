from django.urls import path

from . import views

urlpatterns = [
    path("seances/<int:pk>/attendance/", views.AttendanceSheetView.as_view(), name="seance-attendance"),
    path("attendance/", views.AttendanceHistoryView.as_view(), name="attendance-history"),
    path("me/attendance/", views.MyAttendanceView.as_view(), name="me-attendance"),
]
