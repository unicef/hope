from datetime import date
from typing import Any, Callable

import openpyxl
import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    CountryFactory,
    DocumentFactory,
    DocumentTypeFactory,
    HouseholdFactory,
    IndividualFactory,
    IndividualRoleInHouseholdFactory,
    ProgramFactory,
    UserFactory,
)
from hope.apps.household.const import NON_BENEFICIARY, ROLE_ALTERNATE, ROLE_PRIMARY
from hope.models import (
    BusinessArea,
    Country,
    Document,
    DocumentType,
    Household,
    Individual,
    IndividualRoleInHousehold,
    Program,
    User,
)
from hope.one_time_scripts.bulk_add_delegates import bulk_add_delegates, rollback_delegates

pytestmark = [
    pytest.mark.usefixtures("mock_elasticsearch"),
    pytest.mark.django_db,
]

HEADER = (
    "Program",
    "HOPE INDIVIDUAL ID",
    "pp_full_name_i_c",
    "pp_gender_i_c",
    "pp_birth_date_i_c",
    "pp_relationship_i_c",
    "pp_national_id_no_i_c",
)
LABELS = ("Program", "HOPE ID", "Alternative Collector Name", "Gender", "DOB", "Relationship", "National ID")


@pytest.fixture
def business_area() -> BusinessArea:
    return BusinessAreaFactory(slug="afghanistan", name="Afghanistan")


@pytest.fixture
def program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area, name="CBS")


@pytest.fixture
def other_program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area, name="ECE")


@pytest.fixture
def household(program: Program) -> Household:
    return HouseholdFactory(program=program, business_area=program.business_area, size=1, create_role=False)


@pytest.fixture
def person(household: Household) -> Individual:
    return IndividualFactory(household=household, program=household.program, business_area=household.business_area)


@pytest.fixture
def person_in_other_program(person: Individual, other_program: Program) -> Individual:
    other_household = HouseholdFactory(
        program=other_program, business_area=other_program.business_area, size=1, create_role=False
    )
    return IndividualFactory(
        household=other_household,
        program=other_program,
        business_area=other_program.business_area,
        unicef_id=person.unicef_id,
    )


@pytest.fixture
def primary_role(person: Individual, household: Household) -> IndividualRoleInHousehold:
    return IndividualRoleInHouseholdFactory(individual=person, household=household, role=ROLE_PRIMARY)


@pytest.fixture
def existing_alternate(household: Household, program: Program) -> IndividualRoleInHousehold:
    collector = IndividualFactory(
        household=None, program=program, business_area=program.business_area, relationship=NON_BENEFICIARY
    )
    return IndividualRoleInHouseholdFactory(individual=collector, household=household, role=ROLE_ALTERNATE)


@pytest.fixture
def afghanistan() -> Country:
    return CountryFactory(name="Afghanistan", iso_code2="AF", iso_code3="AFG")


@pytest.fixture
def national_id_type() -> DocumentType:
    return DocumentTypeFactory(key="national_id", label="National ID")


@pytest.fixture
def existing_national_id(
    person: Individual, program: Program, afghanistan: Country, national_id_type: DocumentType
) -> Document:
    return DocumentFactory(
        individual=person,
        program=program,
        type=national_id_type,
        country=afghanistan,
        document_number="1400-0101-12345",
        status=Document.STATUS_VALID,
    )


@pytest.fixture
def existing_alternate_national_id(
    existing_alternate: IndividualRoleInHousehold, afghanistan: Country, national_id_type: DocumentType
) -> Document:
    return DocumentFactory(
        individual=existing_alternate.individual,
        type=national_id_type,
        country=afghanistan,
        document_number="1400-0101-99999",
        status=Document.STATUS_VALID,
    )


@pytest.fixture
def user() -> User:
    return UserFactory(email="loader@unicef.org")


@pytest.fixture
def write_workbook(tmp_path: Any) -> Callable[..., str]:
    def write(rows: list[tuple], header: tuple = HEADER) -> str:
        workbook = openpyxl.Workbook()
        worksheet = workbook.active
        worksheet.append(list(header))
        for row in rows:
            worksheet.append(list(row))
        path = tmp_path / "delegates.xlsx"
        workbook.save(path)
        return str(path)

    return write


def test_row_creates_delegate_without_household(
    person: Individual, program: Program, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", None)]
    )

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    delegate = Individual.objects.get(full_name="Ahmad Delegate")
    assert result["created"] == [2]
    assert delegate.household is None
    assert delegate.relationship == NON_BENEFICIARY
    assert delegate.sex == "MALE"
    assert delegate.birth_date == date(1980, 1, 2)
    assert delegate.program_id == program.pk
    assert delegate.rdi_merge_status == "MERGED"


def test_delegate_becomes_alternate_collector_of_the_person_household(
    person: Individual,
    household: Household,
    primary_role: IndividualRoleInHousehold,
    user: User,
    write_workbook: Callable[..., str],
) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", None)]
    )

    bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    roles = dict(
        IndividualRoleInHousehold.objects.filter(household=household).values_list("role", "individual__full_name")
    )
    assert roles == {ROLE_PRIMARY: person.full_name, ROLE_ALTERNATE: "Ahmad Delegate"}


def test_relationship_from_file_is_ignored(person: Individual, user: User, write_workbook: Callable[..., str]) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "BROTHER_SISTER", None)]
    )

    bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    assert Individual.objects.get(full_name="Ahmad Delegate").relationship == NON_BENEFICIARY


def test_delegate_is_created_in_the_programme_named_on_the_row(
    person_in_other_program: Individual, other_program: Program, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [
            (
                "ECE",
                person_in_other_program.unicef_id,
                "Ahmad Delegate",
                "MALE",
                date(1980, 1, 2),
                "NON_BENEFICIARY",
                None,
            )
        ]
    )

    bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    delegate = Individual.objects.get(full_name="Ahmad Delegate")
    assert delegate.program_id == other_program.pk
    assert delegate.households_and_roles.get().household_id == person_in_other_program.household_id


def test_labels_row_under_the_header_is_skipped(
    person: Individual, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [LABELS, ("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", None)]
    )

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    assert result["created"] == [3]
    assert result["failed"] == []


def test_national_id_is_stored_as_document(
    person: Individual,
    afghanistan: Country,
    national_id_type: DocumentType,
    user: User,
    write_workbook: Callable[..., str],
) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", "1400-0101-12345")]
    )

    bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    document = Document.objects.get(individual__full_name="Ahmad Delegate")
    assert document.document_number == "1400-0101-12345"
    assert document.type == national_id_type
    assert document.country == afghanistan
    assert document.program_id == person.program_id


def test_numeric_national_id_is_stored_without_decimal_part(
    person: Individual,
    afghanistan: Country,
    national_id_type: DocumentType,
    user: User,
    write_workbook: Callable[..., str],
) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", 123456.0)]
    )

    bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    assert Document.objects.get(individual__full_name="Ahmad Delegate").document_number == "123456"


def test_national_id_used_by_someone_else_fails_the_row_and_creates_nothing(
    person: Individual, existing_national_id: Document, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", "1400-0101-12345")]
    )

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    assert [row for row, _detail in result["failed"]] == [2]
    assert not Individual.objects.filter(full_name="Ahmad Delegate").exists()


def test_validate_only_writes_nothing(person: Individual, user: User, write_workbook: Callable[..., str]) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", None)]
    )

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org")

    assert result["created"] == [2]
    assert not Individual.objects.filter(full_name="Ahmad Delegate").exists()


def test_repeated_run_skips_already_created_delegate(
    person: Individual, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", None)]
    )
    bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    assert result["created"] == []
    assert [row for row, _detail in result["skipped"]] == [2]
    assert Individual.objects.filter(full_name="Ahmad Delegate").count() == 1


def test_unknown_person_fails_the_row(person: Individual, user: User, write_workbook: Callable[..., str]) -> None:
    path = write_workbook(
        [("CBS", "IND-00-0000.0000", "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", None)]
    )

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    assert result["failed"] == [(2, "individual IND-00-0000.0000 not found in programme CBS")]
    assert not Individual.objects.filter(full_name="Ahmad Delegate").exists()


def test_person_from_another_programme_fails_the_row(
    person: Individual, other_program: Program, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("ECE", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", None)]
    )

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    assert result["failed"] == [(2, f"individual {person.unicef_id} not found in programme ECE")]


def test_household_with_alternate_collector_fails_the_row(
    person: Individual, existing_alternate: IndividualRoleInHousehold, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", None)]
    )

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    household_id = person.household.unicef_id
    assert result["failed"] == [
        (2, f"household {household_id} already has alternate collector {existing_alternate.individual.unicef_id}")
    ]
    assert not Individual.objects.filter(full_name="Ahmad Delegate").exists()


def test_missing_required_value_fails_the_row(
    person: Individual, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", None, date(1980, 1, 2), "NON_BENEFICIARY", None)]
    )

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    assert result["failed"] == [(2, "missing required sex")]


def test_unknown_columns_are_reported_as_ignored(
    person: Individual, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "Mohammad", 45)],
        header=(
            "Program",
            "HOPE INDIVIDUAL ID",
            "pp_full_name_i_c",
            "pp_gender_i_c",
            "pp_birth_date_i_c",
            "Father Name",
            "pp_age",
        ),
    )

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    assert result["ignored_columns"] == ["Father Name", "age"]
    assert result["created"] == [2]


def test_applied_row_returns_hope_id_of_created_delegate(
    person: Individual, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", None)]
    )

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    delegate = Individual.objects.get(full_name="Ahmad Delegate")
    assert delegate.unicef_id
    assert result["created_ids"] == [delegate.unicef_id]


def test_validate_only_returns_no_hope_ids(person: Individual, user: User, write_workbook: Callable[..., str]) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", None)]
    )

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org")

    assert result["created_ids"] == []


def test_rollback_hard_deletes_delegate_with_its_role_and_document(
    existing_alternate: IndividualRoleInHousehold, existing_alternate_national_id: Document
) -> None:
    delegate = existing_alternate.individual

    deleted = rollback_delegates("afghanistan", [delegate.unicef_id], apply=True)

    assert deleted == [delegate.unicef_id]
    assert not Individual.all_objects.filter(pk=delegate.pk).exists()
    assert not IndividualRoleInHousehold.all_objects.filter(pk=existing_alternate.pk).exists()
    assert not Document.all_objects.filter(pk=existing_alternate_national_id.pk).exists()


def test_rollback_validate_only_deletes_nothing(existing_alternate: IndividualRoleInHousehold) -> None:
    delegate = existing_alternate.individual

    deleted = rollback_delegates("afghanistan", [delegate.unicef_id])

    assert deleted == [delegate.unicef_id]
    assert Individual.objects.filter(pk=delegate.pk).exists()


def test_rollback_with_non_delegate_id_deletes_nothing(
    person: Individual, existing_alternate: IndividualRoleInHousehold
) -> None:
    delegate = existing_alternate.individual

    with pytest.raises(ValueError, match=f"not a delegate: {person.unicef_id}"):
        rollback_delegates("afghanistan", [delegate.unicef_id, person.unicef_id], apply=True)

    assert Individual.objects.filter(pk=delegate.pk).exists()
    assert Individual.objects.filter(pk=person.pk).exists()


def test_rollback_with_unknown_id_deletes_nothing(existing_alternate: IndividualRoleInHousehold) -> None:
    delegate = existing_alternate.individual

    with pytest.raises(ValueError, match="not a delegate: IND-00-0000.0000"):
        rollback_delegates("afghanistan", [delegate.unicef_id, "IND-00-0000.0000"], apply=True)

    assert Individual.objects.filter(pk=delegate.pk).exists()


def test_delegate_can_be_added_again_after_rollback(
    person: Individual, user: User, write_workbook: Callable[..., str]
) -> None:
    path = write_workbook(
        [("CBS", person.unicef_id, "Ahmad Delegate", "MALE", date(1980, 1, 2), "NON_BENEFICIARY", None)]
    )
    first = bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)
    rollback_delegates("afghanistan", first["created_ids"], apply=True)

    result = bulk_add_delegates(path, "afghanistan", "loader@unicef.org", apply=True)

    assert result["created"] == [2]
    assert result["failed"] == []
