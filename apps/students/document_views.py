"""Documents des candidatures et des dossiers apprenants (ADM-005, APP-006).

`documents/` : équipe, selon le propriétaire du document (`lead.*` pour une demande, `student.*` pour un
dossier). `me/documents/` : documents que l'équipe a partagés avec l'apprenant connecté. Un document
hors périmètre, ou retiré, répond 404.
"""

from django.http import FileResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.admissions.models import Lead
from apps.admissions.serializers import PersonRefSerializer
from common.permissions import ActionCapabilities, IsStudent
from common.serializers import ReasonSerializer
from common.uploads import DOCUMENTS, validate_upload

from . import services
from .choices import DocumentKind
from .models import StudentDocument, StudentProfile

TAG = "Apprenants et inscriptions"


def _validate_file(upload):
    return validate_upload(upload, DOCUMENTS)


class DocumentSerializer(serializers.ModelSerializer):
    uploaded_by = PersonRefSerializer(read_only=True)
    file_type = serializers.SerializerMethodField()

    class Meta:
        model = StudentDocument
        fields = [
            "id", "student", "lead", "kind", "title", "file_type", "file_size", "shared_with_student",
            "uploaded_by", "created_at",
        ]  # fmt: skip

    def get_file_type(self, obj) -> str:
        return obj.file.name.rpartition(".")[2].upper()


class MyDocumentSerializer(DocumentSerializer):
    class Meta(DocumentSerializer.Meta):
        fields = ["id", "kind", "title", "file_type", "file_size", "created_at"]


class DocumentWriteSerializer(serializers.Serializer):
    student = serializers.PrimaryKeyRelatedField(queryset=StudentProfile.objects.all(), required=False)
    lead = serializers.PrimaryKeyRelatedField(queryset=Lead.objects.all(), required=False)
    kind = serializers.ChoiceField(choices=DocumentKind.choices)
    title = serializers.CharField(max_length=160)
    file = serializers.FileField(validators=[_validate_file])
    shared_with_student = serializers.BooleanField(required=False, default=False)


class DocumentShareSerializer(serializers.Serializer):
    shared_with_student = serializers.BooleanField()


def _documents():
    return StudentDocument.objects.filter(removed_at__isnull=True).select_related("uploaded_by")


def _file_response(document):
    name = document.file.name.rsplit("/")[-1]
    return FileResponse(document.file.open("rb"), as_attachment=True, filename=name)


@extend_schema(tags=[TAG])
class DocumentViewSet(viewsets.GenericViewSet):
    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("student.view", "lead.view"),
        "create": ("student.edit_admin", "lead.update"),
        "partial_update": ("student.edit_admin", "lead.update"),
        "remove": ("student.edit_admin", "lead.update"),
        "download": ("student.view", "lead.view", "kind:student"),
    }
    serializer_class = DocumentSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]
    pagination_class = None
    filter_backends = []

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return StudentDocument.objects.none()
        user = self.request.user
        if user.kind == "student":
            return _documents().filter(student__user=user, shared_with_student=True)
        return _documents()

    def _require(self, owner_is_student, *, write):
        """Capacité propre au propriétaire : dossier apprenant ou demande."""
        if owner_is_student:
            code = "student.edit_admin" if write else "student.view"
        else:
            code = "lead.update" if write else "lead.view"
        if not self.request.user.has_capability(code):
            raise PermissionDenied

    def _document(self, *, write):
        document = self.get_object()
        if self.request.user.kind != "student":
            self._require(document.student_id is not None, write=write)
        return document

    @extend_schema(
        summary="Documents d'un dossier ou d'une demande",
        parameters=[
            OpenApiParameter("student", int, description="Dossier apprenant."),
            OpenApiParameter("lead", int, description="Demande d'inscription."),
        ],
        responses=DocumentSerializer(many=True),
    )
    def list(self, request):
        student, lead = request.query_params.get("student"), request.query_params.get("lead")
        wanted = student or lead
        if bool(student) == bool(lead) or not wanted.isdigit():
            raise ValidationError({"student": ["Indiquez un dossier apprenant ou une demande."]})
        self._require(bool(student), write=False)
        queryset = self.get_queryset().filter(**({"student": wanted} if student else {"lead": wanted}))
        return Response(DocumentSerializer(queryset, many=True).data)

    @extend_schema(
        summary="Ajouter un document",
        description="Multipart. Formats bureautiques, PDF, images ; taille maximale selon les paramètres. "
        "Les pièces d'une demande rejoignent le dossier à la conversion. Journalisé.",
        request={"multipart/form-data": DocumentWriteSerializer},
        responses={201: DocumentSerializer},
    )
    def create(self, request):
        serializer = DocumentWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        self._require(data.get("student") is not None, write=True)
        document = services.add_document(
            actor=request.user,
            student=data.get("student"),
            lead=data.get("lead"),
            kind=data["kind"],
            title=data["title"],
            upload=data["file"],
            shared=data["shared_with_student"],
            request=request,
        )
        return Response(DocumentSerializer(document).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Partager ou non un document avec l'apprenant",
        request=DocumentShareSerializer,
        responses=DocumentSerializer,
    )
    def partial_update(self, request, pk=None):
        document = self._document(write=True)
        serializer = DocumentShareSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        document = services.share_document(
            document=document, shared=serializer.validated_data["shared_with_student"]
        )
        return Response(DocumentSerializer(document).data)

    @extend_schema(
        summary="Retirer un document",
        description="Motif obligatoire. Le document n'est plus proposé ; le fichier et la trace restent.",
        request=ReasonSerializer,
        responses={204: None},
    )
    @action(detail=True, methods=["post"])
    def remove(self, request, pk=None):
        document = self._document(write=True)
        serializer = ReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.remove_document(
            actor=request.user,
            document=document,
            reason=serializer.validated_data["reason"],
            request=request,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        summary="Télécharger un document",
        description="L'apprenant ne télécharge que les documents partagés avec lui.",
        responses={(200, "application/octet-stream"): OpenApiTypes.BINARY},
    )
    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        return _file_response(self._document(write=False))


@extend_schema(tags=["Espace apprenant"])
class MyDocumentsView(APIView):
    permission_classes = [IsStudent]

    @extend_schema(summary="Mes documents", responses=MyDocumentSerializer(many=True))
    def get(self, request):
        profile = get_object_or_404(StudentProfile, user=request.user)
        documents = _documents().filter(student=profile, shared_with_student=True)
        return Response(MyDocumentSerializer(documents, many=True).data)
