import pytest

from hope.apps.universal_update_script.universal_individual_update_service.validation_primitives import (
    canonical_multiselect_choices,
    canonical_single_choice,
    choice_is_valid,
    is_valid_geolocation,
    multiselect_choices_are_valid,
    normalize_excel_value,
    parse_boolean,
    split_multiselect_values,
    validate_document_number_regexes,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("12.345, -67.89", True),
        (" -1.5,2.5 ", True),
        ("not-a-geopoint", False),
        ("12, 34", False),
        (123, False),
    ],
)
def test_is_valid_geolocation(value: object, expected: bool) -> None:
    assert is_valid_geolocation(value) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("a, b, c", ["a", "b", "c"]),
        ("a; b; c", ["a", "b", "c"]),
        ("a b  c", ["a", "b", "c"]),
        (" a, ; b ", ["a", "b"]),
        ([" a ", "", "b"], ["a", "b"]),
        (("x", " y "), ["x", "y"]),
    ],
)
def test_split_multiselect_values(value: object, expected: list[str]) -> None:
    assert split_multiselect_values(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (True, True),
        (False, False),
        ("TRUE", True),
        ("true", True),
        (" True ", True),
        ("1", True),
        ("FALSE", False),
        ("false", False),
        ("0", False),
        ("yes", None),
        ("2", None),
        (1, True),
        (0, False),
        (None, None),
    ],
)
def test_parse_boolean(value: object, expected: bool | None) -> None:
    assert parse_boolean(value) is expected


def test_validate_document_number_regexes() -> None:
    assert validate_document_number_regexes("AB-1234", [r"^[A-Z]{2}-\d{4}$"]) is True
    assert validate_document_number_regexes("AB-1234", [r"^[A-Z]{2}-", r".*\d{4}$"]) is True
    assert validate_document_number_regexes("1234", [r"^[A-Z]{2}-\d{4}$"]) is False
    assert validate_document_number_regexes("anything", []) is True


def test_normalize_excel_value() -> None:
    assert normalize_excel_value(1.0) == 1
    assert normalize_excel_value(1.5) == 1.5
    assert normalize_excel_value("1") == "1"
    assert normalize_excel_value(True) is True


def test_choice_validation_and_canonicalization() -> None:
    assert choice_is_valid(" MALE ", ["MALE", "FEMALE"]) is True
    assert choice_is_valid("invalid", ["MALE", "FEMALE"]) is False
    assert multiselect_choices_are_valid("seeing; HEARING", ["SEEING", "HEARING"]) is True
    assert multiselect_choices_are_valid(",", ["SEEING", "HEARING"]) is False
    assert canonical_single_choice(" MALE ", ["MALE"]) == "MALE"
    assert canonical_single_choice(" unknown ", ["MALE"]) == " unknown "
    assert canonical_single_choice(None, ["MALE"]) is None
    assert canonical_multiselect_choices("seeing; HEARING", ["SEEING", "HEARING"]) == ["SEEING", "HEARING"]
    assert canonical_multiselect_choices("unknown", ["SEEING"]) == ["unknown"]
    assert canonical_multiselect_choices(",", ["SEEING"]) == []
    assert canonical_multiselect_choices(None, ["SEEING"]) is None
