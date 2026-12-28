import logging
from typing import cast

from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from hope.apps.core.utils import IDENTIFICATION_TYPE_TO_KEY_MAPPING
from hope.apps.household.const import (
    IDENTIFICATION_TYPE_TAX_ID,
)
from hope.apps.household.filters import _prepare_kobo_asset_id_value
from hope.apps.household.serializers import (
    HouseholdStatusResponseSerializer,
    serialize_by_household,
    serialize_by_individual,
)
from hope.apps.utils.profiling import profiling
from hope.models import BusinessArea, Household, PendingDocument, PendingHousehold, PendingIndividual

logger = logging.getLogger(__name__)


def get_individual(tax_id: str, business_area_code: str | None) -> PendingIndividual:
    pending_documents = (
        PendingDocument.objects.all()
        if not business_area_code
        else PendingDocument.objects.filter(
            individual__household__registration_data_import__business_area__code=business_area_code
        )
    ).filter(
        type__key=IDENTIFICATION_TYPE_TO_KEY_MAPPING[IDENTIFICATION_TYPE_TAX_ID],
        document_number=tax_id,
    )
    if pending_documents.count() > 1:
        raise ValidationError(f"Multiple imported documents ({pending_documents.count()}) with given tax_id found")
    if pending_documents.count() == 1:
        doc = pending_documents.first()
        if doc is None:
            raise NotFound(f"Document with given tax_id: {tax_id} not found")
        return cast("PendingIndividual", doc.individual)
    raise NotFound(f"Document with given tax_id: {tax_id} not found")


def get_household(detail_id: str, business_area_code: str | None) -> PendingHousehold | Household | None:
    kobo_asset_value = _prepare_kobo_asset_id_value(detail_id)

    households = Household.objects.filter(detail_id__endswith=kobo_asset_value)
    if business_area_code:
        households = households.filter(business_area__code=business_area_code)
    if households.count() > 1:
        raise ValidationError(f"Multiple households ({households.count()}) with given detail_id found")
    if households.count() == 1:
        return households.first()

    imported_households = PendingHousehold.objects.filter(detail_id__endswith=kobo_asset_value)
    if business_area_code:
        imported_households = imported_households.filter(business_area__code=business_area_code)
    if imported_households.count() > 1:
        raise ValidationError(
            f"Multiple imported households ({imported_households.count()}) with given detail_id found"
        )
    if imported_households.count() == 1:
        return imported_households.first()

    raise NotFound(f"Household with given detail_id: {detail_id} not found")


def get_household_or_individual(
    tax_id: str | None, detail_id: str | None, business_area_code: str | None
) -> tuple[dict, BusinessArea]:
    if tax_id and detail_id:
        raise ValidationError("Tax id and detail_id are mutually exclusive")

    if tax_id:
        individual = get_individual(tax_id, business_area_code)
        return serialize_by_individual(individual, tax_id), individual.business_area

    if detail_id:
        household = get_household(detail_id, business_area_code)
        if household is None:
            raise NotFound("Household not found")
        return serialize_by_household(household), household.business_area

    raise ValidationError("tax_id or detail_id is required")


class HouseholdStatusView(APIView):
    permission_classes = (IsAuthenticated,)

    @staticmethod
    def _has_business_area_access(request: Request, business_area: BusinessArea) -> bool:
        user = request.user
        if user.is_superuser:
            return True
        role_assignments = user.role_assignments.filter(business_area=business_area)
        return role_assignments.exclude(expiry_date__lt=timezone.now()).exists()

    @extend_schema(responses=HouseholdStatusResponseSerializer)
    @profiling(name="Household status")
    def get(self, request: Request) -> Response:
        query_params = request.query_params

        tax_id = query_params.get("tax_id", None)
        detail_id = query_params.get("detail_id", None)
        business_area_code: str | None = query_params.get("business_area_code")

        if business_area_code:
            business_area = BusinessArea.objects.filter(code=business_area_code).first()
            if business_area is None:
                raise NotFound("Business area not found")
            if not self._has_business_area_access(request, business_area):
                raise PermissionDenied("You do not have access to this business area.")

        data, business_area = get_household_or_individual(tax_id, detail_id, business_area_code)
        if not self._has_business_area_access(request, business_area):
            raise PermissionDenied("You do not have access to this business area.")

        response_serializer = HouseholdStatusResponseSerializer(instance=data)

        return Response(response_serializer.data, status=200)
