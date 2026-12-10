from unittest.mock import patch

import pytest

from extras.test_utils.factories import CurrencyFactory
from hope.apps.core.field_attributes.core_fields_attributes import (
    FieldFactory,
    get_core_fields_attributes,
)
from hope.apps.core.field_attributes.fields_types import TYPE_STRING, Scope


@pytest.mark.parametrize("field_name", ["photo", "facility", "facility_admin_area"])
def test_people_data_change_offers_selected_rdi_core_fields(field_name: str) -> None:
    field = next(field for field in get_core_fields_attributes() if field["name"] == field_name)

    assert Scope.XLSX_PEOPLE in field["scope"]
    assert Scope.PEOPLE_UPDATE in field["scope"]


def test_all_core_fields_have_lookup_attribute():
    fields = get_core_fields_attributes()

    missing_lookups = [field.get("name") for field in fields if not field.get("lookup")]

    assert not missing_lookups, f"Fields without lookup: {missing_lookups}"


@patch(
    "hope.apps.core.field_attributes.core_fields_attributes.get_core_fields_attributes",
    lambda: [
        {
            "id": "b1f90314-b8b8-4bcb-9265-9d48d1fce5a4",
            "type": TYPE_STRING,
            "name": "given_name",
            "lookup": "given_name",
            "required": False,
            "label": {"English(EN)": "Given name"},
            "hint": "",
            "choices": [],
            "associated_with": "individual",
            "xlsx_field": "given_name_i_c",
            "scope": [
                Scope.GLOBAL,
                Scope.TARGETING,
                Scope.KOBO_IMPORT,
                Scope.INDIVIDUAL_UPDATE,
                Scope.XLSX_PEOPLE,
            ],
        },
        {
            "id": "b1f90314-b8b8-4bcb-9265-9d48d1fce524",
            "type": TYPE_STRING,
            "name": "given_name1",
            "lookup": "given_name1",
            "required": False,
            "label": {"English(EN)": "Given name1"},
            "hint": "",
            "choices": [],
            "associated_with": "individual",
            "xlsx_field": "given_name1_i_c",
            "scope": [
                Scope.GLOBAL,
                Scope.TARGETING,
                Scope.KOBO_IMPORT,
                Scope.INDIVIDUAL_UPDATE,
            ],
        },
        {
            "id": "36ab3421-6e7a-40d1-b816-ea5cbdcc0b6a",
            "type": TYPE_STRING,
            "name": "full_name",
            "lookup": "full_name",
            "required": True,
            "label": {"English(EN)": "Full name"},
            "hint": "",
            "choices": [],
            "associated_with": "individual",
            "xlsx_field": "full_name_i_c",
            "scope": [Scope.GLOBAL, Scope.XLSX_PEOPLE],
        },
    ],
)
def test_field_factory_filters_by_xlsx_people_scope():
    scopes = [Scope.GLOBAL, Scope.XLSX_PEOPLE]

    result = FieldFactory.from_only_scopes(scopes)

    assert len(result) == 2


@patch(
    "hope.apps.core.field_attributes.core_fields_attributes.get_core_fields_attributes",
    lambda: [
        {
            "id": "b1f90314-b8b8-4bcb-9265-9d48d1fce5a4",
            "type": TYPE_STRING,
            "name": "given_name",
            "lookup": "given_name",
            "required": False,
            "label": {"English(EN)": "Given name"},
            "hint": "",
            "choices": [],
            "associated_with": "individual",
            "xlsx_field": "given_name_i_c",
            "scope": [
                Scope.GLOBAL,
                Scope.TARGETING,
                Scope.KOBO_IMPORT,
                Scope.INDIVIDUAL_UPDATE,
                Scope.XLSX_PEOPLE,
            ],
        }
    ],
)
def test_field_factory_modifies_xlsx_field_for_xlsx_people_scope():
    scopes = [Scope.GLOBAL, Scope.XLSX_PEOPLE]

    result = FieldFactory.from_only_scopes(scopes)

    assert result[0]["xlsx_field"] == "pp_given_name_i_c"


def test_field_factory_returns_all_core_fields_choices():
    choices = FieldFactory.get_all_core_fields_choices()

    assert choices[0] == ("age", "Age (calculated)")


@pytest.mark.django_db
def test_currency_field_attribute_has_deferred_choices(django_assert_num_queries):
    """The currency field attribute uses _choices lambda, not static choices."""
    with django_assert_num_queries(0):
        fields = get_core_fields_attributes()
        currency_field = next(f for f in fields if f["name"] == "currency")

    assert currency_field["choices"] == []
    assert "_choices" in currency_field
    assert callable(currency_field["_choices"])


@pytest.mark.django_db
def test_currency_field_attribute_choices_returns_db_currencies(django_assert_num_queries):
    from hope.models.currency import Currency

    Currency.objects.all().delete()
    CurrencyFactory(code="PLN", name="Polish Zloty")
    CurrencyFactory(code="USD", name="United States Dollar")

    fields = get_core_fields_attributes()
    currency_field = next(f for f in fields if f["name"] == "currency")
    with django_assert_num_queries(1):
        choices = currency_field["_choices"]()

    assert len(choices) == 2
    assert choices[0] == {"label": {"English(EN)": "Polish Zloty"}, "value": "PLN"}
    assert choices[1] == {"label": {"English(EN)": "United States Dollar"}, "value": "USD"}


@pytest.mark.parametrize("level", [1, 2, 3, 4])
@pytest.mark.parametrize(
    ("change_scope", "rdi_scope", "subject"),
    [
        (Scope.HOUSEHOLD_UPDATE, Scope.GLOBAL, "Household"),
        (Scope.PEOPLE_UPDATE, Scope.XLSX_PEOPLE, "Social Worker"),
    ],
)
def test_admin_level_labels_match_rdi(change_scope: Scope, rdi_scope: Scope, subject: str, level: int) -> None:
    field_name = f"admin{level}"
    expected_label = f"{subject} resides in which Admin {level}?"
    data_change_fields = FieldFactory.from_scope(change_scope).to_dict_by("name")
    rdi_fields = FieldFactory.from_scope(rdi_scope).to_dict_by("name")

    assert data_change_fields[field_name]["label"]["English(EN)"] == expected_label
    assert rdi_fields[field_name]["label"]["English(EN)"] == expected_label


@pytest.mark.parametrize("change_scope", [Scope.HOUSEHOLD_UPDATE, Scope.PEOPLE_UPDATE])
def test_zip_code_data_change_label_matches_rdi(change_scope: Scope) -> None:
    rdi_field = next(field for field in FieldFactory.from_scope(Scope.XLSX_PEOPLE) if field["name"] == "zip_code")
    change_field = next(field for field in FieldFactory.from_scope(change_scope) if field["name"] == "zip_code")

    assert change_field["associated_with"] == "Household"
    assert change_field["label"]["English(EN)"] == rdi_field["label"]["English(EN)"] == "Zip code"
