from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.db.transaction import atomic
from django.http import Http404
from django.utils import timezone
from django.utils.functional import cached_property
from django_countries import Countries
from drf_spectacular.utils import OpenApiTypes, extend_schema, extend_schema_field
from rest_framework import serializers, status
from rest_framework.response import Response

from hope.api.endpoints.base import HOPEAPIBusinessAreaView, HOPEAPIView
from hope.api.endpoints.rdi.common import (
    DisabilityChoiceField,
    NullableChoiceField,
)
from hope.api.endpoints.rdi.cw_ids import duplicated_cw_ids, existing_cw_ids
from hope.api.endpoints.rdi.lax import AccountLaxSerializer, DocumentSerializerLax
from hope.api.endpoints.rdi.mixin import AccountMixin, DocumentMixin
from hope.api.endpoints.rdi.stored_files import (
    STORED_FILE_DIRECTORY_CONTEXT_KEY,
    ImageFlexFieldsValidationMixin,
    StoredImageField,
    get_stored_file_directory,
)
from hope.api.endpoints.rdi.upload import BirthDateValidator
from hope.api.utils import CurrencySlugRelatedField, OnUnchangedCode
from hope.apps.household.const import (
    BLANK,
    DATA_SHARING_CHOICES,
    DISABILITY_CHOICES,
    HEAD,
    MARITAL_STATUS_CHOICE,
    NON_BENEFICIARY,
    NOT_DISABLED,
    OBSERVED_DISABILITY_CHOICE,
    RESIDENCE_STATUS_CHOICE,
    ROLE_PRIMARY,
)
from hope.apps.periodic_data_update.utils import populate_pdu_with_null_values
from hope.models import (
    AccountAttachment,
    Area,
    Country,
    FlexibleAttribute,
    Grant,
    PendingAccount,
    PendingHousehold,
    PendingIndividual,
    RegistrationDataImport,
)

if TYPE_CHECKING:
    from rest_framework.request import Request

INDIVIDUAL_FLEX_FIELD_SUFFIX = "_i_f"

PEOPLE_TYPE_CHOICES = (
    (BLANK, "None"),
    (NON_BENEFICIARY, "Non Beneficiary"),
)


# Don't show this choices in the API documentation, but use it for validation
@extend_schema_field(OpenApiTypes.STR)
class DynamicAreaChoiceField(serializers.ChoiceField):
    pass


class PushPeopleListSerializer(serializers.ListSerializer):
    def validate(self, attrs: list[dict]) -> list[dict]:
        cw_ids = [item["country_workspace_id"] for item in attrs if item.get("country_workspace_id")]
        duplicated = sorted(duplicated_cw_ids(cw_ids))
        if duplicated:
            raise serializers.ValidationError(
                {
                    "country_workspace_id": [
                        f"Duplicate country_workspace_id values in payload: {', '.join(duplicated[:100])}."
                    ]
                }
            )
        existing = sorted(existing_cw_ids(self.context["business_area"], cw_ids))
        if existing:
            raise serializers.ValidationError(
                {
                    "country_workspace_id": [
                        (
                            "Individuals with these country_workspace_id values already exist: "
                            f"{', '.join(existing[:100])}."
                        )
                    ]
                }
            )
        return attrs


class PushPeopleSerializer(ImageFlexFieldsValidationMixin, serializers.ModelSerializer):
    first_registration_date = serializers.DateTimeField(default=timezone.now)
    last_registration_date = serializers.DateTimeField(default=timezone.now)
    observed_disability = serializers.MultipleChoiceField(
        choices=OBSERVED_DISABILITY_CHOICE,
        allow_empty=True,
        required=False,
    )
    marital_status = serializers.ChoiceField(choices=MARITAL_STATUS_CHOICE, allow_blank=True, required=False)
    documents = DocumentSerializerLax(many=True, required=False)
    accounts = AccountLaxSerializer(many=True, required=False)
    birth_date = serializers.DateField(validators=[BirthDateValidator()])
    photo = StoredImageField(model_field=(PendingIndividual, "photo"), allow_blank=True, required=False)
    disability_certificate_picture = StoredImageField(
        model_field=(PendingIndividual, "disability_certificate_picture"),
        allow_null=True,
        allow_blank=True,
        required=False,
    )

    type = serializers.ChoiceField(choices=PEOPLE_TYPE_CHOICES, required=True)

    country_origin = NullableChoiceField(choices=Countries(), required=False, allow_blank=True, allow_null=True)
    country = NullableChoiceField(choices=Countries(), required=False, allow_blank=True, allow_null=True)
    residence_status = serializers.ChoiceField(choices=RESIDENCE_STATUS_CHOICE, required=False, allow_blank=True)
    village = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    currency = CurrencySlugRelatedField(
        on_unchanged_code=OnUnchangedCode.ALWAYS_ACTIVE,
        required=False,
        allow_null=True,
    )

    phone_no = serializers.CharField(allow_null=True, allow_blank=True, required=False)
    phone_no_alternative = serializers.CharField(allow_null=True, allow_blank=True, required=False)

    admin1 = DynamicAreaChoiceField(allow_blank=True, allow_null=True, required=False, default="", choices=[])
    admin2 = DynamicAreaChoiceField(allow_blank=True, allow_null=True, required=False, default="", choices=[])
    admin3 = DynamicAreaChoiceField(allow_blank=True, allow_null=True, required=False, default="", choices=[])
    admin4 = DynamicAreaChoiceField(allow_blank=True, allow_null=True, required=False, default="", choices=[])
    disability = DisabilityChoiceField(choices=DISABILITY_CHOICES, required=False, allow_blank=True)
    consent_sharing = serializers.MultipleChoiceField(choices=DATA_SHARING_CHOICES, required=False)
    country_workspace_id = serializers.CharField(required=True, max_length=150)
    identification_key = serializers.CharField(required=False, allow_null=True, max_length=255)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["admin1"].choices = Area.objects.filter(area_type__area_level=1).values_list("p_code", "name")
        self.fields["admin2"].choices = Area.objects.filter(area_type__area_level=2).values_list("p_code", "name")
        self.fields["admin3"].choices = Area.objects.filter(area_type__area_level=3).values_list("p_code", "name")
        self.fields["admin4"].choices = Area.objects.filter(area_type__area_level=4).values_list("p_code", "name")

    def validate_disability(self, value: str) -> str:
        if value == "":
            return NOT_DISABLED
        return value

    class Meta:
        model = PendingIndividual
        list_serializer_class = PushPeopleListSerializer
        exclude = [
            "id",
            "registration_data_import",
            "business_area",
            "deduplication_batch_results",
            "deduplication_golden_record_results",
            "deduplication_batch_status",
            "created_at",
            "updated_at",
            "unicef_id",
            "household",
            "detail_id",
            "program",
        ]


class PeopleUploadMixin(DocumentMixin, AccountMixin):
    @staticmethod
    def save_account(member: PendingIndividual, doc: dict) -> PendingAccount:
        """Create the account and its attachments, whose ``file`` is a validated name of a file in the storage."""
        attachments = doc.pop("attachments", [])
        account = PendingAccount.objects.create(individual=member, **doc)
        AccountAttachment.objects.bulk_create(
            AccountAttachment(account=account, file=item["file"], title=item["title"]) for item in attachments
        )
        return account

    def save_people(self, rdi: RegistrationDataImport, people_data: list[dict]) -> list[int]:
        people_ids = []
        for person_data in people_data:
            documents = person_data.pop("documents", [])
            accounts = person_data.pop("accounts", [])

            hh = self._create_household(person_data, rdi)
            ind = self._create_individual(documents, accounts, hh, person_data, rdi)
            people_ids.append(ind.id)
        return people_ids

    def _create_household(self, person_data: dict, rdi: RegistrationDataImport) -> PendingHousehold | None:
        if person_data.get("type") == NON_BENEFICIARY:
            return None
        household_fields = [field.name for field in PendingHousehold._meta.get_fields()]
        household_data = {field: value for field, value in person_data.items() if field in household_fields}
        household_data["village"] = household_data.get("village") or ""
        admin_areas = [
            household_data.pop("admin4"),
            household_data.pop("admin3"),
            household_data.pop("admin2"),
            household_data.pop("admin1"),
        ]

        if country := household_data.pop("country"):
            household_data["country"] = Country.objects.get(iso_code2=country)

        if country_origin := household_data.pop("country_origin", None):
            household_data["country_origin"] = Country.objects.get(iso_code2=country_origin)

        household = PendingHousehold.objects.create(
            business_area=rdi.business_area,
            registration_data_import=rdi,
            program_id=rdi.program_id,
            collect_type=PendingHousehold.CollectType.SINGLE.value,
            **household_data,
        )
        the_lowest_p_code = next((admin_area for admin_area in admin_areas if admin_area), None)
        if the_lowest_p_code:
            admin_area_to_set = Area.objects.filter(p_code=the_lowest_p_code).first()
            household.set_admin_areas(admin_area_to_set)
        household.save()
        return household

    def _create_individual(
        self,
        documents: list[dict],
        accounts: list[dict],
        hh: PendingHousehold | None,
        person_data: dict,
        rdi: RegistrationDataImport,
    ) -> PendingIndividual:
        individual_fields = [field.name for field in PendingIndividual._meta.get_fields()]
        individual_data = {field: value for field, value in person_data.items() if field in individual_fields}
        person_type = person_data.get("type")
        individual_data.pop("relationship", None)
        relationship = NON_BENEFICIARY if person_type is NON_BENEFICIARY else HEAD
        individual_data["phone_no"] = individual_data.get("phone_no") or ""
        individual_data["phone_no_alternative"] = individual_data.get("phone_no_alternative") or ""
        individual_data["flex_fields"] = populate_pdu_with_null_values(rdi.program, individual_data.get("flex_fields"))

        ind = PendingIndividual.objects.create(
            business_area=rdi.business_area,
            household=hh,
            registration_data_import=rdi,
            program=rdi.program,
            relationship=relationship,
            **individual_data,
        )
        ind.validate_phone_numbers()
        ind.save(update_fields=("phone_no_valid", "phone_no_alternative_valid"))

        if person_type is not NON_BENEFICIARY:
            hh.head_of_household = ind
            hh.individuals_and_roles.create(individual=ind, role=ROLE_PRIMARY)
            hh.save()

        for doc in documents:
            doc["photo"] = doc.pop("image", None) or ""
            self.save_document(ind, doc)

        for account in accounts:
            self.save_account(ind, account)

        return ind


class PushPeopleToRDIView(HOPEAPIBusinessAreaView, PeopleUploadMixin, HOPEAPIView):
    permission = Grant.API_RDI_UPLOAD

    @cached_property
    def selected_rdi(self) -> RegistrationDataImport:
        try:
            return RegistrationDataImport.objects.select_related("program").get(
                status=RegistrationDataImport.LOADING,
                id=self.kwargs["rdi"],
                business_area__slug=self.kwargs["business_area"],
            )
        except RegistrationDataImport.DoesNotExist:
            raise Http404

    @cached_property
    def image_flex_field_names(self) -> set[str]:
        """Names of the IMAGE flex fields of individuals, both as registered and without the ``_i_f`` suffix."""
        names = FlexibleAttribute.objects.filter(
            associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
            type=FlexibleAttribute.IMAGE,
            is_removed=False,
        ).values_list("name", flat=True)
        return {key for name in names for key in (name, name.removesuffix(INDIVIDUAL_FLEX_FIELD_SUFFIX))}

    @extend_schema(request=PushPeopleSerializer)
    @atomic()
    def post(self, request: "Request", business_area: str, rdi: UUID) -> Response:
        serializer = PushPeopleSerializer(
            data=request.data,
            many=True,
            context={
                "business_area": self.selected_business_area,
                "get_image_flex_fields": lambda: self.image_flex_field_names,
                STORED_FILE_DIRECTORY_CONTEXT_KEY: get_stored_file_directory(
                    self.selected_business_area.slug, self.selected_rdi.program.code
                ),
            },
        )
        if serializer.is_valid():
            people_ids = self.save_people(self.selected_rdi, serializer.validated_data)

            response = {
                "id": self.selected_rdi.id,
                "people": people_ids,
            }
            return Response(response, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
