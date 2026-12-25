"""Updatable field registries derived from Django model metadata with explicit allowlists."""

from typing import Any

from django.db import models
from multiselectfield import MultiSelectField
from phonenumber_field.modelfields import PhoneNumberField

from hope.apps.universal_update_script.universal_individual_update_service.validator_and_handlers import (
    handle_admin_field,
    handle_boolean_field,
    handle_choices_field,
    handle_country_field,
    handle_currency_field,
    handle_date_field,
    handle_datetime_field,
    handle_facility_field,
    handle_flex_field,
    handle_integer_field,
    handle_latin_name_field,
    handle_multiselect_field,
    validate_admin,
    validate_birth_date,
    validate_boolean,
    validate_choices,
    validate_country,
    validate_currency,
    validate_date,
    validate_email,
    validate_facility,
    validate_flex_field,
    validate_integer,
    validate_latin_name,
    validate_max_length,
    validate_multiselect_choices,
    validate_phone_number,
    validate_positive_integer,
)
from hope.models import (
    AccountType,
    Area,
    Country,
    Currency,
    DocumentType,
    Facility,
    FlexibleAttribute,
    Household,
    Individual,
)
from hope.models.individual import LATIN_NAME_FIELDS

FieldSpec = tuple[str, Any, Any]

UPDATABLE_INDIVIDUAL_FIELDS: tuple[str, ...] = (
    "full_name",
    "given_name",
    "middle_name",
    "family_name",
    "full_name_latin",
    "given_name_latin",
    "middle_name_latin",
    "family_name_latin",
    "sex",
    "birth_date",
    "estimated_birth_date",
    "marital_status",
    "phone_no",
    "phone_no_alternative",
    "email",
    "payment_delivery_phone_no",
    "relationship",
    "work_status",
    "first_registration_date",
    "last_registration_date",
    "enrolled_in_nutrition_programme",
    "pregnant",
    "disability",
    "observed_disability",
    "seeing_disability",
    "hearing_disability",
    "physical_disability",
    "memory_disability",
    "selfcare_disability",
    "comms_disability",
    "who_answers_phone",
    "who_answers_alt_phone",
    "fchild_hoh",
    "child_hoh",
    "preferred_language",
    "age_at_registration",
)

UPDATABLE_HOUSEHOLD_FIELDS: tuple[str, ...] = (
    "consent",
    "residence_status",
    "country_origin",
    "address",
    "zip_code",
    "admin1",
    "admin2",
    "admin3",
    "admin4",
    "facility",
    "size",
    "female_age_group_0_5_count",
    "female_age_group_6_11_count",
    "female_age_group_12_17_count",
    "female_age_group_18_59_count",
    "female_age_group_60_count",
    "pregnant_count",
    "male_age_group_0_5_count",
    "male_age_group_6_11_count",
    "male_age_group_12_17_count",
    "male_age_group_18_59_count",
    "male_age_group_60_count",
    "female_age_group_0_5_disabled_count",
    "female_age_group_6_11_disabled_count",
    "female_age_group_12_17_disabled_count",
    "female_age_group_18_59_disabled_count",
    "female_age_group_60_disabled_count",
    "male_age_group_0_5_disabled_count",
    "male_age_group_6_11_disabled_count",
    "male_age_group_12_17_disabled_count",
    "male_age_group_18_59_disabled_count",
    "male_age_group_60_disabled_count",
    "children_count",
    "male_children_count",
    "female_children_count",
    "children_disabled_count",
    "male_children_disabled_count",
    "female_children_disabled_count",
    "returnee",
    "first_registration_date",
    "last_registration_date",
    "fchild_hoh",
    "child_hoh",
    "village",
    "registration_method",
    "currency",
    "unhcr_id",
)

_FK_FIELD_HANDLERS: dict[type[models.Model], tuple[Any, Any]] = {
    Country: (validate_country, handle_country_field),
    Area: (validate_admin, handle_admin_field),
    Facility: (validate_facility, handle_facility_field),
    Currency: (validate_currency, handle_currency_field),
}

_FIELD_OVERRIDES: dict[tuple[type[models.Model], str], tuple[Any, Any]] = {
    **{(Individual, name): (validate_latin_name, handle_latin_name_field) for name in LATIN_NAME_FIELDS},
    (Individual, "birth_date"): (validate_birth_date, handle_date_field),
    (Individual, "email"): (validate_email, None),
    (Household, "size"): (validate_positive_integer, handle_integer_field),
}


_FIELD_TYPE_SPECS: tuple[tuple[type[Any], tuple[Any, Any]], ...] = (
    (models.BooleanField, (validate_boolean, handle_boolean_field)),
    (models.DateTimeField, (validate_date, handle_datetime_field)),
    (models.DateField, (validate_date, handle_date_field)),
    (models.IntegerField, (validate_integer, handle_integer_field)),
    (PhoneNumberField, (validate_phone_number, None)),
    (models.CharField, (validate_max_length, None)),
)


def _resolve_field_spec(model_class: type[models.Model], field_name: str) -> tuple[Any, Any]:
    if (override := _FIELD_OVERRIDES.get((model_class, field_name))) is not None:
        return override

    model_field = model_class._meta.get_field(field_name)
    if isinstance(model_field, models.ForeignKey):
        return _FK_FIELD_HANDLERS[model_field.related_model]
    if isinstance(model_field, MultiSelectField):
        return (validate_multiselect_choices, handle_multiselect_field)
    if getattr(model_field, "choices", None):
        return (validate_choices, handle_choices_field)
    for field_cls, spec in _FIELD_TYPE_SPECS:
        if isinstance(model_field, field_cls):
            return spec
    return (None, None)


def _build_field_registry(
    model_class: type[models.Model],
    field_names: tuple[str, ...],
) -> dict[str, FieldSpec]:
    return {name: (name, *_resolve_field_spec(model_class, name)) for name in field_names}


individual_fields: dict[str, FieldSpec] = _build_field_registry(Individual, UPDATABLE_INDIVIDUAL_FIELDS)
_SHARED_FIELD_NAMES = set(UPDATABLE_INDIVIDUAL_FIELDS) & set(UPDATABLE_HOUSEHOLD_FIELDS)
household_fields: dict[str, FieldSpec] = {
    (f"hh__{name}" if name in _SHARED_FIELD_NAMES else name): spec
    for name, spec in _build_field_registry(Household, UPDATABLE_HOUSEHOLD_FIELDS).items()
}


def get_individual_flex_fields() -> dict[Any, Any]:
    flex_fields_dict = {}
    for flexible_attribute in (
        FlexibleAttribute.objects.filter(associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL)
        .select_related("pdu_data")
        .prefetch_related("choices")
    ):
        flex_fields_dict[f"flex_ind__{flexible_attribute.name}"] = (
            flexible_attribute.name,
            validate_flex_field,
            handle_flex_field,
        )
    return flex_fields_dict


def get_household_flex_fields() -> dict[Any, Any]:
    flex_fields_dict = {}
    for flexible_attribute in (
        FlexibleAttribute.objects.filter(associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD)
        .select_related("pdu_data")
        .prefetch_related("choices")
    ):
        flex_fields_dict[f"flex_hh__{flexible_attribute.name}"] = (
            flexible_attribute.name,
            validate_flex_field,
            handle_flex_field,
        )
    return flex_fields_dict


def get_document_fields() -> list[Any]:
    return [(f"{x}_no_i_c", f"{x}_country_i_c") for x in DocumentType.objects.values_list("key", flat=True)]


def get_account_fields() -> dict[Any, Any]:
    deliver_mechanism_data_fields = {}
    for account_type_instance in AccountType.objects.all():
        account_type = account_type_instance.key
        wallet_fields: set[tuple[str, str | None]] = set()
        wallet_fields.add((f"account__{account_type}__*", None))
        wallet_fields.add((f"account__{account_type}__number", "number"))
        wallet_fields.add(
            (
                f"account__{account_type}__financial_institution_pk",
                "financial_institution",
            )
        )
        if len(wallet_fields) > 0:
            deliver_mechanism_data_fields[account_type] = tuple(wallet_fields)
    return deliver_mechanism_data_fields
