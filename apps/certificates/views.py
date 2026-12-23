"""Attestations (`certificates/`) et espace apprenant (`me/certificate/`).

Contrat : API_DOCUMENTATION §7, §12.

- Registre et éligibilité : pédagogie, administration, direction ; un formateur consulte
  l'éligibilité de ses promotions. Délivrance et révocation : pédagogie seulement.
- Vérification publique : par code de vérification seulement (le numéro ne suffit pas), limitée en
  fréquence, sans nom complet ni motif.
- PDF conforme à la charte (ReportLab), produit à la demande : `certificates/{id}/pdf/` et
  `me/certificates/{number}/pdf/`.
"""

from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from common.permissions import ActionCapabilities, IsStudent
from common.serializers import DeliverySerializer

from . import services
from .choices import CertificateStatus, VerificationStatus
from .filters import CertificateFilter
from .models import Certificate
from .pdf import certificate_pdf_response
from .selectors import certificate_queryset, cohort_eligibility, cohorts_visible_to, student_certificates
from .serializers import (
    CertificateDetailSerializer,
    CertificateSerializer,
    CohortEligibilitySerializer,
    IssueSerializer,
    MyCertificateSerializer,
    RevokeSerializer,
    VerificationSerializer,
)

TAG = "Attestations"
PDF_RESPONSE = {(200, "application/pdf"): OpenApiTypes.BINARY}


@extend_schema(tags=[TAG])
class CertificateViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Registre des attestations délivrées et révoquées."""

    permission_classes = [ActionCapabilities]
    required_capabilities = {
        "list": ("certificate.view",),
        "retrieve": ("certificate.view",),
        "create": ("certificate.validate",),
        "revoke": ("certificate.validate",),
        "pdf": ("certificate.download",),
        "send": ("certificate.download",),
    }
    filterset_class = CertificateFilter
    search_fields = ["number", "holder_name", "enrollment__student__reference"]
    ordering_fields = ["issued_at", "number"]

    def get_queryset(self):
        return certificate_queryset()

    def get_serializer_class(self):
        return CertificateSerializer if self.action == "list" else CertificateDetailSerializer

    @extend_schema(
        summary="Délivrer une attestation",
        description="Pédagogie seulement, confirmation explicite (`confirm`). Si un critère manque, "
        "`waiver_reason` est obligatoire (sinon 409 `criteria_not_met`). Inscription confirmée ou parcours "
        "terminé (409 `enrollment_not_eligible`) ; une seule attestation par inscription (409 "
        "`certificate_exists`). Les critères constatés sont figés ; la délivrance est journalisée.",
        request=IssueSerializer,
        responses={201: CertificateDetailSerializer},
    )
    def create(self, request):
        serializer = IssueSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        certificate = services.issue(
            actor=request.user,
            enrollment=data["enrollment"],
            kind=data["kind"],
            waiver_reason=data.get("waiver_reason", ""),
            mention=data.get("mention", ""),
            request=request,
        )
        certificate = certificate_queryset().get(pk=certificate.pk)
        return Response(CertificateDetailSerializer(certificate).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Révoquer une attestation",
        description="Motif obligatoire (ATT-005). L'attestation reste vérifiable avec le statut "
        "« révoquée ».",
        request=RevokeSerializer,
        responses=CertificateDetailSerializer,
    )
    @action(detail=True, methods=["post"])
    def revoke(self, request, pk=None):
        serializer = RevokeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        certificate = services.revoke(
            actor=request.user,
            certificate=self.get_object(),
            reason=serializer.validated_data["reason"],
            request=request,
        )
        return Response(CertificateDetailSerializer(certificate_queryset().get(pk=certificate.pk)).data)

    @extend_schema(
        summary="Attestation en PDF",
        description="Attestation conforme à la charte (ATT-003), avec QR code de vérification (ATT-004). "
        "Une attestation révoquée porte la mention « RÉVOQUÉE ». Pédagogie et administration.",
        responses=PDF_RESPONSE,
    )
    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        return certificate_pdf_response(self.get_object())

    @extend_schema(
        summary="Envoyer l'attestation par e-mail",
        description="PDF joint, à l'adresse du compte de l'apprenant (jamais une adresse libre). "
        "`delivery` dit ce qui s'est réellement passé. 409 si l'attestation est révoquée ou "
        "l'apprenant sans adresse.",
        request=None,
        responses=DeliverySerializer,
    )
    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        certificate = self.get_object()
        delivery = services.email_certificate(actor=request.user, certificate=certificate, request=request)
        return Response({"delivery": delivery, "to": certificate.enrollment.student.user.email})


@extend_schema(tags=[TAG])
class EligibilityView(APIView):
    permission_classes = [ActionCapabilities]
    required_capabilities = {"get": ("certificate.view", "kind:trainer")}

    @extend_schema(
        summary="Éligibilité d'une promotion",
        description="Un rang par apprenant (inscription confirmée, suspendue, terminée ou interrompue) : "
        "critères de la formation, valeur constatée, élément manquant, état et possibilité de délivrer "
        "(ATT-002). Un formateur ne voit que ses promotions (404 sinon).",
        parameters=[OpenApiParameter("cohort", OpenApiTypes.INT, required=True)],
        responses=CohortEligibilitySerializer,
    )
    def get(self, request):
        raw = request.query_params.get("cohort", "")
        if not raw.isdigit():
            raise ValidationError({"cohort": "Indiquez la session."})
        cohort = get_object_or_404(cohorts_visible_to(request.user), pk=int(raw))
        return Response(CohortEligibilitySerializer(cohort_eligibility(cohort, viewer=request.user)).data)


@extend_schema(tags=[TAG])
class VerifyView(APIView):
    """Vérification publique (ATT-004) : aucune authentification, 30 requêtes par minute et par adresse."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "certificate_verify"

    @extend_schema(
        summary="Vérifier une attestation",
        description="Par code de vérification (majuscules, espaces et tirets ignorés). Renvoie le nom "
        "abrégé, "
        "la formation, la période, la date de délivrance et le statut ; 404 pour un code inconnu.",
        responses={200: VerificationSerializer, 404: None},
    )
    def get(self, request, code):
        normalized = services.normalize_code(code)
        certificate = Certificate.objects.filter(verification_code=normalized).first() if normalized else None
        if certificate is None:
            raise NotFound("Aucune attestation ne correspond à ce code.")
        revoked = certificate.status == CertificateStatus.REVOKED
        data = {
            "reference": certificate.number,
            "holder_name": certificate.holder_short_name,
            "course_title": certificate.course_title,
            "document_label": certificate.document_label,
            "period": {"start": certificate.period_start, "end": certificate.period_end},
            "issued_on": timezone.localdate(certificate.issued_at),
            "status": VerificationStatus.REVOKED if revoked else VerificationStatus.VALID,
            "revoked_on": timezone.localdate(certificate.revoked_at)
            if revoked and certificate.revoked_at
            else None,
        }
        return Response(VerificationSerializer(data).data)


@extend_schema(tags=["Espace apprenant"])
class MyCertificateView(APIView):
    permission_classes = [IsStudent]

    @extend_schema(
        summary="Mon attestation",
        description="Pour chaque inscription en cours, terminée ou interrompue : critères de la formation "
        "avec "
        "ma valeur et l'élément manquant, et l'attestation délivrée (numéro, code de vérification). "
        "PDF : `me/certificates/{number}/pdf/`.",
        responses=MyCertificateSerializer(many=True),
    )
    def get(self, request):
        return Response(MyCertificateSerializer(student_certificates(request.user), many=True).data)


@extend_schema(
    tags=["Espace apprenant"],
    summary="Mon attestation en PDF",
    description="Attestation délivrée et non révoquée de l'apprenant connecté, désignée par son numéro "
    "(404 sinon, y compris pour celle d'un autre apprenant).",
    responses=PDF_RESPONSE,
)
class MyCertificatePdfView(APIView):
    permission_classes = [IsStudent]

    def get(self, request, number):
        certificate = get_object_or_404(
            certificate_queryset(),
            number=number,
            status=CertificateStatus.ISSUED,
            enrollment__student__user=request.user,
        )
        return certificate_pdf_response(certificate)
