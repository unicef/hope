from datetime import date
from typing import Any, Callable

import openpyxl
import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    CountryFactory,
    DocumentFactory,
    DocumentTypeFactory,
    FlexibleAttributeFactory,
    HouseholdFactory,
    IndividualFactory,
    IndividualRoleInHouseholdFactory,
    ProgramFactory,
    UserFactory,
)
from hope.apps.grievance.models import GrievanceTicket
from hope.models import (
    BusinessArea,
    Country,
    Document,
    DocumentType,
    FlexibleAttribute,
    Household,
    Individual,
    Program,
    User,
)
from hope.one_time_scripts.bulk_add_individuals import bulk_add_individuals, rollback_individuals

pytestmark = [
    pytest.mark.usefixtures("mock_elasticsearch"),
    pytest.mark.django_db,
]

DEFAULT_HEADER = ("programme_name", "unicef_id", "full_name_i_c", "gender_i_c", "birth_date_i_c", "relationship_i_c")
EGYPT_HEADER = (
    "hh_unicef_id",
    "unicef_id",
    "national_id_no_i_c",
    "national_id_issuer_i_c",
    "full_name_i_c",
    "gender_i_c",
    "birth_date_i_c",
)
EGYPT_OPTIONS: dict[str, Any] = {
    "program_name": "MCCT",
    "column_aliases": {"hh_unicef_id": "unicef_id", "unicef_id": "individual_unicef_id"},
    "defaults": {"relationship": "SON_DAUGHTER"},
    "member_relationships": ("HEAD", "WIFE_HUSBAND"),
}


@pytest.fixture
def business_area() -> BusinessArea:
    return BusinessAreaFactory(slug="myanmar", name="Myanmar")


@pytest.fixture
def program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area, name="MCCT")


@pytest.fixture
def household(program: Program) -> Household:
    return HouseholdFactory(program=program, business_area=program.business_area, size=1, create_role=False)


@pytest.fixture
def other_household(program: Program) -> Household:
    return HouseholdFactory(program=program, business_area=program.business_area, size=1, create_role=False)


@pytest.fixture
def removed_household(program: Program) -> Household:
    return HouseholdFactory(
        program=program, business_area=program.business_area, size=1, create_role=False, is_removed=True
    )


@pytest.fixture
def pending_household(program: Program) -> Household:
    return HouseholdFactory(
        program=program, business_area=program.business_area, size=1, create_role=False, rdi_merge_status="PENDING"
    )


@pytest.fixture
def mother(household: Household) -> Individual:
    return IndividualFactory(household=household)


@pytest.fixture
def head(household: Household) -> Individual:
    return IndividualFactory(household=household, relationship="HEAD")


@pytest.fixture
def spouse(household: Household) -> Individual:
    return IndividualFactory(household=household, relationship="WIFE_HUSBAND")


@pytest.fixture
def sibling(household: Household) -> Individual:
    return IndividualFactory(household=household, relationship="BROTHER_SISTER")


@pytest.fixture
def egypt() -> Country:
    return CountryFactory(name="Egypt", short_name="Egypt", iso_code2="EG", iso_code3="EGY")


@pytest.fixture
def national_id_type() -> DocumentType:
    return DocumentTypeFactory(key="national_id", label="National ID")


@pytest.fixture
def existing_national_id(household: Household, egypt: Country, national_id_type: DocumentType) -> Document:
    return DocumentFactory(
        individual=household.head_of_household,
        type=national_id_type,
        country=egypt,
        document_number="P1234567",
        status=Document.STATUS_VALID,
    )


@pytest.fixture
def user() -> User:
    return UserFactory(email="loader@unicef.org")


@pytest.fixture
def mother_name_flex_field() -> FlexibleAttribute:
    return FlexibleAttributeFactory(
        name="ind_mother_full_name_i_f",
        type=FlexibleAttribute.STRING,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
    )


@pytest.fixture
def birth_weight_flex_field() -> FlexibleAttribute:
    return FlexibleAttributeFactory(
        name="birth_weight_grams_i_f",
        type=FlexibleAttribute.INTEGER,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
    )


@pytest.fixture
def vaccination_date_flex_field() -> FlexibleAttribute:
    return FlexibleAttributeFactory(
        name="vaccination_date_i_f",
        type=FlexibleAttribute.DATE,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
    )


@pytest.fixture
def write_workbook(tmp_path: Any) -> Callable[..., str]:
    def write(rows: list[tuple], header: tuple = DEFAULT_HEADER) -> str:
        workbook = openpyxl.Workbook()
        worksheet = workbook.active
        worksheet.append(list(header))
        for row in rows:
            worksheet.append(list(row))
        path = tmp_path / "newborns.xlsx"
        workbook.save(path)
        return str(path)

    return write


def test_row_creates_individual_in_the_household(
    household: Household, program: Program, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook([("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")])

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    individual = Individual.objects.get(household=household, full_name="Baby Aye")
    assert result["created"] == [2]
    assert individual.sex == "MALE"
    assert individual.birth_date == date(2026, 5, 12)
    assert individual.relationship == "SON_DAUGHTER"
    assert individual.program_id == program.pk
    assert individual.rdi_merge_status == "MERGED"
    assert individual.registration_data_import_id == household.registration_data_import_id


def test_closed_ticket_is_recorded_for_the_created_individual(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook([("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")])

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    ticket = GrievanceTicket.objects.get(household_unicef_id=household.unicef_id)
    assert ticket.status == GrievanceTicket.STATUS_CLOSED
    assert ticket.category == GrievanceTicket.CATEGORY_DATA_CHANGE
    assert ticket.issue_type == GrievanceTicket.ISSUE_TYPE_DATA_CHANGE_ADD_INDIVIDUAL
    assert ticket.add_individual_ticket_details.approve_status is True
    assert ticket.created_by == user


def test_household_size_grows_by_the_number_of_created_individuals(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [
            ("MCCT", household.unicef_id, "Baby One", "MALE", date(2026, 5, 12), "SON_DAUGHTER"),
            ("MCCT", household.unicef_id, "Baby Two", "FEMALE", date(2026, 6, 1), "SON_DAUGHTER"),
        ]
    )

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    household.refresh_from_db()
    assert household.size == 3


def test_individual_count_is_reported_before_and_after(
    household: Household, user: User, write_workbook: Callable[..., str], capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_workbook(
        [
            ("MCCT", household.unicef_id, "Baby One", "MALE", date(2026, 5, 12), "SON_DAUGHTER"),
            ("MCCT", household.unicef_id, "Baby Two", "FEMALE", date(2026, 6, 1), "SON_DAUGHTER"),
        ]
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["individuals_before"] == 1
    assert result["individuals_after"] == 3
    assert "individuals: 1 before, 3 after, +2 (OK, 2 rows created)" in capsys.readouterr().out


def test_validate_only_run_writes_nothing(household: Household, user: User, write_workbook: Callable[..., str]) -> None:
    path = write_workbook([("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")])

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org")

    assert result["created"] == [2]
    assert not Individual.objects.filter(full_name="Baby Aye").exists()
    assert not GrievanceTicket.objects.exists()


def test_flex_field_column_is_stored_on_the_individual(
    household: Household, user: User, mother_name_flex_field: FlexibleAttribute, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER", "Daw Mya")],
        header=(*DEFAULT_HEADER, "ind_mother_full_name_i_f"),
    )

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    individual = Individual.objects.get(household=household, full_name="Baby Aye")
    assert individual.flex_fields["ind_mother_full_name_i_f"] == "Daw Mya"


@pytest.mark.parametrize(
    "cell_value",
    [pytest.param("3200", id="text_cell"), pytest.param(3200, id="number_cell")],
)
def test_integer_flex_field_is_stored_as_a_number(
    household: Household,
    user: User,
    birth_weight_flex_field: FlexibleAttribute,
    write_workbook: Callable[..., str],
    cell_value: Any,
) -> None:
    path = write_workbook(
        [("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER", cell_value)],
        header=(*DEFAULT_HEADER, "birth_weight_grams_i_f"),
    )

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    individual = Individual.objects.get(household=household, full_name="Baby Aye")
    assert individual.flex_fields["birth_weight_grams_i_f"] == 3200


def test_date_flex_field_is_stored_as_iso_text(
    household: Household,
    user: User,
    vaccination_date_flex_field: FlexibleAttribute,
    write_workbook: Callable[..., str],
) -> None:
    path = write_workbook(
        [("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER", date(2026, 6, 20))],
        header=(*DEFAULT_HEADER, "vaccination_date_i_f"),
    )

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    individual = Individual.objects.get(household=household, full_name="Baby Aye")
    assert individual.flex_fields["vaccination_date_i_f"] == "2026-06-20"


def test_unregistered_flex_field_fails_the_row(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER", "something")],
        header=(*DEFAULT_HEADER, "ind_unknown_i_f"),
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == []
    assert "ind_unknown_i_f is not a correct" in result["failed"][0][1]
    assert not Individual.objects.filter(full_name="Baby Aye").exists()


@pytest.mark.parametrize(
    ("full_name", "sex", "birth_date", "relationship", "expected_error"),
    [
        pytest.param("", "MALE", date(2026, 5, 12), "SON_DAUGHTER", "missing required full_name", id="no_name"),
        pytest.param("Baby Aye", "", date(2026, 5, 12), "SON_DAUGHTER", "missing required sex", id="no_sex"),
        pytest.param("Baby Aye", "MALE", "", "SON_DAUGHTER", "missing required birth_date", id="no_birth_date"),
        pytest.param("Baby Aye", "MALE", date(2026, 5, 12), "", "missing required relationship", id="no_relationship"),
        pytest.param("Baby Aye", "Girl", date(2026, 5, 12), "SON_DAUGHTER", "invalid 'Girl'", id="bad_sex"),
        pytest.param("Baby Aye", "MALE", date(2026, 5, 12), "CHILD", "invalid 'CHILD'", id="bad_relationship"),
        pytest.param("Baby Aye", "MALE", "not a date", "SON_DAUGHTER", "does not match format", id="bad_birth_date"),
    ],
)
def test_invalid_row_fails_and_creates_nothing(
    household: Household,
    user: User,
    write_workbook: Callable[..., str],
    full_name: str,
    sex: str,
    birth_date: Any,
    relationship: str,
    expected_error: str,
) -> None:
    path = write_workbook([("MCCT", household.unicef_id, full_name, sex, birth_date, relationship)])

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == []
    assert expected_error in result["failed"][0][1]
    assert Individual.objects.filter(household=household).count() == 1


def test_unexpected_error_is_reported_with_its_type(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER", date(2026, 1, 1))],
        header=(*DEFAULT_HEADER, "age_at_registration"),
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org")

    assert result["created"] == []
    assert result["failed"][0][0] == 2
    assert result["failed"][0][1].startswith("TypeError: int() argument")


def test_head_relationship_is_reported_as_a_warning(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook([("MCCT", household.unicef_id, "New Head", "MALE", date(1990, 5, 12), "HEAD")])

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org")

    assert result["created"] == [2]
    assert result["warnings"] == [
        (2, "relationship HEAD makes this individual the head of household and sets every other member to UNKNOWN")
    ]
    assert not Individual.objects.filter(full_name="New Head").exists()


def test_unknown_household_fails_only_that_row(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [
            ("MCCT", "HH-00-0000.0000", "Missing Home", "MALE", date(2026, 5, 12), "SON_DAUGHTER"),
            ("MCCT", household.unicef_id, "Baby Aye", "FEMALE", date(2026, 6, 1), "SON_DAUGHTER"),
        ]
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org")

    assert result["created"] == [3]
    assert result["failed"] == [(2, "household HH-00-0000.0000 not found in programme MCCT")]


def test_apply_run_writes_nothing_when_a_reference_is_broken(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [
            ("MCCT", "HH-00-0000.0000", "Missing Home", "MALE", date(2026, 5, 12), "SON_DAUGHTER"),
            ("MCCT", household.unicef_id, "Baby Aye", "FEMALE", date(2026, 6, 1), "SON_DAUGHTER"),
        ]
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == []
    assert result["failed"] == [(2, "household HH-00-0000.0000 not found in programme MCCT")]
    assert not Individual.objects.filter(full_name="Baby Aye").exists()
    assert not GrievanceTicket.objects.exists()


def test_removed_household_fails_the_row(
    removed_household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("MCCT", removed_household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")]
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org")

    assert result["failed"] == [(2, f"household {removed_household.unicef_id} removed in programme MCCT")]


def test_pending_household_fails_the_row(
    pending_household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("MCCT", pending_household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")]
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org")

    assert result["failed"] == [(2, f"household {pending_household.unicef_id} not merged in programme MCCT")]


def test_unknown_programme_fails_the_row(household: Household, user: User, write_workbook: Callable[..., str]) -> None:
    path = write_workbook([("Nutrition", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")])

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == []
    assert result["failed"] == [(2, "programme 'Nutrition' not found")]


def test_member_of_the_household_passes_the_row(
    household: Household, mother: Individual, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER", mother.unicef_id)],
        header=(*DEFAULT_HEADER, "individual_unicef_id"),
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == [2]
    assert Individual.objects.filter(household=household, full_name="Baby Aye").exists()


def test_member_of_another_household_fails_the_row(
    household: Household, other_household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    member = other_household.head_of_household
    path = write_workbook(
        [("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER", member.unicef_id)],
        header=(*DEFAULT_HEADER, "individual_unicef_id"),
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org")

    assert result["failed"] == [
        (2, f"individual {member.unicef_id} belongs to {other_household.unicef_id}, not {household.unicef_id}")
    ]


def test_unknown_member_fails_the_row(household: Household, user: User, write_workbook: Callable[..., str]) -> None:
    path = write_workbook(
        [("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER", "IND-00-0000.0000")],
        header=(*DEFAULT_HEADER, "individual_unicef_id"),
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org")

    assert result["failed"] == [(2, "individual IND-00-0000.0000 not found in programme MCCT")]


def test_repeated_run_does_not_create_the_individual_twice(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook([("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")])

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)
    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == []
    assert result["skipped"][0][0] == 2
    assert Individual.objects.filter(household=household, full_name="Baby Aye").count() == 1


def test_rows_sharing_name_and_birth_date_are_both_created(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [
            ("MCCT", household.unicef_id, "Baby Mya", "MALE", date(2026, 5, 12), "SON_DAUGHTER"),
            ("MCCT", household.unicef_id, "Baby Mya", "FEMALE", date(2026, 5, 12), "SON_DAUGHTER"),
        ]
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == [2, 3]
    assert Individual.objects.filter(household=household, full_name="Baby Mya").count() == 2


def test_repeated_run_does_not_duplicate_rows_sharing_name_and_birth_date(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [
            ("MCCT", household.unicef_id, "Baby Mya", "MALE", date(2026, 5, 12), "SON_DAUGHTER"),
            ("MCCT", household.unicef_id, "Baby Mya", "FEMALE", date(2026, 5, 12), "SON_DAUGHTER"),
        ]
    )

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)
    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == []
    assert Individual.objects.filter(household=household, full_name="Baby Mya").count() == 2


def test_interrupted_run_creates_only_the_individual_that_is_missing(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    IndividualFactory(
        household=household,
        full_name="Baby Mya",
        birth_date=date(2026, 5, 12),
    )
    path = write_workbook(
        [
            ("MCCT", household.unicef_id, "Baby Mya", "MALE", date(2026, 5, 12), "SON_DAUGHTER"),
            ("MCCT", household.unicef_id, "Baby Mya", "FEMALE", date(2026, 5, 12), "SON_DAUGHTER"),
        ]
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == [3]
    assert result["skipped"][0][0] == 2
    assert Individual.objects.filter(household=household, full_name="Baby Mya").count() == 2


def test_existing_individual_is_skipped(household: Household, user: User, write_workbook: Callable[..., str]) -> None:
    IndividualFactory(
        household=household,
        full_name="Baby Aye",
        birth_date=date(2026, 5, 12),
    )
    path = write_workbook([("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")])

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == []
    assert "Baby Aye already in" in result["skipped"][0][1]
    assert not GrievanceTicket.objects.exists()


def test_aliased_relationship_column_is_accepted(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")],
        header=("programme_name", "unicef_id", "full_name_i_c", "gender_i_c", "birth_date_i_c", "relationship to hh"),
    )

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    individual = Individual.objects.get(household=household, full_name="Baby Aye")
    assert individual.relationship == "SON_DAUGHTER"


def test_header_padded_with_whitespace_still_matches_its_column(
    household: Household, user: User, mother_name_flex_field: FlexibleAttribute, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER", "Daw Mya")],
        header=(*DEFAULT_HEADER, " ind_mother_full_name_i_f "),
    )

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    individual = Individual.objects.get(household=household, full_name="Baby Aye")
    assert individual.flex_fields["ind_mother_full_name_i_f"] == "Daw Mya"


def test_value_padded_with_whitespace_is_stripped(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook([("MCCT", household.unicef_id, "  Baby Aye  ", "MALE", date(2026, 5, 12), "SON_DAUGHTER")])

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert Individual.objects.filter(household=household, full_name="Baby Aye").exists()


def test_zero_width_space_is_removed_from_core_and_flex_values(
    household: Household, user: User, mother_name_flex_field: FlexibleAttribute, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [
            (
                "MCCT",
                household.unicef_id,
                "\u200bBaby\u200b Aye",
                "MALE",
                date(2026, 5, 12),
                "SON_DAUGHTER",
                "\u200bDaw\u200b Mya",
            )
        ],
        header=(*DEFAULT_HEADER, "ind_mother_full_name_i_f"),
    )

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    individual = Individual.objects.get(household=household, full_name="Baby Aye")
    assert individual.flex_fields["ind_mother_full_name_i_f"] == "Daw Mya"


def test_text_birth_date_is_read_as_day_first(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook([("MCCT", household.unicef_id, "Baby Aye", "MALE", "12/05/2026", "SON_DAUGHTER")])

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    individual = Individual.objects.get(household=household, full_name="Baby Aye")
    assert individual.birth_date == date(2026, 5, 12)


def test_computed_age_column_is_ignored(household: Household, user: User, write_workbook: Callable[..., str]) -> None:
    path = write_workbook(
        [("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER", 0)],
        header=(*DEFAULT_HEADER, "age"),
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == [2]
    assert Individual.objects.filter(household=household, full_name="Baby Aye").exists()


@pytest.mark.parametrize(
    ("column", "cell_value"),
    [
        pytest.param("first_registration_date_i_c", date(2020, 1, 1), id="registration_date"),
        pytest.param("photo_i_c", "photo.jpg", id="photo"),
        pytest.param("Remarks", "ok", id="free_text"),
    ],
)
def test_unmatched_column_is_reported_and_ignored(
    household: Household,
    user: User,
    write_workbook: Callable[..., str],
    capsys: pytest.CaptureFixture[str],
    column: str,
    cell_value: Any,
) -> None:
    path = write_workbook(
        [("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER", cell_value)],
        header=(*DEFAULT_HEADER, column),
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == [2]
    assert f"ignored columns: ['{column}']" in capsys.readouterr().out
    assert Individual.objects.filter(household=household, full_name="Baby Aye").exists()


def test_blank_rows_are_skipped(household: Household, user: User, write_workbook: Callable[..., str]) -> None:
    path = write_workbook(
        [
            ("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER"),
            (None, None, None, None, None, None),
            ("MCCT", household.unicef_id, "Baby Two", "FEMALE", date(2026, 6, 1), "SON_DAUGHTER"),
        ]
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    assert result["created"] == [2, 4]
    assert result["failed"] == []


def test_sheet_is_chosen_by_name_when_given(household: Household, user: User, tmp_path: Any) -> None:
    workbook = openpyxl.Workbook()
    first = workbook.active
    first.title = "Disability"
    first.append(list(DEFAULT_HEADER))
    first.append(["MCCT", household.unicef_id, "Wrong Sheet", "MALE", date(2026, 5, 12), "SON_DAUGHTER"])
    second = workbook.create_sheet("MCCT")
    second.append(list(DEFAULT_HEADER))
    second.append(["MCCT", household.unicef_id, "Right Sheet", "MALE", date(2026, 5, 12), "SON_DAUGHTER"])
    path = tmp_path / "two_sheets.xlsx"
    workbook.save(path)

    bulk_add_individuals(str(path), "myanmar", "loader@unicef.org", sheet_name="MCCT", apply=True)

    assert Individual.objects.filter(household=household, full_name="Right Sheet").exists()
    assert not Individual.objects.filter(full_name="Wrong Sheet").exists()


def test_unknown_sheet_name_raises(household: Household, user: User, write_workbook: Callable[..., str]) -> None:
    path = write_workbook([("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")])

    with pytest.raises(KeyError, match="Worksheet Wrong does not exist"):
        bulk_add_individuals(path, "myanmar", "loader@unicef.org", sheet_name="Wrong")


def test_instruction_row_below_the_header_is_skipped_with_first_data_row(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [
            (
                "Required. Programme",
                "Required. Household ID",
                "Required. Name",
                "MALE or FEMALE",
                "YYYY-MM-DD",
                "Required",
            ),
            ("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER"),
        ]
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", first_data_row=3, apply=True)

    assert result["created"] == [3]
    assert result["failed"] == []


def test_header_below_a_title_row_is_read_with_header_row(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [DEFAULT_HEADER, ("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")],
        header=("Add Individual - MCCT",),
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", header_row=2, first_data_row=3, apply=True)

    assert result["created"] == [3]
    assert Individual.objects.filter(household=household, full_name="Baby Aye").exists()


def test_egypt_layout_creates_son_daughter_with_national_id(
    household: Household,
    head: Individual,
    egypt: Country,
    national_id_type: DocumentType,
    user: User,
    write_workbook: Callable[..., str],
) -> None:
    path = write_workbook(
        [(household.unicef_id, head.unicef_id, "P1234567", "EGY", "Baby Aye", "MALE", date(2026, 5, 12))],
        header=EGYPT_HEADER,
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True, **EGYPT_OPTIONS)

    individual = Individual.objects.get(household=household, full_name="Baby Aye")
    document = individual.documents.get()
    assert result["created"] == [2]
    assert individual.relationship == "SON_DAUGHTER"
    assert document.type == national_id_type
    assert document.country == egypt
    assert document.document_number == "P1234567"


def test_egypt_layout_without_number_creates_individual_without_document(
    household: Household,
    head: Individual,
    egypt: Country,
    national_id_type: DocumentType,
    user: User,
    write_workbook: Callable[..., str],
) -> None:
    path = write_workbook(
        [(household.unicef_id, head.unicef_id, None, None, "Baby Aye", "MALE", date(2026, 5, 12))],
        header=EGYPT_HEADER,
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True, **EGYPT_OPTIONS)

    individual = Individual.objects.get(household=household, full_name="Baby Aye")
    assert result["created"] == [2]
    assert not individual.documents.exists()


def test_spouse_of_the_head_passes_the_member_check(
    household: Household,
    spouse: Individual,
    egypt: Country,
    national_id_type: DocumentType,
    user: User,
    write_workbook: Callable[..., str],
) -> None:
    path = write_workbook(
        [(household.unicef_id, spouse.unicef_id, None, None, "Baby Aye", "MALE", date(2026, 5, 12))],
        header=EGYPT_HEADER,
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", **EGYPT_OPTIONS)

    assert result["created"] == [2]
    assert result["failed"] == []


def test_member_with_other_relationship_fails_the_row(
    household: Household,
    sibling: Individual,
    egypt: Country,
    national_id_type: DocumentType,
    user: User,
    write_workbook: Callable[..., str],
) -> None:
    path = write_workbook(
        [(household.unicef_id, sibling.unicef_id, None, None, "Baby Aye", "MALE", date(2026, 5, 12))],
        header=EGYPT_HEADER,
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", **EGYPT_OPTIONS)

    assert result["failed"] == [
        (
            2,
            (
                f"individual {sibling.unicef_id} is BROTHER_SISTER in {household.unicef_id}, "
                "expected one of ['HEAD', 'WIFE_HUSBAND']"
            ),
        )
    ]


@pytest.mark.parametrize(
    ("issuer", "number"),
    [
        pytest.param("eg", "5551234", id="iso2_lowercase"),
        pytest.param("Egypt", 5551234, id="name_and_number_cell"),
        pytest.param("EGY", 5551234.0, id="iso3_and_float_cell"),
    ],
)
def test_document_issuer_and_number_are_normalised(
    household: Household,
    head: Individual,
    egypt: Country,
    national_id_type: DocumentType,
    user: User,
    write_workbook: Callable[..., str],
    issuer: str,
    number: Any,
) -> None:
    path = write_workbook(
        [(household.unicef_id, head.unicef_id, number, issuer, "Baby Aye", "MALE", date(2026, 5, 12))],
        header=EGYPT_HEADER,
    )

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True, **EGYPT_OPTIONS)

    document = Document.objects.get(individual__full_name="Baby Aye")
    assert document.country == egypt
    assert document.document_number == "5551234"


def test_blank_issuer_falls_back_to_the_default_issuer(
    household: Household,
    head: Individual,
    egypt: Country,
    national_id_type: DocumentType,
    user: User,
    write_workbook: Callable[..., str],
) -> None:
    path = write_workbook(
        [(household.unicef_id, head.unicef_id, "P1234567", None, "Baby Aye", "MALE", date(2026, 5, 12))],
        header=EGYPT_HEADER,
    )

    bulk_add_individuals(
        path, "myanmar", "loader@unicef.org", apply=True, default_document_issuer="EGY", **EGYPT_OPTIONS
    )

    document = Document.objects.get(individual__full_name="Baby Aye")
    assert document.country == egypt


@pytest.mark.parametrize(
    ("issuer", "expected_error"),
    [
        pytest.param(None, "missing national_id_issuer_i_c for document P1234567", id="no_issuer"),
        pytest.param("Atlantis", "unknown country 'Atlantis' for national_id_issuer_i_c", id="unknown_issuer"),
    ],
)
def test_unusable_issuer_fails_the_row(
    household: Household,
    head: Individual,
    egypt: Country,
    national_id_type: DocumentType,
    user: User,
    write_workbook: Callable[..., str],
    issuer: str | None,
    expected_error: str,
) -> None:
    path = write_workbook(
        [(household.unicef_id, head.unicef_id, "P1234567", issuer, "Baby Aye", "MALE", date(2026, 5, 12))],
        header=EGYPT_HEADER,
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True, **EGYPT_OPTIONS)

    assert result["failed"] == [(2, expected_error)]
    assert not Individual.objects.filter(full_name="Baby Aye").exists()


def test_unknown_document_type_fails_the_row(
    household: Household, head: Individual, egypt: Country, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [(household.unicef_id, head.unicef_id, "P1234567", "EGY", "Baby Aye", "MALE", date(2026, 5, 12))],
        header=EGYPT_HEADER,
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", **EGYPT_OPTIONS)

    assert result["failed"] == [(2, "document type 'national_id' does not exist")]


def test_document_number_already_in_the_programme_fails_the_row(
    household: Household,
    head: Individual,
    existing_national_id: Document,
    user: User,
    write_workbook: Callable[..., str],
) -> None:
    path = write_workbook(
        [(household.unicef_id, head.unicef_id, "P1234567", "EGY", "Baby Aye", "MALE", date(2026, 5, 12))],
        header=EGYPT_HEADER,
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True, **EGYPT_OPTIONS)

    assert result["failed"] == [(2, "national_id P1234567 already exists in programme MCCT")]
    assert not Individual.objects.filter(full_name="Baby Aye").exists()


def test_document_number_repeated_in_the_file_fails_the_second_row(
    household: Household,
    head: Individual,
    egypt: Country,
    national_id_type: DocumentType,
    user: User,
    write_workbook: Callable[..., str],
) -> None:
    path = write_workbook(
        [
            (household.unicef_id, head.unicef_id, "P1234567", "EGY", "Baby One", "MALE", date(2026, 5, 12)),
            (household.unicef_id, head.unicef_id, "P1234567", "EGY", "Baby Two", "FEMALE", date(2026, 5, 12)),
        ],
        header=EGYPT_HEADER,
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True, **EGYPT_OPTIONS)

    assert result["created"] == [2]
    assert result["failed"] == [(3, "national_id P1234567 repeated in the file")]


def test_repeated_egypt_run_skips_the_created_newborn(
    household: Household,
    head: Individual,
    egypt: Country,
    national_id_type: DocumentType,
    user: User,
    write_workbook: Callable[..., str],
) -> None:
    path = write_workbook(
        [(household.unicef_id, head.unicef_id, "P1234567", "EGY", "Baby Aye", "MALE", date(2026, 5, 12))],
        header=EGYPT_HEADER,
    )

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True, **EGYPT_OPTIONS)
    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True, **EGYPT_OPTIONS)

    assert result["created"] == []
    assert result["failed"] == []
    assert Document.objects.filter(document_number="P1234567").count() == 1


def test_programme_column_in_the_row_wins_over_program_name(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook([("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")])

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", program_name="Nutrition")

    assert result["created"] == [2]


def test_aliases_mapping_two_columns_onto_one_name_raise(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [(household.unicef_id, "IND-00-0000.0000", None, None, "Baby Aye", "MALE", date(2026, 5, 12))],
        header=EGYPT_HEADER,
    )

    with pytest.raises(ValueError, match=r"several columns map onto \['unicef_id'\]"):
        bulk_add_individuals(
            path, "myanmar", "loader@unicef.org", program_name="MCCT", column_aliases={"hh_unicef_id": "unicef_id"}
        )


def test_ids_of_created_individuals_are_returned(
    household: Household, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [
            ("MCCT", household.unicef_id, "Baby One", "MALE", date(2026, 5, 12), "SON_DAUGHTER"),
            ("MCCT", household.unicef_id, "Baby Two", "FEMALE", date(2026, 6, 1), "SON_DAUGHTER"),
        ]
    )

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True)

    baby_one = Individual.objects.get(household=household, full_name="Baby One")
    baby_two = Individual.objects.get(household=household, full_name="Baby Two")
    assert result["created_ids"] == [baby_one.unicef_id, baby_two.unicef_id]


def test_validate_only_run_returns_no_ids(household: Household, user: User, write_workbook: Callable[..., str]) -> None:
    path = write_workbook([("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")])

    result = bulk_add_individuals(path, "myanmar", "loader@unicef.org")

    assert result["created_ids"] == []


@pytest.fixture
def newborn_ids(
    household: Household,
    head: Individual,
    egypt: Country,
    national_id_type: DocumentType,
    user: User,
    write_workbook: Callable[..., str],
) -> list[str]:
    path = write_workbook(
        [(household.unicef_id, head.unicef_id, "P1234567", "EGY", "Baby Aye", "MALE", date(2026, 5, 12))],
        header=EGYPT_HEADER,
    )
    return bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True, **EGYPT_OPTIONS)["created_ids"]


@pytest.fixture
def newborn_with_role(newborn_ids: list[str], household: Household) -> Individual:
    newborn = Individual.objects.get(unicef_id=newborn_ids[0])
    IndividualRoleInHouseholdFactory(household=household, individual=newborn, role="ALTERNATE")
    return newborn


def test_created_ids_are_appended_to_the_file_when_path_given(
    household: Household, user: User, write_workbook: Callable[..., str], tmp_path: Any
) -> None:
    path = write_workbook([("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")])
    ids_file = tmp_path / "created_ids.txt"
    ids_file.write_text("IND-FROM-EARLIER-RUN\n")

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=True, created_ids_path=str(ids_file))

    individual = Individual.objects.get(household=household, full_name="Baby Aye")
    assert ids_file.read_text() == f"IND-FROM-EARLIER-RUN\n{individual.unicef_id}\n"


def test_created_ids_file_is_not_written_when_only_validating(
    household: Household, user: User, write_workbook: Callable[..., str], tmp_path: Any
) -> None:
    path = write_workbook([("MCCT", household.unicef_id, "Baby Aye", "MALE", date(2026, 5, 12), "SON_DAUGHTER")])
    ids_file = tmp_path / "created_ids.txt"

    bulk_add_individuals(path, "myanmar", "loader@unicef.org", apply=False, created_ids_path=str(ids_file))

    assert not ids_file.exists()


def test_rollback_validate_only_deletes_nothing(newborn_ids: list[str]) -> None:
    result = rollback_individuals("myanmar", newborn_ids)

    assert result == newborn_ids
    assert Individual.all_objects.filter(unicef_id__in=newborn_ids).exists()


def test_rollback_hard_deletes_the_individual(newborn_ids: list[str]) -> None:
    rollback_individuals("myanmar", newborn_ids, apply=True)

    assert not Individual.all_objects.filter(unicef_id__in=newborn_ids).exists()


def test_rollback_deletes_the_individual_document(newborn_ids: list[str]) -> None:
    rollback_individuals("myanmar", newborn_ids, apply=True)

    assert not Document.all_objects.filter(document_number="P1234567").exists()


def test_rollback_deletes_the_add_individual_ticket(newborn_ids: list[str], household: Household) -> None:
    rollback_individuals("myanmar", newborn_ids, apply=True)

    assert not GrievanceTicket.objects.filter(household_unicef_id=household.unicef_id).exists()


def test_rollback_restores_the_household_size(newborn_ids: list[str], household: Household) -> None:
    rollback_individuals("myanmar", newborn_ids, apply=True)

    household.refresh_from_db()
    assert household.size == 1


def test_rollback_of_unknown_id_raises_and_deletes_nothing(newborn_ids: list[str]) -> None:
    with pytest.raises(ValueError, match="nothing deleted, IND-00-0000.0000: not found"):
        rollback_individuals("myanmar", [*newborn_ids, "IND-00-0000.0000"], apply=True)

    assert Individual.all_objects.filter(unicef_id__in=newborn_ids).exists()


def test_rollback_of_head_of_household_raises(newborn_ids: list[str], household: Household) -> None:
    head_id = household.head_of_household.unicef_id

    with pytest.raises(ValueError, match=f"nothing deleted, {head_id}: head of household"):
        rollback_individuals("myanmar", [head_id], apply=True)

    assert Individual.objects.filter(unicef_id=head_id).exists()


def test_rollback_of_individual_without_add_ticket_raises(newborn_ids: list[str], head: Individual) -> None:
    with pytest.raises(ValueError, match=f"nothing deleted, {head.unicef_id}: no closed Add Individual ticket"):
        rollback_individuals("myanmar", [head.unicef_id], apply=True)

    assert Individual.objects.filter(unicef_id=head.unicef_id).exists()


def test_rollback_of_individual_used_elsewhere_raises(newborn_with_role: Individual) -> None:
    with pytest.raises(ValueError, match=f"{newborn_with_role.unicef_id}: would also delete IndividualRoleInHousehold"):
        rollback_individuals("myanmar", [newborn_with_role.unicef_id], apply=True)

    assert Individual.objects.filter(pk=newborn_with_role.pk).exists()
