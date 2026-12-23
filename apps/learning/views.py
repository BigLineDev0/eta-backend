"""Ressources (`resources/`), devoirs (`assignments/`), rendus et notes (`submissions/`), résultats d'une
promotion (`cohorts/{id}/results/`) et espace apprenant (`me/program/`, `me/assignments/`, `me/grades/`).
Contrat : API_DOCUMENTATION §7, §9.

Périmètre : la pédagogie et l'administration consultent tout, la pédagogie modifie ; un formateur
consulte et modifie ses promotions (affectation en cours) ; un apprenant voit ce qui est publié pour
ses promotions. Tout objet hors périmètre répond 404.
"""

from collections import Counter

from django.core.exceptions import PermissionDenied
from django.db.models import Count, Prefetch
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.catalog.choices import ModuleProgress
from apps.cohorts.models import Cohort, CohortModule
from apps.cohorts.views import taught_cohorts
from apps.students.models import Enrollment
from common.permissions import ActionCapabilities, IsStudent

from . import services
from .choices import EXPECTED_ENROLLMENT_STATUSES, AssignmentStatus, SubmissionMode, WorkStatus
from .filters import AssignmentFilter, ResourceFilter, ToGradeFilter
from .models import BankQuestion, GradeChange, Submission
from .selectors import (
    assignment_queryset,
    assignments_of_student,
    assignments_visible_to,
    average,
    bank_courses_of,
    bank_questions_visible_to,
    cohort_results,
    expected_enrollments,
    grade_of,
    is_done,
    on_twenty,
    published_grade,
    published_grades_of,
    resource_queryset,
    resources_of_student,
    resources_visible_to,
    student_enrollments,
    submission_queryset,
    submissions_visible_to,
    with_counts,
    work_status,
)
from .serializers import (
    AssignmentSerializer,
    AssignmentSubmissionsSerializer,
    AssignmentUpdateSerializer,
    AssignmentWriteSerializer,
    BankQuestionCreateSerializer,
    BankQuestionInputSerializer,
    BankQuestionSerializer,
    BankThemeSerializer,
    CohortResultsSerializer,
    GradeInputSerializer,
    LessonDoneSerializer,
    MyAssignmentSerializer,
    MyGradesSerializer,
    MyProgramSerializer,
    MyQuizSerializer,
    QuizAnswersSerializer,
    QuizSerializer,
    ResourceSerializer,
    ResourceUpdateSerializer,
    ResourceWriteSerializer,
    SubmissionDetailSerializer,
    SubmissionSerializer,
    SubmitSerializer,
)

TAG = "Pédagogie"
FILE_RESPONSE = {(200, "application/octet-stream"): OpenApiTypes.BINARY}
OUT_OF_SCOPE = "Session inconnue ou hors de votre périmètre."


def _file_response(field):
    if not field:
        raise NotFound("Aucun fichier.")
    return FileResponse(field.open("rb"), as_attachment=True, filename=field.name.rsplit("/")[-1])


def _check_trainer_cohort(user, cohort, field="cohort"):
    """Un formateur n'agit que sur ses promotions ; le message ne dit pas si la promotion existe."""
    if user.kind == "trainer" and not taught_cohorts(user).filter(cohort=cohort.pk).exists():
        raise ValidationError({field: [OUT_OF_SCOPE]})


# --- Ressources ---


@extend_schema(tags=[TAG])
class ResourceViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = ResourceSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("learning.view", "kind:trainer"),
        "retrieve": ("learning.view", "kind:trainer"),
        "create": ("learning.edit", "kind:trainer"),
        "partial_update": ("learning.edit", "kind:trainer"),
        "download": ("learning.view", "kind:trainer", "kind:student"),
    }
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_class = ResourceFilter
    search_fields = ["title", "description"]
    ordering_fields = ["title", "created_at", "published_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return resource_queryset().none()
        user = self.request.user
        if user.kind == "student":
            return resources_of_student(user)
        return resources_visible_to(user)

    def _result(self, resource, code=status.HTTP_200_OK):
        return Response(ResourceSerializer(resource_queryset().get(pk=resource.pk)).data, status=code)

    @extend_schema(
        summary="Publier une ressource",
        description="Multipart pour un fichier (formats bureautiques, PDF, images, texte, ZIP ; taille "
        "maximale selon les paramètres). Une ressource est un fichier **ou** un lien. `course` (commune "
        "à toutes les promotions d'une formation) est réservé à la pédagogie ; un formateur publie pour "
        "ses promotions.",
        request={"multipart/form-data": ResourceWriteSerializer, "application/json": ResourceWriteSerializer},
        responses={201: ResourceSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = ResourceWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = {
            k: v for k, v in serializer.validated_data.items() if v not in (None, "") or k == "description"
        }
        user = request.user
        if data.get("cohort") is not None:
            _check_trainer_cohort(user, data["cohort"])
        elif user.kind == "trainer":
            raise ValidationError(
                {"course": ["Les ressources communes à une formation sont publiées par la pédagogie."]}
            )
        resource = services.create_resource(actor=user, data=data)
        return self._result(resource, status.HTTP_201_CREATED)

    @extend_schema(
        summary="Modifier ou (dé)publier une ressource",
        request={
            "multipart/form-data": ResourceUpdateSerializer,
            "application/json": ResourceUpdateSerializer,
        },
        responses=ResourceSerializer,
    )
    def partial_update(self, request, *args, **kwargs):
        resource = self.get_object()
        if request.user.kind == "trainer" and resource.cohort_id is None:
            raise PermissionDenied
        serializer = ResourceUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        resource = services.update_resource(resource=resource, data=dict(serializer.validated_data))
        return self._result(resource)

    @extend_schema(summary="Télécharger le fichier d'une ressource", responses=FILE_RESPONSE)
    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        return _file_response(self.get_object().file)


# --- Devoirs ---


@extend_schema(tags=[TAG])
class AssignmentViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = AssignmentSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("learning.view", "kind:trainer"),
        "retrieve": ("learning.view", "kind:trainer"),
        "create": ("learning.edit", "kind:trainer"),
        "partial_update": ("learning.edit", "kind:trainer"),
        "publish": ("learning.edit", "kind:trainer"),
        "close": ("learning.edit", "kind:trainer"),
        "questions": ("learning.view", "kind:trainer"),
        "set_questions": ("learning.edit", "kind:trainer"),
        "submissions": ("learning.view", "grade.view", "kind:trainer"),
        "grade_in_session": ("grade.edit", "kind:trainer"),
    }
    http_method_names = ["get", "post", "patch", "put", "head", "options"]
    filterset_class = AssignmentFilter
    search_fields = ["title", "instructions"]
    ordering_fields = ["due_at", "created_at", "title"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return assignment_queryset().none()
        return with_counts(assignments_visible_to(self.request.user))

    def _result(self, assignment, code=status.HTTP_200_OK):
        fresh = with_counts(assignment_queryset()).get(pk=assignment.pk)
        return Response(AssignmentSerializer(fresh).data, status=code)

    @extend_schema(
        summary="Créer un devoir (brouillon)",
        description="Devoir, quiz, projet ou évaluation finale d'une promotion active. "
        "`submission_mode = none` pour une évaluation faite en séance. Grille facultative (PED-010).",
        request=AssignmentWriteSerializer,
        responses={201: AssignmentSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = AssignmentWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        cohort = data.pop("cohort")
        _check_trainer_cohort(request.user, cohort)
        assignment = services.create_assignment(actor=request.user, cohort=cohort, data=data)
        return self._result(assignment, status.HTTP_201_CREATED)

    @extend_schema(
        summary="Modifier un devoir",
        description="Brouillon ou publié. Note maximale et grille figées dès qu'une note existe "
        "(409 `assignment_graded`) ; mode de rendu figé dès qu'un rendu existe (409 "
        "`assignment_has_submissions`). Un changement d'échéance recalcule le retard des rendus.",
        request=AssignmentUpdateSerializer,
        responses=AssignmentSerializer,
    )
    def partial_update(self, request, *args, **kwargs):
        assignment = self.get_object()
        serializer = AssignmentUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        assignment = services.update_assignment(assignment=assignment, data=dict(serializer.validated_data))
        return self._result(assignment)

    @extend_schema(
        summary="Publier un devoir",
        description="Le devoir devient visible des apprenants de la promotion, qui en sont notifiés.",
        request=None,
        responses=AssignmentSerializer,
    )
    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        assignment = services.publish_assignment(actor=request.user, assignment=self.get_object())
        return self._result(assignment)

    @extend_schema(
        summary="Clore un devoir",
        description="Plus aucun dépôt ; la correction reste possible.",
        request=None,
        responses=AssignmentSerializer,
    )
    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        assignment = services.close_assignment(actor=request.user, assignment=self.get_object())
        return self._result(assignment)

    def _quiz(self, assignment):
        answers = list(
            Submission.objects.filter(assignment=assignment, submitted_at__isnull=False).values_list(
                "answers", flat=True
            )
        )
        correct = Counter(entry["question"] for rows in answers for entry in rows if entry["correct"])
        data = {
            "questions": assignment.questions.all(),
            "answers_count": len(answers),
            "editable": not answers and assignment.status != AssignmentStatus.CLOSED,
        }
        return Response(QuizSerializer(data, context={"correct_counts": correct}).data)

    @extend_schema(
        summary="Questions d'un quiz en ligne",
        description="Bonnes réponses comprises, avec le nombre de réponses justes par question.",
        responses=QuizSerializer,
    )
    @action(detail=True, methods=["get"], pagination_class=None, filter_backends=[])
    def questions(self, request, pk=None):
        return self._quiz(self.get_object())

    @extend_schema(
        summary="Remplacer les questions d'un quiz",
        description="Liste complète, dans l'ordre. Possible tant que personne n'a répondu "
        "(409 `quiz_has_submissions`). Un quiz se publie avec au moins une question.",
        request=QuizSerializer,
        responses=QuizSerializer,
    )
    @questions.mapping.put
    def set_questions(self, request, pk=None):
        assignment = self.get_object()
        serializer = QuizSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.set_quiz_questions(assignment=assignment, questions=serializer.validated_data["questions"])
        return self._quiz(assignment)

    @extend_schema(
        summary="Rendus d'un devoir",
        description="Chaque apprenant attendu (inscription confirmée ou suspendue), rendu manquant compris, "
        "et tout apprenant ayant déposé un rendu.",
        responses=AssignmentSubmissionsSerializer,
    )
    @action(detail=True, methods=["get"], pagination_class=None, filter_backends=[])
    def submissions(self, request, pk=None):
        assignment = self.get_object()
        submissions = {
            s.enrollment_id: s
            for s in submission_queryset().filter(assignment=assignment).prefetch_related("grade__changes")
        }
        enrollments = list(expected_enrollments(assignment.cohort))
        extra = set(submissions) - {e.pk for e in enrollments}
        if extra:
            enrollments += list(Enrollment.objects.filter(pk__in=extra).select_related("student__user"))
        now = timezone.now()
        rows = [
            {
                "enrollment": e.pk,
                "student": e.student,
                "enrollment_status": e.status,
                "work_status": work_status(assignment, submissions.get(e.pk), now),
                "submission": submissions.get(e.pk),
            }
            for e in enrollments
        ]
        return Response(AssignmentSubmissionsSerializer({"assignment": assignment, "rows": rows}).data)

    @extend_schema(
        summary="Noter une évaluation sans rendu",
        description="Pour un devoir `submission_mode = none` (évaluation en séance) : un rendu vide est "
        "créé, puis noté. Mêmes règles que `submissions/{id}/grade/`.",
        request=GradeInputSerializer,
        responses=SubmissionDetailSerializer,
    )
    @action(detail=True, methods=["put"], url_path=r"grades/(?P<enrollment_id>\d+)")
    def grade_in_session(self, request, pk=None, enrollment_id=None):
        assignment = self.get_object()
        enrollment = get_object_or_404(Enrollment, pk=enrollment_id, cohort=assignment.cohort)
        serializer = GradeInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        grade = services.grade_in_session(
            actor=request.user,
            assignment=assignment,
            enrollment=enrollment,
            request=request,
            **serializer.validated_data,
        )
        return Response(SubmissionDetailSerializer(_detail_queryset().get(pk=grade.submission_id)).data)


# --- Banque de questions (PED-008) ---


@extend_schema(tags=[TAG])
class BankQuestionViewSet(
    mixins.ListModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Banque de questions par formation et par thème. Un formateur voit et enrichit celle des
    formations de ses sessions (partagée avec les autres formateurs) ; la pédagogie voit et modifie
    toutes les banques. Hors périmètre : 404."""

    serializer_class = BankQuestionSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("learning.view", "kind:trainer"),
        "themes": ("learning.view", "kind:trainer"),
        "create": ("learning.edit", "kind:trainer"),
        "partial_update": ("learning.edit", "kind:trainer"),
        "destroy": ("learning.edit", "kind:trainer"),
    }
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    filterset_fields = ["course", "theme"]
    search_fields = ["text", "theme"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return BankQuestion.objects.none()
        return bank_questions_visible_to(self.request.user)

    @extend_schema(
        summary="Ajouter des questions à la banque",
        description="Une ou plusieurs questions pour une formation de son périmètre, saisies dans la "
        "banque ou envoyées depuis un quiz.",
        request=BankQuestionCreateSerializer,
        responses={201: BankQuestionSerializer(many=True)},
    )
    def create(self, request, *args, **kwargs):
        serializer = BankQuestionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        course = serializer.validated_data["course"]
        if not bank_courses_of(request.user).filter(pk=course.pk).exists():
            raise ValidationError({"course": ["Formation inconnue ou hors de votre périmètre."]})
        created = services.create_bank_questions(
            actor=request.user, course=course, questions=serializer.validated_data["questions"]
        )
        fresh = bank_questions_visible_to(request.user).filter(pk__in=[q.pk for q in created])
        return Response(BankQuestionSerializer(fresh, many=True).data, status=status.HTTP_201_CREATED)

    @extend_schema(summary="Modifier une question de la banque", request=BankQuestionInputSerializer)
    def partial_update(self, request, *args, **kwargs):
        question = self.get_object()
        serializer = BankQuestionInputSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        services.update_bank_question(question=question, data=serializer.validated_data)
        return Response(BankQuestionSerializer(self.get_queryset().get(pk=question.pk)).data)

    @extend_schema(summary="Retirer une question de la banque")
    def destroy(self, request, *args, **kwargs):
        services.delete_bank_question(actor=request.user, question=self.get_object(), request=request)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        summary="Thèmes de la banque",
        description="Thèmes déjà utilisés, avec leur nombre de questions ; `course` limite à une formation.",
        parameters=[OpenApiParameter("course", int, required=False)],
        responses=BankThemeSerializer(many=True),
    )
    @action(detail=False, methods=["get"], pagination_class=None, filter_backends=[])
    def themes(self, request):
        queryset = self.get_queryset()
        course = request.query_params.get("course")
        if course:
            if not course.isdigit():
                raise ValidationError({"course": ["Identifiant invalide."]})
            queryset = queryset.filter(course=course)
        rows = queryset.values("theme").annotate(count=Count("pk")).order_by("theme")
        return Response(BankThemeSerializer(rows, many=True).data)


# --- Rendus et notes ---


def _detail_queryset():
    changes = GradeChange.objects.select_related("author")
    return submission_queryset().prefetch_related(Prefetch("grade__changes", queryset=changes))


@extend_schema(tags=[TAG])
class SubmissionViewSet(mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = SubmissionDetailSerializer
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "retrieve": ("learning.view", "grade.view", "kind:trainer"),
        "to_grade": ("learning.view", "grade.view", "kind:trainer"),
        "file": ("learning.view", "grade.view", "kind:trainer", "kind:student"),
        "grade": ("grade.edit", "kind:trainer"),
    }
    http_method_names = ["get", "put", "head", "options"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return submission_queryset().none()
        queryset = submissions_visible_to(self.request.user)
        if self.action == "retrieve":
            queryset = queryset.prefetch_related(
                Prefetch("grade__changes", queryset=GradeChange.objects.select_related("author"))
            )
        return queryset

    @extend_schema(
        summary="File de correction",
        description="Rendus déposés sans note publiée, du plus ancien au plus récent (accueil du formateur).",
        parameters=[
            OpenApiParameter("cohort", int, description="Promotion."),
            OpenApiParameter("assignment", int, description="Devoir."),
        ],
        responses=SubmissionSerializer(many=True),
    )
    @action(detail=False, methods=["get"], url_path="to-grade", filter_backends=[])
    def to_grade(self, request):
        queryset = (
            self.get_queryset()
            .filter(submitted_at__isnull=False)
            .exclude(grade__published_at__isnull=False)
            .order_by("submitted_at", "pk")
        )
        filterset = ToGradeFilter(request.query_params, queryset=queryset)
        if not filterset.is_valid():
            raise ValidationError(filterset.errors)
        page = self.paginate_queryset(filterset.qs)
        return self.get_paginated_response(SubmissionSerializer(page, many=True).data)

    @extend_schema(summary="Fichier d'un rendu", responses=FILE_RESPONSE)
    @action(detail=True, methods=["get"])
    def file(self, request, pk=None):
        return _file_response(self.get_object().file)

    @extend_schema(
        summary="Noter un rendu",
        description="Note entre 0 et la note maximale, grille facultative, retour écrit. `publish` rend la "
        "note visible de l'apprenant ; une note publiée le reste. Toute modification d'une note publiée "
        "exige `reason`, est historisée et journalisée (PED-011). Un devoir en brouillon ne se note pas.",
        request=GradeInputSerializer,
        responses=SubmissionDetailSerializer,
    )
    @action(detail=True, methods=["put"])
    def grade(self, request, pk=None):
        submission = self.get_object()
        if submission.submitted_at is None and submission.assignment.submission_mode != SubmissionMode.NONE:
            raise NotFound
        serializer = GradeInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.grade_submission(
            actor=request.user, submission=submission, request=request, **serializer.validated_data
        )
        return Response(SubmissionDetailSerializer(_detail_queryset().get(pk=submission.pk)).data)


# --- Résultats d'une promotion (PED-009) ---


@extend_schema(tags=[TAG])
class CohortResultsView(APIView):
    """Pédagogie, administration et formateurs (périmètre) : détail par apprenant. Direction : synthèse
    agrégée seulement (`students` nul), selon la matrice des droits (Notes : C synth.)."""

    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("grade.view", "grade.stats", "kind:trainer")}

    @extend_schema(summary="Résultats d'une promotion", responses=CohortResultsSerializer)
    def get(self, request, pk):
        user = request.user
        cohorts = (
            Cohort.objects.filter(pk__in=taught_cohorts(user)) if user.kind == "trainer" else Cohort.objects
        )
        cohort = get_object_or_404(cohorts, pk=pk)
        detailed = user.kind == "trainer" or user.has_capability("grade.view")
        return Response(CohortResultsSerializer(cohort_results(cohort, with_students=detailed)).data)


# --- Espace apprenant ---


def _my_enrollment(user, cohort_id):
    """Inscription de l'apprenant dans la promotion, de préférence celle qui permet de déposer."""
    enrollments = list(student_enrollments(user).filter(cohort_id=cohort_id))
    enrollments.sort(key=lambda e: e.status not in EXPECTED_ENROLLMENT_STATUSES)
    return enrollments[0] if enrollments else None


def _my_assignment_row(assignment, enrollment, submission, now):
    grade = grade_of(submission)
    quiz = assignment.submission_mode == SubmissionMode.QUIZ
    can_submit = (
        assignment.status == AssignmentStatus.PUBLISHED
        and assignment.submission_mode != SubmissionMode.NONE
        and enrollment.status in EXPECTED_ENROLLMENT_STATUSES
        and grade is None
        and not (quiz and now > assignment.due_at)  # un quiz se ferme à l'échéance
    )
    return {
        "assignment": assignment,
        "enrollment": enrollment.pk,
        "work_status": work_status(assignment, submission, now),
        "can_submit": can_submit,
        "submission": submission if submission is not None and submission.submitted_at else None,
        "grade": published_grade(submission),
    }


@extend_schema(tags=["Espace apprenant"])
class MyAssignmentsView(APIView):
    permission_classes = [IsStudent]

    @extend_schema(
        summary="Mes devoirs",
        description="Devoirs publiés ou clos de mes promotions, avec l'état de mon rendu et ma note publiée.",
        parameters=[
            OpenApiParameter(
                "status", str, enum=WorkStatus.values, description="Filtre sur l'état du rendu."
            ),
            OpenApiParameter("enrollment", int, description="Inscription."),
        ],
        responses=MyAssignmentSerializer(many=True),
    )
    def get(self, request):
        wanted = request.query_params.get("status")
        if wanted and wanted not in WorkStatus.values:
            raise ValidationError({"status": [f"Valeurs possibles : {', '.join(WorkStatus.values)}."]})
        # Une inscription qui permet de déposer l'emporte (elle est placée en dernier).
        ordered = sorted(
            student_enrollments(request.user), key=lambda e: e.status in EXPECTED_ENROLLMENT_STATUSES
        )
        enrollments = {e.cohort_id: e for e in ordered}
        wanted_enrollment = request.query_params.get("enrollment")
        submissions = {
            (s.assignment_id, s.enrollment_id): s
            for s in Submission.objects.filter(
                enrollment__in=[e.pk for e in enrollments.values()]
            ).select_related("grade")
        }
        now = timezone.now()
        rows = []
        for assignment in assignments_of_student(request.user).order_by("due_at", "pk"):
            enrollment = enrollments[assignment.cohort_id]
            if wanted_enrollment and str(enrollment.pk) != wanted_enrollment:
                continue
            row = _my_assignment_row(
                assignment, enrollment, submissions.get((assignment.pk, enrollment.pk)), now
            )
            if not wanted or row["work_status"] == wanted:
                rows.append(row)
        return Response(MyAssignmentSerializer(rows, many=True).data)


@extend_schema(tags=["Espace apprenant"])
class MySubmissionView(APIView):
    permission_classes = [IsStudent]

    @extend_schema(
        summary="Déposer ou remplacer mon rendu",
        description="Multipart : `link`, `file`, `comment`, selon le mode de rendu du devoir. Possible "
        "jusqu'à la clôture du devoir (après l'échéance, le rendu est marqué en retard) et tant qu'il "
        "n'est pas noté.",
        request={"multipart/form-data": SubmitSerializer, "application/json": SubmitSerializer},
        responses={201: MyAssignmentSerializer, 200: MyAssignmentSerializer},
    )
    def post(self, request, pk):
        assignment = get_object_or_404(assignments_of_student(request.user), pk=pk)
        enrollment = _my_enrollment(request.user, assignment.cohort_id)
        serializer = SubmitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        existed = Submission.objects.filter(assignment=assignment, enrollment=enrollment).exists()
        submission = services.submit(
            actor=request.user,
            assignment=assignment,
            enrollment=enrollment,
            link=data["link"],
            upload=data.get("file"),
            comment=data["comment"],
            request=request,
        )
        row = _my_assignment_row(assignment, enrollment, submission, timezone.now())
        code = status.HTTP_200_OK if existed else status.HTTP_201_CREATED
        return Response(MyAssignmentSerializer(row).data, status=code)


def _my_quiz(assignment, enrollment, submission):
    now = timezone.now()
    revealed = submission is not None and (
        now > assignment.due_at or assignment.status == AssignmentStatus.CLOSED
    )
    answers = {entry["question"]: entry for entry in submission.answers} if submission else {}
    questions = []
    for question in assignment.questions.all():
        answer = answers.get(question.pk)
        questions.append(
            {
                "id": question.pk,
                "text": question.text,
                "choices": [choice["text"] for choice in question.choices],
                "multiple": len(question.correct_choices) > 1,
                "points": question.points,
                "picked": answer["choices"] if answer else [],
                "is_correct": answer["correct"] if revealed and answer else None,
                "correct_choices": question.correct_choices if revealed else None,
                "explanation": question.explanation if revealed else None,
            }
        )
    return {
        "work": _my_assignment_row(assignment, enrollment, submission, now),
        "questions": questions,
        "correction_available": revealed,
    }


@extend_schema(tags=["Espace apprenant"])
class MyQuizView(APIView):
    permission_classes = [IsStudent]

    def _context(self, request, pk):
        assignment = get_object_or_404(
            assignments_of_student(request.user).filter(submission_mode=SubmissionMode.QUIZ), pk=pk
        )
        return assignment, _my_enrollment(request.user, assignment.cohort_id)

    @extend_schema(
        summary="Mon quiz",
        description="Questions sans les bonnes réponses ; elles s'ajoutent, avec les explications, une fois "
        "le quiz passé et l'échéance échue.",
        responses=MyQuizSerializer,
    )
    def get(self, request, pk):
        assignment, enrollment = self._context(request, pk)
        submission = (
            Submission.objects.filter(assignment=assignment, enrollment=enrollment)
            .select_related("grade")
            .first()
        )
        return Response(MyQuizSerializer(_my_quiz(assignment, enrollment, submission)).data)

    @extend_schema(
        summary="Répondre à mon quiz",
        description="Une seule tentative, avant l'échéance (409 `quiz_expired`, `duplicate_submission`). "
        "La note est calculée par le serveur et publiée aussitôt.",
        request=QuizAnswersSerializer,
        responses={201: MyQuizSerializer},
    )
    def post(self, request, pk):
        assignment, enrollment = self._context(request, pk)
        serializer = QuizAnswersSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        submission = services.submit_quiz(
            actor=request.user,
            assignment=assignment,
            enrollment=enrollment,
            answers=serializer.validated_data["answers"],
        )
        data = MyQuizSerializer(_my_quiz(assignment, enrollment, submission)).data
        return Response(data, status=status.HTTP_201_CREATED)


@extend_schema(tags=["Espace apprenant"])
class MyGradesView(APIView):
    permission_classes = [IsStudent]

    @extend_schema(
        summary="Mes notes",
        description="Notes publiées, par inscription, avec la moyenne sur 20 (non pondérée ; nulle sans "
        "note).",
        responses=MyGradesSerializer(many=True),
    )
    def get(self, request):
        result = []
        for enrollment in student_enrollments(request.user):
            grades = list(published_grades_of(enrollment))
            result.append(
                {
                    "enrollment": enrollment.pk,
                    "cohort": enrollment.cohort,
                    "course": enrollment.cohort.session.course,
                    "average": average(grades),
                    "grades": [
                        {
                            "assignment": g.submission.assignment,
                            "score": g.score,
                            "score_on_20": on_twenty(g.score, g.submission.assignment.max_score),
                            "feedback": g.feedback,
                            "rubric_levels": g.rubric_levels,
                            "published_at": g.published_at,
                        }
                        for g in grades
                    ],
                }
            )
        return Response(MyGradesSerializer(result, many=True).data)


@extend_schema(tags=["Espace apprenant"])
class MyProgramView(APIView):
    permission_classes = [IsStudent]

    @extend_schema(
        summary="Mon programme",
        description="Par inscription : modules et avancement de la promotion, ressources publiées par module "
        "(ESP-002), et progression (modules terminés, devoirs rendus) (ESP-003).",
        responses=MyProgramSerializer(many=True),
    )
    def get(self, request):
        user = request.user
        resources = list(resources_of_student(user).order_by("module__order", "title", "pk"))
        result = []
        for enrollment in student_enrollments(user):
            cohort = enrollment.cohort
            course = cohort.session.course
            mine = [r for r in resources if r.cohort_id == cohort.pk or r.course_id == course.pk]
            progress = {p.module_id: p.status for p in CohortModule.objects.filter(cohort=cohort)}
            modules = list(course.modules.order_by("order"))
            studied = set(enrollment.lesson_completions.values_list("module_id", "topic"))
            # Une leçon retirée du programme ne compte plus.
            topics_done = {m.pk: [t for t in m.topics if (m.pk, t) in studied] for m in modules}
            published = list(assignments_of_student(user).filter(cohort=cohort))
            submissions = {
                s.assignment_id: s
                for s in Submission.objects.filter(enrollment=enrollment).select_related("grade")
            }
            result.append(
                {
                    "enrollment": enrollment.pk,
                    "enrollment_status": enrollment.status,
                    "course": course,
                    "cohort": cohort,
                    "progress": {
                        "modules_done": sum(1 for m in modules if progress.get(m.pk) == ModuleProgress.DONE),
                        "modules_total": len(modules),
                        "lessons_done": sum(len(done) for done in topics_done.values()),
                        "lessons_total": sum(len(m.topics) for m in modules),
                        "assignments_done": sum(1 for a in published if is_done(submissions.get(a.pk))),
                        "assignments_published": len(published),
                    },
                    "modules": [
                        {
                            "id": m.pk,
                            "order": m.order,
                            "title": m.title,
                            "summary": m.summary,
                            "topics": m.topics,
                            "topics_done": topics_done[m.pk],
                            "duration_label": m.duration_label,
                            "status": progress.get(m.pk, ModuleProgress.PLANNED),
                            "resources": [r for r in mine if r.module_id == m.pk],
                        }
                        for m in modules
                    ],
                    "other_resources": [r for r in mine if r.module_id is None],
                }
            )
        return Response(MyProgramSerializer(result, many=True).data)


@extend_schema(tags=["Espace apprenant"])
class MyLessonView(APIView):
    permission_classes = [IsStudent]

    @extend_schema(
        summary="Marquer une leçon comme étudiée",
        description="Repère personnel (PED-004) : sans effet sur les résultats ni sur l'attestation. "
        "`topic` est l'intitulé de la leçon au programme du module.",
        request=LessonDoneSerializer,
        responses=LessonDoneSerializer,
    )
    def put(self, request):
        serializer = LessonDoneSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        enrollment = get_object_or_404(student_enrollments(request.user), pk=data["enrollment"])
        module = get_object_or_404(enrollment.cohort.session.course.modules, pk=data["module"])
        services.set_lesson_done(enrollment=enrollment, module=module, topic=data["topic"], done=data["done"])
        return Response(data)
