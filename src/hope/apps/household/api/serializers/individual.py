from datetime import date
import uuid

from dateutil.parser import parse
from dateutil.relativedelta import relativedelta
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.utils.serializer_helpers import ReturnDict

from hope.apps.account.permissions import Permissions
from hope.apps.core.api.mixins import AdminUrlSerializerMixin
from hope.apps.core.utils import resolve_flex_fields_choices_to_string
from hope.apps.grievance.models import GrievanceTicket
from hope.apps.household.api.serializers.household import (
    HouseholdSimpleSerializer,
    IndividualListHouseholdSerializer,
    LinkedGrievanceTicketSerializer,
)
from hope.apps.household.api.serializers.registration_data_import import (
    RegistrationDataImportSerializer,
)
from hope.apps.household.const import (
    DUPLICATE,
    DUPLICATE_IN_BATCH,
)
from hope.apps.program.api.serializers import ProgramOnlyNameSerializer
from hope.models import (
    Account,
    AccountAttachment,
    Country,
    Document,
    DocumentType,
    Individual,
    IndividualIdentity,
    IndividualRoleInHousehold,
)


class DocumentTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocumentType
        fields = (
            "id",
            "label",
            "key",
        )


class CountrySerializer(serializers.ModelSerializer):
    class Meta:
        model = Country
        fields = (
            "id",
            "name",
            "iso_code3",
        )


class DocumentSerializer(serializers.ModelSerializer):
    type = DocumentTypeSerializer()
    country = CountrySerializer()

    class Meta:
        model = Document
        fields = (
            "id",
            "type",
            "country",
            "document_number",
            "photo",
        )


class DocumentPhotoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Document
        fields = (
            "id",
            "document_number",
            "photo",
        )


class IndividualSmallSerializer(serializers.ModelSerializer):
    class Meta:
        model = Individual
        fields = (
            "id",
            "unicef_id",
        )


class IndividualIdNameSerializer(serializers.ModelSerializer):
    class Meta:
        model = Individual
        fields = (
            "id",
            "unicef_id",
            "full_name",
            "full_name_latin",
        )


class IndividualIdentitySerializer(serializers.ModelSerializer):
    country = CountrySerializer()

    class Meta:
        model = IndividualIdentity
        fields = ("id", "country", "number", "partner")


class AccountDataFieldSerializer(serializers.Serializer):
    key = serializers.CharField()
    value = serializers.CharField()


class AccountAttachmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = AccountAttachment
        fields = ("id", "title", "file", "uploaded_at", "created_by")


class AccountSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()
    account_type_key = serializers.CharField(source="account_type.key")
    data_fields = serializers.SerializerMethodField()
    attachments = AccountAttachmentSerializer(many=True, read_only=True)

    class Meta:
        model = Account
        fields = (
            "id",
            "name",
            "data_fields",
            "account_type",
            "number",
            "financial_institution",
            "account_type_key",
            "attachments",
        )

    def get_name(self, obj: Account) -> str:
        return obj.account_type.label

    @extend_schema_field(AccountDataFieldSerializer(many=True))
    def get_data_fields(self, obj: Account) -> list:
        return [{"key": key, "value": value} for key, value in sorted(obj.data.items())]


class IndividualSimpleSerializer(serializers.ModelSerializer):
    household = HouseholdSimpleSerializer()
    roles_in_households = serializers.SerializerMethodField()
    role = serializers.SerializerMethodField()
    documents = serializers.SerializerMethodField()
    program_code = serializers.CharField(source="program.code")

    class Meta:
        model = Individual
        fields = (
            "id",
            "unicef_id",
            "full_name",
            "full_name_latin",
            "household",
            "roles_in_households",
            "relationship",
            "role",
            "documents",
            "program_code",
        )

    def get_roles_in_households(self, obj: Individual) -> dict:
        return IndividualRoleInHouseholdSerializer(
            obj.households_and_roles(manager="all_merge_status_objects").select_related(
                "household__facility__admin_area"
            ),
            many=True,
        ).data

    def get_role(self, obj: Individual) -> str:
        role = obj.households_and_roles(manager="all_objects").filter(household=obj.household).first()
        return role.get_role_display() if role else "-"

    def get_documents(self, obj: Individual) -> dict:
        return DocumentSerializer(obj.documents(manager="all_merge_status_objects").all(), many=True).data


class IndividualRoleInHouseholdSerializer(serializers.ModelSerializer):
    household = HouseholdSimpleSerializer()

    class Meta:
        model = IndividualRoleInHousehold
        fields = (
            "id",
            "household",
            "role",
        )


class DeduplicationResultSerializer(serializers.Serializer):
    unicef_id = serializers.SerializerMethodField()
    hit_id = serializers.CharField(required=False)
    full_name = serializers.CharField(required=False)
    score = serializers.FloatField(required=False)
    proximity_to_score = serializers.FloatField(required=False)
    location = serializers.SerializerMethodField()
    age = serializers.SerializerMethodField()
    duplicate = serializers.SerializerMethodField()
    distinct = serializers.SerializerMethodField()

    def get_unicef_id(self, obj: dict) -> str | None:
        hit_id = obj.get("hit_id")
        # If hit_id is a valid UUID string, use it directly as the PK
        try:
            uuid.UUID(hit_id)
            pk = hit_id
        except (ValueError, TypeError):  # pragma: no cover
            return None
        try:
            individual = Individual.all_objects.get(id=pk)
        except Individual.DoesNotExist:  # pragma: no cover
            return None
        return str(individual.unicef_id)

    def get_location(self, obj: dict) -> str:
        return obj.get("location", "Not provided")

    def get_age(self, obj: dict) -> int | None:
        dob = obj.get("dob")
        if not dob:
            return None
        birth = parse(dob)
        return relativedelta(date.today(), birth).years

    def get_duplicate(self, obj: dict) -> bool:
        return bool(obj.get("duplicate", False))

    def get_distinct(self, obj: dict) -> bool:
        return bool(obj.get("distinct", False))


class BiometricDeduplicationEngineSimilarityPairIndividualSerializer(serializers.Serializer):
    id = serializers.CharField()
    photo = serializers.SerializerMethodField()
    full_name = serializers.CharField()
    unicef_id = serializers.CharField()
    similarity_score = serializers.FloatField()
    age = serializers.IntegerField()
    location = serializers.CharField()

    def get_photo(self, obj: dict) -> str | None:
        individual = Individual.all_objects.filter(id=obj.get("id")).first()
        return individual.photo.url if individual and individual.photo else None


class IndividualListSerializer(serializers.ModelSerializer):
    household = IndividualListHouseholdSerializer()
    relationship_display = serializers.CharField(source="get_relationship_display")
    deduplication_batch_status_display = serializers.CharField(source="get_deduplication_batch_status_display")
    biometric_deduplication_batch_status_display = serializers.CharField(
        source="get_biometric_deduplication_batch_status_display"
    )

    deduplication_batch_results = serializers.SerializerMethodField()
    biometric_deduplication_batch_results = serializers.SerializerMethodField()

    deduplication_golden_record_status_display = serializers.CharField(
        source="get_deduplication_golden_record_status_display"
    )
    biometric_deduplication_golden_record_status_display = serializers.CharField(
        source="get_biometric_deduplication_golden_record_status_display"
    )

    deduplication_golden_record_results = serializers.SerializerMethodField()
    biometric_deduplication_golden_record_results = serializers.SerializerMethodField()
    program = ProgramOnlyNameSerializer()
    role = serializers.SerializerMethodField()

    class Meta:
        model = Individual
        fields = (
            "id",
            "unicef_id",
            "full_name",
            "full_name_latin",
            "household",
            "status",
            "relationship",
            "age",
            "sex",
            "relationship_display",
            "birth_date",
            "phone_no",
            "deduplication_batch_status",
            "deduplication_batch_status_display",
            "biometric_deduplication_batch_status",
            "biometric_deduplication_batch_status_display",
            "deduplication_batch_results",
            "biometric_deduplication_batch_results",
            "deduplication_golden_record_status",
            "deduplication_golden_record_status_display",
            "biometric_deduplication_golden_record_status",
            "biometric_deduplication_golden_record_status_display",
            "deduplication_golden_record_results",
            "biometric_deduplication_golden_record_results",
            "program",
            "last_registration_date",
            "role",
        )

    def get_role(self, obj: dict) -> str | None:
        roles = getattr(obj, "prefetched_roles", None)
        if roles is not None:
            role = roles[0] if roles else None
        else:
            role = obj.households_and_roles(manager="all_objects").filter(household=obj.household).first()

        if not role:
            return None
        return role.get_role_display()

    @extend_schema_field(DeduplicationResultSerializer(many=True))
    def get_deduplication_batch_results(self, obj: Individual) -> ReturnDict:
        key = "duplicates" if obj.deduplication_batch_status == DUPLICATE_IN_BATCH else "possible_duplicates"
        results = obj.deduplication_batch_results.get(key, {})
        serializer = DeduplicationResultSerializer(results, many=True, context=self.context)
        return serializer.data

    @extend_schema_field(BiometricDeduplicationEngineSimilarityPairIndividualSerializer(many=True))
    def get_biometric_deduplication_batch_results(self, obj: Individual) -> ReturnDict:
        results = obj.biometric_deduplication_batch_results
        serializer = BiometricDeduplicationEngineSimilarityPairIndividualSerializer(
            results, many=True, context=self.context
        )
        return serializer.data

    @extend_schema_field(DeduplicationResultSerializer(many=True))
    def get_deduplication_golden_record_results(self, obj: Individual) -> ReturnDict:
        key = "duplicates" if obj.deduplication_golden_record_status == DUPLICATE else "possible_duplicates"
        results = obj.deduplication_golden_record_results.get(key, {})
        serializer = DeduplicationResultSerializer(results, many=True, context=self.context)
        return serializer.data

    @extend_schema_field(BiometricDeduplicationEngineSimilarityPairIndividualSerializer(many=True))
    def get_biometric_deduplication_golden_record_results(self, obj: Individual) -> ReturnDict:
        results = obj.biometric_deduplication_golden_record_results
        serializer = BiometricDeduplicationEngineSimilarityPairIndividualSerializer(
            results, many=True, context=self.context
        )
        return serializer.data


class IndividualDetailSerializer(AdminUrlSerializerMixin, serializers.ModelSerializer):
    household = HouseholdSimpleSerializer()
    role = serializers.SerializerMethodField()
    registration_data_import = RegistrationDataImportSerializer()
    import_id = serializers.SerializerMethodField()
    documents = serializers.SerializerMethodField()
    identities = serializers.SerializerMethodField()
    accounts = serializers.SerializerMethodField()
    roles_in_households = serializers.SerializerMethodField()
    flex_fields = serializers.SerializerMethodField()
    linked_grievances = serializers.SerializerMethodField()
    identification_key_label = serializers.CharField(source="program.identification_key_individual_label", default=None)
    biometric_deduplication_golden_record_status = serializers.CharField(
        source="get_biometric_deduplication_golden_record_status_display"
    )
    linked_grievances_biometrics = serializers.SerializerMethodField()

    class Meta:
        model = Individual
        fields = (
            "id",
            "unicef_id",
            "full_name",
            "given_name",
            "middle_name",
            "family_name",
            "full_name_latin",
            "given_name_latin",
            "middle_name_latin",
            "family_name_latin",
            "sex",
            "age",
            "birth_date",
            "estimated_birth_date",
            "marital_status",
            "work_status",
            "pregnant",
            "household",
            "role",
            "relationship",
            "registration_data_import",
            "import_id",
            "admin_url",
            "preferred_language",
            "roles_in_households",
            "observed_disability",
            "seeing_disability",
            "hearing_disability",
            "physical_disability",
            "memory_disability",
            "selfcare_disability",
            "comms_disability",
            "disability",
            "documents",
            "identities",
            "accounts",
            "email",
            "phone_no",
            "phone_no_valid",
            "phone_no_alternative",
            "phone_no_alternative_valid",
            "sanction_list_last_check",
            "status",
            "deduplication_golden_record_status",
            "flex_fields",
            "linked_grievances",
            "photo",
            "biometric_deduplication_golden_record_status",
            "linked_grievances_biometrics",
            # for grievance table
            "enrolled_in_nutrition_programme",
            "who_answers_phone",
            "who_answers_alt_phone",
            "payment_delivery_phone_no",
            "identification_key",
            "identification_key_label",
        )

    def get_role(self, obj: Individual) -> str | None:
        role = obj.households_and_roles(manager="all_merge_status_objects").order_by("created_at").first()
        return role.role if role else None

    @extend_schema_field(DocumentSerializer(many=True))
    def get_documents(self, obj: Individual) -> dict:
        return DocumentSerializer(obj.documents(manager="all_merge_status_objects").all(), many=True).data

    @extend_schema_field(IndividualIdentitySerializer(many=True))
    def get_identities(self, obj: Individual) -> dict:
        return IndividualIdentitySerializer(obj.identities(manager="all_merge_status_objects").all(), many=True).data

    @extend_schema_field(AccountSerializer(many=True))
    def get_accounts(self, obj: Individual) -> dict:
        if self.context["request"].user.has_perm(
            Permissions.POPULATION_VIEW_INDIVIDUAL_DELIVERY_MECHANISMS_SECTION.value,
            obj.program,
        ):
            queryset = obj.accounts(manager="all_objects").prefetch_related("attachments")
        else:
            queryset = obj.accounts.none()
        return AccountSerializer(queryset, many=True).data

    def get_flex_fields(self, obj: Individual) -> dict:
        return resolve_flex_fields_choices_to_string(obj)

    @extend_schema_field(IndividualRoleInHouseholdSerializer(many=True))
    def get_roles_in_households(self, obj: Individual) -> dict:
        return IndividualRoleInHouseholdSerializer(
            obj.households_and_roles(manager="all_merge_status_objects").select_related(
                "household__facility__admin_area"
            ),
            many=True,
        ).data

    @extend_schema_field(LinkedGrievanceTicketSerializer(many=True))
    def get_linked_grievances(self, obj: Individual) -> dict:
        if obj.household:
            queryset = GrievanceTicket.objects.filter(household_unicef_id=obj.household.unicef_id)
        else:
            queryset = GrievanceTicket.objects.none()
        return LinkedGrievanceTicketSerializer(queryset, many=True).data

    @extend_schema_field(LinkedGrievanceTicketSerializer(many=True))
    def get_linked_grievances_biometrics(self, obj: Individual) -> dict:
        if obj.household:
            queryset = GrievanceTicket.objects.filter(
                household_unicef_id=obj.household.unicef_id,
                issue_type=GrievanceTicket.ISSUE_TYPE_BIOMETRICS_SIMILARITY,
            )
        else:
            queryset = GrievanceTicket.objects.none()
        return LinkedGrievanceTicketSerializer(queryset, many=True).data

    def get_import_id(self, obj: Individual) -> str | None:
        return f"{obj.unicef_id} (Detail ID {obj.detail_id})" if obj.detail_id else obj.unicef_id


class IndividualForTicketSerializer(serializers.ModelSerializer):
    household = HouseholdSimpleSerializer()
    deduplication_golden_record_results = serializers.SerializerMethodField()
    documents = serializers.SerializerMethodField()
    program_code = serializers.CharField(source="program.code")

    class Meta:
        model = Individual
        fields = (
            "id",
            "unicef_id",
            "household",
            "full_name",
            "full_name_latin",
            "birth_date",
            "last_registration_date",
            "sex",
            "deduplication_golden_record_results",
            "duplicate",
            "documents",
            "program",
            "program_code",
        )

    @extend_schema_field(DeduplicationResultSerializer(many=True))
    def get_deduplication_golden_record_results(self, obj: Individual) -> ReturnDict:
        key = "duplicates" if obj.deduplication_golden_record_status == DUPLICATE else "possible_duplicates"
        results = obj.deduplication_golden_record_results.get(key, {})
        serializer = DeduplicationResultSerializer(results, many=True, context=self.context)
        return serializer.data

    @extend_schema_field(DocumentSerializer(many=True))
    def get_documents(self, obj: Individual) -> dict:
        return DocumentSerializer(obj.documents(manager="all_merge_status_objects").all(), many=True).data


class IndividualPhotoDetailSerializer(serializers.ModelSerializer):
    documents = serializers.SerializerMethodField()

    class Meta:
        model = Individual
        fields = (
            "id",
            "photo",
            "documents",
        )

    @extend_schema_field(DocumentPhotoSerializer(many=True))
    def get_documents(self, obj: Individual) -> dict:
        return DocumentPhotoSerializer(obj.documents(manager="all_merge_status_objects").all(), many=True).data
