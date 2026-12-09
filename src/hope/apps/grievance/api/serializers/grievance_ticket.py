from datetime import date, timedelta
from typing import Any

from django.utils import timezone
from rest_framework import serializers

from hope.apps.account.api.serializers import PartnerSerializer, UserSerializer
from hope.apps.core.api.fields import ScopedRelatedField
from hope.apps.core.api.mixins import AdminUrlSerializerMixin
from hope.apps.core.utils import to_choice_object
from hope.apps.geo.api.serializers import AreaListSerializer
from hope.apps.grievance.api.serializers.ticket_detail import (
    TICKET_DETAILS_SERIALIZER_MAPPING,
)
from hope.apps.grievance.constants import (
    MY_TASKS_TABS,
    PRIORITY_CHOICES,
    SUBMISSION_CHANNEL_CHOICES,
    SUBMISSION_CHANNEL_HOPE,
    SUBMISSION_CHANNEL_MANUAL_CHOICES,
    URGENCY_CHOICES,
)
from hope.apps.grievance.models import GrievanceDocument, GrievanceTicket, TicketNote
from hope.apps.household.api.serializers.household import HouseholdForTicketSerializer
from hope.apps.household.api.serializers.individual import (
    IndividualSimpleSerializer,
)
from hope.apps.household.const import ROLE_CHOICE
from hope.apps.payment.api.serializers import PaymentSmallSerializer
from hope.apps.program.api.serializers import ProgramSmallSerializer
from hope.apps.utils.phone import is_valid_phone_number
from hope.models import (
    Area,
    Document,
    Feedback,
    Household,
    Individual,
    IndividualIdentity,
    Partner,
    Payment,
    Program,
    User,
)
from hope.models.individual import ascii_name_validator, normalize_latin_name


class CreateAccountSerializer(serializers.Serializer):
    account_type = serializers.CharField(required=True)
    financial_institution = serializers.CharField(required=True)
    number = serializers.CharField(required=True, max_length=256)
    data_fields = serializers.JSONField(required=False)
    approve_status = serializers.BooleanField(required=False)


class EditAccountSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    financial_institution = serializers.CharField(required=True)
    number = serializers.CharField(required=True, max_length=256)
    data_fields = serializers.JSONField(required=False)
    approve_status = serializers.BooleanField(required=False)


class GrievanceTicketSimpleSerializer(serializers.ModelSerializer):
    class Meta:
        model = GrievanceTicket
        fields = (
            "id",
            "unicef_id",
        )


class GrievanceTicketRelatedSerializer(serializers.ModelSerializer):
    class Meta:
        model = GrievanceTicket
        fields = (
            "id",
            "unicef_id",
            "category",
            "issue_type",
            "status",
        )


class GrievanceDocumentSerializer(serializers.ModelSerializer):
    file_name = serializers.SerializerMethodField()
    file_path = serializers.SerializerMethodField()
    created_by = UserSerializer()

    class Meta:
        model = GrievanceDocument
        fields = (
            "id",
            "name",
            "created_by",
            "created_at",
            "updated_at",
            "file_size",
            "content_type",
            "file_path",
            "file_name",
        )

    def get_file_name(self, obj: GrievanceDocument) -> str:
        return obj.file_name

    def get_file_path(self, obj: GrievanceDocument) -> str:
        return obj.file_path


class TicketNoteSerializer(serializers.ModelSerializer):
    created_by = UserSerializer()

    class Meta:
        model = TicketNote
        fields = (
            "id",
            "description",
            "created_by",
            "created_at",
            "updated_at",
        )


class HouseholdUpdateRolesSerializer(serializers.Serializer):
    individual = ScopedRelatedField(queryset=Individual.objects.all(), required=True)
    new_role = serializers.ChoiceField(choices=ROLE_CHOICE + (("NO_ROLE", "No role"),), required=False)

    def validate_new_role(self, value: str) -> str | None:
        if value == "NO_ROLE":
            return None
        return value


class GrievanceTicketListSerializer(serializers.ModelSerializer):
    programs = serializers.SerializerMethodField()
    household_id = serializers.CharField(source="ticket_details.household.id", default="")
    household_unicef_id = serializers.CharField(source="ticket_details.household.unicef_id", default="")
    individual_id = serializers.CharField(source="ticket_details.individual.id", default="")
    individual_unicef_id = serializers.CharField(source="ticket_details.individual.unicef_id", default="")
    admin = serializers.CharField(source="admin2.name", default="")
    assigned_to = UserSerializer()
    related_tickets_count = serializers.SerializerMethodField()
    total_days = serializers.SerializerMethodField()
    created_by = UserSerializer()
    target_id = serializers.SerializerMethodField()
    unread = serializers.SerializerMethodField()

    class Meta:
        model = GrievanceTicket
        fields = [
            "id",
            "admin",
            "unicef_id",
            "status",
            "household_unicef_id",
            "individual_unicef_id",
            "individual_id",
            "household_id",
            "assigned_to",
            "user_modified",
            "category",
            "issue_type",
            "priority",
            "urgency",
            "submission_channel",
            "created_at",
            "created_by",
            "total_days",
            "related_tickets_count",
            "programs",
            "target_id",
            "unread",
        ]

    def get_programs(self, obj: GrievanceTicket) -> dict:
        return ProgramSmallSerializer(obj.programs, many=True).data

    def get_related_tickets_count(self, obj: GrievanceTicket) -> int:
        # batched per page by GrievanceListBatchMixin, absent outside the list endpoints
        existing_tickets_counts = self.context.get("existing_tickets_counts")
        if existing_tickets_counts is None:
            return obj._related_tickets.count()
        existing_count = existing_tickets_counts.get(obj.household_unicef_id, 0)
        linked_tickets = list(obj.linked_tickets.all())
        if obj.household_unicef_id:
            overlap = sum(1 for t in linked_tickets if t.household_unicef_id == obj.household_unicef_id)
            return len(linked_tickets) + existing_count - overlap
        return len(linked_tickets) + existing_count

    def get_total_days(self, obj: GrievanceTicket) -> int | None:
        return getattr(obj, "total_days", None)

    def get_unread(self, obj: GrievanceTicket) -> bool:
        # qs annotated in the list view when my_tasks_tab is given, False otherwise
        return bool(getattr(obj, "unread", False))

    def get_target_id(self, obj: GrievanceTicket) -> str | None:
        # qs annotated values in the list view
        if getattr(obj, "has_social_worker_program_annotated", None):
            ticket_details = obj.ticket_details
            if ticket_details and getattr(ticket_details, "individual", None):
                return ticket_details.individual.unicef_id if ticket_details.individual else ""
            # batched per page by GrievanceListBatchMixin, absent outside the list endpoints
            fallback_individual_unicef_ids = self.context.get("fallback_individual_unicef_ids") or {}
            return fallback_individual_unicef_ids.get(obj.household_unicef_id, "")

        return obj.household_unicef_id or ""


class GrievanceTicketDetailSerializer(AdminUrlSerializerMixin, GrievanceTicketListSerializer):
    partner = PartnerSerializer()
    postpone_deduplication = serializers.BooleanField(source="business_area.postpone_deduplication")
    individual = IndividualSimpleSerializer(source="ticket_details.individual", allow_null=True)
    payment_record = serializers.SerializerMethodField()
    related_tickets = serializers.SerializerMethodField()
    linked_tickets = serializers.SerializerMethodField()
    existing_tickets = serializers.SerializerMethodField()
    documentation = serializers.SerializerMethodField()
    ticket_notes = TicketNoteSerializer(many=True)
    ticket_details = serializers.SerializerMethodField()
    household = HouseholdForTicketSerializer(source="ticket_details.household", allow_null=True)
    admin = serializers.CharField(source="admin2.name", default="")
    admin2 = AreaListSerializer()
    total_days = serializers.SerializerMethodField()
    programs = serializers.SerializerMethodField()
    created_by = UserSerializer()
    target_id = serializers.SerializerMethodField()

    class Meta(GrievanceTicketListSerializer.Meta):
        fields = [
            "id",
            "unicef_id",
            "status",
            "programs",
            "household",
            "individual",
            "admin",
            "admin2",
            "assigned_to",
            "user_modified",
            "category",
            "issue_type",
            "priority",
            "urgency",
            "submission_channel",
            "created_at",
            "created_by",
            "updated_at",
            "total_days",
            "target_id",
            "related_tickets",
            "admin_url",
            "consent",
            "partner",
            "postpone_deduplication",
            "description",
            "language",
            "area",
            "payment_record",
            "linked_tickets",
            "existing_tickets",
            "comments",
            "documentation",
            "ticket_notes",
            "ticket_details",
        ]

    def get_total_days(self, obj: GrievanceTicket) -> int | None:
        return getattr(obj, "total_days", None)

    def get_target_id(self, obj: GrievanceTicket) -> str | None:
        return obj.target_id

    def get_payment_record(self, obj: GrievanceTicket) -> dict | None:
        payment_verification = getattr(obj.ticket_details, "payment_verification", None)
        if payment_verification:
            payment_record = getattr(payment_verification, "payment", None)
        else:
            payment_record = getattr(obj.ticket_details, "payment", None)
        return PaymentSmallSerializer(payment_record).data if payment_record else None

    def get_related_tickets(self, obj: GrievanceTicket) -> dict:
        return GrievanceTicketSimpleSerializer(obj._related_tickets.order_by("-created_at"), many=True).data

    def get_linked_tickets(self, obj: GrievanceTicket) -> dict:
        return GrievanceTicketSimpleSerializer(obj._linked_tickets.order_by("-created_at"), many=True).data

    def get_existing_tickets(self, obj: GrievanceTicket) -> dict:
        return GrievanceTicketSimpleSerializer(obj._existing_tickets.order_by("-created_at"), many=True).data

    def get_documentation(self, obj: GrievanceTicket) -> dict:
        return GrievanceDocumentSerializer(obj.support_documents.order_by("-created_at"), many=True).data

    def get_ticket_details(self, obj: GrievanceTicket) -> dict | None:
        ticket_details = obj.ticket_details
        serializer = TICKET_DETAILS_SERIALIZER_MAPPING.get(type(ticket_details))
        return serializer(ticket_details, context=self.context).data if serializer else None

    def get_programs(self, obj: GrievanceTicket) -> dict:
        return ProgramSmallSerializer(obj.programs, many=True).data


# Served from /api/rest/choices/grievance-tickets/ - keys must not depend on the business area.
class GrievanceChoicesSerializer(serializers.Serializer):
    grievance_ticket_status_choices = serializers.SerializerMethodField()
    grievance_ticket_category_choices = serializers.SerializerMethodField()
    grievance_ticket_manual_category_choices = serializers.SerializerMethodField()
    grievance_ticket_filter_category_choices = serializers.SerializerMethodField()
    grievance_ticket_system_category_choices = serializers.SerializerMethodField()
    grievance_ticket_priority_choices = serializers.SerializerMethodField()
    grievance_ticket_urgency_choices = serializers.SerializerMethodField()
    grievance_ticket_submission_channel_choices = serializers.SerializerMethodField()
    grievance_ticket_manual_submission_channel_choices = serializers.SerializerMethodField()
    grievance_ticket_issue_type_choices = serializers.SerializerMethodField()

    def get_grievance_ticket_status_choices(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return to_choice_object(GrievanceTicket.STATUS_CHOICES)

    def get_grievance_ticket_category_choices(self, info: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return to_choice_object(GrievanceTicket.CATEGORY_CHOICES)

    def get_grievance_ticket_manual_category_choices(self, info: Any, **kwargs: Any) -> list[dict[str, Any]]:
        """Categories a user is allowed to create a ticket in."""
        return to_choice_object(GrievanceTicket.CREATE_CATEGORY_CHOICES)

    def get_grievance_ticket_filter_category_choices(self, info: Any, **kwargs: Any) -> list[dict[str, Any]]:
        """All non system-generated categories."""
        return to_choice_object(GrievanceTicket.MANUAL_CATEGORIES)

    def get_grievance_ticket_system_category_choices(self, info: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return to_choice_object(GrievanceTicket.SYSTEM_CATEGORIES)

    def get_grievance_ticket_priority_choices(self, info: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return to_choice_object(PRIORITY_CHOICES)

    def get_grievance_ticket_urgency_choices(self, info: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return to_choice_object(URGENCY_CHOICES)

    def get_grievance_ticket_submission_channel_choices(self, info: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return to_choice_object(SUBMISSION_CHANNEL_CHOICES)

    def get_grievance_ticket_manual_submission_channel_choices(self, info: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return to_choice_object(SUBMISSION_CHANNEL_MANUAL_CHOICES)

    def get_grievance_ticket_issue_type_choices(self, info: Any, **kwargs: Any) -> list[dict]:
        categories = dict(GrievanceTicket.CATEGORY_CHOICES)
        return [
            {"category": key, "label": categories[key], "sub_categories": value}
            for (key, value) in GrievanceTicket.ISSUE_TYPES_CHOICES.items()
        ]


class IndividualDocumentSerializer(serializers.Serializer):
    country = serializers.CharField()
    key = serializers.CharField()
    number = serializers.CharField()
    new_photo = serializers.ImageField(required=False, write_only=True, allow_null=True)
    photo = serializers.ImageField(required=False, write_only=True, allow_null=True)


class EditIndividualDocumentSerializer(serializers.Serializer):
    id = ScopedRelatedField(queryset=Document.objects.all(), scope_path="individual__business_area")
    country = serializers.CharField()
    key = serializers.CharField()
    number = serializers.CharField()
    photo = serializers.CharField(required=False, read_only=True, allow_null=True)
    new_photo = serializers.ImageField(required=False, write_only=True, allow_null=True)


class IndividualIdentityGTSerializer(serializers.Serializer):
    country = serializers.CharField()
    partner = serializers.CharField()
    number = serializers.CharField()


class EditIndividualIdentitySerializer(serializers.Serializer):
    id = ScopedRelatedField(queryset=IndividualIdentity.objects.all(), scope_path="individual__business_area")
    country = serializers.CharField()
    partner = serializers.CharField()
    number = serializers.CharField()


class HouseholdUpdateDataSerializer(serializers.Serializer):
    admin1 = serializers.CharField(required=False)
    admin2 = serializers.CharField(required=False)
    admin3 = serializers.CharField(required=False)
    admin4 = serializers.CharField(required=False)
    status = serializers.CharField(required=False)
    consent = serializers.BooleanField(required=False, allow_null=True)
    consent_sign = serializers.ImageField(required=False, allow_null=True)
    consent_sharing = serializers.ListField(child=serializers.CharField(), required=False)
    residence_status = serializers.CharField(required=False, allow_blank=True)
    country_origin = serializers.CharField(required=False)
    country = serializers.CharField(required=False)
    size = serializers.IntegerField(required=False, min_value=0)
    address = serializers.CharField(required=False, max_length=1024)
    zip_code = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=12)
    female_age_group_0_5_count = serializers.IntegerField(required=False, min_value=0)
    female_age_group_6_11_count = serializers.IntegerField(required=False, min_value=0)
    female_age_group_12_17_count = serializers.IntegerField(required=False, min_value=0)
    female_age_group_18_59_count = serializers.IntegerField(required=False, min_value=0)
    female_age_group_60_count = serializers.IntegerField(required=False, min_value=0)
    pregnant_count = serializers.IntegerField(required=False, min_value=0)
    male_age_group_0_5_count = serializers.IntegerField(required=False, min_value=0)
    male_age_group_6_11_count = serializers.IntegerField(required=False, min_value=0)
    male_age_group_12_17_count = serializers.IntegerField(required=False, min_value=0)
    male_age_group_18_59_count = serializers.IntegerField(required=False, min_value=0)
    male_age_group_60_count = serializers.IntegerField(required=False, min_value=0)
    other_sex_group_count = serializers.IntegerField(required=False, min_value=0)
    unknown_sex_group_count = serializers.IntegerField(required=False, min_value=0)
    female_age_group_0_5_disabled_count = serializers.IntegerField(required=False, min_value=0)
    female_age_group_6_11_disabled_count = serializers.IntegerField(required=False, min_value=0)
    female_age_group_12_17_disabled_count = serializers.IntegerField(required=False, min_value=0)
    female_age_group_18_59_disabled_count = serializers.IntegerField(required=False, min_value=0)
    female_age_group_60_disabled_count = serializers.IntegerField(required=False, min_value=0)
    male_age_group_0_5_disabled_count = serializers.IntegerField(required=False, min_value=0)
    male_age_group_6_11_disabled_count = serializers.IntegerField(required=False, min_value=0)
    male_age_group_12_17_disabled_count = serializers.IntegerField(required=False, min_value=0)
    male_age_group_18_59_disabled_count = serializers.IntegerField(required=False, min_value=0)
    male_age_group_60_disabled_count = serializers.IntegerField(required=False, min_value=0)
    returnee = serializers.BooleanField(required=False, allow_null=True)
    fchild_hoh = serializers.BooleanField(required=False)
    child_hoh = serializers.BooleanField(required=False)
    start = serializers.DateTimeField(required=False)
    name_enumerator = serializers.CharField(required=False, max_length=250)
    org_enumerator = serializers.CharField(required=False)
    org_name_enumerator = serializers.CharField(required=False, max_length=250)
    village = serializers.CharField(required=False, max_length=250)
    registration_method = serializers.CharField(required=False, allow_blank=True)
    currency = serializers.CharField(required=False)
    unhcr_id = serializers.CharField(required=False, max_length=250)
    facility = serializers.CharField(required=False, allow_blank=True)
    facility_admin_area = serializers.CharField(required=False, allow_blank=True)
    flex_fields = serializers.JSONField(required=False)
    roles = serializers.ListField(child=HouseholdUpdateRolesSerializer(), required=False)

    @staticmethod
    def validate_roles(value: list[dict[str, str]]) -> list[dict[str, str]]:
        new_roles = [item["new_role"] for item in value]
        duplicates = {role for role in new_roles if new_roles.count(role) > 1 and role is not None}
        if duplicates:
            raise serializers.ValidationError(f"Duplicate roles are not allowed: {', '.join(duplicates)}")
        return value


class LatinNameField(serializers.CharField):
    """Collapses whitespace before ascii_name_validator runs, so the stored value is clean."""

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("validators", [ascii_name_validator])
        super().__init__(**kwargs)

    def to_internal_value(self, data: Any) -> str:
        return normalize_latin_name(super().to_internal_value(data))


def validate_phone_number(value: str) -> None:
    if not is_valid_phone_number(value):
        raise serializers.ValidationError(
            "Enter a valid phone number with the country code", code="invalid_phone_number"
        )


def validate_birth_date_not_in_future(value: date) -> None:
    # No local calendar date is later than tomorrow in UTC
    if value > timezone.now().date() + timedelta(days=1):
        raise serializers.ValidationError("Birth date cannot be in the future", code="birth_date_in_future")


class PhoneNumberField(serializers.CharField):
    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("validators", [validate_phone_number])
        super().__init__(**kwargs)


class AddIndividualDataSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=255)
    given_name = serializers.CharField(required=False, max_length=85)
    middle_name = serializers.CharField(required=False, max_length=85)
    family_name = serializers.CharField(required=False, max_length=85)
    full_name_latin = LatinNameField(required=False, max_length=500)
    given_name_latin = LatinNameField(required=False, max_length=150)
    middle_name_latin = LatinNameField(required=False, max_length=150)
    family_name_latin = LatinNameField(required=False, max_length=150)
    sex = serializers.CharField()
    birth_date = serializers.DateField(validators=[validate_birth_date_not_in_future])
    estimated_birth_date = serializers.BooleanField()
    marital_status = serializers.CharField(required=False)
    phone_no = PhoneNumberField(required=False)
    phone_no_alternative = PhoneNumberField(required=False)
    email = serializers.EmailField(required=False, max_length=255)
    relationship = serializers.CharField()
    disability = serializers.CharField(required=False)
    work_status = serializers.CharField(required=False)
    enrolled_in_nutrition_programme = serializers.BooleanField(required=False)
    pregnant = serializers.BooleanField(required=False)
    observed_disability = serializers.ListField(child=serializers.CharField(), required=False)
    seeing_disability = serializers.CharField(required=False)
    hearing_disability = serializers.CharField(required=False)
    physical_disability = serializers.CharField(required=False)
    memory_disability = serializers.CharField(required=False)
    selfcare_disability = serializers.CharField(required=False)
    comms_disability = serializers.CharField(required=False)
    who_answers_phone = serializers.CharField(required=False, max_length=150)
    who_answers_alt_phone = serializers.CharField(required=False, max_length=150)
    business_area = serializers.CharField(required=False)
    documents = IndividualDocumentSerializer(many=True, required=False)
    identities = IndividualIdentityGTSerializer(many=True, required=False)
    accounts = CreateAccountSerializer(many=True, required=False)
    preferred_language = serializers.CharField(required=False)
    flex_fields = serializers.JSONField(required=False)
    payment_delivery_phone_no = PhoneNumberField(required=False)
    photo = serializers.ImageField(required=False, allow_null=True)


class IndividualUpdateDataSerializer(serializers.Serializer):
    status = serializers.CharField(required=False)
    full_name = serializers.CharField(required=False, max_length=255)
    given_name = serializers.CharField(required=False, max_length=85)
    middle_name = serializers.CharField(required=False, max_length=85)
    family_name = serializers.CharField(required=False, max_length=85)
    full_name_latin = LatinNameField(required=False, max_length=500)
    given_name_latin = LatinNameField(required=False, max_length=150)
    middle_name_latin = LatinNameField(required=False, max_length=150)
    family_name_latin = LatinNameField(required=False, max_length=150)
    sex = serializers.CharField(required=False)
    birth_date = serializers.DateField(required=False, validators=[validate_birth_date_not_in_future])
    estimated_birth_date = serializers.BooleanField(required=False)
    marital_status = serializers.CharField(required=False, allow_null=True)
    phone_no = PhoneNumberField(required=False)
    phone_no_alternative = PhoneNumberField(required=False)
    email = serializers.EmailField(required=False, max_length=255)
    relationship = serializers.CharField(required=False)
    disability = serializers.CharField(required=False)
    work_status = serializers.CharField(required=False, allow_blank=True)
    enrolled_in_nutrition_programme = serializers.BooleanField(required=False)
    pregnant = serializers.BooleanField(required=False, allow_null=True)
    observed_disability = serializers.ListField(child=serializers.CharField(), required=False)
    seeing_disability = serializers.CharField(required=False, allow_blank=True)
    hearing_disability = serializers.CharField(required=False, allow_blank=True)
    physical_disability = serializers.CharField(required=False, allow_blank=True)
    memory_disability = serializers.CharField(required=False, allow_blank=True)
    selfcare_disability = serializers.CharField(required=False, allow_blank=True)
    comms_disability = serializers.CharField(required=False, allow_blank=True)
    who_answers_phone = serializers.CharField(required=False, max_length=150)
    who_answers_alt_phone = serializers.CharField(required=False, max_length=150)
    documents = IndividualDocumentSerializer(many=True, required=False)
    documents_to_remove = serializers.ListField(
        child=serializers.CharField(),
        required=False,
    )
    documents_to_edit = EditIndividualDocumentSerializer(many=True, required=False)
    identities = IndividualIdentityGTSerializer(many=True, required=False)
    identities_to_remove = serializers.ListField(
        child=serializers.CharField(),
        required=False,
    )
    identities_to_edit = EditIndividualIdentitySerializer(many=True, required=False)
    accounts = CreateAccountSerializer(many=True, required=False)
    accounts_to_edit = EditAccountSerializer(many=True, required=False)
    preferred_language = serializers.CharField(required=False)
    flex_fields = serializers.JSONField(required=False)
    payment_delivery_phone_no = PhoneNumberField(required=False)
    photo = serializers.ImageField(required=False, allow_null=True)
    ind_identification_key = serializers.CharField(required=False, allow_blank=True, max_length=255)
    # people fields
    consent = serializers.CharField(required=False, allow_null=True, help_text="People update")
    residence_status = serializers.CharField(required=False, allow_blank=True, help_text="People update")
    country_origin = serializers.CharField(required=False, help_text="People update")
    country = serializers.CharField(required=False, help_text="People update")
    address = serializers.CharField(required=False, max_length=1024, help_text="People update")
    zip_code = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=12, help_text="People update"
    )
    village = serializers.CharField(required=False, max_length=250, help_text="People update")
    currency = serializers.CharField(required=False, help_text="People update")
    unhcr_id = serializers.CharField(required=False, max_length=250, help_text="People update")
    name_enumerator = serializers.CharField(required=False, max_length=250, help_text="People update")
    org_enumerator = serializers.CharField(required=False, help_text="People update")
    org_name_enumerator = serializers.CharField(required=False, max_length=250, help_text="People update")
    registration_method = serializers.CharField(required=False, help_text="People update")
    admin1 = serializers.CharField(required=False, help_text="People update")
    admin2 = serializers.CharField(required=False, help_text="People update")
    admin3 = serializers.CharField(required=False, help_text="People update")
    admin4 = serializers.CharField(required=False, help_text="People update")
    consent_sign = serializers.ImageField(required=False, allow_null=True, help_text="People update")
    hh_identification_key = serializers.CharField(
        required=False, allow_blank=True, max_length=255, help_text="People update"
    )
    facility = serializers.CharField(required=False, allow_blank=True, help_text="People update")
    facility_admin_area = serializers.CharField(required=False, allow_blank=True, help_text="People update")


class PositiveFeedbackTicketExtras(serializers.Serializer):
    household = ScopedRelatedField(required=False, queryset=Household.objects.all())
    individual = ScopedRelatedField(required=False, queryset=Individual.objects.all())


class NegativeFeedbackTicketExtras(serializers.Serializer):
    household = ScopedRelatedField(required=False, queryset=Household.objects.all())
    individual = ScopedRelatedField(required=False, queryset=Individual.objects.all())


class GrievanceComplaintTicketExtras(serializers.Serializer):
    household = ScopedRelatedField(required=False, queryset=Household.objects.all(), allow_null=True)
    individual = ScopedRelatedField(required=False, queryset=Individual.objects.all(), allow_null=True)
    payment_record = serializers.ListField(
        required=False,
        child=ScopedRelatedField(queryset=Payment.objects.all()),
    )


class ReferralTicketExtras(serializers.Serializer):
    household = ScopedRelatedField(required=False, queryset=Household.objects.all())
    individual = ScopedRelatedField(required=False, queryset=Individual.objects.all())


class SensitiveGrievanceTicketExtras(serializers.Serializer):
    household = ScopedRelatedField(required=False, queryset=Household.objects.all())
    individual = ScopedRelatedField(required=False, queryset=Individual.objects.all())
    payment_record = serializers.ListField(
        child=ScopedRelatedField(queryset=Payment.objects.all()),
        required=False,
    )


class AddIndividualIssueTypeExtras(serializers.Serializer):
    household = ScopedRelatedField(queryset=Household.objects.all())
    individual_data = AddIndividualDataSerializer()


class UpdateAddIndividualIssueTypeExtras(serializers.Serializer):
    individual_data = AddIndividualDataSerializer()


class HouseholdDeleteIssueTypeExtras(serializers.Serializer):
    household = ScopedRelatedField(queryset=Household.objects.all())


class IndividualDeleteIssueTypeExtras(serializers.Serializer):
    individual = ScopedRelatedField(queryset=Individual.objects.all())


class HouseholdDataUpdateIssueTypeExtras(serializers.Serializer):
    household = ScopedRelatedField(queryset=Household.objects.all())
    household_data = HouseholdUpdateDataSerializer()


class UpdateHouseholdDataUpdateIssueTypeExtras(serializers.Serializer):
    household_data = HouseholdUpdateDataSerializer()


class IndividualDataUpdateIssueTypeExtras(serializers.Serializer):
    individual = ScopedRelatedField(required=False, queryset=Individual.objects.all())
    individual_data = IndividualUpdateDataSerializer()


class UpdateIndividualDataUpdateIssueTypeExtras(serializers.Serializer):
    individual_data = IndividualUpdateDataSerializer()


class IssueTypeExtrasSerializer(serializers.Serializer):
    household_data_update_issue_type_extras = HouseholdDataUpdateIssueTypeExtras(required=False)
    individual_data_update_issue_type_extras = IndividualDataUpdateIssueTypeExtras(required=False)
    individual_delete_issue_type_extras = IndividualDeleteIssueTypeExtras(required=False)
    household_delete_issue_type_extras = HouseholdDeleteIssueTypeExtras(required=False)
    add_individual_issue_type_extras = AddIndividualIssueTypeExtras(required=False)


class CategoryExtrasSerializer(serializers.Serializer):
    sensitive_grievance_ticket_extras = SensitiveGrievanceTicketExtras(required=False)
    grievance_complaint_ticket_extras = GrievanceComplaintTicketExtras(required=False)
    positive_feedback_ticket_extras = PositiveFeedbackTicketExtras(required=False)
    negative_feedback_ticket_extras = NegativeFeedbackTicketExtras(required=False)
    referral_ticket_extras = ReferralTicketExtras(required=False)


class CreateGrievanceTicketExtrasSerializer(serializers.Serializer):
    category = CategoryExtrasSerializer(required=False)
    issue_type = IssueTypeExtrasSerializer(required=False)


class GrievanceDocumentCreateSerializer(serializers.Serializer):
    name = serializers.CharField()
    file = serializers.FileField(use_url=False)


class TicketPaymentVerificationDetailsExtras(serializers.Serializer):
    new_received_amount = serializers.FloatField()
    new_status = serializers.CharField()


class CreateGrievanceTicketSerializer(serializers.Serializer):
    description = serializers.CharField()
    assigned_to = serializers.PrimaryKeyRelatedField(required=False, queryset=User.objects.all())
    category = serializers.IntegerField()
    issue_type = serializers.IntegerField(required=False)
    submission_channel = serializers.ChoiceField(
        choices=SUBMISSION_CHANNEL_MANUAL_CHOICES, required=False, allow_null=True
    )
    admin = serializers.PrimaryKeyRelatedField(required=False, allow_null=True, queryset=Area.objects.all())
    area = serializers.CharField(required=False, allow_blank=True)
    language = serializers.CharField(required=False, allow_blank=True)
    consent = serializers.BooleanField()
    linked_tickets = serializers.ListField(
        child=ScopedRelatedField(queryset=GrievanceTicket.objects.all()),
        required=False,
        allow_empty=True,
    )
    extras = CreateGrievanceTicketExtrasSerializer(allow_null=True, required=False)
    priority = serializers.IntegerField(required=False)
    urgency = serializers.IntegerField(required=False)
    partner = serializers.PrimaryKeyRelatedField(queryset=Partner.objects.all(), required=False, allow_null=True)
    program = ScopedRelatedField(queryset=Program.objects.all(), required=False, allow_null=True)
    comments = serializers.CharField(required=False, allow_null=True)
    linked_feedback_id = ScopedRelatedField(queryset=Feedback.objects.all(), required=False, allow_null=True)
    documentation = GrievanceDocumentCreateSerializer(many=True, required=False, allow_null=True)


class UpdateGrievanceTicketExtrasSerializer(serializers.Serializer):
    household_data_update_issue_type_extras = UpdateHouseholdDataUpdateIssueTypeExtras(required=False, allow_null=True)
    individual_data_update_issue_type_extras = UpdateIndividualDataUpdateIssueTypeExtras(
        required=False, allow_null=True
    )
    add_individual_issue_type_extras = UpdateAddIndividualIssueTypeExtras(required=False, allow_null=True)
    category = CategoryExtrasSerializer(required=False, allow_null=True)
    ticket_payment_verification_details_extras = TicketPaymentVerificationDetailsExtras(required=False, allow_null=True)


class CreateGrievanceDocumentSerializer(serializers.Serializer):
    name = serializers.CharField()
    file = serializers.FileField(
        use_url=False,
    )


class UpdateGrievanceDocumentSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    file = serializers.FileField(
        use_url=False,
    )


class UpdateGrievanceTicketSerializer(serializers.Serializer):
    version = serializers.IntegerField(required=False)
    assigned_to = serializers.PrimaryKeyRelatedField(allow_null=True, queryset=User.objects.all())
    admin = serializers.PrimaryKeyRelatedField(required=False, allow_null=True, queryset=Area.objects.all())
    area = serializers.CharField(required=False, allow_blank=True)
    language = serializers.CharField(allow_blank=True)
    linked_tickets = serializers.ListField(
        child=ScopedRelatedField(queryset=GrievanceTicket.objects.all()),
        required=False,
        allow_empty=True,
    )
    household = ScopedRelatedField(queryset=Household.objects.all(), required=False)
    individual = ScopedRelatedField(queryset=Individual.objects.all(), required=False)
    payment_record = ScopedRelatedField(queryset=Payment.objects.all(), required=False)
    extras = UpdateGrievanceTicketExtrasSerializer(required=False)
    priority = serializers.IntegerField()
    urgency = serializers.IntegerField()
    # All choices (incl. HOPE) accepted here because the FE echoes a system ticket's existing HOPE
    # value back; validate_submission_channel rejects HOPE on anything that is not system-generated.
    submission_channel = serializers.ChoiceField(choices=SUBMISSION_CHANNEL_CHOICES, required=False, allow_null=True)
    partner = serializers.PrimaryKeyRelatedField(queryset=Partner.objects.all(), required=False, allow_null=True)
    program = ScopedRelatedField(queryset=Program.objects.all(), required=False, allow_null=True)
    comments = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    documentation = CreateGrievanceDocumentSerializer(many=True, required=False, allow_null=True)
    documentation_to_update = UpdateGrievanceDocumentSerializer(many=True, required=False, allow_null=True)
    documentation_to_delete = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        allow_empty=True,
    )

    def validate_submission_channel(self, value: int | None) -> int | None:
        if value == SUBMISSION_CHANNEL_HOPE and not self.instance.is_system_generated:
            raise serializers.ValidationError("HOPE Generated is set by the system and cannot be selected.")
        return value


class GrievanceStatusChangeSerializer(serializers.Serializer):
    status = serializers.IntegerField()
    version = serializers.IntegerField(required=False)


class GrievanceCloseAsUniqueSerializer(serializers.Serializer):
    version = serializers.IntegerField(required=False)


class GrievanceCreateNoteSerializer(serializers.Serializer):
    description = serializers.CharField()
    version = serializers.IntegerField(required=False)


class GrievanceIndividualDataChangeApproveSerializer(serializers.Serializer):
    individual_approve_data = serializers.JSONField(required=False)
    approved_documents_to_create = serializers.ListField(child=serializers.IntegerField(), required=False)
    approved_documents_to_edit = serializers.ListField(child=serializers.IntegerField(), required=False)
    approved_documents_to_remove = serializers.ListField(child=serializers.IntegerField(), required=False)
    approved_identities_to_create = serializers.ListField(child=serializers.IntegerField(), required=False)
    approved_identities_to_edit = serializers.ListField(child=serializers.IntegerField(), required=False)
    approved_identities_to_remove = serializers.ListField(child=serializers.IntegerField(), required=False)
    approved_accounts_to_create = serializers.ListField(child=serializers.IntegerField(), required=False)
    approved_accounts_to_edit = serializers.ListField(child=serializers.IntegerField(), required=False)
    flex_fields_approve_data = serializers.DictField(child=serializers.BooleanField(), required=False)
    version = serializers.IntegerField(required=False)


class GrievanceHouseholdDataChangeApproveSerializer(serializers.Serializer):
    household_approve_data = serializers.JSONField(required=False)
    flex_fields_approve_data = serializers.DictField(child=serializers.BooleanField(), required=False)
    version = serializers.IntegerField(required=False)


class GrievanceUpdateApproveStatusSerializer(serializers.Serializer):
    approve_status = serializers.BooleanField()
    version = serializers.IntegerField(required=False)


class GrievanceDeleteHouseholdApproveStatusSerializer(serializers.Serializer):
    approve_status = serializers.BooleanField()
    reason_hh_id = serializers.CharField(required=False, allow_blank=True)
    version = serializers.IntegerField(required=False)


class GrievanceNeedsAdjudicationApproveSerializer(serializers.Serializer):
    selected_individual_id = ScopedRelatedField(queryset=Individual.objects.all(), required=False, allow_null=True)
    duplicate_individual_ids = serializers.ListField(
        child=ScopedRelatedField(queryset=Individual.objects.all()),
        required=False,
    )
    distinct_individual_ids = serializers.ListField(
        child=ScopedRelatedField(queryset=Individual.objects.all()),
        required=False,
    )
    clear_individual_ids = serializers.ListField(
        child=ScopedRelatedField(queryset=Individual.objects.all()),
        required=False,
    )
    version = serializers.IntegerField(required=False)


class GrievanceReassignRoleSerializer(serializers.Serializer):
    household_id = ScopedRelatedField(
        queryset=Household.objects.all(),
    )
    household_version = serializers.IntegerField(required=False)
    individual_id = ScopedRelatedField(
        queryset=Individual.objects.all(),
    )
    individual_version = serializers.IntegerField(required=False)
    new_individual_id = ScopedRelatedField(queryset=Individual.objects.all(), required=False)
    role = serializers.CharField()
    version = serializers.IntegerField(required=False)


class BulkUpdateGrievanceTicketsAssigneesSerializer(serializers.Serializer):
    grievance_ticket_ids = serializers.ListField(
        child=serializers.UUIDField(),
    )
    assigned_to = serializers.UUIDField()


class BulkUpdateGrievanceTicketsPrioritySerializer(serializers.Serializer):
    grievance_ticket_ids = serializers.ListField(
        child=serializers.UUIDField(),
    )
    priority = serializers.IntegerField()


class BulkUpdateGrievanceTicketsUrgencySerializer(serializers.Serializer):
    grievance_ticket_ids = serializers.ListField(
        child=serializers.UUIDField(),
    )
    urgency = serializers.IntegerField()


class BulkGrievanceTicketsAddNoteSerializer(serializers.Serializer):
    grievance_ticket_ids = serializers.ListField(
        child=serializers.UUIDField(),
    )
    note = serializers.CharField()


class BulkCloseGrievanceTicketsSerializer(serializers.Serializer):
    grievance_ticket_ids = serializers.ListField(
        child=serializers.UUIDField(),
    )


class NeedsAdjudicationRoleReassignEntrySerializer(serializers.Serializer):
    role = serializers.CharField()
    household = serializers.CharField()
    individual = serializers.CharField()
    new_individual = serializers.CharField()


class NeedsAdjudicationResolutionSerializer(serializers.Serializer):
    ticket_id = serializers.UUIDField()
    duplicate_individual_ids = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)
    distinct_individual_ids = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)
    role_reassign_data = serializers.DictField(
        child=NeedsAdjudicationRoleReassignEntrySerializer(), required=False, default=dict
    )

    def validate(self, attrs: dict) -> dict:
        if not attrs["duplicate_individual_ids"] and not attrs["distinct_individual_ids"]:
            raise serializers.ValidationError("At least one individual must be marked as duplicate or distinct.")
        overlap = set(attrs["duplicate_individual_ids"]) & set(attrs["distinct_individual_ids"])
        if overlap:
            raise serializers.ValidationError("An individual cannot be both duplicate and distinct.")
        return attrs


class BulkNeedsAdjudicationResultSerializer(serializers.Serializer):
    """What the batch did: the tickets it resolved, and the ones it skipped as already closed."""

    resolved = GrievanceTicketSimpleSerializer(many=True)
    skipped_closed = GrievanceTicketSimpleSerializer(many=True)


MAX_NEEDS_ADJUDICATION_BATCH = 50


class BulkNeedsAdjudicationSerializer(serializers.Serializer):
    tickets = NeedsAdjudicationResolutionSerializer(many=True, allow_empty=False)

    def validate_tickets(self, value: list[dict]) -> list[dict]:
        if len(value) > MAX_NEEDS_ADJUDICATION_BATCH:
            raise serializers.ValidationError(
                f"At most {MAX_NEEDS_ADJUDICATION_BATCH} tickets can be finalized at once, got {len(value)}."
            )
        ticket_ids = [resolution["ticket_id"] for resolution in value]
        if len(set(ticket_ids)) != len(ticket_ids):
            raise serializers.ValidationError("Each ticket can only be resolved once per request.")
        # an individual can sit on several tickets
        duplicates = {individual_id for resolution in value for individual_id in resolution["duplicate_individual_ids"]}
        distinct = {individual_id for resolution in value for individual_id in resolution["distinct_individual_ids"]}
        if duplicates & distinct:
            raise serializers.ValidationError(
                "An individual cannot be marked duplicate on one ticket and distinct on another."
            )
        return value


class MyTasksVisitSerializer(serializers.Serializer):
    # the programme code when My Tasks is opened inside a programme: the dots then cover that programme only
    program = serializers.CharField(required=False, allow_blank=False)


class MyTasksTabSerializer(MyTasksVisitSerializer):
    tab = serializers.ChoiceField(choices=MY_TASKS_TABS)


class MyTasksUnreadTabsSerializer(serializers.Serializer):
    # presets of the tabs holding a ticket the user has not opened since somebody else changed it
    unread_tabs = serializers.ListField(child=serializers.CharField())
