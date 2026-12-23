"""Feuille d'appel (`seances/{id}/attendance/`), historique d'un apprenant (`attendance/`) et
présences de l'apprenant connecté (`me/attendance/`). Contrat : API_DOCUMENTATION §7, §8.
"""

from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.cohorts.views import taught_cohorts
from apps.schedules.choices import SeanceStatus
from apps.schedules.selectors import seances_visible_to
from apps.students.models import Enrollment
from common.permissions import ActionCapabilities, IsStudent

from . import services
from .models import Attendance, AttendanceChange
from .serializers import (
    AttendanceHistorySerializer,
    AttendanceInputSerializer,
    AttendanceSheetSerializer,
    MyAttendanceSerializer,
)


def records_of(enrollment):
    changes = AttendanceChange.objects.select_related("author").order_by("-created_at", "-pk")
    return (
        Attendance.objects.filter(enrollment=enrollment)
        .select_related("seance__module", "recorded_by")
        .prefetch_related(Prefetch("changes", queryset=changes))
        .order_by("-seance__starts_at", "-pk")
    )


def history(enrollment):
    records = records_of(enrollment)
    return {
        "enrollment": enrollment.pk,
        "student": enrollment.student,
        "cohort": enrollment.cohort,
        **services.attendance_summary(records),
        "records": records,
    }


@extend_schema(tags=["Séances et présences"])
class AttendanceSheetView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "get": ("attendance.view", "attendance.edit", "kind:trainer"),
        "put": ("attendance.edit", "kind:trainer"),
    }

    def get_seance(self):
        return get_object_or_404(seances_visible_to(self.request.user), pk=self.kwargs["pk"])

    def sheet(self, seance):
        recorded = {a.enrollment_id: a for a in Attendance.objects.filter(seance=seance)}
        entries = []
        for enrollment in services.expected_enrollments(seance):
            attendance = recorded.get(enrollment.pk)
            entries.append(
                {
                    "enrollment": enrollment.pk,
                    "student": enrollment.student,
                    "enrollment_status": enrollment.status,
                    "status": attendance.status if attendance else None,
                    "comment": attendance.comment if attendance else "",
                    "recorded_at": attendance.recorded_at if attendance else None,
                }
            )
        can_record = (
            seance.status in (SeanceStatus.PLANNED, SeanceStatus.HELD) and timezone.now() >= seance.starts_at
        )
        return AttendanceSheetSerializer(
            {
                "seance": seance,
                "can_record": can_record,
                "correction_requires_reason": services.is_late_correction(seance),
                "entries": entries,
            }
        ).data

    @extend_schema(summary="Feuille d'appel", responses=AttendanceSheetSerializer)
    def get(self, request, pk):
        return Response(self.sheet(self.get_seance()))

    @extend_schema(
        summary="Saisir ou corriger l'appel",
        description="Saisie groupée en une transaction, à partir de l'heure de début (409 `too_early` "
        "avant). Inscriptions attendues : `confirmed` ou `suspended` de la promotion. Une modification "
        "d'une présence saisie est une correction historisée ; après le jour de la séance, `reason` est "
        "obligatoire et la correction est journalisée. La séance passe en « tenue ».",
        request=AttendanceInputSerializer,
        responses=AttendanceSheetSerializer,
    )
    def put(self, request, pk):
        seance = self.get_seance()
        serializer = AttendanceInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.record_sheet(actor=request.user, seance=seance, **serializer.validated_data)
        seance.refresh_from_db()
        return Response(self.sheet(seance))


@extend_schema(tags=["Séances et présences"])
class AttendanceHistoryView(APIView):
    """Historique des présences d'une inscription, avec les corrections et le taux d'assiduité."""

    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("attendance.view", "kind:trainer")}

    @extend_schema(
        summary="Présences d'un apprenant",
        parameters=[OpenApiParameter("enrollment", int, required=True, description="Inscription.")],
        responses=AttendanceHistorySerializer,
    )
    def get(self, request):
        enrollment_id = request.query_params.get("enrollment", "")
        if not enrollment_id.isdigit():
            raise ValidationError({"enrollment": ["Indiquez l'inscription (identifiant numérique)."]})
        enrollments = Enrollment.objects.select_related("student__user", "cohort")
        if request.user.kind == "trainer":
            enrollments = enrollments.filter(cohort__in=taught_cohorts(request.user))
        enrollment = get_object_or_404(enrollments, pk=int(enrollment_id))
        return Response(AttendanceHistorySerializer(history(enrollment)).data)


@extend_schema(tags=["Espace apprenant"])
class MyAttendanceView(APIView):
    """Présences et taux de l'apprenant connecté, par inscription (PLN-007)."""

    permission_classes = [IsAuthenticated, IsStudent]

    @extend_schema(summary="Mes présences", responses=MyAttendanceSerializer(many=True))
    def get(self, request):
        enrollments = (
            Enrollment.objects.filter(student__user=request.user)
            .exclude(status="cancelled")
            .select_related("student__user", "cohort")
            .order_by("-created_at", "-pk")
        )
        return Response(MyAttendanceSerializer([history(e) for e in enrollments], many=True).data)
