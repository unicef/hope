import datetime as dt
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files import File
from django.urls import reverse
import openpyxl
import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    HouseholdFactory,
    IndividualFactory,
    ProgramFactory,
    RegistrationDataImportFactory,
    UserFactory,
    XlsxUpdateFileFactory,
)
from hope.apps.household.const import FEMALE, HEAD, MALE, OTHER, SON_DAUGHTER, WIFE_HUSBAND
from hope.apps.household.services.individual_xlsx_update import IndividualXlsxUpdate, InvalidColumnsError
from hope.models import AsyncJob, LogEntry

pytestmark = pytest.mark.django_db


@pytest.fixture
def business_area():
    return BusinessAreaFactory(slug="afghanistan", name="Afghanistan")


@pytest.fixture
def program(business_area):
    return ProgramFactory(business_area=business_area)


@pytest.fixture
def registration_data_import(business_area, program):
    return RegistrationDataImportFactory(business_area=business_area, program=program)


@pytest.fixture
def household(business_area, program, registration_data_import):
    return HouseholdFactory(
        business_area=business_area,
        program=program,
        registration_data_import=registration_data_import,
        create_role=False,
        size=4,
    )


@pytest.fixture
def individuals(household, business_area, program, registration_data_import):
    individuals_data = [
        {
            "registration_data_import": registration_data_import,
            "given_name": "Patryk",
            "full_name": "Patryk Kowalski",
            "middle_name": "",
            "family_name": "Kowalski",
            "phone_no": "123-123-123",
            "phone_no_alternative": "",
            "relationship": HEAD,
            "sex": MALE,
            "birth_date": "1955-09-07",
        },
        {
            "registration_data_import": registration_data_import,
            "given_name": "Karolina",
            "full_name": "Karolina Kowalska",
            "middle_name": "",
            "family_name": "Kowalska",
            "phone_no": "453-85-423",
            "phone_no_alternative": "",
            "relationship": WIFE_HUSBAND,
            "sex": FEMALE,
            "birth_date": "1955-09-05",
        },
        {
            "registration_data_import": registration_data_import,
            "given_name": "Angela",
            "full_name": "Angela Kowalska",
            "middle_name": "",
            "family_name": "Kowalska",
            "phone_no": "934-25-25-121",
            "phone_no_alternative": "",
            "relationship": SON_DAUGHTER,
            "sex": OTHER,
            "birth_date": "1985-08-12",
        },
        {
            "registration_data_import": registration_data_import,
            "given_name": "Angela",
            "full_name": "Angela Dąbrowska",
            "middle_name": "",
            "family_name": "Dąbrowska",
            "phone_no": "934-25-25-121",
            "phone_no_alternative": "",
            "relationship": SON_DAUGHTER,
            "sex": MALE,
            "birth_date": "1985-08-12",
        },
    ]
    individuals = [
        IndividualFactory(
            household=household,
            business_area=business_area,
            program=program,
            **individual_data,
        )
        for individual_data in individuals_data
    ]
    household.head_of_household = individuals[0]
    household.save(update_fields=["head_of_household"])
    return individuals


@pytest.fixture
def valid_file():
    content = Path(f"{settings.TESTS_ROOT}/apps/household/test_file/valid_updated_test_file.xlsx").read_bytes()
    return File(BytesIO(content), name="valid_updated_test_file.xlsx")


@pytest.fixture
def valid_file_complex():
    content = Path(f"{settings.TESTS_ROOT}/apps/household//test_file/valid_updated_test_file_complex.xlsx").read_bytes()
    return File(BytesIO(content), name="valid_updated_test_file_complex.xlsx")


@pytest.fixture
def invalid_file():
    content = Path(f"{settings.TESTS_ROOT}/apps/household/test_file/invalid_updated_test_file.xlsx").read_bytes()
    return File(BytesIO(content), name="invalid_updated_test_file.xlsx")


@pytest.fixture
def invalid_phone_no_file():
    content = Path(
        f"{settings.TESTS_ROOT}/apps/household/test_file/invalid_updated_test_file_wrong_phone_no.xlsx"
    ).read_bytes()
    return File(BytesIO(content), name="invalid_updated_phone_no_test_file.xlsx")


@pytest.fixture
def xlsx_update_file(business_area, valid_file):
    return XlsxUpdateFileFactory(
        file=valid_file,
        business_area=business_area,
        xlsx_match_columns=["individual__given_name"],
    )


@pytest.fixture
def xlsx_update_file_without_match_columns(business_area, valid_file):
    return XlsxUpdateFileFactory(file=valid_file, business_area=business_area, xlsx_match_columns=None)


@pytest.fixture
def staff_client(client):
    user = UserFactory(is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="add_xlsxupdatefile"))
    client.force_login(user, "django.contrib.auth.backends.ModelBackend")
    return client


@pytest.fixture
def relationship_file():
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Individuals"
    sheet.append(["individual__given_name", "individual__relationship"])
    sheet.append(["Karolina", SON_DAUGHTER])
    content = BytesIO()
    workbook.save(content)
    return File(BytesIO(content.getvalue()), name="relationship_update.xlsx")


@pytest.fixture
def xlsx_update_relationship_file(business_area, relationship_file):
    return XlsxUpdateFileFactory(
        file=relationship_file,
        business_area=business_area,
        xlsx_match_columns=["individual__given_name"],
    )


@pytest.fixture
def uploader():
    return UserFactory(username="xlsx_uploader")


@pytest.fixture
def xlsx_update_file_with_uploader(business_area, valid_file, uploader):
    return XlsxUpdateFileFactory(
        file=valid_file,
        business_area=business_area,
        xlsx_match_columns=["individual__given_name"],
        uploaded_by=uploader,
    )


@pytest.fixture
def xlsx_update_invalid_file(business_area, invalid_file):
    return XlsxUpdateFileFactory(
        file=invalid_file,
        business_area=business_area,
        xlsx_match_columns=["individual__given_name"],
    )


@pytest.fixture
def xlsx_update_valid_file_complex(business_area, valid_file_complex):
    return XlsxUpdateFileFactory(
        file=valid_file_complex,
        business_area=business_area,
        xlsx_match_columns=["individual__full_name"],
    )


@pytest.fixture
def xlsx_update_invalid_phone_no_file(business_area, invalid_phone_no_file):
    return XlsxUpdateFileFactory(
        file=invalid_phone_no_file,
        business_area=business_area,
        xlsx_match_columns=["individual__given_name"],
    )


def test_generate_report(xlsx_update_file, individuals) -> None:
    updater = IndividualXlsxUpdate(xlsx_update_file)

    report = updater.get_matching_report()

    assert len(report[IndividualXlsxUpdate.STATUS_UNIQUE]) == 2
    assert len(report[IndividualXlsxUpdate.STATUS_NO_MATCH]) == 1
    assert len(report[IndividualXlsxUpdate.STATUS_MULTIPLE_MATCH]) == 1


def test_generate_report_rows_carry_row_number_and_matched_individuals(xlsx_update_file, individuals) -> None:
    updater = IndividualXlsxUpdate(xlsx_update_file)

    report = updater.get_matching_report()

    assert report[IndividualXlsxUpdate.STATUS_NO_MATCH][0].row_number == 5
    assert report[IndividualXlsxUpdate.STATUS_NO_MATCH][0].individuals == []
    assert report[IndividualXlsxUpdate.STATUS_MULTIPLE_MATCH][0].row_number == 4
    assert len(report[IndividualXlsxUpdate.STATUS_MULTIPLE_MATCH][0].individuals) == 2
    assert report[IndividualXlsxUpdate.STATUS_UNIQUE][0].row_number == 2
    assert len(report[IndividualXlsxUpdate.STATUS_UNIQUE][0].individuals) == 1


def test_update_individuals(xlsx_update_file, individuals) -> None:
    updater = IndividualXlsxUpdate(xlsx_update_file)

    updater.update_individuals()

    [individual.refresh_from_db() for individual in individuals]

    assert individuals[0].family_name == "Dąbrowski"
    assert individuals[1].family_name == "Dąbrowska"
    assert individuals[2].family_name == "Kowalska"
    assert individuals[3].family_name == "Dąbrowska"


def test_raise_error_when_invalid_columns(xlsx_update_invalid_file) -> None:
    with pytest.raises(InvalidColumnsError) as context:
        IndividualXlsxUpdate(xlsx_update_invalid_file)

    assert "Invalid columns" in str(context.value)


def test_complex_update_individual(xlsx_update_valid_file_complex, individuals) -> None:
    updater = IndividualXlsxUpdate(xlsx_update_valid_file_complex)

    updater.update_individuals()

    [individual.refresh_from_db() for individual in individuals]

    assert individuals[0].family_name == "Kowalski"
    assert individuals[1].family_name == "Kowalska"
    assert individuals[2].family_name == "Kowalska"
    assert individuals[3].family_name == "Dąbrowska"

    assert individuals[0].given_name == "Patryk"
    assert individuals[1].given_name == "Karolina"
    assert individuals[2].given_name == "Angela"
    assert individuals[3].given_name == "Angela"

    assert individuals[0].full_name == "Patryk Kowalski"
    assert individuals[1].full_name == "Karolina Kowalska"
    assert individuals[2].full_name == "Angela Kowalska"
    assert individuals[3].full_name == "Angela Dąbrowska"

    assert individuals[0].phone_no == "934-25-25-197"
    assert individuals[1].phone_no == "934-25-25-198"
    assert individuals[2].phone_no == "934-25-25-199"
    assert individuals[3].phone_no == "934-25-25-121"

    assert individuals[0].birth_date == dt.date(1965, 8, 5)
    assert individuals[1].birth_date == dt.date(1965, 8, 6)
    assert individuals[2].birth_date == dt.date(1965, 8, 7)
    assert individuals[3].birth_date == dt.date(1985, 8, 12)


def test_raise_error_when_invalid_phone_number(xlsx_update_invalid_phone_no_file, individuals) -> None:
    with pytest.raises(ValidationError) as context:
        IndividualXlsxUpdate(xlsx_update_invalid_phone_no_file).update_individuals()

    assert str({"phone_no": [f"Invalid phone number for individual {individuals[0]}."]}) == str(context.value)


def test_update_individuals_schedules_recalculation_for_recalc_fields(
    xlsx_update_valid_file_complex, individuals
) -> None:
    updater = IndividualXlsxUpdate(xlsx_update_valid_file_complex)

    updater.update_individuals()

    job = AsyncJob.objects.get(
        action="hope.apps.household.celery_tasks.recalculate_population_fields_async_task_action"
    )
    assert job.config["household_ids"] == [str(individuals[0].household_id)]


@pytest.mark.enable_activity_log
def test_update_individuals_logs_activity_against_uploader_and_program(
    xlsx_update_file_with_uploader, individuals, uploader, program
) -> None:
    updater = IndividualXlsxUpdate(xlsx_update_file_with_uploader)

    updater.update_individuals()

    log = LogEntry.objects.get(object_id=individuals[0].pk)
    assert log.user == uploader
    assert list(log.programs.all()) == [program]


def test_update_individuals_skips_recalculation_without_recalc_fields(xlsx_update_file, individuals) -> None:
    updater = IndividualXlsxUpdate(xlsx_update_file)

    updater.update_individuals()

    assert not AsyncJob.objects.filter(
        action="hope.apps.household.celery_tasks.recalculate_population_fields_async_task_action"
    ).exists()


def test_update_individuals_recounts_program_when_relationship_updated(
    xlsx_update_relationship_file, individuals, program, django_capture_on_commit_callbacks
) -> None:
    updater = IndividualXlsxUpdate(xlsx_update_relationship_file)

    with django_capture_on_commit_callbacks(execute=True):
        updater.update_individuals()

    job = AsyncJob.objects.get(action="hope.apps.program.celery_tasks.adjust_program_size_async_task_action")
    assert job.config["program_id"] == str(program.id)


def test_update_individuals_skips_program_recount_without_relationship(
    xlsx_update_valid_file_complex, individuals, django_capture_on_commit_callbacks
) -> None:
    updater = IndividualXlsxUpdate(xlsx_update_valid_file_complex)

    with django_capture_on_commit_callbacks(execute=True):
        updater.update_individuals()

    assert not AsyncJob.objects.filter(
        action="hope.apps.program.celery_tasks.adjust_program_size_async_task_action"
    ).exists()


def test_admin_report_uses_match_columns_chosen_after_upload(
    staff_client, xlsx_update_file_without_match_columns, individuals
) -> None:
    response = staff_client.post(
        reverse("admin:household_xlsxupdatefile_add"),
        {
            "stage": "3",
            "xlsx_update_file": str(xlsx_update_file_without_match_columns.pk),
            "xlsx_match_columns": ["individual__given_name"],
        },
    )

    assert response.status_code == 200
    assert len(response.context["unique_report_rows"]) == 2
    assert len(response.context["no_match_report_rows"]) == 1
    assert len(response.context["multiple_match_report_rows"]) == 1


def test_admin_report_uses_match_columns_sent_with_upload(
    staff_client, business_area, program, registration_data_import, valid_file, individuals
) -> None:
    response = staff_client.post(
        reverse("admin:household_xlsxupdatefile_add"),
        {
            "stage": "2",
            "business_area": str(business_area.pk),
            "program": str(program.pk),
            "registration_data_import": str(registration_data_import.pk),
            "file": valid_file,
            "xlsx_match_columns": ["individual__given_name"],
        },
    )

    assert response.status_code == 200
    assert len(response.context["unique_report_rows"]) == 2
    assert len(response.context["no_match_report_rows"]) == 1
    assert len(response.context["multiple_match_report_rows"]) == 1
