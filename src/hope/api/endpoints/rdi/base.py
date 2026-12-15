from dataclasses import asdict
import logging
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from django.core.validators import URLValidator
from django.db.models import QuerySet
from django.db.transaction import atomic
from django.http import HttpRequest
from django.http.response import Http404, HttpResponseBase
from django.utils.functional import cached_property
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.generics import CreateAPIView, UpdateAPIView
from rest_framework.request import Request
from rest_framework.response import Response

from hope.api.endpoints.base import BusinessAreaIngestCWOnlyMixin, HOPEAPIBusinessAreaView, HOPEAPIView
from hope.api.endpoints.rdi.cw_ids import collect_member_cw_ids, duplicated_cw_ids, existing_cw_ids
from hope.api.endpoints.rdi.mixin import HouseholdUploadMixin
from hope.api.endpoints.rdi.upload import CountryWorkspaceHouseholdSerializer
from hope.api.utils import humanize_errors
from hope.apps.core.api.fields import ScopedSlugRelatedField
from hope.apps.registration_data.celery_tasks import (
    rdi_dispatcher_task,
    remove_rdi_population_async_task,
)
from hope.models import (
    Country,
    Grant,
    PendingHousehold,
    PendingIndividual,
    Program,
    RegistrationDataImport,
    User,
)

if TYPE_CHECKING:
    from hope.models import BusinessArea

logger = logging.getLogger(__name__)


class RDISerializer(serializers.ModelSerializer):
    program = ScopedSlugRelatedField(slug_field="id", required=True, queryset=Program.objects.all(), write_only=True)
    imported_by_email = serializers.EmailField(required=True, write_only=True)
    country_workspace_id = serializers.CharField(
        required=True,
        max_length=255,
    )

    class Meta:
        model = RegistrationDataImport
        fields = ("name", "program", "imported_by_email", "country_workspace_id")

    def create(self, validated_data: dict) -> None:
        validated_data.pop("imported_by_email", None)
        return super().create(validated_data)


class CreateRDIView(BusinessAreaIngestCWOnlyMixin, HOPEAPIBusinessAreaView, CreateAPIView):
    """Api to Create RDI for selected business area."""

    permission = Grant.API_RDI_CREATE
    serializer_class = RDISerializer

    def get_queryset(self) -> QuerySet[RegistrationDataImport]:
        return RegistrationDataImport.objects.filter(business_area=self.selected_business_area)

    def dispatch(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        return super().dispatch(request, *args, **kwargs)

    @atomic()
    def perform_create(self, serializer: serializers.BaseSerializer) -> None:
        imported_by_email = serializer.validated_data.get("imported_by_email")
        try:
            imported_by = User.objects.get(email=imported_by_email)
        except User.DoesNotExist:
            raise PermissionDenied("User with this email does not exist.")
        self.rdi = serializer.save(
            business_area=self.selected_business_area,
            status=RegistrationDataImport.LOADING,
            imported_by=imported_by,
            data_source=RegistrationDataImport.API,
            number_of_individuals=0,
            number_of_households=0,
        )
        logger.warning(
            "#### HOPE RDI created rdi=%s country_workspace_id=%s program=%s ba=%s",
            self.rdi.pk,
            self.rdi.country_workspace_id,
            self.rdi.program_id,
            self.selected_business_area.slug,
        )

    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        headers = self.get_success_headers(serializer.data)
        return Response(
            {
                "id": serializer.instance.pk,
                "name": self.rdi.name,
                "country_workspace_id": self.rdi.country_workspace_id,
            },
            status=status.HTTP_201_CREATED,
            headers=headers,
        )


class CountryWorkspaceIdContextMixin:
    """Resolves, once per request, which member country workspace ids are taken or duplicated."""

    def _cw_id_context(self, cw_ids: list[str]) -> dict[str, set[str]]:
        return {
            "existing_cw_ids": existing_cw_ids(self.selected_business_area, cw_ids),
            "duplicated_cw_ids": duplicated_cw_ids(cw_ids),
        }


class PushToRDIView(
    BusinessAreaIngestCWOnlyMixin,
    HOPEAPIBusinessAreaView,
    HouseholdUploadMixin,
    CountryWorkspaceIdContextMixin,
    HOPEAPIView,
):
    """Api to link Households with selected RDI."""

    permission = Grant.API_RDI_CREATE

    @cached_property
    def selected_rdi(self) -> RegistrationDataImport:
        try:
            return RegistrationDataImport.objects.get(
                status=RegistrationDataImport.LOADING,
                id=self.kwargs["rdi"],
                business_area=self.selected_business_area,
            )
        except RegistrationDataImport.DoesNotExist:
            raise Http404

    @atomic()
    def post(
        self,
        request: Request,
        business_area: "BusinessArea",
        rdi: RegistrationDataImport,
    ) -> Response:
        serializer = CountryWorkspaceHouseholdSerializer(
            data=request.data,
            many=True,
            context=self._cw_id_context(collect_member_cw_ids(request.data)),
        )

        if serializer.is_valid():
            totals = self.save_households(self.selected_rdi, serializer.validated_data)
            return Response(
                {"id": self.selected_rdi.id, **asdict(totals)},
                status=status.HTTP_201_CREATED,
            )
        # ``serializer.errors`` is a per-household list here; humanize_errors expects it keyed.
        return Response(humanize_errors({"households": serializer.errors}), status=status.HTTP_400_BAD_REQUEST)


class PushLaxToRDIView(
    BusinessAreaIngestCWOnlyMixin,
    HOPEAPIBusinessAreaView,
    HouseholdUploadMixin,
    CountryWorkspaceIdContextMixin,
    HOPEAPIView,
):
    """Api to link Households with selected RDI."""

    permission = Grant.API_RDI_CREATE

    @cached_property
    def selected_rdi(self) -> RegistrationDataImport:
        try:
            return RegistrationDataImport.objects.get(
                status=RegistrationDataImport.LOADING,
                id=self.kwargs["rdi"],
                business_area=self.selected_business_area,
            )
        except RegistrationDataImport.DoesNotExist:
            raise Http404

    def post(
        self,
        request: Request,
        business_area: "BusinessArea",
        rdi: RegistrationDataImport,
    ) -> Response:
        # The initial serializer
        total_households = 0
        total_errors = 0
        total_accepted = 0
        errs = []

        program_id = self.selected_rdi.program.id
        cw_id_context = self._cw_id_context(collect_member_cw_ids(request.data))

        for household_data in request.data:
            total_households += 1
            serializer = CountryWorkspaceHouseholdSerializer(data=household_data, context=cw_id_context)
            if serializer.is_valid():
                members: list[dict] = serializer.validated_data.pop("members", [])

                if country := serializer.validated_data.get("country"):
                    serializer.validated_data["country"] = Country.objects.get(iso_code2=country)
                if country_origin := serializer.validated_data.get("country_origin"):
                    serializer.validated_data["country_origin"] = Country.objects.get(iso_code2=country_origin)

                hh = PendingHousehold.objects.create(
                    registration_data_import=self.selected_rdi,
                    program_id=program_id,
                    business_area=self.selected_business_area,
                    **serializer.validated_data,
                )

                for member_data in members:
                    self.save_member(self.selected_rdi, hh, member_data)
                errs.append({"pk": hh.pk})
                total_accepted += 1
            else:
                errs.append(serializer.errors)
                total_errors += 1

        results = humanize_errors({"households": errs})
        return Response(
            {
                "id": self.selected_rdi.id,
                "processed": total_households,
                "accepted": total_accepted,
                "errors": total_errors,
                **results,
            },
            status=status.HTTP_201_CREATED,
        )


class CompleteRDIView(BusinessAreaIngestCWOnlyMixin, HOPEAPIBusinessAreaView, UpdateAPIView):
    """Api to Create RDI for selected business area."""

    permission = Grant.API_RDI_CREATE
    serializer_class = RDISerializer

    @cached_property
    def selected_rdi(self) -> RegistrationDataImport:
        try:
            return RegistrationDataImport.objects.get(
                status=RegistrationDataImport.LOADING,
                id=self.kwargs["rdi"],
                business_area=self.selected_business_area,
            )
        except RegistrationDataImport.DoesNotExist:
            raise Http404

    def post(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return self.update(request, *args, **kwargs)

    @atomic()
    def update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        self.selected_rdi.number_of_households = PendingHousehold.objects.filter(
            registration_data_import=self.selected_rdi
        ).count()
        self.selected_rdi.number_of_individuals = PendingIndividual.objects.filter(
            registration_data_import=self.selected_rdi
        ).count()
        self.selected_rdi.status = RegistrationDataImport.MERGE_SCHEDULED
        self.selected_rdi.save()
        rdi_dispatcher_task(self.selected_rdi.program)
        logger.warning(
            "#### HOPE RDI completed rdi=%s country_workspace_id=%s status=%s individuals=%s",
            self.selected_rdi.pk,
            self.selected_rdi.country_workspace_id,
            self.selected_rdi.status,
            self.selected_rdi.number_of_individuals,
        )

        return Response(
            [
                {"id": self.selected_rdi.pk, "status": self.selected_rdi.status},
            ]
        )


class RDIResetSerializer(serializers.Serializer):
    callback_url = serializers.URLField(
        required=True,
        validators=[URLValidator(schemes=["http", "https"])],
    )
    signed_token = serializers.CharField(required=True)

    def validate_callback_url(self, value: str) -> str:
        if "//" in urlsplit(value).path:
            raise serializers.ValidationError("callback_url path must not contain '//'")
        return value


class ResetRDIView(BusinessAreaIngestCWOnlyMixin, HOPEAPIBusinessAreaView):
    """Async reset (hard-delete) of a CW-managed RDI.

    RDI is resettable in every status except ``MERGED`` (terminal -> 409). An in-flight
    merge holding the row lock is not waited on -> 409 ``rdi_merge_in_progress`` (retryable).
    """

    permission = Grant.API_RDI_DELETE

    @extend_schema(request=RDIResetSerializer)
    def post(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        rdi_id = self.kwargs["rdi"]
        serializer = RDIResetSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        callback_url = serializer.validated_data["callback_url"]
        signed_token = serializer.validated_data["signed_token"]
        logger.debug("RDI reset requested for %s (callback_url=%s)", rdi_id, callback_url)

        with atomic():
            base_qs = RegistrationDataImport.objects.filter(
                id=rdi_id,
                business_area=self.selected_business_area,
                country_workspace_id__isnull=False,
            )
            try:
                rdi = base_qs.select_for_update(skip_locked=True, of=("self",)).select_related("program").get()
            except RegistrationDataImport.DoesNotExist:
                if base_qs.exists():
                    logger.info("RDI reset conflict for %s: row lock held by an in-flight merge", rdi_id)
                    return Response({"error": "rdi_merge_in_progress"}, status=status.HTTP_409_CONFLICT)
                logger.info("RDI reset 404 for %s: unknown or not CW-managed", rdi_id)
                raise Http404

            if rdi.status == RegistrationDataImport.MERGED:
                logger.info("RDI reset conflict for %s: already MERGED (terminal)", rdi_id)
                return Response({"error": "rdi_already_merged"}, status=status.HTTP_409_CONFLICT)

            job = remove_rdi_population_async_task(rdi, callback_url=callback_url, signed_token=signed_token)
            if job is None:
                logger.info("RDI reset for %s is already in progress (status %s)", rdi_id, rdi.status)
                return Response({"id": str(rdi.id), "status": rdi.status}, status=status.HTTP_202_ACCEPTED)

            rdi.status = RegistrationDataImport.DELETE_SCHEDULED
            rdi.save(update_fields=["status"])
            # The RDI just left the merge queue; we need to trigger the queue, so a newer RDI waiting
            # behind will start being processed.
            rdi_dispatcher_task(rdi.program)
            logger.info("RDI reset scheduled for %s: delete rdi job %s queued", rdi_id, job.pk)

        return Response({"id": str(rdi.id), "status": rdi.status}, status=status.HTTP_202_ACCEPTED)
