from dataclasses import asdict
from datetime import date, datetime
import logging
from typing import TYPE_CHECKING, Any

from django.db.transaction import atomic
from django.urls import reverse
from django.utils import timezone
from django_countries import Countries
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from hope.api.endpoints.base import HOPEAPIBusinessAreaView
from hope.api.endpoints.rdi.cw_ids import cw_id_error
from hope.api.endpoints.rdi.mixin import HouseholdUploadMixin
from hope.api.utils import CurrencySlugRelatedField, OnUnchangedCode, humanize_errors
from hope.apps.core.api.fields import ScopedSlugRelatedField, UTCDateField
from hope.apps.core.utils import IDENTIFICATION_TYPE_TO_KEY_MAPPING
from hope.apps.household.const import (
    DATA_SHARING_CHOICES,
    HEAD,
    IDENTIFICATION_TYPE_CHOICE,
    ROLE_ALTERNATE,
    ROLE_PRIMARY,
)
from hope.models import (
    Account,
    AccountAttachment,
    AccountType,
    Area,
    BusinessArea,
    FinancialInstitution,
    Grant,
    PendingAccount,
    PendingDocument,
    PendingHousehold,
    PendingIndividual,
    Program,
    RegistrationDataImport,
)
from hope.models.business_area import ALL_EXCEPT_CW_INGEST_REJECT_MSG

if TYPE_CHECKING:
    from rest_framework.request import Request

    from hope.models import BusinessArea

logger = logging.getLogger(__name__)


class BirthDateValidator:
    def __call__(self, value: date) -> None:
        if value >= datetime.today().date():
            raise ValidationError("Birth date must be in the past")


class HouseholdValidator:
    def __call__(self, value: Any) -> None:  # noqa
        head_of_household = None
        alternate_collector = None
        primary_collector = None
        members = value.get("members", [])
        errs = {}
        if not members:
            raise ValidationError({"members": "This field is required"})
        for data in members:
            rel = data.get("relationship", None)
            role = data.get("role", None)
            if rel == HEAD:
                if head_of_household:
                    errs["head_of_household"] = "Only one HoH allowed"
                head_of_household = data
            if role == ROLE_PRIMARY:
                if primary_collector:
                    errs["primary_collector"] = "Only one Primary Collector allowed"
                primary_collector = data
            elif role == ROLE_ALTERNATE:
                if alternate_collector:
                    errs["alternate_collector"] = "Only one Alternate Collector allowed"
                alternate_collector = data
        if not head_of_household:
            errs["head_of_household"] = "Missing Head Of Household"
        if not primary_collector:
            errs["primary_collector"] = "Missing Primary Collector"
        if errs:
            raise ValidationError(errs)


class DocumentSerializerUpload(serializers.ModelSerializer):
    type = serializers.ChoiceField(
        choices=[(IDENTIFICATION_TYPE_TO_KEY_MAPPING[value], label) for (value, label) in IDENTIFICATION_TYPE_CHOICE],
        required=True,
    )
    country = serializers.ChoiceField(choices=Countries())
    image = serializers.CharField(allow_blank=True, required=False)
    document_number = serializers.CharField(required=True)
    issuance_date = UTCDateField(required=False)
    expiry_date = UTCDateField(required=False)

    class Meta:
        model = PendingDocument
        exclude = [
            "individual",
            "photo",
            "program",
        ]


class AccountAttachmentSerializerUpload(serializers.ModelSerializer):
    title = serializers.CharField(allow_blank=True, required=False)
    file = serializers.CharField()

    class Meta:
        model = AccountAttachment
        fields = ["title", "file"]

    def validate_file(self, value: str) -> str:
        # Checked before decoding: base64 packs 3 bytes into 4 characters, so the length is enough
        # to reject an oversized blob without holding the decoded image in memory. The model
        # enforces the exact limit once the file exists.
        decoded_size = len(value) * 3 // 4
        if decoded_size > AccountAttachment.FILE_SIZE_LIMIT:
            raise ValidationError(f"File size must be ≤ {AccountAttachment.FILE_SIZE_LIMIT // (1024 * 1024)}MB.")
        return value


class AccountSerializerUpload(serializers.ModelSerializer):
    type = serializers.SlugRelatedField(
        source="account_type",
        slug_field="key",
        required=True,
        queryset=AccountType.objects.all(),
    )
    number = serializers.CharField(allow_blank=True, required=False)
    financial_institution = serializers.PrimaryKeyRelatedField(
        required=False, queryset=FinancialInstitution.objects.all()
    )
    data = serializers.JSONField(required=False, default=dict)  # type: ignore
    attachments = AccountAttachmentSerializerUpload(many=True, required=False)

    class Meta:
        model = PendingAccount
        fields = ["type", "number", "financial_institution", "data", "attachments"]

    def validate_attachments(self, value: list[dict]) -> list[dict]:
        if len(value) > AccountAttachment.FILE_LIMIT:
            raise ValidationError(f"An account cannot have more than {AccountAttachment.FILE_LIMIT} attachments.")
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        attrs = super().validate(attrs)
        if not attrs.get("financial_institution"):
            account_type = attrs["account_type"].key
            number = attrs.get("number")
            attrs["financial_institution"] = FinancialInstitution.get_generic_one(
                account_type, Account.is_valid_iban(number)
            )
        return attrs


class IndividualSerializer(serializers.ModelSerializer):
    first_registration_date = serializers.DateTimeField(default=timezone.now)
    last_registration_date = serializers.DateTimeField(default=timezone.now)
    household = serializers.ReadOnlyField()
    role = serializers.CharField(allow_blank=True, required=False)
    observed_disability = serializers.CharField(allow_blank=True, required=False)
    country_origin = serializers.CharField(allow_blank=True, required=False)
    marital_status = serializers.CharField(allow_blank=True, required=False)
    documents = DocumentSerializerUpload(many=True, required=False)
    birth_date = serializers.DateField(validators=[BirthDateValidator()])
    accounts = AccountSerializerUpload(many=True, required=False)
    photo = serializers.CharField(allow_blank=True, required=False)
    identification_key = serializers.CharField(required=False, allow_null=True, max_length=255)

    class Meta:
        model = PendingIndividual
        exclude = [
            "id",
            "registration_data_import",
            "business_area",
            "deduplication_batch_results",
            "deduplication_golden_record_results",
            "deduplication_batch_status",
            "created_at",
            "updated_at",
            "version",
            "vector_column",
            "unicef_id",
            "program",
            "country_workspace_id",
        ]

    def validate_role(self, value: str | None) -> str | None:
        if value in (ROLE_PRIMARY, ROLE_ALTERNATE):
            return value
        if not value:
            return None
        if value.upper()[0] == "P":
            return ROLE_PRIMARY
        if value.upper()[0] == "A":
            return ROLE_ALTERNATE
        raise ValidationError("Invalid value %s. Check values at %s" % (value, reverse("api:role-list")))


# the collision merge matches members by identification_key and fails on a member without one
MEMBER_WITHOUT_IDENTIFICATION_KEY_ERROR = "Every member needs an identification_key when the household has one."


class HouseholdSerializer(serializers.ModelSerializer):
    first_registration_date = serializers.DateTimeField(default=timezone.now)
    last_registration_date = serializers.DateTimeField(default=timezone.now)
    members = IndividualSerializer(many=True, required=True)
    country = serializers.ChoiceField(choices=Countries())
    country_origin = serializers.ChoiceField(choices=Countries(), required=False)
    size = serializers.IntegerField(required=False, allow_null=True)
    consent_sharing = serializers.MultipleChoiceField(choices=DATA_SHARING_CHOICES, required=False)
    village = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    identification_key = serializers.CharField(required=False, allow_null=True, max_length=255)
    currency = CurrencySlugRelatedField(
        on_unchanged_code=OnUnchangedCode.ALWAYS_ACTIVE,
        required=False,
        allow_null=True,
    )

    admin1 = serializers.SlugRelatedField(
        slug_field="p_code",
        required=False,
        allow_null=True,
        queryset=Area.objects.filter(area_type__area_level=1),
    )
    admin2 = serializers.SlugRelatedField(
        slug_field="p_code",
        required=False,
        allow_null=True,
        queryset=Area.objects.filter(area_type__area_level=2),
    )
    admin3 = serializers.SlugRelatedField(
        slug_field="p_code",
        required=False,
        allow_null=True,
        queryset=Area.objects.filter(area_type__area_level=3),
    )
    admin4 = serializers.SlugRelatedField(
        slug_field="p_code",
        required=False,
        allow_null=True,
        queryset=Area.objects.filter(area_type__area_level=4),
    )

    class Meta:
        model = PendingHousehold
        exclude = [
            "id",
            "head_of_household",
            "registration_data_import",
            "business_area",
            "program",
            "kobo_submission_uuid",
            "kobo_submission_time",
            "latitude",
            "longitude",
            "detail_id",
            "version",
            "unicef_id",
        ]
        validators = [HouseholdValidator()]

    def to_representation(self, instance: PendingHousehold) -> dict:
        ret = super().to_representation(instance)
        ret.pop("members", None)
        return ret

    def validate(self, attrs: dict) -> dict:
        if attrs.get("identification_key") and any(not member.get("identification_key") for member in attrs["members"]):
            raise ValidationError({"members": MEMBER_WITHOUT_IDENTIFICATION_KEY_ERROR})
        return attrs


class CountryWorkspaceIndividualSerializer(IndividualSerializer):
    """Members pushed by the Country Workspace, which owns and guarantees ``country_workspace_id``.

    The base serializer excludes the field so partners uploading through ``rdi/upload/`` - always a
    non-CW business area - cannot squat ids the CW flow depends on for findings binding.
    """

    country_workspace_id = serializers.CharField(required=True, max_length=150)

    class Meta(IndividualSerializer.Meta):
        exclude = [field for field in IndividualSerializer.Meta.exclude if field != "country_workspace_id"]


class CountryWorkspaceHouseholdSerializer(HouseholdSerializer):
    members = CountryWorkspaceIndividualSerializer(many=True, required=True)

    def validate_members(self, value: list[dict]) -> list[dict]:
        existing = self.context.get("existing_cw_ids", set())
        duplicated = self.context.get("duplicated_cw_ids", set())
        errors = [cw_id_error(member.get("country_workspace_id"), existing, duplicated) for member in value]
        if any(errors):
            raise ValidationError([error or {} for error in errors])
        return value


class RDINestedSerializer(HouseholdUploadMixin, serializers.ModelSerializer):
    name = serializers.CharField(required=True)
    households = HouseholdSerializer(many=True, required=True)
    program = ScopedSlugRelatedField(slug_field="id", required=True, queryset=Program.objects.all(), write_only=True)

    class Meta:
        model = RegistrationDataImport
        fields = ("name", "households", "program")

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.business_area = kwargs.pop("business_area", None)
        # built by hand in the view, so the scope has to be set here
        kwargs.setdefault("context", {})["business_area"] = self.business_area
        super().__init__(*args, **kwargs)

    def validate_households(self, value: Any) -> Any:
        if not value:
            raise ValidationError("This field is required.")
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        attrs = super().validate(attrs)
        program_business_area: BusinessArea = attrs["program"].business_area
        if program_business_area.is_rdi_ingest_source_country_workspace_only:
            raise serializers.ValidationError(ALL_EXCEPT_CW_INGEST_REJECT_MSG)
        return attrs

    @atomic()
    def create(self, validated_data: dict) -> dict:
        created_by = validated_data.pop("user")
        households = validated_data.pop("households")
        program = validated_data.pop("program")

        rdi = RegistrationDataImport.objects.create(
            **validated_data,
            imported_by=created_by,
            data_source=RegistrationDataImport.API,
            number_of_individuals=0,
            number_of_households=0,
            business_area=self.business_area,
            program=program,
        )

        info = self.save_households(rdi, households)
        rdi.number_of_households = info.households
        rdi.number_of_individuals = info.individuals
        rdi.save()

        return dict(id=rdi.pk, name=rdi.name, **asdict(info))


class UploadRDIView(HOPEAPIBusinessAreaView):
    permission = Grant.API_RDI_UPLOAD

    @extend_schema(request=RDINestedSerializer)
    @atomic()
    def post(self, request: "Request", business_area: "BusinessArea") -> Response:
        serializer = RDINestedSerializer(data=request.data, business_area=self.selected_business_area)
        if serializer.is_valid():
            info = serializer.save(user=request.user)
            return Response(info, status=status.HTTP_201_CREATED)
        errors = humanize_errors(serializer.errors)
        return Response(errors, status=status.HTTP_400_BAD_REQUEST)
