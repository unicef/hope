from collections.abc import Callable
from decimal import Decimal
from functools import cache, cached_property, partial
from io import BytesIO
import logging
import mimetypes
from typing import TYPE_CHECKING, Any, cast
from zipfile import BadZipFile

from django.contrib.admin.options import get_content_type_for_model
from django.db import DatabaseError, transaction
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.http import FileResponse, Http404, HttpResponse
from django.utils import timezone
from django_filters import rest_framework as filters
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import mixins, serializers, status
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.generics import get_object_or_404
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from hope.api.caches import cached_response, etag_decorator
from hope.apps.account.actor_snapshot import ActorSnapshot, build_actor_snapshot
from hope.apps.account.permissions import Permissions
from hope.apps.activity_log.utils import copy_model_object, create_diff
from hope.apps.core.api.mixins import (
    BaseViewSet,
    BusinessAreaMixin,
    BusinessAreaProgramsAccessMixin,
    CountActionMixin,
    ProgramMixin,
    ProgramVisibilityMixin,
    SerializerActionMixin,
)
from hope.apps.core.api.parsers import DictDrfNestedParser
from hope.apps.core.utils import check_concurrency_version_in_mutation
from hope.apps.household.api.serializers.individual import AccountSerializer
from hope.apps.payment.api.caches import (
    PaymentPlanGroupListKeyConstructor,
    PaymentPlanKeyConstructor,
    PaymentPlanListKeyConstructor,
    PaymentPlanPurposeListKeyConstructor,
    PaymentVerificationListKeyConstructor,
    TargetPopulationListKeyConstructor,
)
from hope.apps.payment.api.filters import (
    NotEligiblePaymentSearchFilter,
    PaymentOfficeSearchFilter,
    PaymentPlanFilter,
    PaymentPlanGroupFilter,
    PaymentPlanOfficeSearchFilter,
    PaymentSearchFilter,
    PaymentVerificationRecordFilter,
    PendingPaymentFilter,
    TargetPopulationFilter,
)
from hope.apps.payment.api.querysets import with_payment_related_data
from hope.apps.payment.api.serializers import (
    AcceptanceProcessSerializer,
    AccountAttachmentUploadSerializer,
    ApplyCustomExchangeRateSerializer,
    ApplyEngineFormulaSerializer,
    ApplyFlatAmountEntitlementSerializer,
    AssignFundsCommitmentsSerializer,
    FinancialInstitutionChoiceSerializer,
    FollowUpInstructionCreateSerializer,
    FollowUpInstructionDetailSerializer,
    FollowUpInstructionListSerializer,
    FspChoicesSerializer,
    FSPXlsxTemplateSerializer,
    NotEligiblePaymentListSerializer,
    PaymentDetailSerializer,
    PaymentListSerializer,
    PaymentPlanAbortSerializer,
    PaymentPlanBulkActionSerializer,
    PaymentPlanCloseSerializer,
    PaymentPlanCreateFollowUpSerializer,
    PaymentPlanCreateTopUpSerializer,
    PaymentPlanCreateUpdateSerializer,
    PaymentPlanDetailSerializer,
    PaymentPlanExcludeBeneficiariesSerializer,
    PaymentPlanGroupCreateSerializer,
    PaymentPlanGroupDeliveryExportSerializer,
    PaymentPlanGroupDetailSerializer,
    PaymentPlanGroupListSerializer,
    PaymentPlanGroupReconciliationImportSerializer,
    PaymentPlanGroupSendXlsxPasswordSerializer,
    PaymentPlanGroupUpdateSerializer,
    PaymentPlanImportFileSerializer,
    PaymentPlanListSerializer,
    PaymentPlanSerializer,
    PaymentPlanSupportingDocumentSerializer,
    PaymentVerificationPlanActivateSerializer,
    PaymentVerificationPlanCreateSerializer,
    PaymentVerificationPlanDetailsSerializer,
    PaymentVerificationPlanImportSerializer,
    PaymentVerificationPlanListSerializer,
    PaymentVerificationSampleSizeSerializer,
    PaymentVerificationUpdateSerializer,
    PendingPaymentSerializer,
    RevertMarkPaymentAsFailedSerializer,
    SplitPaymentPlanSerializer,
    TargetPopulationCheckIdsResultSerializer,
    TargetPopulationCheckIdsSerializer,
    TargetPopulationCopySerializer,
    TargetPopulationCreateSerializer,
    TargetPopulationDetailSerializer,
    XlsxErrorSerializer,
)
from hope.apps.payment.celery_tasks import (
    export_payment_plan_group_delivery_xlsx_async_task,
    export_pdf_payment_plan_summary_async_task,
    import_payment_plan_fsp_extra_fields_from_xlsx_async_task,
    import_payment_plan_group_delivery_from_xlsx_async_task,
    import_payment_plan_payment_list_from_xlsx_async_task,
    payment_plan_apply_custom_exchange_rate_async_task,
    payment_plan_apply_engine_rule_async_task,
    payment_plan_apply_steficon_hh_selection_async_task,
    payment_plan_exclude_beneficiaries_async_task,
    payment_plan_full_rebuild_async_task,
    payment_plan_set_entitlement_flat_amount_async_task,
    send_payment_plan_group_delivery_xlsx_password_async_task,
)
from hope.apps.payment.flows import PaymentPlanFlow
from hope.apps.payment.notifications import PaymentPlanGroupReconciliationImportNotification
from hope.apps.payment.services.follow_up_instruction_service import FollowUpInstructionService
from hope.apps.payment.services.mark_as_failed import (
    mark_as_failed,
    revert_mark_as_failed,
)
from hope.apps.payment.services.payment_plan_services import PaymentPlanService
from hope.apps.payment.services.sampling import Sampling
from hope.apps.payment.services.top_up_amount_service import TopUpAmountTemplateService
from hope.apps.payment.services.verification_plan_crud_services import (
    VerificationPlanCrudServices,
    get_payment_records,
)
from hope.apps.payment.services.verification_plan_status_change_services import (
    VerificationPlanStatusChangeServices,
)
from hope.apps.payment.services.verifiers import PaymentVerificationArgumentVerifier
from hope.apps.payment.utils import (
    calculate_counts,
    from_received_to_status,
    log_payment_plan_supporting_document,
)
from hope.apps.payment.xlsx.xlsx_follow_up_instruction_reconciliation_import_service import (
    XlsxFollowUpInstructionReconciliationImportService,
)
from hope.apps.payment.xlsx.xlsx_payment_plan_delivery_import_service import (
    NULL_DELIVERY_POLICY_OPTION,
    OVERRIDE_OPTION,
)
from hope.apps.payment.xlsx.xlsx_payment_plan_fsp_extra_fields_export_service import (
    XlsxPaymentPlanFspExtraFieldsExportService,
)
from hope.apps.payment.xlsx.xlsx_payment_plan_fsp_extra_fields_import_service import (
    XlsxPaymentPlanFspExtraFieldsImportService,
)
from hope.apps.payment.xlsx.xlsx_payment_plan_group_delivery_export_service import (
    EmptyDeliveryExportError,
    XlsxPaymentPlanGroupDeliveryExportService,
)
from hope.apps.payment.xlsx.xlsx_payment_plan_group_delivery_import_service import (
    XlsxPaymentPlanGroupDeliveryImportService,
)
from hope.apps.payment.xlsx.xlsx_payment_plan_import_service import (
    XlsxPaymentPlanImportService,
)
from hope.apps.payment.xlsx.xlsx_verification_import_service import (
    XlsxVerificationImportService,
)
from hope.apps.program.api.serializers import PaymentPlanPurposeSerializer
from hope.apps.targeting.api.serializers import TargetPopulationListSerializer
from hope.apps.targeting.services.utils import check_entered_ids
from hope.contrib.vision.models import FundsCommitmentHeader
from hope.contrib.vision.services import FundsCommitmentAssignmentError, VisionService
from hope.models import (
    Account,
    AccountAttachment,
    BusinessArea,
    DeliveryMechanism,
    FileTemp,
    FinancialInstitution,
    FinancialServiceProvider,
    FinancialServiceProviderXlsxTemplate,
    FollowUpInstruction,
    Payment,
    PaymentPlan,
    PaymentPlanGroup,
    PaymentPlanSplit,
    PaymentPlanSupportingDocument,
    PaymentVerification,
    PaymentVerificationPlan,
    ProgramCycle,
    Rule,
    log_create,
)
from hope.models.payment_plan_purpose import PaymentPlanPurpose

if TYPE_CHECKING:
    from hope.models import User

logger = logging.getLogger(__name__)

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

REJECT_PERMISSION_BY_STATUS: dict[str | None, Permissions] = {
    PaymentPlan.Status.IN_APPROVAL: Permissions.PM_ACCEPTANCE_PROCESS_APPROVE,
    PaymentPlan.Status.IN_AUTHORIZATION: Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE,
    PaymentPlan.Status.IN_REVIEW: Permissions.PM_ACCEPTANCE_PROCESS_FINANCIAL_REVIEW,
}


class ScopedPaymentPlanMixin:
    payment_plan_url_kwarg = "payment_plan_pk"

    def scoped_payment_plan(self, pk: Any) -> PaymentPlan:
        return get_object_or_404(PaymentPlan, pk=pk, program_cycle__program=self.program)

    @cached_property
    def payment_plan(self) -> PaymentPlan:
        return self.scoped_payment_plan(self.kwargs.get(self.payment_plan_url_kwarg))


class PaymentPlanMixin:
    serializer_class = PaymentPlanSerializer
    filter_backends = (
        filters.DjangoFilterBackend,
        OrderingFilter,
    )
    filterset_class = PaymentPlanFilter


class PaymentVerificationViewSet(
    CountActionMixin,
    ProgramMixin,
    SerializerActionMixin,
    PaymentPlanMixin,
    ScopedPaymentPlanMixin,
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    BaseViewSet,
):
    program_model_field = "program_cycle__program"
    payment_plan_url_kwarg = "pk"
    queryset = (
        PaymentPlan.objects.filter(status__in=(PaymentPlan.Status.ACCEPTED, PaymentPlan.Status.FINISHED))
        .select_related("currency")
        .order_by("-created_at")
    )
    PERMISSIONS = [Permissions.PAYMENT_VERIFICATION_VIEW_LIST]
    serializer_classes_by_action = {
        "list": PaymentVerificationPlanListSerializer,
        "retrieve": PaymentVerificationPlanDetailsSerializer,
        "create_payment_verification_plan": PaymentVerificationPlanCreateSerializer,
        "update_payment_verification_plan": PaymentVerificationPlanCreateSerializer,
        "activate_payment_verification_plan": PaymentVerificationPlanActivateSerializer,
        "finish_payment_verification_plan": PaymentVerificationPlanActivateSerializer,
        "discard_payment_verification_plan": PaymentVerificationPlanActivateSerializer,
        "invalid_payment_verification_plan": PaymentVerificationPlanActivateSerializer,
        "delete_payment_verification_plan": PaymentVerificationPlanActivateSerializer,
        "export_xlsx_payment_verification_plan": PaymentVerificationPlanActivateSerializer,
        "import_xlsx_payment_verification_plan": PaymentVerificationPlanImportSerializer,
        "sample_size": PaymentVerificationPlanCreateSerializer,
    }
    permissions_by_action = {
        "list": [Permissions.PAYMENT_VERIFICATION_VIEW_LIST],
        "retrieve": [Permissions.PAYMENT_VERIFICATION_VIEW_DETAILS],
        "create_payment_verification_plan": [Permissions.PAYMENT_VERIFICATION_CREATE],
        "update_payment_verification_plan": [Permissions.PAYMENT_VERIFICATION_UPDATE],
        "activate_payment_verification_plan": [Permissions.PAYMENT_VERIFICATION_ACTIVATE],
        "finish_payment_verification_plan": [Permissions.PAYMENT_VERIFICATION_FINISH],
        "discard_payment_verification_plan": [Permissions.PAYMENT_VERIFICATION_DISCARD],
        "invalid_payment_verification_plan": [Permissions.PAYMENT_VERIFICATION_INVALID],
        "delete_payment_verification_plan": [Permissions.PAYMENT_VERIFICATION_DELETE],
        "export_xlsx_payment_verification_plan": [Permissions.PAYMENT_VERIFICATION_EXPORT],
        "import_xlsx_payment_verification_plan": [Permissions.PAYMENT_VERIFICATION_IMPORT],
        "sample_size": [Permissions.PAYMENT_VERIFICATION_CREATE],
    }

    def get_object(self) -> PaymentPlan:
        return self.payment_plan

    def get_verification_plan_object(self) -> PaymentVerificationPlan:
        return get_object_or_404(
            PaymentVerificationPlan,
            id=self.kwargs.get("verification_plan_id"),
            payment_plan=self.payment_plan,
        )

    @etag_decorator(PaymentVerificationListKeyConstructor)
    @cached_response(key_func=PaymentVerificationListKeyConstructor())
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)

    @extend_schema(
        request=PaymentVerificationPlanCreateSerializer,
        responses=PaymentVerificationSampleSizeSerializer,
    )
    @action(detail=True, methods=["post"], url_path="sample-size")
    def sample_size(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        input_data = serializer.validated_data

        verifier = PaymentVerificationArgumentVerifier(input_data)
        verifier.verify("sampling")
        verifier.verify("verification_channel")

        payment_records = get_payment_records(payment_plan, input_data.get("verification_channel"))
        sampling = Sampling(input_data, payment_plan, payment_records)
        number_of_recipients, sample_size = sampling.generate_sampling()

        return Response(
            PaymentVerificationSampleSizeSerializer(
                {
                    "number_of_recipients": number_of_recipients,
                    "sample_size": sample_size,
                }
            ).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=PaymentVerificationPlanCreateSerializer,
        responses={201: PaymentVerificationPlanDetailsSerializer},
    )
    @action(detail=True, methods=["post"], url_path="create-verification-plan")
    @transaction.atomic
    def create_payment_verification_plan(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """Create Payment Verification Plan."""
        payment_plan = self.get_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        verification_plan = VerificationPlanCrudServices.create(payment_plan, serializer.validated_data)
        log_create(
            PaymentVerificationPlan.ACTIVITY_LOG_MAPPING,
            "business_area",
            request.user,
            payment_plan.program,
            old_object=None,
            new_object=verification_plan,
        )
        payment_plan.refresh_from_db()
        return Response(
            data=PaymentVerificationPlanDetailsSerializer(payment_plan).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        request=PaymentVerificationPlanCreateSerializer,
        responses={200: PaymentVerificationPlanDetailsSerializer},
    )
    @action(
        detail=True,
        methods=["patch"],
        url_path="update-verification-plan/(?P<verification_plan_id>[^/.]+)",
    )
    @transaction.atomic
    def update_payment_verification_plan(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        pvp = self.get_verification_plan_object()
        serializer = self.get_serializer(pvp, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        old_payment_verification_plan = copy_model_object(pvp)
        pvp.verification_channel = serializer.validated_data.get("verification_channel")
        pvp.payment_record_verifications.all().delete()

        payment_verification_plan = VerificationPlanCrudServices.update(pvp, serializer.validated_data)

        payment_plan.refresh_from_db()
        log_create(
            PaymentVerificationPlan.ACTIVITY_LOG_MAPPING,
            "business_area",
            request.user,
            getattr(payment_verification_plan.get_program, "pk", None),
            old_object=old_payment_verification_plan,
            new_object=payment_verification_plan,
        )
        return Response(
            data=PaymentVerificationPlanDetailsSerializer(payment_verification_plan.payment_plan).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=PaymentVerificationPlanActivateSerializer,
        responses={200: PaymentVerificationPlanDetailsSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="activate-verification-plan/(?P<verification_plan_id>[^/.]+)",
    )
    @transaction.atomic
    def activate_payment_verification_plan(
        self, request: Request, verification_plan_id: str, *args: Any, **kwargs: Any
    ) -> Response:
        payment_plan = self.get_object()
        try:
            payment_verification_plan = PaymentVerificationPlan.objects.select_for_update(nowait=True).get(
                pk=verification_plan_id, payment_plan=payment_plan
            )
        except PaymentVerificationPlan.DoesNotExist:
            raise Http404
        except DatabaseError:
            raise ValidationError("Payment verification plan is locked by another request.")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        check_concurrency_version_in_mutation(serializer.validated_data.get("version"), payment_verification_plan)
        old_payment_verification_plan = copy_model_object(payment_verification_plan)

        payment_verification_plan = VerificationPlanStatusChangeServices(payment_verification_plan).activate()
        log_create(
            PaymentVerificationPlan.ACTIVITY_LOG_MAPPING,
            "business_area",
            request.user,
            getattr(payment_verification_plan.get_program, "pk", None),
            old_object=old_payment_verification_plan,
            new_object=payment_verification_plan,
        )
        return Response(
            data=PaymentVerificationPlanDetailsSerializer(payment_plan).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=PaymentVerificationPlanActivateSerializer,
        responses={200: PaymentVerificationPlanDetailsSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="finish-verification-plan/(?P<verification_plan_id>[^/.]+)",
    )
    @transaction.atomic
    def finish_payment_verification_plan(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        payment_verification_plan = self.get_verification_plan_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        check_concurrency_version_in_mutation(serializer.validated_data.get("version"), payment_verification_plan)
        old_payment_verification_plan = copy_model_object(payment_verification_plan)

        if payment_verification_plan.status != PaymentVerificationPlan.STATUS_ACTIVE:
            raise ValidationError("You can finish only ACTIVE verification")
        VerificationPlanStatusChangeServices(payment_verification_plan).finish()
        payment_verification_plan.refresh_from_db()
        log_create(
            PaymentVerificationPlan.ACTIVITY_LOG_MAPPING,
            "business_area",
            request.user,
            getattr(payment_verification_plan.get_program, "pk", None),
            old_object=old_payment_verification_plan,
            new_object=payment_verification_plan,
        )
        return Response(
            data=PaymentVerificationPlanDetailsSerializer(payment_plan).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=PaymentVerificationPlanActivateSerializer,
        responses={200: PaymentVerificationPlanDetailsSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="discard-verification-plan/(?P<verification_plan_id>[^/.]+)",
    )
    @transaction.atomic
    def discard_payment_verification_plan(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        payment_verification_plan = self.get_verification_plan_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        check_concurrency_version_in_mutation(serializer.validated_data.get("version"), payment_verification_plan)

        old_payment_verification_plan = copy_model_object(payment_verification_plan)

        payment_verification_plan = VerificationPlanStatusChangeServices(payment_verification_plan).discard()
        log_create(
            PaymentVerificationPlan.ACTIVITY_LOG_MAPPING,
            "business_area",
            request.user,
            getattr(payment_verification_plan.get_program, "pk", None),
            old_object=old_payment_verification_plan,
            new_object=payment_verification_plan,
        )
        return Response(
            data=PaymentVerificationPlanDetailsSerializer(payment_plan).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=PaymentVerificationPlanActivateSerializer,
        responses={200: PaymentVerificationPlanDetailsSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="invalid-verification-plan/(?P<verification_plan_id>[^/.]+)",
    )
    @transaction.atomic
    def invalid_payment_verification_plan(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        payment_verification_plan = self.get_verification_plan_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        check_concurrency_version_in_mutation(serializer.validated_data.get("version"), payment_verification_plan)
        old_payment_verification_plan = copy_model_object(payment_verification_plan)

        payment_verification_plan = VerificationPlanStatusChangeServices(payment_verification_plan).mark_invalid()
        log_create(
            PaymentVerificationPlan.ACTIVITY_LOG_MAPPING,
            "business_area",
            request.user,
            getattr(payment_verification_plan.get_program, "pk", None),
            old_object=old_payment_verification_plan,
            new_object=payment_verification_plan,
        )
        return Response(
            data=PaymentVerificationPlanDetailsSerializer(payment_plan).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=PaymentVerificationPlanActivateSerializer,
        responses={200: PaymentVerificationPlanDetailsSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="delete-verification-plan/(?P<verification_plan_id>[^/.]+)",
    )
    @transaction.atomic
    def delete_payment_verification_plan(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        payment_verification_plan = self.get_verification_plan_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        check_concurrency_version_in_mutation(serializer.validated_data.get("version"), payment_verification_plan)
        program_id = getattr(payment_verification_plan.get_program, "pk", None)
        old_payment_verification_plan = copy_model_object(payment_verification_plan)

        VerificationPlanCrudServices.delete(payment_verification_plan)
        log_create(
            PaymentVerificationPlan.ACTIVITY_LOG_MAPPING,
            "business_area",
            request.user,
            program_id,
            old_object=old_payment_verification_plan,
            new_object=None,
        )
        return Response(
            data=PaymentVerificationPlanDetailsSerializer(payment_plan).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=PaymentVerificationPlanActivateSerializer,
        responses={200: PaymentVerificationPlanDetailsSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="export-xlsx/(?P<verification_plan_id>[^/.]+)",
    )
    @transaction.atomic
    def export_xlsx_payment_verification_plan(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        payment_verification_plan = self.get_verification_plan_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        check_concurrency_version_in_mutation(serializer.validated_data.get("version"), payment_verification_plan)
        program_id = getattr(payment_verification_plan.get_program, "pk", None)
        old_payment_verification_plan = copy_model_object(payment_verification_plan)

        payment_verification_plan = VerificationPlanStatusChangeServices(payment_verification_plan).export_xlsx(
            str(request.user.pk)
        )
        log_create(
            PaymentVerificationPlan.ACTIVITY_LOG_MAPPING,
            "business_area",
            request.user,
            program_id,
            old_object=old_payment_verification_plan,
            new_object=payment_verification_plan,
        )
        return Response(
            data=PaymentVerificationPlanDetailsSerializer(payment_plan).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=PaymentVerificationPlanImportSerializer,
        responses={
            200: PaymentVerificationPlanDetailsSerializer,
            400: XlsxErrorSerializer,
        },
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="import-xlsx/(?P<verification_plan_id>[^/.]+)",
        parser_classes=[DictDrfNestedParser],
    )
    @transaction.atomic
    def import_xlsx_payment_verification_plan(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        payment_verification_plan = self.get_verification_plan_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        file = serializer.validated_data["file"]
        check_concurrency_version_in_mutation(serializer.validated_data.get("version"), payment_verification_plan)
        program_id = getattr(payment_verification_plan.get_program, "pk", None)
        old_payment_verification_plan = copy_model_object(payment_verification_plan)

        import_service = XlsxVerificationImportService(payment_verification_plan, file)
        import_service.open_workbook()
        import_service.validate()
        if len(import_service.errors):
            return Response(
                data=XlsxErrorSerializer(import_service.errors, many=True, context={"request": request}).data,
                status=status.HTTP_400_BAD_REQUEST,
            )

        payment_verification_plan = VerificationPlanStatusChangeServices(payment_verification_plan).import_xlsx(file)

        log_create(
            PaymentVerificationPlan.ACTIVITY_LOG_MAPPING,
            "business_area",
            request.user,
            program_id,
            old_object=old_payment_verification_plan,
            new_object=payment_verification_plan,
        )
        return Response(
            data=PaymentVerificationPlanDetailsSerializer(payment_plan).data,
            status=status.HTTP_200_OK,
        )


class PaymentVerificationRecordViewSet(
    CountActionMixin, ProgramMixin, SerializerActionMixin, ScopedPaymentPlanMixin, BaseViewSet
):
    queryset = Payment.objects.all()
    program_model_field = "program_cycle__program"
    payment_plan_url_kwarg = "payment_verification_pk"
    PERMISSIONS = [Permissions.PAYMENT_VERIFICATION_VIEW_LIST]
    serializer_classes_by_action = {
        "list": PaymentListSerializer,
        "retrieve": PaymentDetailSerializer,
        "partial_update": PaymentVerificationUpdateSerializer,
    }
    permissions_by_action = {
        "list": [Permissions.PAYMENT_VERIFICATION_VIEW_DETAILS],
        "retrieve": [Permissions.PAYMENT_VERIFICATION_VIEW_DETAILS],
        "partial_update": [Permissions.PAYMENT_VERIFICATION_VERIFY],
    }
    filter_backends = (DjangoFilterBackend,)
    filterset_class = PaymentVerificationRecordFilter

    def get_object(self) -> PaymentPlan:
        return self.payment_plan

    def get_verification_record(self) -> Payment:
        return get_object_or_404(
            with_payment_related_data(Payment.objects.all()),
            id=self.kwargs.get("pk"),
            parent=self.payment_plan,
        )

    def get_queryset(self) -> QuerySet:
        has_verification = Exists(PaymentVerification.objects.filter(payment=OuterRef("pk")))
        return with_payment_related_data(self.payment_plan.eligible_payments.filter(has_verification))

    @extend_schema(
        responses={
            200: PaymentListSerializer(many=True),
        },
    )
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """Return list of verification records."""
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    def retrieve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment = self.get_verification_record()
        serializer = self.get_serializer(payment)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @extend_schema(
        request=PaymentVerificationUpdateSerializer,
        responses={200: PaymentDetailSerializer},
    )
    @transaction.atomic
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """Update verification amount."""
        payment = self.get_verification_record()
        payment_verification = payment.payment_verifications.first()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        check_concurrency_version_in_mutation(serializer.validated_data.get("version"), payment_verification)
        received_amount = serializer.validated_data["received_amount"]
        received = serializer.validated_data["received"]
        old_payment_verification = copy_model_object(payment_verification)
        if (
            payment_verification.payment_verification_plan.verification_channel
            != PaymentVerificationPlan.VERIFICATION_CHANNEL_MANUAL
        ):
            raise ValidationError("You can only update status of payment verification for MANUAL verification method")
        if payment_verification.payment_verification_plan.status != PaymentVerificationPlan.STATUS_ACTIVE:
            raise ValidationError(
                f"You can only update status of payment verification for "
                f"{PaymentVerificationPlan.STATUS_ACTIVE} cash plan verification"
            )
        if not payment_verification.is_manually_editable:
            raise ValidationError("You can only edit payment verification in first 10 minutes")
        delivered_amount = payment_verification.payment.delivered_quantity

        if received is None and received_amount is not None and received_amount == 0:
            raise ValidationError("You can't set received_amount {received_amount} and not set received to NO")
        if received is None and received_amount is not None:
            raise ValidationError("You can't set received_amount {received_amount} and not set received to YES")
        if received_amount == 0 and received:
            raise ValidationError("If 'Amount Received' equals to 0, please set status as 'Not Received'")
        if received_amount is not None and received_amount != 0 and not received:
            raise ValidationError(f"If received_amount({received_amount}) is not 0, you should set received to YES")

        payment_verification.status = from_received_to_status(received, received_amount, delivered_amount)  # type: ignore[arg-type]
        payment_verification.status_date = timezone.now()
        payment_verification.received_amount = received_amount
        payment_verification.save()
        payment_verification_plan = payment_verification.payment_verification_plan
        calculate_counts(payment_verification_plan)
        payment_verification_plan.save()
        log_create(
            PaymentVerification.ACTIVITY_LOG_MAPPING,
            "business_area",
            request.user,
            getattr(payment_verification_plan.get_program, "pk", None),
            old_object=old_payment_verification,
            new_object=payment_verification,
        )
        payment.refresh_from_db()

        return Response(
            PaymentDetailSerializer(payment, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )


class PaymentPlanViewSet(
    CountActionMixin,
    ProgramMixin,
    SerializerActionMixin,
    PaymentPlanMixin,
    ScopedPaymentPlanMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    BaseViewSet,
):
    BLOCKED_ACTIONS_FOR_INSTRUCTION_MANAGED = {
        "partial_update",
        "destroy",
        "lock",
        "unlock",
        "lock_fsp",
        "unlock_fsp",
        "send_for_approval",
        "reject",
        "approve",
        "authorize",
        "mark_as_released",
        "send_to_payment_gateway",
        "fsp_extra_fields_import_xlsx",
        "split",
        "close",
        "abort",
        "reactivate_abort",
    }
    program_model_field = "program_cycle__program"
    queryset = (
        PaymentPlan.objects.exclude(status__in=PaymentPlan.PRE_PAYMENT_PLAN_STATUSES)
        .select_related("program_cycle__program__data_collecting_type", "currency", "payment_plan_group")
        .prefetch_related("child_plans")
        .order_by("-created_at")
    )
    http_method_names = ["get", "post", "patch", "delete"]
    PERMISSIONS = [Permissions.PM_VIEW_LIST]
    serializer_classes_by_action = {
        "list": PaymentPlanListSerializer,
        "retrieve": PaymentPlanDetailSerializer,
        "create": PaymentPlanCreateUpdateSerializer,
        "create_follow_up": PaymentPlanCreateFollowUpSerializer,
        "create_top_up": PaymentPlanCreateTopUpSerializer,
        "create_top_up_amendment": PaymentPlanCreateTopUpSerializer,
        "partial_update": PaymentPlanCreateUpdateSerializer,
        "exclude_beneficiaries": PaymentPlanExcludeBeneficiariesSerializer,
        "apply_engine_formula": ApplyEngineFormulaSerializer,
        "entitlement_flat_amount": ApplyFlatAmountEntitlementSerializer,
        "entitlement_import_xlsx": PaymentPlanImportFileSerializer,
        "fsp_extra_fields_import_xlsx": PaymentPlanImportFileSerializer,
        "reject": AcceptanceProcessSerializer,
        "approve": AcceptanceProcessSerializer,
        "authorize": AcceptanceProcessSerializer,
        "mark_as_released": AcceptanceProcessSerializer,
        "split": SplitPaymentPlanSerializer,
        "fsp_xlsx_template_list": FSPXlsxTemplateSerializer,
        "assign_funds_commitments": AssignFundsCommitmentsSerializer,
        "abort": PaymentPlanAbortSerializer,
        "close": PaymentPlanCloseSerializer,
        "custom_exchange_rate": ApplyCustomExchangeRateSerializer,
    }
    permissions_by_action = {
        "list": [
            Permissions.PM_VIEW_LIST,
        ],
        "retrieve": [
            Permissions.PM_VIEW_DETAILS,
        ],
        "create": [Permissions.PM_CREATE],
        "create_follow_up": [Permissions.PM_CREATE],
        "create_top_up": [Permissions.PM_CREATE],
        "top_up_amount_template": [Permissions.PM_CREATE],
        "create_top_up_amendment": [Permissions.PM_CREATE],
        "partial_update": [Permissions.PM_CREATE],
        "destroy": [Permissions.PM_CREATE],
        "exclude_beneficiaries": [Permissions.PM_EXCLUDE_BENEFICIARIES_FROM_FOLLOW_UP_PP],
        "apply_engine_formula": [Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS],
        "lock": [Permissions.PM_LOCK_AND_UNLOCK],
        "unlock": [Permissions.PM_LOCK_AND_UNLOCK],
        "lock_fsp": [Permissions.PM_LOCK_AND_UNLOCK_FSP],
        "unlock_fsp": [Permissions.PM_LOCK_AND_UNLOCK_FSP],
        "entitlement_export_xlsx": [Permissions.PM_VIEW_LIST],
        "entitlement_import_xlsx": [Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS],
        "fsp_extra_fields_template": [Permissions.PM_VIEW_LIST],
        "fsp_extra_fields_import_xlsx": [Permissions.PM_IMPORT_XLSX_WITH_RECONCILIATION],
        "entitlement_flat_amount": [
            Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS,
            Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS,
        ],
        "send_for_approval": [Permissions.PM_SEND_FOR_APPROVAL],
        "approve": [Permissions.PM_ACCEPTANCE_PROCESS_APPROVE],
        "authorize": [Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE],
        "mark_as_released": [Permissions.PM_ACCEPTANCE_PROCESS_FINANCIAL_REVIEW],
        "send_to_payment_gateway": [Permissions.PM_SEND_TO_PAYMENT_GATEWAY],
        "split": [Permissions.PM_SPLIT],
        "export_pdf_payment_plan_summary": [Permissions.PM_EXPORT_PDF_SUMMARY],
        "fsp_xlsx_template_list": [Permissions.PM_EXPORT_XLSX_FOR_FSP],
        "assign_funds_commitments": [Permissions.PM_ASSIGN_FUNDS_COMMITMENTS],
        "ready_for_closure": [Permissions.PM_MARK_READY_FOR_CLOSURE],
        "send_back_to_finished": [Permissions.PM_MARK_READY_FOR_CLOSURE],
        "close": [Permissions.PM_CLOSE_FINISHED],
        "abort": [Permissions.PM_ABORT],
        "reactivate_abort": [Permissions.PM_REACTIVATE_ABORT],
        "custom_exchange_rate": [
            Permissions.PM_CUSTOM_EXCHANGE_RATE,
        ],
    }

    def get_object(self) -> PaymentPlan:
        payment_plan = self.scoped_payment_plan(self.kwargs.get("pk"))
        if payment_plan.is_instruction_managed and self.action in self.BLOCKED_ACTIONS_FOR_INSTRUCTION_MANAGED:
            raise ValidationError("This Payment Plan is managed by a Follow Up Instruction.")
        return payment_plan

    @etag_decorator(PaymentPlanListKeyConstructor)
    @cached_response(key_func=PaymentPlanListKeyConstructor())
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)

    @transaction.atomic
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        if "target_population_id" not in request.data:
            raise ValidationError("target_population_id is required")
        payment_plan = self.scoped_payment_plan(request.data.get("target_population_id"))
        # Despite the name this updates an existing plan, so the serializer gets the instance:
        # that is what lets the currency field keep a plan on its deprecated row when the client
        # echoes back the code a GET handed out. The view still saves via PaymentPlanService.
        serializer = self.get_serializer(payment_plan, data=request.data, context={"payment_plan": payment_plan})
        serializer.is_valid(raise_exception=True)
        old_payment_plan = copy_model_object(payment_plan)

        payment_plan = PaymentPlanService(payment_plan=payment_plan).open(input_data=serializer.validated_data)
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        response_serializer = PaymentPlanDetailSerializer(payment_plan, context={"request": request})
        return Response(
            data=response_serializer.data,
            status=status.HTTP_201_CREATED,
        )

    def _create_child_plan_response(self, request: Request, plan_type: "PaymentPlan.PlanType") -> Response:
        """Shared body for the create-follow-up / create-top-up / create-top-up-amendment actions."""
        payment_plan = self.get_object()
        user = request.user
        serializer = self.get_serializer(data=request.data, context={"payment_plan": payment_plan})
        serializer.is_valid(raise_exception=True)
        child_pp = PaymentPlanService(payment_plan).create_child_plan(
            plan_type=plan_type,
            user=user,
            dispersion_start_date=serializer.validated_data["dispersion_start_date"],
            dispersion_end_date=serializer.validated_data["dispersion_end_date"],
            top_up_amount=serializer.validated_data.get("amounts") or serializer.validated_data.get("fixed_amount"),
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=user,
            programs=child_pp.program,
            old_object=None,
            new_object=child_pp,
        )
        return Response(
            data=PaymentPlanDetailSerializer(child_pp, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        request=PaymentPlanCreateFollowUpSerializer,
        responses={201: PaymentPlanDetailSerializer},
    )
    @action(detail=True, methods=["post"], url_path="create-follow-up")
    @transaction.atomic
    def create_follow_up(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return self._create_child_plan_response(request, PaymentPlan.PlanType.FOLLOW_UP)

    @extend_schema(
        request=PaymentPlanCreateTopUpSerializer,
        responses={201: PaymentPlanDetailSerializer},
    )
    @action(detail=True, methods=["post"], url_path="create-top-up", parser_classes=[MultiPartParser, JSONParser])
    @transaction.atomic
    def create_top_up(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return self._create_child_plan_response(request, PaymentPlan.PlanType.TOP_UP)

    @extend_schema(responses={(200, XLSX_CONTENT_TYPE): OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"], url_path="top-up-amount-template")
    def top_up_amount_template(self, request: Request, *args: Any, **kwargs: Any) -> HttpResponse:
        """Blank per-beneficiary amount template for the child plan this plan can spawn.

        A Standard plan gets the Top-Up template, a Top-Up gets the Amendment one; the sheet is
        identical either way, only the row set differs. Served straight back rather than through
        the async FileTemp route the entitlement export uses: the sheet is built from rows that
        already exist, so there is nothing to wait for.
        """
        payment_plan = self.get_object()
        if payment_plan.plan_type not in (PaymentPlan.PlanType.REGULAR, PaymentPlan.PlanType.TOP_UP):
            raise ValidationError(f"No amount template exists for a {payment_plan.plan_type} plan")
        if payment_plan.status not in PaymentPlan.CHILD_PLAN_SOURCE_STATUSES:
            raise ValidationError(
                f"The amount template is only available for an Accepted or Finished plan, got {payment_plan.status}"
            )
        if not payment_plan.eligible_payments_for_child_plan().exists():
            child_plan = "top-up amendment" if payment_plan.plan_type == PaymentPlan.PlanType.TOP_UP else "top-up"
            raise ValidationError(f"Cannot create a {child_plan} for a payment plan with no eligible payments")

        workbook = TopUpAmountTemplateService(payment_plan).generate_workbook()
        buffer = BytesIO()
        workbook.save(buffer)
        filename = f"top_up_amount_template_{payment_plan.unicef_id or payment_plan.id}.xlsx"
        response = HttpResponse(buffer.getvalue(), content_type=XLSX_CONTENT_TYPE)
        response["Content-Disposition"] = f"attachment; filename={filename}"
        return response

    @extend_schema(
        request=PaymentPlanCreateTopUpSerializer,
        responses={201: PaymentPlanDetailSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="create-top-up-amendment",
        parser_classes=[MultiPartParser, JSONParser],
    )
    @transaction.atomic
    def create_top_up_amendment(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return self._create_child_plan_response(request, PaymentPlan.PlanType.TOP_UP_AMENDMENT)

    @transaction.atomic
    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan=payment_plan).delete()
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=PaymentPlanExcludeBeneficiariesSerializer,
        responses={200: PaymentPlanDetailSerializer},
    )
    @action(detail=True, methods=["post"], url_path="exclude-beneficiaries")
    @transaction.atomic
    def exclude_beneficiaries(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()

        if payment_plan.status not in (
            PaymentPlan.Status.OPEN,
            PaymentPlan.Status.LOCKED,
        ):
            raise ValidationError("Beneficiary can be excluded only for 'Open' or 'Locked' status of Payment Plan")

        serializer = self.get_serializer(
            data=request.data,
        )
        serializer.is_valid(raise_exception=True)
        payment_plan_exclude_beneficiaries_async_task(
            payment_plan,
            serializer.validated_data["excluded_households_ids"],
            serializer.validated_data.get("exclusion_reason", ""),
            str(request.user.pk),
        )

        flow = PaymentPlanFlow(payment_plan)
        flow.background_action_status_excluding_beneficiaries()
        payment_plan.exclude_household_error = ""
        payment_plan.save(update_fields=["background_action_status", "exclude_household_error"])

        payment_plan.refresh_from_db()

        response_serializer = PaymentPlanDetailSerializer(payment_plan, context={"request": request})
        return Response(
            data=response_serializer.data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["get"])
    @transaction.atomic
    def lock(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan).execute_update_status_action(
            input_data={"action": PaymentPlan.Action.LOCK}, user=request.user
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(status=status.HTTP_200_OK, data={"message": "Payment Plan locked"})

    @action(detail=True, methods=["get"])
    @transaction.atomic
    def unlock(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan).execute_update_status_action(
            input_data={"action": PaymentPlan.Action.UNLOCK}, user=request.user
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(status=status.HTTP_200_OK, data={"message": "Payment Plan unlocked"})

    @action(
        detail=True,
        methods=["get"],
        url_path="lock-fsp",
    )
    @transaction.atomic
    def lock_fsp(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan).execute_update_status_action(
            input_data={"action": PaymentPlan.Action.LOCK_FSP}, user=request.user
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(status=status.HTTP_200_OK, data={"message": "Payment Plan FSP locked"})

    @action(
        detail=True,
        methods=["get"],
        url_path="unlock-fsp",
    )
    @transaction.atomic
    def unlock_fsp(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan).execute_update_status_action(
            input_data={"action": PaymentPlan.Action.UNLOCK_FSP}, user=request.user
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(status=status.HTTP_200_OK, data={"message": "Payment Plan FSP unlocked"})

    @extend_schema(
        request=ApplyEngineFormulaSerializer,
        responses={200: PaymentPlanDetailSerializer},
    )
    @action(detail=True, methods=["post"], url_path="apply-engine-formula")
    @transaction.atomic
    def apply_engine_formula(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        if payment_plan.plan_type == PaymentPlan.PlanType.FOLLOW_UP:
            raise ValidationError("Entitlement actions are not available for Follow Up Payment Plans.")
        serializer = self.get_serializer(
            data=request.data,
        )
        if serializer.is_valid():
            engine_formula_rule_id = serializer.validated_data["engine_formula_rule_id"]
            if version := serializer.validated_data.get("version"):
                check_concurrency_version_in_mutation(version, payment_plan)
            engine_rule = get_object_or_404(Rule, id=engine_formula_rule_id, allowed_business_areas=self.business_area)
            if payment_plan.status not in PaymentPlan.CAN_RUN_ENGINE_FORMULA_FOR_ENTITLEMENT:
                raise ValidationError(f"Not allowed to run engine formula within status {payment_plan.status}.")
            if not engine_rule.enabled or engine_rule.deprecated:
                raise ValidationError("This engine rule is not enabled or is deprecated.")
            # PaymentPlan entitlement
            old_payment_plan = copy_model_object(payment_plan)
            if payment_plan.background_action_status == PaymentPlan.BackgroundActionStatus.RULE_ENGINE_RUN:
                raise ValidationError("Rule Engine run in progress")
            flow = PaymentPlanFlow(payment_plan)
            flow.background_action_status_steficon_run()
            payment_plan.save()
            user_id = str(request.user.pk)
            transaction.on_commit(lambda: payment_plan_apply_engine_rule_async_task(payment_plan, engine_rule, user_id))

            log_create(
                mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
                business_area_field="business_area",
                user=request.user,
                programs=payment_plan.program.pk,
                old_object=old_payment_plan,
                new_object=payment_plan,
            )
            payment_plan.refresh_from_db(fields=["background_action_status"])
            response_serializer = PaymentPlanDetailSerializer(payment_plan, context={"request": request})
            return Response(
                data=response_serializer.data,
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(
        detail=True,
        methods=["get"],
        url_path="entitlement-export-xlsx",
    )
    @transaction.atomic
    def entitlement_export_xlsx(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        if payment_plan.plan_type == PaymentPlan.PlanType.FOLLOW_UP:
            raise ValidationError("Entitlement actions are not available for Follow Up Payment Plans.")
        old_payment_plan = copy_model_object(payment_plan)

        if payment_plan.status != PaymentPlan.Status.LOCKED:
            raise ValidationError("You can only export Payment List for LOCKED Payment Plan")

        payment_plan = PaymentPlanService(payment_plan=payment_plan).export_xlsx(user_id=str(request.user.pk))
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(
            data=PaymentPlanDetailSerializer(payment_plan, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=PaymentPlanImportFileSerializer,
        responses={200: PaymentPlanDetailSerializer, 400: XlsxErrorSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="entitlement-import-xlsx",
        parser_classes=[DictDrfNestedParser],
    )
    @transaction.atomic
    def entitlement_import_xlsx(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        if payment_plan.plan_type == PaymentPlan.PlanType.FOLLOW_UP:
            raise ValidationError("Entitlement actions are not available for Follow Up Payment Plans.")
        if payment_plan.status != PaymentPlan.Status.LOCKED:
            raise ValidationError("User can only import for LOCKED Payment Plan")
        if payment_plan.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_ENTITLEMENTS:
            raise ValidationError("Import in progress")

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        file = serializer.validated_data["file"]
        with transaction.atomic():
            import_service = XlsxPaymentPlanImportService(payment_plan, file)
            import_service.open_workbook()
            import_service.validate()
            if import_service.errors:
                return Response(
                    data=XlsxErrorSerializer(import_service.errors, many=True, context={"request": request}).data,
                    status=status.HTTP_400_BAD_REQUEST,
                )
            old_payment_plan = copy_model_object(payment_plan)
            if old_payment_plan.imported_file:
                old_payment_plan.imported_file = copy_model_object(payment_plan.imported_file)
            flow = PaymentPlanFlow(payment_plan)
            flow.background_action_status_xlsx_importing_entitlements()
            payment_plan.save()
            payment_plan = import_service.create_import_xlsx_file(request.user)

            user_id = str(request.user.pk)
            transaction.on_commit(lambda: import_payment_plan_payment_list_from_xlsx_async_task(payment_plan, user_id))
            log_create(
                mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
                business_area_field="business_area",
                user=request.user,
                programs=payment_plan.program.pk,
                old_object=old_payment_plan,
                new_object=payment_plan,
            )
        return Response(
            data=PaymentPlanDetailSerializer(payment_plan, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["get"], url_path="fsp-extra-fields-template")
    def fsp_extra_fields_template(self, request: Request, *args: Any, **kwargs: Any) -> FileResponse:
        payment_plan = self.get_object()
        if payment_plan.status != PaymentPlan.Status.LOCKED_FSP:
            raise ValidationError("FSP extra fields template is available only for LOCKED_FSP Payment Plans.")

        service = XlsxPaymentPlanFspExtraFieldsExportService(payment_plan)
        output = BytesIO()
        service.generate_workbook().save(output)
        output.seek(0)
        return FileResponse(
            output,
            as_attachment=True,
            filename=service.filename,
        )

    @extend_schema(
        request=PaymentPlanImportFileSerializer,
        responses={200: PaymentPlanDetailSerializer, 400: XlsxErrorSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="fsp-extra-fields-import-xlsx",
        parser_classes=[DictDrfNestedParser],
    )
    @transaction.atomic
    def fsp_extra_fields_import_xlsx(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        if payment_plan.status != PaymentPlan.Status.LOCKED_FSP:
            raise ValidationError("FSP extra fields can be imported only for LOCKED_FSP Payment Plans.")
        if (
            payment_plan.background_action_status is not None
            and payment_plan.background_action_status not in PaymentPlan.BACKGROUND_ACTION_ERROR_STATES
        ):
            raise ValidationError("Another background action is already in progress.")

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        file = serializer.validated_data["file"]
        import_service = XlsxPaymentPlanFspExtraFieldsImportService(payment_plan, file)
        try:
            import_service.open_workbook()
        except BadZipFile:
            raise ValidationError("Invalid XLSX file. Upload another file.")
        import_service.validate()
        if import_service.errors:
            return Response(
                data=XlsxErrorSerializer(import_service.errors, many=True, context={"request": request}).data,
                status=status.HTTP_400_BAD_REQUEST,
            )

        file.seek(0)
        file_temp = FileTemp.objects.create(
            object_id=payment_plan.pk,
            content_type=get_content_type_for_model(payment_plan),
            created_by=request.user,
            file=file,
        )
        old_payment_plan = copy_model_object(payment_plan)
        flow = PaymentPlanFlow(payment_plan)
        flow.background_action_status_xlsx_importing_fsp_extra_fields()
        payment_plan.save(update_fields=["background_action_status", "updated_at"])
        user_id = str(request.user.pk)
        transaction.on_commit(
            lambda: import_payment_plan_fsp_extra_fields_from_xlsx_async_task(
                payment_plan,
                str(file_temp.id),
                user_id,
            )
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(
            data=PaymentPlanDetailSerializer(payment_plan, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=ApplyFlatAmountEntitlementSerializer,
        responses={200: PaymentPlanDetailSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="entitlement-flat-amount",
    )
    @transaction.atomic
    def entitlement_flat_amount(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        if payment_plan.plan_type == PaymentPlan.PlanType.FOLLOW_UP:
            raise ValidationError("Entitlement actions are not available for Follow Up Payment Plans.")
        serializer = self.get_serializer(
            data=request.data,
        )
        if payment_plan.status != PaymentPlan.Status.LOCKED:
            raise ValidationError("User can only set entitlements for LOCKED Payment Plan")
        if payment_plan.background_action_status is not None:
            raise ValidationError("Import in progress")

        if serializer.is_valid():
            flat_amount_value = serializer.validated_data["flat_amount_value"]
            if version := serializer.validated_data.get("version"):
                check_concurrency_version_in_mutation(version, payment_plan)
            # PaymentPlan entitlement
            flow = PaymentPlanFlow(payment_plan)
            flow.background_action_status_importing_entitlements()
            payment_plan.flat_amount_value = flat_amount_value
            payment_plan.save()
            payment_plan.refresh_from_db(fields=["background_action_status", "flat_amount_value"])
            flat_amount_user_id = str(request.user.pk)
            transaction.on_commit(
                lambda: payment_plan_set_entitlement_flat_amount_async_task(payment_plan, flat_amount_user_id)
            )
            response_serializer = PaymentPlanDetailSerializer(payment_plan, context={"request": request})
            return Response(
                data=response_serializer.data,
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @extend_schema(
        request=ApplyCustomExchangeRateSerializer,
        responses={200: PaymentPlanDetailSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="custom-exchange-rate",
    )
    @transaction.atomic
    def custom_exchange_rate(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        serializer = self.get_serializer(data=request.data)
        if payment_plan.status not in [PaymentPlan.Status.OPEN, PaymentPlan.Status.IN_REVIEW]:
            raise ValidationError("User can only set custom exchange rate for OPEN/IN_REVIEW Payment Plan")
        serializer.is_valid(raise_exception=True)

        exchange_rate = serializer.validated_data.get("custom_exchange_rate")
        unore_exchange_rate = serializer.validated_data.get("unore_exchange_rate")
        if version := serializer.validated_data.get("version"):
            check_concurrency_version_in_mutation(version, payment_plan)

        flow = PaymentPlanFlow(payment_plan)
        flow.background_action_status_applying_custom_exchange_rate()

        if exchange_rate is not None:
            payment_plan.exchange_rate = exchange_rate
            payment_plan.custom_exchange_rate = True
            payment_plan.custom_exchange_rate_set_by = cast("User", request.user)
        else:
            payment_plan.exchange_rate = unore_exchange_rate
            payment_plan.custom_exchange_rate = False
            payment_plan.custom_exchange_rate_set_by = None
        payment_plan.save(
            update_fields=[
                "background_action_status",
                "custom_exchange_rate",
                "exchange_rate",
                "custom_exchange_rate_set_by",
            ]
        )
        payment_plan.refresh_from_db(
            fields=[
                "background_action_status",
                "custom_exchange_rate",
                "exchange_rate",
                "custom_exchange_rate_set_by",
            ]
        )
        transaction.on_commit(lambda: payment_plan_apply_custom_exchange_rate_async_task(payment_plan))
        response_serializer = PaymentPlanDetailSerializer(payment_plan, context={"request": request})
        return Response(
            data=response_serializer.data,
            status=status.HTTP_200_OK,
        )

    @action(
        detail=True,
        methods=["get"],
        url_path="send-for-approval",
    )
    @transaction.atomic
    def send_for_approval(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan).execute_update_status_action(
            input_data={"action": PaymentPlan.Action.SEND_FOR_APPROVAL},
            user=request.user,
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(
            data=PaymentPlanDetailSerializer(payment_plan, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def reject(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)

        reject_permission = REJECT_PERMISSION_BY_STATUS.get(payment_plan.status)
        if reject_permission and not request.user.has_perm(reject_permission.value, payment_plan.program_cycle.program):
            raise PermissionDenied(detail={"required_permissions": [reject_permission.value]})
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = {"action": PaymentPlan.Action.REJECT, "comment": serializer.validated_data.get("comment")}
        payment_plan = PaymentPlanService(payment_plan).execute_update_status_action(input_data=data, user=request.user)
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(
            data=PaymentPlanDetailSerializer(payment_plan, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def approve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = {"action": PaymentPlan.Action.APPROVE, "comment": serializer.validated_data.get("comment")}
        payment_plan = PaymentPlanService(payment_plan).execute_update_status_action(input_data=data, user=request.user)
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(
            data=PaymentPlanDetailSerializer(payment_plan, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def authorize(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = {"action": PaymentPlan.Action.AUTHORIZE, "comment": serializer.validated_data.get("comment")}
        payment_plan = PaymentPlanService(payment_plan).execute_update_status_action(input_data=data, user=request.user)
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(
            data=PaymentPlanDetailSerializer(payment_plan, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"], url_path="mark-as-released")
    @transaction.atomic
    def mark_as_released(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        if payment_plan.vision_managed:
            raise ValidationError("Vision-managed Payment Plans are released automatically after FC assignment")
        old_payment_plan = copy_model_object(payment_plan)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = {"action": PaymentPlan.Action.REVIEW, "comment": serializer.validated_data.get("comment")}
        payment_plan = PaymentPlanService(payment_plan).execute_update_status_action(input_data=data, user=request.user)
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(
            data=PaymentPlanDetailSerializer(payment_plan, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["get"], url_path="send-to-payment-gateway")
    @transaction.atomic
    def send_to_payment_gateway(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        if payment_plan.vision_managed:
            raise ValidationError("Vision-managed Payment Plans can only be sent to Payment Gateway automatically")
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan).execute_update_status_action(
            input_data={"action": PaymentPlan.Action.SEND_TO_PAYMENT_GATEWAY},
            user=request.user,
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(
            data=PaymentPlanDetailSerializer(payment_plan, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def split(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        splits_sent_to_pg = payment_plan.splits.filter(
            sent_to_payment_gateway=True,
        )
        if splits_sent_to_pg.exists():
            raise ValidationError("Payment plan is already sent to payment gateway")

        if payment_plan.status != PaymentPlan.Status.ACCEPTED:
            raise ValidationError("Payment plan must be accepted to make a split")

        payments_no = request.data.get("payments_no")
        split_type = request.data.get("split_type")
        if not split_type:
            raise ValidationError("split_type is required")
        if split_type == PaymentPlanSplit.SplitType.BY_RECORDS:
            if not payments_no:
                raise ValidationError("Payment Number is required for split by records")
            if (payment_plan.eligible_payments.count() // payments_no) > PaymentPlanSplit.MAX_CHUNKS:
                raise ValidationError(f"Cannot split Payment Plan into more than {PaymentPlanSplit.MAX_CHUNKS} parts")

        with transaction.atomic():
            payment_plan_service = PaymentPlanService(payment_plan=payment_plan)
            payment_plan_service.split(split_type, payments_no)
        return Response(
            data=PaymentPlanDetailSerializer(payment_plan, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["get"], url_path="export-pdf-payment-plan-summary")
    @transaction.atomic
    def export_pdf_payment_plan_summary(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        export_pdf_payment_plan_summary_async_task(payment_plan, str(request.user.pk))
        return Response(
            data=PaymentPlanDetailSerializer(payment_plan, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(responses={200: FSPXlsxTemplateSerializer(many=True)})
    @action(detail=False, methods=["get"], url_path="fsp-xlsx-template-list")
    @transaction.atomic
    def fsp_xlsx_template_list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        qs = FinancialServiceProviderXlsxTemplate.objects.filter(
            financial_service_providers__allowed_business_areas__slug=self.business_area_slug
        ).order_by("name")

        page = self.paginate_queryset(qs)
        if page is not None:
            serializer = FSPXlsxTemplateSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        return Response(
            data=FSPXlsxTemplateSerializer(qs, many=True).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=AssignFundsCommitmentsSerializer,
        responses={200: PaymentPlanDetailSerializer},
    )
    @action(detail=True, methods=["post"], url_path="assign-funds-commitments")
    @transaction.atomic
    def assign_funds_commitments(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        requested_numbers = set(serializer.validated_data["funds_commitment_numbers"])

        payment_plan = self.get_object()
        if payment_plan.vision_managed:
            raise ValidationError("Funds Commitments are assigned automatically for Vision-managed Payment Plans")
        if payment_plan.status != PaymentPlan.Status.IN_REVIEW:
            raise ValidationError("Payment plan must be in review")

        funds_commitment_headers = list(
            FundsCommitmentHeader.objects.filter(funds_commitment_number__in=requested_numbers)
        )
        if len(funds_commitment_headers) != len(requested_numbers):
            raise ValidationError("One or more Funds Commitment Headers were not found")
        try:
            VisionService.assign_selected_funds_commitment_headers(payment_plan, funds_commitment_headers)
        except FundsCommitmentAssignmentError as error:
            message = "One or more Funds Commitment Headers are not available for this Business Area"
            raise ValidationError(message) from error

        payment_plan.refresh_from_db()
        return Response(
            data=PaymentPlanDetailSerializer(payment_plan, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["get"], url_path="ready-for-closure")
    @transaction.atomic
    def ready_for_closure(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan).ready_for_closure(user=cast("User", request.user))
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(status=status.HTTP_200_OK, data={"message": "Payment Plan marked as ready for closure"})

    @action(detail=True, methods=["get"], url_path="send-back-to-finished")
    @transaction.atomic
    def send_back_to_finished(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan).send_back_to_finished(user=cast("User", request.user))
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(status=status.HTTP_200_OK, data={"message": "Payment Plan sent back to finished"})

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def close(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        closure_comment = serializer.validated_data.get("closure_comment")
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan).close(
            closure_comment=closure_comment, user_id=str(request.user.pk)
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(status=status.HTTP_200_OK, data={"message": "Payment Plan closed"})

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def abort(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        abort_comment = serializer.validated_data.get("abort_comment")

        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan).abort(abort_comment, user_id=str(request.user.pk))
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(status=status.HTTP_200_OK, data={"message": "Payment Plan aborted"})

    @action(detail=True, methods=["get"], url_path="reactivate-abort")
    @transaction.atomic
    def reactivate_abort(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan).reactivate_abort(user_id=str(request.user.pk))
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(status=status.HTTP_200_OK, data={"message": "Payment Plan reactivate abort"})


class PaymentPlanGlobalViewSet(
    BusinessAreaProgramsAccessMixin,
    SerializerActionMixin,
    CountActionMixin,
    PaymentPlanMixin,
    mixins.ListModelMixin,
    BaseViewSet,
):
    queryset = (
        PaymentPlan.objects.exclude(status__in=PaymentPlan.PRE_PAYMENT_PLAN_STATUSES)
        .select_related("program_cycle__program__data_collecting_type", "currency", "payment_plan_group")
        .prefetch_related("child_plans")
        .order_by("-created_at")
    )
    serializer_classes_by_action = {
        "list": PaymentPlanListSerializer,
    }
    PERMISSIONS = [Permissions.PM_VIEW_LIST]
    program_model_field = "program_cycle__program"
    filterset_class = PaymentPlanOfficeSearchFilter


class FollowUpInstructionViewSet(
    CountActionMixin,
    ProgramMixin,
    SerializerActionMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    BaseViewSet,
):
    program_model_field = "program"
    queryset = (
        FollowUpInstruction.objects.select_related("business_area", "program", "created_by")
        .prefetch_related("payment_plans__source_payment_plan", "payment_plans__currency")
        .order_by("-created_at")
    )
    PERMISSIONS = [Permissions.PM_VIEW_LIST]
    serializer_classes_by_action = {
        "list": FollowUpInstructionListSerializer,
        "retrieve": FollowUpInstructionDetailSerializer,
        "create": FollowUpInstructionCreateSerializer,
        "delivery_import_xlsx": PaymentPlanImportFileSerializer,
        "reject": AcceptanceProcessSerializer,
        "approve": AcceptanceProcessSerializer,
        "authorize": AcceptanceProcessSerializer,
        "mark_as_released": AcceptanceProcessSerializer,
        "abort": PaymentPlanAbortSerializer,
    }
    permissions_by_action = {
        "list": [Permissions.PM_VIEW_LIST],
        "retrieve": [Permissions.PM_VIEW_DETAILS],
        "create": [Permissions.PM_CREATE],
        "lock": [Permissions.PM_LOCK_AND_UNLOCK],
        "unlock": [Permissions.PM_LOCK_AND_UNLOCK],
        "lock_fsp": [Permissions.PM_LOCK_AND_UNLOCK_FSP],
        "unlock_fsp": [Permissions.PM_LOCK_AND_UNLOCK_FSP],
        "send_for_approval": [Permissions.PM_SEND_FOR_APPROVAL],
        "approve": [Permissions.PM_ACCEPTANCE_PROCESS_APPROVE],
        "authorize": [Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE],
        "mark_as_released": [Permissions.PM_ACCEPTANCE_PROCESS_FINANCIAL_REVIEW],
        "delivery_export_xlsx": [Permissions.PM_VIEW_LIST],
        "delivery_import_xlsx": [Permissions.PM_IMPORT_XLSX_WITH_RECONCILIATION],
        "close": [Permissions.PM_CLOSE_FINISHED],
        "abort": [Permissions.PM_ABORT],
        "reactivate_abort": [Permissions.PM_REACTIVATE_ABORT],
    }

    def get_object(self) -> FollowUpInstruction:
        return get_object_or_404(self.get_queryset(), id=self.kwargs.get("pk"))

    def _detail_response(self, instruction: FollowUpInstruction, status_code: int = status.HTTP_200_OK) -> Response:
        return Response(
            data=FollowUpInstructionDetailSerializer(instruction, context={"request": self.request}).data,
            status=status_code,
        )

    @staticmethod
    def _request_user(request: Request) -> "User":
        return cast("User", request.user)

    @transaction.atomic
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = self._request_user(request)
        instruction = FollowUpInstructionService(self.program).create(
            user=user,
            payment_plan_group_ids=[str(group_id) for group_id in serializer.validated_data["payment_plan_group_ids"]],
            dispersion_start_date=serializer.validated_data["dispersion_start_date"],
            dispersion_end_date=serializer.validated_data["dispersion_end_date"],
        )
        return self._detail_response(instruction, status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    @transaction.atomic
    def lock(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        user = self._request_user(request)
        instruction = FollowUpInstructionService(instruction=instruction).execute_payment_plan_action(
            PaymentPlan.Action.LOCK,
            user,
        )
        return self._detail_response(instruction)

    @action(detail=True, methods=["get"])
    @transaction.atomic
    def unlock(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        user = self._request_user(request)
        instruction = FollowUpInstructionService(instruction=instruction).execute_payment_plan_action(
            PaymentPlan.Action.UNLOCK,
            user,
        )
        return self._detail_response(instruction)

    @action(detail=True, methods=["get"], url_path="lock-fsp")
    @transaction.atomic
    def lock_fsp(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        user = self._request_user(request)
        instruction = FollowUpInstructionService(instruction=instruction).execute_payment_plan_action(
            PaymentPlan.Action.LOCK_FSP,
            user,
        )
        return self._detail_response(instruction)

    @action(detail=True, methods=["get"], url_path="unlock-fsp")
    @transaction.atomic
    def unlock_fsp(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        user = self._request_user(request)
        instruction = FollowUpInstructionService(instruction=instruction).execute_payment_plan_action(
            PaymentPlan.Action.UNLOCK_FSP,
            user,
        )
        return self._detail_response(instruction)

    @action(detail=True, methods=["get"], url_path="send-for-approval")
    @transaction.atomic
    def send_for_approval(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        user = self._request_user(request)
        instruction = FollowUpInstructionService(instruction=instruction).execute_payment_plan_action(
            PaymentPlan.Action.SEND_FOR_APPROVAL,
            user,
        )
        return self._detail_response(instruction)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def reject(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        reject_permission = REJECT_PERMISSION_BY_STATUS.get(instruction.status)
        if reject_permission and not request.user.has_perm(reject_permission.value, instruction.program):
            raise PermissionDenied(detail={"required_permissions": [reject_permission.value]})
        user = self._request_user(request)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instruction = FollowUpInstructionService(instruction=instruction).execute_payment_plan_action(
            PaymentPlan.Action.REJECT,
            user,
            extra_input_data={"comment": serializer.validated_data.get("comment")},
        )
        return self._detail_response(instruction)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def approve(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        user = self._request_user(request)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instruction = FollowUpInstructionService(instruction=instruction).execute_payment_plan_action(
            PaymentPlan.Action.APPROVE,
            user,
            extra_input_data={"comment": serializer.validated_data.get("comment")},
        )
        return self._detail_response(instruction)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def authorize(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        user = self._request_user(request)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instruction = FollowUpInstructionService(instruction=instruction).execute_payment_plan_action(
            PaymentPlan.Action.AUTHORIZE,
            user,
            extra_input_data={"comment": serializer.validated_data.get("comment")},
        )
        return self._detail_response(instruction)

    @action(detail=True, methods=["post"], url_path="mark-as-released")
    @transaction.atomic
    def mark_as_released(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        user = self._request_user(request)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instruction = FollowUpInstructionService(instruction=instruction).execute_payment_plan_action(
            PaymentPlan.Action.REVIEW,
            user,
            extra_input_data={"comment": serializer.validated_data.get("comment")},
        )
        return self._detail_response(instruction)

    @action(detail=True, methods=["get"], url_path="delivery-export-xlsx")
    @transaction.atomic
    def delivery_export_xlsx(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        instruction = FollowUpInstructionService(instruction=instruction).delivery_export_xlsx(
            self._request_user(request)
        )
        return self._detail_response(instruction)

    @extend_schema(
        request=PaymentPlanImportFileSerializer,
        responses={200: FollowUpInstructionDetailSerializer, 400: XlsxErrorSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="delivery-import-xlsx",
        parser_classes=[DictDrfNestedParser],
    )
    @transaction.atomic
    def delivery_import_xlsx(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        file = serializer.validated_data["file"]

        import_service = XlsxFollowUpInstructionReconciliationImportService(instruction, file)
        try:
            import_service.open_workbook()
        except BadZipFile:
            raise ValidationError(
                "Wrong file type or password protected .zip file. Upload another file, or remove the password."
            )
        import_service.validate()
        if import_service.errors:
            return Response(
                data=XlsxErrorSerializer(import_service.errors, many=True, context={"request": request}).data,
                status=status.HTTP_400_BAD_REQUEST,
            )

        file.seek(0)
        instruction = FollowUpInstructionService(instruction=instruction).import_delivery_xlsx(
            self._request_user(request), file
        )
        return self._detail_response(instruction)

    @action(detail=True, methods=["get"])
    @transaction.atomic
    def close(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        instruction = FollowUpInstructionService(instruction=instruction).close(self._request_user(request))
        return self._detail_response(instruction)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def abort(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        user = self._request_user(request)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instruction = FollowUpInstructionService(instruction=instruction).abort(
            user, serializer.validated_data.get("abort_comment")
        )
        return self._detail_response(instruction)

    @action(detail=True, methods=["get"], url_path="reactivate-abort")
    @transaction.atomic
    def reactivate_abort(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        instruction = self.get_object()
        instruction = FollowUpInstructionService(instruction=instruction).reactivate_abort(self._request_user(request))
        return self._detail_response(instruction)


class TargetPopulationViewSet(
    CountActionMixin,
    ProgramMixin,
    SerializerActionMixin,
    PaymentPlanMixin,
    ScopedPaymentPlanMixin,
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    BaseViewSet,
):
    program_model_field = "program_cycle__program"
    queryset = (
        PaymentPlan.objects.all().select_related("currency", "created_by", "payment_plan_group").order_by("-created_at")
    )
    http_method_names = ["get", "post", "patch", "delete"]
    serializer_classes_by_action = {
        "list": TargetPopulationListSerializer,
        "retrieve": TargetPopulationDetailSerializer,
        "create": TargetPopulationCreateSerializer,
        "partial_update": TargetPopulationCreateSerializer,
        "copy": TargetPopulationCopySerializer,
        "check_ids": TargetPopulationCheckIdsSerializer,
        "apply_engine_formula": ApplyEngineFormulaSerializer,
        "pending_payments": PendingPaymentSerializer,  # to show list of households in target population
    }
    permissions_by_action = {
        "list": [Permissions.TARGETING_VIEW_LIST],
        "retrieve": [Permissions.TARGETING_VIEW_DETAILS],
        "create": [Permissions.TARGETING_CREATE],
        "partial_update": [Permissions.TARGETING_UPDATE],
        "destroy": [Permissions.TARGETING_REMOVE],
        "copy": [Permissions.TARGETING_DUPLICATE],
        "check_ids": [Permissions.TARGETING_CREATE, Permissions.TARGETING_UPDATE],
        "apply_engine_formula": [Permissions.TARGETING_UPDATE],
        "pending_payments": [Permissions.TARGETING_VIEW_DETAILS],
        "pending_payments_count": [Permissions.TARGETING_VIEW_DETAILS],
        "lock": [Permissions.TARGETING_LOCK],
        "unlock": [Permissions.TARGETING_UNLOCK],
        "rebuild": [Permissions.TARGETING_LOCK],
        "mark_ready": [Permissions.TARGETING_CREATE, Permissions.TARGETING_SEND],
    }
    filterset_class = TargetPopulationFilter

    def get_object(self) -> PaymentPlan:
        return self.scoped_payment_plan(self.kwargs.get("pk"))

    @etag_decorator(TargetPopulationListKeyConstructor)
    @cached_response(key_func=TargetPopulationListKeyConstructor())
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)

    @transaction.atomic
    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan = self.get_object()
        old_payment_plan = copy_model_object(payment_plan)
        payment_plan = PaymentPlanService(payment_plan=payment_plan).delete()
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["get"])
    @transaction.atomic
    def lock(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        tp = self.get_object()
        old_tp = copy_model_object(tp)
        payment_plan = PaymentPlanService(tp).execute_update_status_action(
            input_data={"action": PaymentPlan.Action.TP_LOCK}, user=request.user
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_tp,
            new_object=tp,
        )
        return Response(status=status.HTTP_200_OK, data={"message": "Target Population locked"})

    @action(detail=True, methods=["get"])
    @transaction.atomic
    def unlock(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        tp = self.get_object()
        old_tp = copy_model_object(tp)

        payment_plan = PaymentPlanService(tp).execute_update_status_action(
            input_data={"action": PaymentPlan.Action.TP_UNLOCK}, user=request.user
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_tp,
            new_object=tp,
        )
        return Response(status=status.HTTP_200_OK, data={"message": "Target Population unlocked"})

    @action(detail=True, methods=["get"])
    @transaction.atomic
    def rebuild(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        tp = self.get_object()
        old_tp = copy_model_object(tp)

        payment_plan = PaymentPlanService(tp).execute_update_status_action(
            input_data={"action": PaymentPlan.Action.TP_REBUILD}, user=request.user
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_tp,
            new_object=tp,
        )
        return Response(status=status.HTTP_200_OK, data={"message": "Target Population rebuilding"})

    @extend_schema(
        responses={200: PendingPaymentSerializer(many=True)},
        parameters=[
            OpenApiParameter(
                name="ordering",
            ),
        ],
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="pending-payments",
        filter_backends=[],
    )
    @transaction.atomic
    def pending_payments(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        tp = self.get_object()
        queryset = tp.payment_items.select_related("household", "head_of_household", "household__admin2").all()

        filterset = PendingPaymentFilter(request.GET, queryset=queryset)
        queryset = filterset.qs

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    @extend_schema(
        responses={
            status.HTTP_200_OK: inline_serializer("CountResponse", fields={"count": serializers.IntegerField()})
        },
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="pending-payments/count",
        filter_backends=[],
    )
    def pending_payments_count(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        tp = self.get_object()
        pending_payments_count = tp.payment_items.count()
        return Response({"count": pending_payments_count}, status=status.HTTP_200_OK)

    @action(
        detail=True,
        methods=["get"],
        url_path="mark-ready",
    )
    @transaction.atomic
    def mark_ready(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        tp = self.get_object()
        old_tp = copy_model_object(tp)

        payment_plan = PaymentPlanService(tp).execute_update_status_action(
            input_data={"action": PaymentPlan.Action.DRAFT}, user=request.user
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program.pk,
            old_object=old_tp,
            new_object=tp,
        )
        return Response(
            status=status.HTTP_200_OK,
            data={"message": "Target Population ready for Payment Plan"},
        )

    @extend_schema(responses={status.HTTP_200_OK: TargetPopulationCheckIdsResultSerializer})
    @action(detail=False, methods=["post"], url_path="check-ids")
    def check_ids(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = check_entered_ids(
            serializer.validated_data["rules"], serializer.validated_data["excluded_ids"], self.program
        )
        return Response(TargetPopulationCheckIdsResultSerializer(result).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def copy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        user = request.user
        data = dict(request.data)
        data["target_population_id"] = kwargs.get("pk")

        serializer = self.get_serializer(
            data=data,
        )
        if serializer.is_valid():
            name = serializer.validated_data["name"].strip()
            payment_plan_id = serializer.validated_data["target_population_id"]
            program_cycle_id = serializer.validated_data["program_cycle_id"]
            payment_plan_group_id = serializer.validated_data["payment_plan_group_id"]
            purposes = serializer.validated_data["payment_plan_purposes"]
            payment_plan = self.scoped_payment_plan(payment_plan_id)
            program_cycle = get_object_or_404(ProgramCycle, pk=program_cycle_id, program=self.program)
            program = program_cycle.program

            if program_cycle.status == ProgramCycle.FINISHED:
                raise ValidationError("Not possible to assign Finished Program Cycle to Targeting.")
            if PaymentPlan.objects.filter(name=name, program_cycle=program_cycle, is_removed=False).exists():
                raise ValidationError(
                    f"Target Population with name: {name} and program cycle: {program_cycle.title} already exists."
                )
            if not (
                payment_plan_group := PaymentPlanGroup.objects.filter(
                    pk=payment_plan_group_id, cycle=program_cycle
                ).first()
            ):
                raise ValidationError("Payment Plan Group does not exist in the given Programme Cycle.")

            payment_plan_copy = PaymentPlan(
                name=name,
                created_by=user,
                business_area=payment_plan.business_area,
                status=PaymentPlan.Status.TP_OPEN,
                status_date=timezone.now(),
                start_date=program_cycle.start_date,
                end_date=program_cycle.end_date,
                build_status=PaymentPlan.BuildStatus.BUILD_STATUS_PENDING,
                built_at=timezone.now(),
                male_children_count=payment_plan.male_children_count,
                female_children_count=payment_plan.female_children_count,
                male_adults_count=payment_plan.male_adults_count,
                female_adults_count=payment_plan.female_adults_count,
                total_households_count=payment_plan.total_households_count,
                total_individuals_count=payment_plan.total_individuals_count,
                steficon_rule_targeting=payment_plan.steficon_rule_targeting,
                steficon_targeting_applied_date=payment_plan.steficon_targeting_applied_date,
                program_cycle=program_cycle,
                payment_plan_group=payment_plan_group,
                financial_service_provider=payment_plan.financial_service_provider,
                delivery_mechanism=payment_plan.delivery_mechanism,
            )
            PaymentPlanService.copy_target_criteria(payment_plan, payment_plan_copy)
            payment_plan_copy.save()
            payment_plan_copy.payment_plan_purposes.set(purposes)
            payment_plan_copy.refresh_from_db()

            transaction.on_commit(lambda: payment_plan_full_rebuild_async_task(payment_plan_copy))
            log_create(
                PaymentPlan.ACTIVITY_LOG_MAPPING,
                "business_area",
                user,
                getattr(program, "pk", None),
                old_object=None,
                new_object=payment_plan_copy,
            )
            response_serializer = TargetPopulationDetailSerializer(payment_plan_copy, context={"request": request})
            return Response(
                data=response_serializer.data,
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"], url_path="apply-engine-formula")
    @transaction.atomic
    def apply_engine_formula(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        tp = self.get_object()
        serializer = self.get_serializer(
            data=request.data,
        )
        serializer.is_valid(raise_exception=True)
        engine_formula_rule_id = serializer.validated_data["engine_formula_rule_id"]
        if version := serializer.validated_data.get("version"):
            check_concurrency_version_in_mutation(version, tp)
        engine_rule = get_object_or_404(Rule, id=engine_formula_rule_id, allowed_business_areas=self.business_area)
        # tp vulnerability_score
        if tp.status not in PaymentPlan.CAN_RUN_ENGINE_FORMULA_FOR_VULNERABILITY_SCORE:
            raise ValidationError(f"Not allowed to run engine formula within status {tp.status}.")
        if not engine_rule.enabled or engine_rule.deprecated:
            raise ValidationError("This engine rule is not enabled or is deprecated.")
        old_tp = copy_model_object(tp)
        tp.steficon_rule_targeting = engine_rule.latest
        tp.status = PaymentPlan.Status.TP_STEFICON_WAIT
        tp.save()
        payment_plan_apply_steficon_hh_selection_async_task(tp, str(engine_rule.id), str(request.user.pk))
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=tp.program.pk,
            old_object=old_tp,
            new_object=tp,
        )
        tp.refresh_from_db(fields=["background_action_status"])
        response_serializer = TargetPopulationDetailSerializer(tp, context={"request": request})
        return Response(
            data=response_serializer.data,
            status=status.HTTP_200_OK,
        )


class PaymentPlanManagerialViewSet(
    BusinessAreaProgramsAccessMixin,
    PaymentPlanMixin,
    mixins.ListModelMixin,
    BaseViewSet,
):
    queryset = PaymentPlan.objects.all()
    PERMISSIONS = [
        Permissions.PAYMENT_VIEW_LIST_MANAGERIAL,
    ]
    program_model_field = "program_cycle__program"

    def get_queryset(self) -> QuerySet:
        return (
            super()
            .get_queryset()
            .filter(
                status__in=[
                    PaymentPlan.Status.IN_APPROVAL,
                    PaymentPlan.Status.IN_AUTHORIZATION,
                    PaymentPlan.Status.IN_REVIEW,
                    PaymentPlan.Status.ACCEPTED,
                ],
            )
            .select_related("program_cycle__program")
            .annotate(
                has_unreconciled_payments=Exists(
                    Payment.objects.eligible().unreconciled().filter(parent=OuterRef("pk"))
                )
            )
        )

    @etag_decorator(PaymentPlanKeyConstructor)
    @cached_response(key_func=PaymentPlanKeyConstructor())
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)

    @action(
        detail=False,
        methods=["post"],
        url_path="bulk-action",
        serializer_class=PaymentPlanBulkActionSerializer,
    )
    @transaction.atomic
    def bulk_action(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        action_name = serializer.validated_data["action"]
        comment = serializer.validated_data.get("comment", "")
        input_data = {"action": action_name, "comment": comment}
        # One AD lookup for the whole batch, made by the first plan that passes its checks, before that plan locks
        # any row; the rows locked by earlier plans stay locked until the loop ends.
        get_actor_snapshot = cache(partial(build_actor_snapshot, cast("User", request.user)))
        payment_plans: QuerySet[PaymentPlan] = PaymentPlan.objects.filter(
            id__in=serializer.validated_data["ids"]
        ).select_related(
            "business_area",
            "program_cycle__program",
            "imported_file",
            "export_file_entitlement",
            "export_file_delivery",
        )
        with transaction.atomic():
            for payment_plan in payment_plans:
                self._perform_payment_plan_status_action(
                    payment_plan,
                    input_data,
                    self.business_area,
                    request,
                    get_actor_snapshot,
                )

        return Response(status=status.HTTP_204_NO_CONTENT)

    @transaction.atomic
    def _perform_payment_plan_status_action(
        self,
        payment_plan: PaymentPlan,
        input_data: dict,
        business_area: BusinessArea,
        request: Request,
        get_actor_snapshot: Callable[[], ActorSnapshot],
    ) -> None:
        if input_data["action"] == PaymentPlan.Action.REVIEW.value and payment_plan.vision_managed:
            return
        if payment_plan.is_instruction_managed:
            raise ValidationError("This Payment Plan is managed by a Follow Up Instruction.")
        perm = self._get_action_permission(input_data["action"])
        if not self.request.user.has_perm(
            perm,  # type: ignore
            payment_plan.program_cycle.program or business_area,
        ):
            raise PermissionDenied(detail={"required_permissions": [perm]})

        old_payment_plan = copy_model_object(payment_plan)
        if old_payment_plan.imported_file:
            old_payment_plan.imported_file = copy_model_object(payment_plan.imported_file)
        if old_payment_plan.export_file_entitlement:
            old_payment_plan.export_file_entitlement = copy_model_object(payment_plan.export_file_entitlement)
        if old_payment_plan.export_file_delivery:
            old_payment_plan.export_file_delivery = copy_model_object(payment_plan.export_file_delivery)

        payment_plan = PaymentPlanService(payment_plan).execute_update_status_action(
            input_data=input_data, user=request.user, actor_snapshot=get_actor_snapshot()
        )
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_plan.program_cycle.program_id,
            old_object=old_payment_plan,
            new_object=payment_plan,
        )

    def _get_action_permission(self, action_name: str) -> str | None:
        action_to_permissions_map = {
            PaymentPlan.Action.APPROVE.name: Permissions.PM_ACCEPTANCE_PROCESS_APPROVE.name,
            PaymentPlan.Action.AUTHORIZE.name: Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE.name,
            PaymentPlan.Action.REVIEW.name: Permissions.PM_ACCEPTANCE_PROCESS_FINANCIAL_REVIEW.name,
        }
        return action_to_permissions_map.get(action_name)


class AccountViewSet(
    ProgramVisibilityMixin,
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    BaseViewSet,
):
    queryset = Account.all_objects.select_related("account_type").prefetch_related("attachments")
    serializer_class = AccountSerializer
    program_model_field = "individual__program"
    admin_area_model_fields = [
        "individual__household__admin1",
        "individual__household__admin2",
        "individual__household__admin3",
    ]
    PERMISSIONS = [Permissions.POPULATION_VIEW_INDIVIDUAL_DELIVERY_MECHANISMS_SECTION]

    def get_queryset(self) -> QuerySet:
        return super().get_queryset().filter(individual_id=self.kwargs["individual_pk"], individual__is_removed=False)


class AccountAttachmentViewSet(ProgramVisibilityMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin, BaseViewSet):
    queryset = AccountAttachment.objects.all()
    serializer_class = AccountAttachmentUploadSerializer
    lookup_field = "file_id"
    program_model_field = "account__individual__program"
    admin_area_model_fields = [
        "account__individual__household__admin1",
        "account__individual__household__admin2",
        "account__individual__household__admin3",
    ]

    PERMISSIONS = [Permissions.POPULATION_VIEW_INDIVIDUAL_DELIVERY_MECHANISMS_SECTION]

    def get_queryset(self) -> QuerySet:
        return (
            super()
            .get_queryset()
            .filter(
                account_id=self.kwargs["account_pk"],
                account__individual_id=self.kwargs["individual_pk"],
                account__individual__is_removed=False,
            )
        )

    def get_object(self) -> AccountAttachment:
        return get_object_or_404(self.get_queryset(), id=self.kwargs["file_id"])

    def get_serializer_context(self) -> dict[str, Any]:
        # The account is resolved here, not in the serializer: CreateModelMixin.create() never calls
        # get_queryset(), so without this the upload would skip the program and area-limit filtering
        # that destroy and download get from ProgramVisibilityMixin.
        context = super().get_serializer_context()
        context["account"] = get_object_or_404(self._visible_accounts(), id=self.kwargs["account_pk"])
        return context

    def _visible_accounts(self) -> QuerySet:
        accounts = Account.all_objects.filter(
            individual__program=self.program,
            individual_id=self.kwargs["individual_pk"],
            individual__is_removed=False,
        )
        if area_limits := self.request.user.partner.get_area_limits_for_program(self.program.id):
            areas_null = Q(
                individual__household__admin1__isnull=True,
                individual__household__admin2__isnull=True,
                individual__household__admin3__isnull=True,
            )
            areas_query = (
                Q(individual__household__admin1__in=area_limits)
                | Q(individual__household__admin2__in=area_limits)
                | Q(individual__household__admin3__in=area_limits)
            )
            accounts = accounts.filter(areas_null | areas_query)
        return accounts

    @action(detail=True, methods=["get"])
    def download(self, request: Request, *args: Any, **kwargs: Any) -> FileResponse:
        attachment = self.get_object()
        file = attachment.file
        file_mimetype, _ = mimetypes.guess_type(file.url)
        return FileResponse(
            file.open(),
            as_attachment=True,
            content_type=file_mimetype or "application/octet-stream",
        )


class PaymentPlanSupportingDocumentViewSet(
    ProgramMixin, ScopedPaymentPlanMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin, BaseViewSet
):
    serializer_class = PaymentPlanSupportingDocumentSerializer
    lookup_field = "file_id"

    permissions_by_action = {
        "create": [Permissions.PM_UPLOAD_SUPPORTING_DOCUMENT],
        "delete": [Permissions.PM_DELETE_SUPPORTING_DOCUMENT],
        "destroy": [Permissions.PM_DELETE_SUPPORTING_DOCUMENT],
        "download": [Permissions.PM_DOWNLOAD_SUPPORTING_DOCUMENT],
    }

    def get_queryset(self) -> QuerySet:
        return PaymentPlanSupportingDocument.objects.filter(payment_plan=self.payment_plan)

    def get_object(self) -> PaymentPlanSupportingDocument:
        return get_object_or_404(self.get_queryset(), id=self.kwargs.get("file_id"))

    def get_serializer_context(self) -> dict:
        context = super().get_serializer_context()
        context["payment_plan"] = self.payment_plan
        return context

    @transaction.atomic
    def perform_create(self, serializer: Any) -> None:
        document = serializer.save()
        log_payment_plan_supporting_document(document.payment_plan, self.request.user, document.title, created=True)

    @transaction.atomic
    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        document = self.get_object()
        payment_plan = document.payment_plan
        title = document.title
        document.delete()
        log_payment_plan_supporting_document(payment_plan, request.user, title, created=False)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["get"])
    @transaction.atomic
    def download(self, request: Request, *args: Any, **kwargs: Any) -> FileResponse:
        document = self.get_object()
        file = document.file
        file_mimetype, _ = mimetypes.guess_type(file.url)
        return FileResponse(
            file.open(),
            as_attachment=True,
            content_type=file_mimetype or "application/octet-stream",
        )


class PaymentViewSet(
    CountActionMixin,
    ProgramMixin,
    SerializerActionMixin,
    ScopedPaymentPlanMixin,
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    BaseViewSet,
):
    queryset = Payment.objects.all()
    lookup_field = "payment_id"
    serializer_classes_by_action = {
        "list": PaymentListSerializer,
        "not_eligible": NotEligiblePaymentListSerializer,
        "retrieve": PaymentDetailSerializer,
        "revert_mark_as_failed": RevertMarkPaymentAsFailedSerializer,
    }
    permissions_by_action = {
        "list": [
            Permissions.PM_VIEW_DETAILS,
            Permissions.PAYMENT_VERIFICATION_VIEW_DETAILS,
        ],
        "retrieve": [
            Permissions.PM_VIEW_DETAILS,
            Permissions.PAYMENT_VERIFICATION_VIEW_DETAILS,
        ],
        # Both actions need a functional permission for BaseRestPermission; get_queryset adds the superuser-only gate.
        "not_eligible": [
            Permissions.PM_VIEW_DETAILS,
            Permissions.PAYMENT_VERIFICATION_VIEW_DETAILS,
        ],
        "not_eligible_count": [
            Permissions.PM_VIEW_DETAILS,
            Permissions.PAYMENT_VERIFICATION_VIEW_DETAILS,
        ],
        "mark_as_failed": [Permissions.PM_MARK_PAYMENT_AS_FAILED],
        "revert_mark_as_failed": [Permissions.PM_MARK_PAYMENT_AS_FAILED],
    }
    filter_backends = (DjangoFilterBackend,)
    filterset_class = PaymentSearchFilter

    def get_object(self) -> Payment:
        # the details page is reached by a plain link with no plan id, so scope to the program instead
        queryset = Payment.objects.all()
        if not self.request.user.is_superuser:
            queryset = queryset.exclude(status=Payment.STATUS_NOT_ELIGIBLE)
        return get_object_or_404(
            with_payment_related_data(queryset),
            id=self.kwargs["payment_id"],
            parent__program_cycle__program=self.program,
        )

    def get_queryset(self) -> QuerySet:
        parent = self.payment_plan
        if self.action in ("not_eligible", "not_eligible_count"):
            if not self.request.user.is_superuser:
                raise PermissionDenied("Only superusers can view Not Eligible payments.")
            return with_payment_related_data(parent.payment_items.filter(status=Payment.STATUS_NOT_ELIGIBLE))
        if parent.status == PaymentPlan.Status.OPEN:
            queryset = parent.eligible_payments_with_conflicts
        else:
            queryset = parent.eligible_payments
        return with_payment_related_data(queryset)

    @extend_schema(responses={200: NotEligiblePaymentListSerializer(many=True)})
    @action(
        detail=False,
        methods=["get"],
        url_path="not-eligible",
        filterset_class=NotEligiblePaymentSearchFilter,
    )
    def not_eligible(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return self.list(request, *args, **kwargs)

    @extend_schema(
        responses={status.HTTP_200_OK: inline_serializer("CountResponse", fields={"count": serializers.IntegerField()})}
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="not-eligible/count",
        filterset_class=NotEligiblePaymentSearchFilter,
    )
    def not_eligible_count(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        queryset = self.filter_queryset(self.get_queryset()).order_by()
        return Response({"count": queryset.count()})

    @action(
        detail=True,
        methods=["get"],
        url_path="mark-as-failed",
    )
    @transaction.atomic
    def mark_as_failed(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment = self.get_object()
        mark_as_failed(payment, str(request.user.pk))
        return Response(
            data=PaymentDetailSerializer(payment, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @action(
        detail=True,
        methods=["post"],
        serializer_class=PaymentDetailSerializer,
        url_path="revert-mark-as-failed",
    )
    @transaction.atomic
    def revert_mark_as_failed(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment = self.get_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        delivered_quantity = serializer.validated_data.get("delivered_quantity")
        delivery_date = serializer.validated_data.get("delivery_date")
        revert_mark_as_failed(payment, Decimal(delivered_quantity), delivery_date, str(request.user.pk))
        return Response(
            data=PaymentDetailSerializer(payment, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )


class PaymentGlobalViewSet(
    BusinessAreaProgramsAccessMixin,
    SerializerActionMixin,
    CountActionMixin,
    mixins.ListModelMixin,
    BaseViewSet,
):
    queryset = Payment.objects.exclude(parent__status__in=PaymentPlan.PRE_PAYMENT_PLAN_STATUSES).all()
    serializer_classes_by_action = {
        "list": PaymentListSerializer,
    }
    PERMISSIONS = [Permissions.PM_VIEW_DETAILS]
    filter_backends = (DjangoFilterBackend, OrderingFilter)
    filterset_class = PaymentOfficeSearchFilter
    program_model_field = "program"

    def get_queryset(self) -> QuerySet:
        queryset = super().get_queryset().eligible()
        return with_payment_related_data(queryset).order_by("-created_at")


@extend_schema(responses={200: FspChoicesSerializer(many=True)})
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def available_fsps_for_delivery_mechanisms(
    request: Request, business_area_slug: str, *args: Any, **kwargs: Any
) -> Response:
    delivery_mechanisms = DeliveryMechanism.objects.filter(is_active=True)

    fsps = (
        FinancialServiceProvider.objects.filter(
            allowed_business_areas__slug=business_area_slug,
        )
        .prefetch_related(
            "delivery_mechanisms",
            "fsp_xlsx_template_per_delivery_mechanisms__delivery_mechanism",
        )
        .distinct()
    )

    def get_fsps(dm: DeliveryMechanism) -> list[dict[str, Any]]:
        result = []
        for fsp in fsps:
            dm_names = {d.name for d in fsp.delivery_mechanisms.all()}
            if dm.name not in dm_names:
                continue

            templates = list(fsp.fsp_xlsx_template_per_delivery_mechanisms.all())
            has_templates = bool(templates)
            template_dm_names = {t.delivery_mechanism.name for t in templates if t.delivery_mechanism}

            if dm.name in template_dm_names or not has_templates:
                result.append({"id": fsp.id, "name": fsp.name})
        return result

    list_resp = [
        {
            "delivery_mechanism": delivery_mechanism,
            "fsps": get_fsps(delivery_mechanism),
        }
        for delivery_mechanism in delivery_mechanisms
    ]

    serializer = FspChoicesSerializer(list_resp, many=True)
    return Response(serializer.data)


class PaymentPlanGroupViewSet(
    CountActionMixin,
    SerializerActionMixin,
    ProgramMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    BaseViewSet,
):
    queryset = PaymentPlanGroup.objects.select_related("cycle").order_by("cycle__title", "created_at")
    program_model_field = "cycle__program"
    filter_backends = (DjangoFilterBackend,)
    filterset_class = PaymentPlanGroupFilter

    serializer_classes_by_action = {
        "list": PaymentPlanGroupListSerializer,
        "retrieve": PaymentPlanGroupDetailSerializer,
        "create": PaymentPlanGroupCreateSerializer,
        "update": PaymentPlanGroupUpdateSerializer,
        "delivery_export_xlsx": PaymentPlanGroupDeliveryExportSerializer,
        "send_xlsx_password": PaymentPlanGroupSendXlsxPasswordSerializer,
        "delivery_import_xlsx": PaymentPlanGroupReconciliationImportSerializer,
    }

    permissions_by_action = {
        "list": [Permissions.PM_PAYMENT_PLAN_GROUP_VIEW_LIST],
        "retrieve": [Permissions.PM_PAYMENT_PLAN_GROUP_VIEW_DETAIL],
        "create": [Permissions.PM_PAYMENT_PLAN_GROUP_CREATE],
        "update": [Permissions.PM_PAYMENT_PLAN_GROUP_UPDATE],
        "destroy": [Permissions.PM_PAYMENT_PLAN_GROUP_DELETE],
        "send_to_payment_gateway": [Permissions.PM_PAYMENT_PLAN_GROUP_SEND_TO_PAYMENT_GATEWAY],
        "delivery_export_xlsx": [Permissions.PM_PAYMENT_PLAN_GROUP_EXPORT_XLSX],
        "send_xlsx_password": [Permissions.PM_SEND_XLSX_PASSWORD],
        "delivery_import_xlsx": [Permissions.PM_PAYMENT_PLAN_GROUP_IMPORT_XLSX],
    }

    @etag_decorator(PaymentPlanGroupListKeyConstructor)
    @cached_response(key_func=PaymentPlanGroupListKeyConstructor())
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)

    @transaction.atomic
    def perform_create(self, serializer: Any) -> None:
        payment_plan_group = serializer.save()
        log_create(
            mapping=PaymentPlanGroup.ACTIVITY_LOG_MAPPING,
            business_area_field="cycle.program.business_area",
            user=self.request.user,
            programs=payment_plan_group.cycle.program.pk,
            old_object=None,
            new_object=payment_plan_group,
        )

    @transaction.atomic
    def perform_update(self, serializer: Any) -> None:
        old_payment_plan_group = copy_model_object(serializer.instance)
        payment_plan_group = serializer.save()
        if not create_diff(old_payment_plan_group, payment_plan_group, PaymentPlanGroup.ACTIVITY_LOG_MAPPING):
            return
        log_create(
            mapping=PaymentPlanGroup.ACTIVITY_LOG_MAPPING,
            business_area_field="cycle.program.business_area",
            user=self.request.user,
            programs=payment_plan_group.cycle.program.pk,
            old_object=old_payment_plan_group,
            new_object=payment_plan_group,
        )

    @transaction.atomic
    def perform_destroy(self, instance: PaymentPlanGroup) -> None:
        if instance.payment_plans.exists():
            raise ValidationError("Cannot delete a group that has payment plans.")
        if instance.cycle.payment_plan_groups.count() == 1:
            raise ValidationError("Cannot delete the last group in a cycle.")
        deleted_payment_plan_group = copy_model_object(instance)
        program_id = instance.cycle.program.pk
        instance.delete()
        log_create(
            mapping=PaymentPlanGroup.ACTIVITY_LOG_MAPPING,
            business_area_field="cycle.program.business_area",
            user=self.request.user,
            programs=program_id,
            old_object=deleted_payment_plan_group,
            new_object=None,
        )

    @extend_schema(
        request=PaymentPlanGroupDeliveryExportSerializer,
        responses={200: PaymentPlanGroupDetailSerializer},
    )
    @action(detail=True, methods=["post"], url_path="delivery-export-xlsx")
    @transaction.atomic
    def delivery_export_xlsx(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan_group = self.get_object()
        if not payment_plan_group.can_start_background_action:
            raise ValidationError("Another background action is already in progress.")

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        export_tag = serializer.validated_data["export_tag"]
        fsp_xlsx_template_id = serializer.validated_data["fsp_xlsx_template_id"]
        plan_type = serializer.validated_data["plan_type"]

        if fsp_xlsx_template_id is not None:
            template = get_object_or_404(FinancialServiceProviderXlsxTemplate, pk=fsp_xlsx_template_id)
            if "fsp_auth_code" in template.columns and not request.user.has_perm(
                Permissions.PM_DOWNLOAD_FSP_AUTH_CODE.value,
                payment_plan_group.cycle.program,
            ):
                raise PermissionDenied(detail={"required_permissions": [Permissions.PM_DOWNLOAD_FSP_AUTH_CODE.value]})

        if export_tag is not None:
            if not payment_plan_group.payment_plans.filter(export_tag=export_tag).exists():
                raise ValidationError(f"No batch found for export_tag={export_tag} in this group.")
        else:
            exportable_plans = payment_plan_group.payment_plans.filter(
                status__in=[PaymentPlan.Status.ACCEPTED, PaymentPlan.Status.FINISHED],
                plan_type=plan_type,
                export_tag__isnull=True,
            )
            if not exportable_plans.exists():
                raise ValidationError(
                    "Export requires at least one not-yet-exported payment plan in ACCEPTED or FINISHED status."
                )
            if not Payment.objects.filter(parent__in=exportable_plans).eligible().exists():
                raise ValidationError("Export failed: there are no eligible payments to export.")

            # Reject up-front if every plan would be filtered out (e.g. no FSP XLSX template mapping),
            # so the user gets the error on click instead of a silently failing background task.
            exportable_ids = XlsxPaymentPlanGroupDeliveryExportService(
                payment_plan_group,
                fsp_xlsx_template_id=fsp_xlsx_template_id,
                export_tag=export_tag,
                plan_type=plan_type,
            ).preview_export()
            if not exportable_ids:
                raise ValidationError(EmptyDeliveryExportError.MESSAGE)

        old_payment_plan_group = copy_model_object(payment_plan_group)
        payment_plan_group.background_action_status = PaymentPlanGroup.BackgroundActionStatus.XLSX_EXPORTING
        payment_plan_group.save(update_fields=["background_action_status"])
        log_create(
            mapping=PaymentPlanGroup.ACTIVITY_LOG_MAPPING,
            business_area_field="cycle.program.business_area",
            user=request.user,
            programs=payment_plan_group.cycle.program.pk,
            old_object=old_payment_plan_group,
            new_object=payment_plan_group,
        )
        transaction.on_commit(
            lambda: export_payment_plan_group_delivery_xlsx_async_task(
                payment_plan_group, str(request.user.pk), fsp_xlsx_template_id, export_tag, plan_type
            )
        )
        return Response(
            data=PaymentPlanGroupDetailSerializer(payment_plan_group, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=PaymentPlanGroupSendXlsxPasswordSerializer,
        responses={200: PaymentPlanGroupDetailSerializer},
    )
    @action(detail=True, methods=["post"], url_path="send-xlsx-password")
    def send_xlsx_password(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan_group = self.get_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        export_tag = serializer.validated_data["export_tag"]

        if not payment_plan_group.payment_plans.filter(
            export_tag=export_tag, export_file_delivery__isnull=False
        ).exists():
            raise ValidationError(f"No exported batch file found for export_tag={export_tag} in this group.")

        transaction.on_commit(
            lambda: send_payment_plan_group_delivery_xlsx_password_async_task(
                payment_plan_group, str(request.user.pk), export_tag
            )
        )
        return Response(
            data=PaymentPlanGroupDetailSerializer(payment_plan_group, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=PaymentPlanGroupReconciliationImportSerializer,
        responses={200: PaymentPlanGroupDetailSerializer, 400: XlsxErrorSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="delivery-import-xlsx",
        parser_classes=[DictDrfNestedParser],
    )
    @transaction.atomic
    def delivery_import_xlsx(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payment_plan_group = self.get_object()
        if not payment_plan_group.can_start_background_action:
            raise ValidationError("Another background action is already in progress.")
        importable_plans = payment_plan_group.payment_plans.filter(
            status__in=[PaymentPlan.Status.ACCEPTED, PaymentPlan.Status.FINISHED, PaymentPlan.Status.CLOSED],
        )
        if not importable_plans.exists():
            raise ValidationError("Import requires at least one payment plan in ACCEPTED, FINISHED, or CLOSED status.")

        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        file = serializer.validated_data["file"]
        override = serializer.validated_data[OVERRIDE_OPTION]
        null_delivery_policy = serializer.validated_data[NULL_DELIVERY_POLICY_OPTION]

        override_permission = Permissions.PM_IMPORT_XLSX_WITH_RECONCILIATION_OVERRIDE
        if override and not request.user.has_perm(override_permission.value, payment_plan_group.cycle.program):
            raise PermissionDenied(detail={"required_permissions": [override_permission.value]})

        import_service = XlsxPaymentPlanGroupDeliveryImportService(
            payment_plan_group,
            file,
            override=override,
            null_delivery_policy=null_delivery_policy,
        )
        try:
            import_service.open_workbook()
        except BadZipFile:
            raise ValidationError(
                "Wrong file type or password protected .zip file. Upload another file, or remove the password."
            )
        import_service.validate()
        if import_service.errors:
            if import_service.conflict_errors:
                PaymentPlanGroupReconciliationImportNotification(
                    payment_plan_group,
                    cast("User", request.user),
                    file.name,
                ).send_conflict(import_service.errors, len(import_service.conflict_errors))
            return Response(
                data=XlsxErrorSerializer(import_service.errors, many=True, context={"request": request}).data,
                status=status.HTTP_400_BAD_REQUEST,
            )

        file_temp = FileTemp.objects.create(
            object_id=payment_plan_group.pk,
            content_type=get_content_type_for_model(payment_plan_group),
            created_by=request.user,
            file=file,
            extras={
                OVERRIDE_OPTION: override,
                NULL_DELIVERY_POLICY_OPTION: null_delivery_policy,
            },
        )
        old_payment_plan_group = copy_model_object(payment_plan_group)
        payment_plan_group.delivery_import_file = file_temp
        payment_plan_group.background_action_status = (
            PaymentPlanGroup.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION
        )
        payment_plan_group.save(update_fields=["delivery_import_file", "background_action_status"])
        log_create(
            mapping=PaymentPlanGroup.ACTIVITY_LOG_MAPPING,
            business_area_field="cycle.program.business_area",
            user=request.user,
            programs=payment_plan_group.cycle.program.pk,
            old_object=old_payment_plan_group,
            new_object=payment_plan_group,
        )
        user_id = str(request.user.pk)
        transaction.on_commit(
            lambda: import_payment_plan_group_delivery_from_xlsx_async_task(
                payment_plan_group,
                user_id,
                override=override,
                null_delivery_policy=null_delivery_policy,
            )
        )
        return Response(
            data=PaymentPlanGroupDetailSerializer(payment_plan_group, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"], url_path="send-to-payment-gateway")
    def send_to_payment_gateway(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """Queue an async send-to-payment-gateway job for the group's sendable payment plans.

        A payment plan is sendable when it is ACCEPTED, has an FSP that routes through the payment
        gateway (either its use_payment_gateway flag is True or the FSP communication_channel is API),
        still has splits not yet sent to the gateway, and is not already being sent. The group object
        is locked for update to prevent double processing the same objects.
        """
        group = self.get_object()

        with transaction.atomic():
            PaymentPlanGroup.objects.select_for_update().get(pk=group.pk)

            # Take only the pks: the queryset annotates has_unsent_splits, and copy_model_object()
            # below raises TypeError on an annotated instance.
            plans = list(
                PaymentPlan.objects.filter(
                    pk__in=group.sendable_to_payment_gateway_plans().values("pk")
                ).select_related("program_cycle")
            )
            if not plans:
                raise ValidationError("No payment plans can be sent to payment gateway.")

            for plan in plans:
                old_plan = copy_model_object(plan)
                program_id = plan.program_cycle.program_id
                updated_plan = PaymentPlanService(plan).execute_update_status_action(
                    input_data={"action": PaymentPlan.Action.SEND_TO_PAYMENT_GATEWAY},
                    user=request.user,
                )
                log_create(
                    mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
                    business_area_field="business_area",
                    user=request.user,
                    programs=program_id,
                    old_object=old_plan,
                    new_object=updated_plan,
                )

        return Response(
            data=PaymentPlanGroupDetailSerializer(group, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )


class FinancialInstitutionViewSet(BusinessAreaMixin, SerializerActionMixin, BaseViewSet):
    queryset = FinancialInstitution.objects.all()
    permissions_by_action = {
        "choices": [
            Permissions.RDI_VIEW_DETAILS,
            Permissions.POPULATION_VIEW_INDIVIDUALS_LIST,
            Permissions.POPULATION_VIEW_INDIVIDUALS_DETAILS,
        ],
    }
    serializer_classes_by_action = {
        "choices": FinancialInstitutionChoiceSerializer,
    }

    def get_queryset(self) -> QuerySet:
        return (
            FinancialInstitution.objects.filter(Q(country__business_areas=self.business_area) | Q(country__isnull=True))
            .distinct()
            .order_by("id")
        )

    @extend_schema(responses={200: FinancialInstitutionChoiceSerializer(many=True)})
    @action(detail=False, methods=["get"], url_path="choices", url_name="choices", pagination_class=None)
    def choices(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return Response(self.get_serializer(self.get_queryset(), many=True).data)


class PaymentPlanPurposeViewSet(
    CountActionMixin,
    mixins.ListModelMixin,
    BaseViewSet,
):
    queryset = PaymentPlanPurpose.objects.all()
    serializer_class = PaymentPlanPurposeSerializer
    PERMISSIONS = [Permissions.PM_PAYMENT_PLAN_PURPOSE_VIEW_LIST]
    filter_backends = (SearchFilter,)
    search_fields = ("name",)

    def get_queryset(self) -> QuerySet:
        ba_slug = self.kwargs.get("business_area_slug")
        return PaymentPlanPurpose.objects.filter(Q(limit_to__isnull=True) | Q(limit_to__slug=ba_slug)).distinct()

    @etag_decorator(PaymentPlanPurposeListKeyConstructor)
    @cached_response(key_func=PaymentPlanPurposeListKeyConstructor())
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)
