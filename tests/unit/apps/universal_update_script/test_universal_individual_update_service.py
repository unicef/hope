from datetime import UTC, datetime
from io import BytesIO
from typing import Any
from unittest.mock import patch

from constance.test import override_config
from django.core.files.base import ContentFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
import openpyxl
import pytest

from extras.test_utils.factories import (
    AreaFactory,
    BusinessAreaFactory,
    CurrencyFactory,
    FacilityFactory,
    HouseholdFactory,
    IndividualFactory,
    ProgramFactory,
)
from hope.apps.universal_update_script.universal_individual_update_service.all_updatable_fields import (
    _resolve_field_spec,
    household_fields,
    individual_fields,
)
from hope.apps.universal_update_script.universal_individual_update_service.universal_individual_update_service import (
    UniversalIndividualUpdateService,
)
from hope.apps.universal_update_script.universal_individual_update_service.validator_and_handlers import (
    ValidationContext,
    get_generator_handler,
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
    FEMALE,
    MALE,
    Account,
    AccountType,
    Area,
    AreaType,
    AsyncJob,
    Country,
    Currency,
    Document,
    DocumentType,
    DocumentValidator,
    Facility,
    FinancialInstitution,
    FlexibleAttribute,
    FlexibleAttributeChoice,
    Household,
    Individual,
    PeriodicFieldData,
    Program,
    UniversalUpdate,
)

pytestmark = [
    pytest.mark.django_db(),
    pytest.mark.xdist_group(name="elasticsearch"),
    pytest.mark.elasticsearch,
    pytest.mark.usefixtures("django_elasticsearch_setup"),
]


@pytest.fixture
def poland() -> Country:
    return Country.objects.create(name="Poland", iso_code2="PL", iso_code3="POL", iso_num="616")


@pytest.fixture
def germany() -> Country:
    return Country.objects.create(name="Germany", iso_code2="DE", iso_code3="DEU", iso_num="276")


@pytest.fixture
def state(poland: Country) -> AreaType:
    return AreaType.objects.create(name="State", country=poland)


@pytest.fixture
def district(poland: Country, state: AreaType) -> AreaType:
    return AreaType.objects.create(name="District", parent=state, country=poland, area_level=2)


@pytest.fixture
def admin1(state: AreaType) -> Area:
    return Area.objects.create(name="Kabul", area_type=state, p_code="AF11")


@pytest.fixture
def admin2(district: AreaType, admin1: Area) -> Area:
    return Area.objects.create(name="Kabul1", area_type=district, parent=admin1, p_code="AF1115")


@pytest.fixture
def facility(business_area, admin1: Area) -> Facility:
    return FacilityFactory(
        name="HEALTH CENTER",
        business_area=business_area,
        admin_area=admin1,
    )


@pytest.fixture
def business_area():
    return BusinessAreaFactory(code="0060", slug="afghanistan", name="Afghanistan", active=True)


@pytest.fixture
def program(poland: Country, germany: Country, business_area) -> Program:
    business_area.countries.add(poland, germany)

    return ProgramFactory(
        name="Test Program for Household",
        status=Program.ACTIVE,
        business_area=business_area,
    )


def _build_validation_context(business_area, program) -> ValidationContext:
    areas_by_p_code = {
        area.p_code: area
        for area in Area.objects.select_related("area_type").filter(
            area_type__country__in=business_area.countries.all(),
            p_code__isnull=False,
        )
        if area.p_code
    }
    facilities_by_key = {
        (facility.name, facility.admin_area.p_code): facility
        for facility in Facility.objects.select_related("admin_area").filter(
            business_area=business_area,
            admin_area__isnull=False,
        )
        if facility.admin_area.p_code
    }
    flex_attributes: dict[tuple[int, str], FlexibleAttribute] = {}
    flex_choices_by_attr_id: dict[Any, set[str]] = {}
    for attr in FlexibleAttribute.objects.select_related("pdu_data").prefetch_related("choices"):
        flex_attributes[(attr.associated_with, attr.name)] = attr
        flex_choices_by_attr_id[attr.id] = {choice.name for choice in attr.choices.all()}
    return ValidationContext(
        business_area=business_area,
        program=program,
        areas_by_p_code=areas_by_p_code,
        countries_by_name={country.name: country for country in Country.objects.all()},
        facilities_by_key=facilities_by_key,
        financial_institutions_by_id=FinancialInstitution.objects.in_bulk(),
        flex_attributes=flex_attributes,
        flex_choices_by_attr_id=flex_choices_by_attr_id,
    )


def _validate_row(service: UniversalIndividualUpdateService, headers: list[str], row: list[Any]) -> list[str]:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append(row)
    return service.validate(ws, headers)


@pytest.fixture
def account_type() -> AccountType:
    ac_mobile, _ = AccountType.objects.update_or_create(key="mobile", label="Mobile")
    return ac_mobile


@pytest.fixture
def flexible_attribute_individual() -> FlexibleAttribute:
    return FlexibleAttribute.objects.create(
        name="muac",
        type=FlexibleAttribute.INTEGER,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
        label={"English(EN)": "Muac"},
    )


@pytest.fixture
def flexible_attribute_household() -> FlexibleAttribute:
    return FlexibleAttribute.objects.create(
        name="eggs",
        type=FlexibleAttribute.STRING,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
        label={"English(EN)": "Eggs"},
    )


@pytest.fixture
def individual(
    program: Program,
    admin1: Area,
    admin2: Area,
    flexible_attribute_individual: FlexibleAttribute,
    flexible_attribute_household: FlexibleAttribute,
    account_type: AccountType,
) -> Individual:
    household = HouseholdFactory(
        unicef_id="HH-20-0000.0002",
        business_area=program.business_area,
        program=program,
        admin1=admin1,
        size=954,
        returnee=True,
        address="Wrocław",
        flex_fields={"eggs": "OLD"},
    )

    ind = household.head_of_household
    ind.unicef_id = "IND-00-0000.0011"
    ind.phone_no = "+48555444333"
    ind.sex = MALE
    ind.given_name = "Test Name"
    ind.flex_fields = {"muac": 25}
    ind.save(update_fields=["unicef_id", "sex", "phone_no", "given_name", "flex_fields"])
    return ind


@pytest.fixture
def wallet(individual: Individual, account_type: AccountType) -> Account:
    financial_institution = FinancialInstitution.objects.create(
        name="Test Financial Institution",
        type=FinancialInstitution.FinancialInstitutionType.TELCO,
    )

    return Account.objects.create(
        account_type=account_type,
        financial_institution=financial_institution,
        individual=individual,
        number="1234567890",
        data={"provider": "Example Provider"},
        rdi_merge_status=Account.MERGED,
    )


@pytest.fixture
def document_national_id(individual: Individual, program: Program, poland: Country) -> Document:
    document_type = DocumentType.objects.create(key="national_id", label="National ID")
    return Document.objects.create(
        individual=individual,
        program=program,
        type=document_type,
        document_number="Test 123",
        rdi_merge_status=Document.MERGED,
        country=poland,
    )


@pytest.fixture
def household_with_eur(program: Program, all_currencies: None) -> Household:
    return HouseholdFactory(
        business_area=program.business_area,
        program=program,
        currency=Currency.objects.get(code="EUR"),
    )


@pytest.fixture
def universal_update_for_currency(program: Program) -> UniversalUpdate:
    update = UniversalUpdate(program=program)
    update.household_fields = ["currency"]
    update.individual_fields = []
    update.individual_flex_fields_fields = []
    update.household_flex_fields_fields = []
    update.save()
    return update


@pytest.fixture
def universal_update_minimal(program: Program) -> UniversalUpdate:
    update = UniversalUpdate(program=program)
    update.save()
    return update


@pytest.fixture
def national_id_type() -> DocumentType:
    return DocumentType.objects.create(key="national_id", label="National ID")


@pytest.fixture
def universal_update_with_documents(program: Program, national_id_type: DocumentType) -> UniversalUpdate:
    update = UniversalUpdate(program=program)
    update.save()
    update.document_types.add(national_id_type)
    return update


@pytest.fixture
def universal_update_with_accounts(program: Program, account_type: AccountType) -> UniversalUpdate:
    update = UniversalUpdate(program=program)
    update.save()
    update.account_types.add(account_type)
    return update


@pytest.fixture
def financial_institution() -> FinancialInstitution:
    return FinancialInstitution.objects.create(
        name="Standalone Financial Institution",
        type=FinancialInstitution.FinancialInstitutionType.TELCO,
    )


@pytest.fixture
def two_national_id_documents(
    individual: Individual, program: Program, national_id_type: DocumentType, poland: Country
) -> list[Document]:
    return [
        Document.objects.create(
            individual=individual,
            program=program,
            type=national_id_type,
            document_number="DOC-1",
            rdi_merge_status=Document.MERGED,
            country=poland,
        ),
        Document.objects.create(
            individual=individual,
            program=program,
            type=national_id_type,
            document_number="DOC-2",
            rdi_merge_status=Document.MERGED,
            country=poland,
        ),
    ]


@pytest.fixture
def two_mobile_wallets(
    individual: Individual, account_type: AccountType, financial_institution: FinancialInstitution
) -> list[Account]:
    return [
        Account.objects.create(
            account_type=account_type,
            financial_institution=financial_institution,
            individual=individual,
            number="111",
            data={"provider": "First Provider"},
            rdi_merge_status=Account.MERGED,
        ),
        Account.objects.create(
            account_type=account_type,
            financial_institution=financial_institution,
            individual=individual,
            number="222",
            data={"provider": "Second Provider"},
            rdi_merge_status=Account.MERGED,
        ),
    ]


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_update_individual(
    individual: Individual,
    program: Program,
    admin1: Area,
    admin2: Area,
    facility: Facility,
    document_national_id: Document,
    account_type: AccountType,
    wallet: Account,
    all_currencies: None,
) -> None:
    """
    This test generates file for individual update
    Then Changes manually individual household document data
    Then runs the update script based on the file generated and checks if data is updated to original

    In this way I'm checking if file is generated correctly and also if service can use the same file to update back
    :param individual:
    :param program:
    :return:
    """
    individual.household.facility = facility
    individual.household.currency = Currency.objects.get(code="EUR")
    individual.household.save()
    given_name_old = individual.given_name
    sex_old = individual.sex
    birth_date_old = individual.birth_date
    phone_no_old = individual.phone_no
    address_old = individual.household.address
    admin1_old = individual.household.admin1
    facility_old = individual.household.facility
    size_old = individual.household.size
    returnee_old = individual.household.returnee
    muac_old = individual.flex_fields.get("muac")
    eggs_old = individual.household.flex_fields.get("eggs")
    wallet_number_old = wallet.number
    document_number_old = document_national_id.document_number
    universal_update = UniversalUpdate(program=program)
    universal_update.unicef_ids = individual.unicef_id
    universal_update.individual_fields = [
        "given_name",
        "sex",
        "birth_date",
        "phone_no",
    ]
    universal_update.individual_flex_fields_fields = ["muac"]
    universal_update.household_flex_fields_fields = ["eggs"]
    universal_update.household_fields = ["address", "admin1", "size", "returnee", "currency", "facility"]
    universal_update.save()
    universal_update.document_types.add(DocumentType.objects.first())
    universal_update.account_types.add(AccountType.objects.first())
    AccountType.objects.create(label="Cash", key="cash")
    service = UniversalIndividualUpdateService(universal_update)
    template_file = service.generate_xlsx_template()

    universal_update.refresh_from_db()
    content = template_file.getvalue()
    universal_update.update_file.save("template.xlsx", ContentFile(content))
    universal_update.save()
    universal_update.refresh_from_db()
    expected_generate_log = "Generating row 0 to 1\nGenerating Finished\n"
    assert universal_update.saved_logs == expected_generate_log
    # Change the data manually
    individual.given_name = "Test Name"
    individual.sex = FEMALE
    individual.birth_date = "1996-06-21"
    individual.phone_no = "+48555111111"
    individual.flex_fields = {"muac": 25}
    individual.save()
    household = individual.household
    household.address = "Wrocław"
    household.admin1 = None
    household.facility = None
    household.size = 100
    household.returnee = False
    household.flex_fields = {"eggs": "NEW"}
    household.currency = Currency.objects.get(code="USD")
    household.save()
    document_national_id.document_number = "111"
    document_national_id.save()
    wallet.number = "0"
    wallet.save(update_fields=["number"])
    service = UniversalIndividualUpdateService(universal_update)
    universal_update.clear_logs()
    service.execute()
    universal_update.refresh_from_db()
    individual.refresh_from_db()
    document_national_id.refresh_from_db()
    wallet.refresh_from_db()
    expected_update_log = """Validating row 0 to 1 Indivduals
Validation successful
Updating row 0 to 1 Individuals
Deduplicating individuals Elasticsearch
Deduplicating documents
Update successful
"""
    assert universal_update.saved_logs == expected_update_log
    assert universal_update.saved_logs == universal_update.logs
    assert individual.given_name == given_name_old
    assert individual.sex == sex_old
    assert individual.birth_date == birth_date_old
    assert individual.phone_no == phone_no_old
    assert individual.household.address == address_old
    assert individual.household.admin1 == admin1_old
    assert individual.household.facility == facility_old
    assert document_national_id.document_number == document_number_old
    assert individual.household.size == size_old
    assert individual.household.returnee == returnee_old
    assert individual.flex_fields.get("muac") == muac_old
    assert individual.household.flex_fields.get("eggs") == eggs_old
    assert wallet.number == wallet_number_old
    assert wallet.data == {"provider": "Example Provider"}


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_update_household_facility_not_found(
    individual: Individual,
    program: Program,
    admin1: Area,
    facility: Facility,
) -> None:
    individual.household.facility = facility
    individual.household.save()
    facility_old = individual.household.facility
    universal_update = UniversalUpdate(program=program)
    universal_update.unicef_ids = individual.unicef_id
    universal_update.household_fields = ["facility"]
    universal_update.save()
    service = UniversalIndividualUpdateService(universal_update)
    template_file = service.generate_xlsx_template()
    universal_update.refresh_from_db()
    content = template_file.getvalue()
    universal_update.update_file.save("template.xlsx", ContentFile(content))
    universal_update.save()
    universal_update.refresh_from_db()
    # Rewrite facility cell to a non-existent name
    wb = openpyxl.load_workbook(universal_update.update_file.path)
    ws = wb.active
    headers = [cell.value for cell in ws[1]]
    facility_col = headers.index("facility") + 1
    ws.cell(row=2, column=facility_col).value = "DOES NOT EXIST FACILITY"
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    universal_update.update_file.save("invalid.xlsx", ContentFile(output.getvalue()))
    service = UniversalIndividualUpdateService(universal_update)
    universal_update.clear_logs()
    service.execute()
    universal_update.refresh_from_db()
    individual.refresh_from_db()
    assert "Validation failed" in universal_update.saved_logs
    assert (
        f"Facility with name DOES NOT EXIST FACILITY and admin_area p_code {facility.admin_area.p_code} "
        f"not found in business area {program.business_area.slug}"
    ) in universal_update.saved_logs
    # Household.facility was not modified
    assert individual.household.facility == facility_old


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_update_household_facility_admin_mismatch(
    individual: Individual,
    program: Program,
    admin1: Area,
    facility: Facility,
    state: AreaType,
) -> None:
    # Second facility - same name, same business area, different admin_area.
    # Bypass FacilityFactory because django_get_or_create=(name, business_area) deduplicates.
    other_admin = AreaFactory(name="Herat", area_type=state, p_code="AF22")
    Facility.objects.create(
        name=facility.name,
        business_area=facility.business_area,
        admin_area=other_admin,
    )
    individual.household.facility = facility
    individual.household.save()
    facility_old = individual.household.facility
    universal_update = UniversalUpdate(program=program)
    universal_update.unicef_ids = individual.unicef_id
    universal_update.household_fields = ["facility"]
    universal_update.save()
    service = UniversalIndividualUpdateService(universal_update)
    template_file = service.generate_xlsx_template()
    universal_update.refresh_from_db()
    content = template_file.getvalue()
    universal_update.update_file.save("template.xlsx", ContentFile(content))
    universal_update.save()
    universal_update.refresh_from_db()
    # Rewrite admin_p_code to point at an admin where no facility with that name exists.
    third_admin = AreaFactory(name="Bamyan", area_type=state, p_code="AF33")
    wb = openpyxl.load_workbook(universal_update.update_file.path)
    ws = wb.active
    headers = [cell.value for cell in ws[1]]
    admin_col = headers.index("facility_admin_p_code") + 1
    ws.cell(row=2, column=admin_col).value = third_admin.p_code
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    universal_update.update_file.save("mismatch.xlsx", ContentFile(output.getvalue()))
    service = UniversalIndividualUpdateService(universal_update)
    universal_update.clear_logs()
    service.execute()
    universal_update.refresh_from_db()
    individual.refresh_from_db()
    assert "Validation failed" in universal_update.saved_logs
    assert (
        f"Facility with name {facility.name} and admin_area p_code {third_admin.p_code} "
        f"not found in business area {program.business_area.slug}"
    ) in universal_update.saved_logs
    assert individual.household.facility == facility_old


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_update_household_facility_missing_admin_p_code(
    individual: Individual,
    program: Program,
    admin1: Area,
    facility: Facility,
) -> None:
    # facility name set but facility_admin_p_code empty - validator rejects.
    individual.household.facility = facility
    individual.household.save()
    facility_old = individual.household.facility
    universal_update = UniversalUpdate(program=program)
    universal_update.unicef_ids = individual.unicef_id
    universal_update.household_fields = ["facility"]
    universal_update.save()
    service = UniversalIndividualUpdateService(universal_update)
    template_file = service.generate_xlsx_template()
    universal_update.refresh_from_db()
    content = template_file.getvalue()
    universal_update.update_file.save("template.xlsx", ContentFile(content))
    universal_update.save()
    universal_update.refresh_from_db()
    wb = openpyxl.load_workbook(universal_update.update_file.path)
    ws = wb.active
    headers = [cell.value for cell in ws[1]]
    admin_col = headers.index("facility_admin_p_code") + 1
    ws.cell(row=2, column=admin_col).value = None
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    universal_update.update_file.save("missing_admin.xlsx", ContentFile(output.getvalue()))
    service = UniversalIndividualUpdateService(universal_update)
    universal_update.clear_logs()
    service.execute()
    universal_update.refresh_from_db()
    individual.refresh_from_db()
    assert "Validation failed" in universal_update.saved_logs
    assert "Column facility_admin_p_code is required when facility is set" in universal_update.saved_logs
    assert individual.household.facility == facility_old


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_update_household_facility_empty_value(
    individual: Individual,
    program: Program,
    admin1: Area,
    facility: Facility,
) -> None:
    # Empty facility cell - validator and handler must short-circuit on None/"",
    # validation passes, ignore_empty_values=True skips the setattr, household stays unchanged.
    individual.household.facility = facility
    individual.household.save()
    facility_old = individual.household.facility
    universal_update = UniversalUpdate(program=program)
    universal_update.unicef_ids = individual.unicef_id
    universal_update.household_fields = ["facility"]
    universal_update.save()
    service = UniversalIndividualUpdateService(universal_update)
    template_file = service.generate_xlsx_template()
    universal_update.refresh_from_db()
    content = template_file.getvalue()
    universal_update.update_file.save("template.xlsx", ContentFile(content))
    universal_update.save()
    universal_update.refresh_from_db()
    wb = openpyxl.load_workbook(universal_update.update_file.path)
    ws = wb.active
    headers = [cell.value for cell in ws[1]]
    facility_col = headers.index("facility") + 1
    ws.cell(row=2, column=facility_col).value = None
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    universal_update.update_file.save("empty.xlsx", ContentFile(output.getvalue()))
    service = UniversalIndividualUpdateService(universal_update)
    universal_update.clear_logs()
    service.execute()
    universal_update.refresh_from_db()
    individual.refresh_from_db()
    assert "Validation failed" not in universal_update.saved_logs
    assert "Validation successful" in universal_update.saved_logs
    assert individual.household.facility == facility_old


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_update_individual_empty_row(
    individual: Individual,
    program: Program,
    admin1: Area,
    admin2: Area,
    document_national_id: Document,
    account_type: AccountType,
    wallet: Account,
) -> None:
    # save old values
    given_name_old = individual.given_name
    sex_old = individual.sex
    birth_date_old = individual.birth_date
    phone_no_old = individual.phone_no
    address_old = individual.household.address
    admin1_old = individual.household.admin1
    size_old = individual.household.size
    returnee_old = individual.household.returnee
    muac_old = individual.flex_fields.get("muac")
    eggs_old = individual.household.flex_fields.get("eggs")
    wallet_number_old = wallet.data.get("phone_number")
    document_number_old = document_national_id.document_number
    universal_update = UniversalUpdate(program=program)
    universal_update.unicef_ids = individual.unicef_id
    universal_update.individual_fields = [
        "given_name",
        "sex",
        "birth_date",
        "phone_no",
    ]
    universal_update.individual_flex_fields_fields = ["muac"]
    universal_update.household_flex_fields_fields = ["eggs"]
    universal_update.household_fields = ["address", "admin1", "size", "returnee"]
    universal_update.save()
    universal_update.document_types.add(DocumentType.objects.first())
    universal_update.account_types.add(AccountType.objects.first())
    service = UniversalIndividualUpdateService(universal_update)
    template_file = service.generate_xlsx_template()
    universal_update.refresh_from_db()
    content = template_file.getvalue()
    universal_update.update_file.save("template.xlsx", ContentFile(content))
    universal_update.save()
    universal_update.refresh_from_db()
    expected_generate_log = "Generating row 0 to 1\nGenerating Finished\n"
    assert universal_update.saved_logs == expected_generate_log
    # empty whole row xlsx template left only unicef id
    wb = openpyxl.load_workbook(universal_update.update_file.path)
    ws = wb.active
    for row in ws.iter_rows(min_row=2, max_row=2):
        for cell in row:
            if cell.column == 1:
                continue
            cell.value = None
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    content = output.getvalue()
    universal_update.update_file.save("testing.xlsx", ContentFile(content))
    service = UniversalIndividualUpdateService(universal_update)
    universal_update.clear_logs()
    service.execute()
    universal_update.refresh_from_db()
    individual.refresh_from_db()
    document_national_id.refresh_from_db()
    wallet.refresh_from_db()
    expected_update_log = """Validating row 0 to 1 Indivduals
Validation successful
Updating row 0 to 1 Individuals
Deduplicating individuals Elasticsearch
Deduplicating documents
Update successful
"""
    assert universal_update.saved_logs == expected_update_log
    assert universal_update.saved_logs == universal_update.logs
    assert individual.given_name == given_name_old
    assert individual.sex == sex_old
    assert individual.birth_date == birth_date_old
    assert individual.phone_no == phone_no_old
    assert individual.household.address == address_old
    assert individual.household.admin1 == admin1_old
    assert document_national_id.document_number == document_number_old
    assert individual.household.size == size_old
    assert individual.household.returnee == returnee_old
    assert individual.flex_fields.get("muac") == muac_old
    assert individual.household.flex_fields.get("eggs") == eggs_old
    assert wallet.data.get("phone_number") == wallet_number_old


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_update_individual_invalid(
    individual: Individual,
    program: Program,
    admin1: Area,
    admin2: Area,
    document_national_id: Document,
    account_type: AccountType,
    wallet: Account,
) -> None:
    # save old values
    given_name_old = individual.given_name
    sex_old = individual.sex
    birth_date_old = individual.birth_date
    phone_no_old = individual.phone_no
    address_old = individual.household.address
    admin1_old = individual.household.admin1
    size_old = individual.household.size
    returnee_old = individual.household.returnee
    muac_old = individual.flex_fields.get("muac")
    eggs_old = individual.household.flex_fields.get("eggs")
    wallet_number_old = wallet.data.get("phone_number")
    document_number_old = document_national_id.document_number
    universal_update = UniversalUpdate(program=program)
    universal_update.unicef_ids = individual.unicef_id
    universal_update.individual_fields = [
        "given_name",
        "sex",
        "birth_date",
        "phone_no",
    ]
    universal_update.individual_flex_fields_fields = ["muac"]
    universal_update.household_flex_fields_fields = ["eggs"]
    universal_update.household_fields = ["address", "admin1", "size", "returnee", "currency"]
    universal_update.save()
    universal_update.document_types.add(DocumentType.objects.first())
    universal_update.account_types.add(AccountType.objects.first())
    service = UniversalIndividualUpdateService(universal_update)
    template_file = service.generate_xlsx_template()
    universal_update.refresh_from_db()
    content = template_file.getvalue()
    universal_update.update_file.save("template.xlsx", ContentFile(content))
    universal_update.save()
    universal_update.refresh_from_db()
    expected_generate_log = "Generating row 0 to 1\nGenerating Finished\n"
    assert universal_update.saved_logs == expected_generate_log
    # put string in every collumn
    wb = openpyxl.load_workbook(universal_update.update_file.path)
    ws = wb.active
    for row in ws.iter_rows(min_row=2, max_row=2):
        for cell in row:
            if cell.column == 1:
                continue
            cell.value = "TEST String"
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    content = output.getvalue()
    universal_update.update_file.save("testing.xlsx", ContentFile(content))
    service = UniversalIndividualUpdateService(universal_update)
    universal_update.clear_logs()
    service.execute()
    universal_update.refresh_from_db()
    individual.refresh_from_db()
    document_national_id.refresh_from_db()
    wallet.refresh_from_db()
    expected_update_log = """Validating row 0 to 1 Indivduals
Validation failed
Row: 2 - Administrative area admin1 with p_code TEST String not found
Row: 2 - TEST String for column size is not a valid integer
Row: 2 - TEST String for column returnee is not a valid boolean allowed values are TRUE or FALSE
Row: 2 - Invalid currency code TEST String
Row: 2 - Invalid value TEST String for column sex allowed values are ['MALE', 'FEMALE', 'OTHER', 'NOT_COLLECTED', 'NOT_ANSWERED']
Row: 2 - TEST String for column birth_date is not a valid date
Row: 2 - TEST String for column phone_no is not a valid phone number
Row: 2 - TEST String for column muac is not a valid integer
Row: 2 - Country not found for field national_id_country_i_c and value TEST String
Row: 2 - Financial institution ID must be a number for field account__mobile__financial_institution_pk
"""  # noqa
    assert universal_update.saved_logs == expected_update_log
    assert universal_update.saved_logs == universal_update.logs
    assert individual.given_name == given_name_old
    assert individual.sex == sex_old
    assert individual.birth_date == birth_date_old
    assert individual.phone_no == phone_no_old
    assert individual.household.address == address_old
    assert individual.household.admin1 == admin1_old
    assert document_national_id.document_number == document_number_old
    assert individual.household.size == size_old
    assert individual.household.returnee == returnee_old
    assert individual.flex_fields.get("muac") == muac_old
    assert individual.household.flex_fields.get("eggs") == eggs_old
    assert wallet.data.get("phone_number") == wallet_number_old


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_update_individual_empty_fields(
    individual: Individual,
    program: Program,
    admin1: Area,
    admin2: Area,
    document_national_id: Document,
    account_type: AccountType,
    wallet: Account,
) -> None:
    universal_update = UniversalUpdate(program=program)
    universal_update.unicef_ids = individual.unicef_id
    universal_update.save()
    service = UniversalIndividualUpdateService(universal_update)
    template_file = service.generate_xlsx_template()
    universal_update.refresh_from_db()
    content = template_file.getvalue()
    universal_update.update_file.save("template.xlsx", ContentFile(content))
    universal_update.save()
    universal_update.refresh_from_db()
    expected_generate_log = "Generating row 0 to 1\nGenerating Finished\n"
    assert universal_update.saved_logs == expected_generate_log
    # empty whole row xlsx template left only unicef id
    wb = openpyxl.load_workbook(universal_update.update_file.path)
    ws = wb.active
    for row in ws.iter_rows(min_row=2, max_row=2):
        for cell in row:
            if cell.column == 1:
                continue
            cell.value = None
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    content = output.getvalue()
    universal_update.update_file.save("testing.xlsx", ContentFile(content))
    service = UniversalIndividualUpdateService(universal_update)
    universal_update.clear_logs()
    service.execute()
    universal_update.refresh_from_db()
    individual.refresh_from_db()
    document_national_id.refresh_from_db()
    wallet.refresh_from_db()
    expected_update_log = """Validating row 0 to 1 Indivduals
Validation successful
Updating row 0 to 1 Individuals
Deduplicating individuals Elasticsearch
Deduplicating documents
Update successful
"""
    assert universal_update.saved_logs == expected_update_log


def test_accounts_validation(
    individual: Individual,
    program: Program,
    admin1: Area,
    admin2: Area,
    document_national_id: Document,
    account_type: AccountType,
    wallet: Account,
) -> None:
    universal_update = UniversalUpdate(program=program)
    universal_update.save()
    universal_update.account_types.add(AccountType.objects.first())
    service = UniversalIndividualUpdateService(universal_update)
    headers = [
        "unicef_id",
        "account__mobile__financial_institution_pk",
        "account__mobile__number",
    ]
    row = [
        individual.unicef_id,
        wallet.financial_institution.id,
        wallet.number,
    ]
    errors = _validate_row(service, headers, row)
    assert errors == []
    row = [
        individual.unicef_id,
        None,  # Missing financial institution
        wallet.number,
    ]
    errors = _validate_row(service, headers, row)
    assert errors == [
        "Row: 2 - Financial institution ID must be provided for account type mobile if any other field is updated"
    ]
    row = [
        individual.unicef_id,
        None,  # Missing financial institution
        None,  # Missing account number
    ]
    errors = _validate_row(service, headers, row)
    assert errors == []


@pytest.fixture
def deprecated_syp() -> Currency:
    return CurrencyFactory(code="SYP", name="Syrian pound Old", vision_code="SYP", active=False)


@pytest.fixture
def household_without_currency() -> Household:
    return HouseholdFactory(currency=None)


def test_validate_currency_valid_code(business_area: object, program: Program, all_currencies: None) -> None:
    assert validate_currency("USD", "currency", Household, business_area, program) is None


def test_validate_currency_unknown_code(business_area: object, program: Program, all_currencies: None) -> None:
    error = validate_currency("ZZZ", "currency", Household, business_area, program)
    assert error == "Invalid currency code ZZZ"


def test_validate_currency_rejects_a_code_with_only_a_deprecated_row(
    business_area: object, program: Program, deprecated_syp: Currency
) -> None:
    error = validate_currency("SYP", "currency", Household, business_area, program)
    assert error == "Invalid currency code SYP"


@pytest.mark.parametrize("value", ["", None])
def test_validate_currency_accepts_a_missing_value(business_area: object, program: Program, value: str | None) -> None:
    assert validate_currency(value, "currency", Household, business_area, program) is None


def test_handle_currency_field_valid_code(
    business_area: object, program: Program, household_with_eur: Household, all_currencies: None
) -> None:
    result = handle_currency_field("USD", "currency", household_with_eur, business_area, program)
    assert result == Currency.objects.get(code="USD")


@pytest.mark.parametrize("value", ["", None])
def test_handle_currency_field_returns_none_for_a_missing_value(
    business_area: object, program: Program, household_with_eur: Household, value: str | None
) -> None:
    assert handle_currency_field(value, "currency", household_with_eur, business_area, program) is None


def test_handle_currency_field_returns_none_for_unknown_code(household_without_currency: Household) -> None:
    household = household_without_currency

    result = handle_currency_field("MISSING", "currency", household, household.business_area, household.program)

    assert result is None


def test_handle_currency_field_returns_none_when_only_deprecated_row_exists(
    household_without_currency: Household, deprecated_syp: Currency
) -> None:
    household = household_without_currency

    result = handle_currency_field("SYP", "currency", household, household.business_area, household.program)

    assert result is None


def test_household_update_currency_eur_to_usd(
    universal_update_for_currency: UniversalUpdate,
    household_with_eur: Household,
    all_currencies: None,
) -> None:
    service = UniversalIndividualUpdateService(universal_update_for_currency)
    service.handle_household_update(("USD",), ["currency"], household_with_eur)
    household_with_eur.save()
    household_with_eur.refresh_from_db()
    assert household_with_eur.currency == Currency.objects.get(code="USD")


def test_household_update_currency_ignore_empty_true(
    universal_update_for_currency: UniversalUpdate,
    household_with_eur: Household,
    all_currencies: None,
) -> None:
    service = UniversalIndividualUpdateService(universal_update_for_currency, ignore_empty_values=True)
    individual = household_with_eur.head_of_household
    errors = _validate_row(service, ["unicef_id", "currency"], [individual.unicef_id, ""])
    assert errors == []
    service.handle_household_update(("",), ["currency"], household_with_eur)
    household_with_eur.save()
    household_with_eur.refresh_from_db()
    assert household_with_eur.currency == Currency.objects.get(code="EUR")


def test_household_update_currency_ignore_empty_false(
    universal_update_for_currency: UniversalUpdate,
    household_with_eur: Household,
) -> None:
    service = UniversalIndividualUpdateService(universal_update_for_currency, ignore_empty_values=False)
    service.handle_household_update(("",), ["currency"], household_with_eur)
    household_with_eur.save()
    household_with_eur.refresh_from_db()
    assert household_with_eur.currency is None


def test_household_update_currency_unknown_blocked_at_validation(
    universal_update_for_currency: UniversalUpdate,
    household_with_eur: Household,
    all_currencies: None,
) -> None:
    service = UniversalIndividualUpdateService(universal_update_for_currency)
    individual = household_with_eur.head_of_household
    errors = _validate_row(service, ["unicef_id", "currency"], [individual.unicef_id, "ZZZ"])
    assert errors == ["Row: 2 - Invalid currency code ZZZ"]
    household_with_eur.refresh_from_db()
    assert household_with_eur.currency == Currency.objects.get(code="EUR")


@pytest.fixture
def syp_pair(db) -> tuple[Currency, Currency]:
    """The post-redenomination layout, built the way the activation migration builds it.

    Deprecating the old row before renaming the new one's code keeps the unique constraints
    satisfied throughout.
    """
    Currency.objects.filter(code="SYP").update(active=False)
    deprecated = CurrencyFactory(code="SYP", name="Syrian pound Old", vision_code="SYP", active=False)
    Currency.objects.filter(vision_code="SYP01").update(code="SYP", active=True)
    active = CurrencyFactory(code="SYP", name="Syrian pound", vision_code="SYP01", active=True)
    return deprecated, active


def test_household_update_currency_moves_household_off_deprecated_row_for_same_code(
    universal_update_for_currency: UniversalUpdate,
    household_with_eur: Household,
    syp_pair: tuple[Currency, Currency],
) -> None:
    deprecated_syp, active_syp = syp_pair
    household_with_eur.currency = deprecated_syp
    household_with_eur.save(update_fields=["currency"])
    service = UniversalIndividualUpdateService(universal_update_for_currency)

    service.handle_household_update(("SYP",), ["currency"], household_with_eur)
    household_with_eur.save()

    household_with_eur.refresh_from_db()
    assert household_with_eur.currency == active_syp


def test_household_update_currency_resolves_active_row_when_code_actually_changes(
    universal_update_for_currency: UniversalUpdate,
    household_with_eur: Household,
    syp_pair: tuple[Currency, Currency],
) -> None:
    _deprecated_syp, active_syp = syp_pair
    service = UniversalIndividualUpdateService(universal_update_for_currency)

    service.handle_household_update(("SYP",), ["currency"], household_with_eur)
    household_with_eur.save()

    household_with_eur.refresh_from_db()
    assert household_with_eur.currency == active_syp


def test_validate_currency_accepts_the_vision_code_alias(
    business_area: object, program: Program, syp_pair: tuple[Currency, Currency], django_assert_num_queries
) -> None:
    with django_assert_num_queries(3):
        error = validate_currency("SYP01", "currency", Household, business_area, program)

    assert error is None


def test_household_update_currency_resolves_the_vision_code_alias_to_the_active_row(
    universal_update_for_currency: UniversalUpdate,
    household_with_eur: Household,
    syp_pair: tuple[Currency, Currency],
    django_assert_num_queries,
) -> None:
    _deprecated_syp, active_syp = syp_pair
    service = UniversalIndividualUpdateService(universal_update_for_currency)
    _ = service.ctx

    with django_assert_num_queries(3):
        service.handle_household_update(("SYP01",), ["currency"], household_with_eur)
    household_with_eur.save()

    household_with_eur.refresh_from_db()
    assert household_with_eur.currency == active_syp


def test_get_generator_handler_renders_currency_code(all_currencies: None) -> None:
    usd = Currency.objects.get(code="USD")
    handler = get_generator_handler(usd)
    assert handler(usd) == "USD"


def test_handle_documents_update_returns_empty_when_document_fields_none(
    universal_update_minimal: UniversalUpdate, individual: Individual
) -> None:
    service = UniversalIndividualUpdateService(universal_update_minimal)
    service.document_fields = None
    documents_to_update, documents_to_create = service.handle_documents_update((), [], individual)
    assert documents_to_update == []
    assert documents_to_create == []


def test_handle_documents_update_creates_new_document(
    universal_update_with_documents: UniversalUpdate,
    individual: Individual,
    national_id_type: DocumentType,
    poland: Country,
) -> None:
    service = UniversalIndividualUpdateService(universal_update_with_documents)
    headers = ["unicef_id", "national_id_no_i_c", "national_id_country_i_c"]
    row = (individual.unicef_id, "NEW-DOC-123", "Poland")
    documents_to_update, documents_to_create = service.handle_documents_update(row, headers, individual)
    assert documents_to_update == []
    assert len(documents_to_create) == 1
    assert documents_to_create[0].document_number == "NEW-DOC-123"
    assert documents_to_create[0].type == national_id_type
    assert documents_to_create[0].country == poland


def test_handle_account_update_creates_new_account(
    universal_update_with_accounts: UniversalUpdate,
    individual: Individual,
    financial_institution: FinancialInstitution,
) -> None:
    service = UniversalIndividualUpdateService(universal_update_with_accounts)
    headers = [
        "unicef_id",
        "account__mobile__financial_institution_pk",
        "account__mobile__number",
        "account__mobile__provider",
    ]
    row = (individual.unicef_id, financial_institution.id, "555000111", "Example Provider")
    service.handle_account_update(row, headers, individual)
    account = Account.objects.get(individual=individual)
    assert account.number == "555000111"
    assert account.data == {"provider": "Example Provider"}
    assert account.financial_institution == financial_institution
    assert account.account_type.key == "mobile"


def test_handle_update_flushes_batch_when_batch_size_reached(
    universal_update_minimal: UniversalUpdate, individual: Individual
) -> None:
    service = UniversalIndividualUpdateService(universal_update_minimal, batch_size=1)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["unicef_id"])
    ws.append([individual.unicef_id])
    with patch(
        "hope.apps.universal_update_script.universal_individual_update_service"
        ".universal_individual_update_service.populate_index"
    ) as populate_index_mock:
        individual_ids = service.handle_update(ws, ["unicef_id"])
    assert individual_ids == [str(individual.id)]
    assert populate_index_mock.call_count == 2  # one flush per chunk, 2 indexes each


def test_handle_update_skips_batch_update_for_chunk_with_only_empty_rows(
    universal_update_minimal: UniversalUpdate,
) -> None:
    service = UniversalIndividualUpdateService(universal_update_minimal, batch_size=1)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["unicef_id"])
    ws.append(["   "])
    with patch(
        "hope.apps.universal_update_script.universal_individual_update_service"
        ".universal_individual_update_service.populate_index"
    ) as populate_index_mock:
        individual_ids = service.handle_update(ws, ["unicef_id"])

    assert individual_ids == []
    populate_index_mock.assert_not_called()


def test_get_individual_row_appends_none_for_missing_document(
    universal_update_with_documents: UniversalUpdate, individual: Individual
) -> None:
    service = UniversalIndividualUpdateService(universal_update_with_documents)
    row = service.get_individual_row(individual)
    assert row == [individual.unicef_id, None, None]


def test_get_individual_row_raises_for_multiple_documents_of_same_type(
    universal_update_with_documents: UniversalUpdate,
    individual: Individual,
    two_national_id_documents: list[Document],
) -> None:
    service = UniversalIndividualUpdateService(universal_update_with_documents)
    with pytest.raises(ValueError, match="Multiple documents found"):
        service.get_individual_row(individual)


def test_get_individual_row_appends_none_for_missing_wallet(
    universal_update_with_accounts: UniversalUpdate, individual: Individual
) -> None:
    service = UniversalIndividualUpdateService(universal_update_with_accounts)
    row = service.get_individual_row(individual)
    assert row == [individual.unicef_id, None, None, None]


def test_get_individual_row_raises_for_multiple_wallets(
    universal_update_with_accounts: UniversalUpdate,
    individual: Individual,
    two_mobile_wallets: list[Account],
) -> None:
    service = UniversalIndividualUpdateService(universal_update_with_accounts)
    with pytest.raises(ValueError, match="Multiple wallets found"):
        service.get_individual_row(individual)


def test_schedule_population_recalculation_queues_single_deduplicated_job(
    individual: Individual, program: Program
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, individual_fields=["sex"])
    service = UniversalIndividualUpdateService(universal_update)

    service.schedule_population_recalculation([str(individual.id), str(individual.id)])

    job = AsyncJob.objects.get(
        action="hope.apps.household.celery_tasks.recalculate_population_fields_async_task_action"
    )
    assert job.config["household_ids"] == [str(individual.household_id)]
    assert job.config["program_id"] == str(program.id)


def test_schedule_population_recalculation_skips_when_no_individuals_processed(program: Program) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, individual_fields=["sex"])
    service = UniversalIndividualUpdateService(universal_update)

    service.schedule_population_recalculation([])

    assert not AsyncJob.objects.filter(
        action="hope.apps.household.celery_tasks.recalculate_population_fields_async_task_action"
    ).exists()


def test_schedule_population_recalculation_skips_without_recalc_fields(
    individual: Individual, program: Program
) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program, individual_fields=["given_name"], household_fields=["address"]
    )
    service = UniversalIndividualUpdateService(universal_update)

    service.schedule_population_recalculation([str(individual.id)])

    assert not AsyncJob.objects.filter(
        action="hope.apps.household.celery_tasks.recalculate_population_fields_async_task_action"
    ).exists()


def test_schedule_population_recalculation_recounts_program_when_relationship_updated(
    individual: Individual, program: Program, django_capture_on_commit_callbacks
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, individual_fields=["relationship"])
    service = UniversalIndividualUpdateService(universal_update)

    with django_capture_on_commit_callbacks(execute=True):
        service.schedule_population_recalculation([str(individual.id)])

    job = AsyncJob.objects.get(action="hope.apps.program.celery_tasks.adjust_program_size_async_task_action")
    assert job.config["program_id"] == str(program.id)


def test_schedule_population_recalculation_skips_program_recount_without_relationship(
    individual: Individual, program: Program, django_capture_on_commit_callbacks
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, individual_fields=["sex"])
    service = UniversalIndividualUpdateService(universal_update)

    with django_capture_on_commit_callbacks(execute=True):
        service.schedule_population_recalculation([str(individual.id)])

    assert not AsyncJob.objects.filter(
        action="hope.apps.program.celery_tasks.adjust_program_size_async_task_action"
    ).exists()


@pytest.fixture
def latin_name_update(individual: Individual, program: Program) -> UniversalUpdate:
    universal_update = UniversalUpdate(program=program)
    universal_update.unicef_ids = individual.unicef_id
    universal_update.individual_fields = ["full_name_latin"]
    universal_update.save()
    template_file = UniversalIndividualUpdateService(universal_update).generate_xlsx_template()
    universal_update.update_file.save("template.xlsx", ContentFile(template_file.getvalue()))
    universal_update.save()
    universal_update.refresh_from_db()
    return universal_update


def _write_column(universal_update: UniversalUpdate, column: str, value: str) -> None:
    wb = openpyxl.load_workbook(universal_update.update_file.path)
    ws = wb.active
    headers = [cell.value for cell in ws[1]]
    ws.cell(row=2, column=headers.index(column) + 1, value=value)
    output = BytesIO()
    wb.save(output)
    universal_update.update_file.save("update.xlsx", ContentFile(output.getvalue()))


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_update_individual_latin_name_stored_as_provided(
    individual: Individual, latin_name_update: UniversalUpdate
) -> None:
    _write_column(latin_name_update, "full_name_latin", "Anna Kovalska")

    UniversalIndividualUpdateService(latin_name_update).execute()

    individual.refresh_from_db()
    latin_name_update.refresh_from_db()
    assert individual.full_name_latin == "Anna Kovalska"
    assert "Update successful" in latin_name_update.saved_logs


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_update_individual_latin_name_stored_normalized(
    individual: Individual, latin_name_update: UniversalUpdate
) -> None:
    _write_column(latin_name_update, "full_name_latin", "  Anna \t\xa0 Kovalska ")

    UniversalIndividualUpdateService(latin_name_update).execute()

    individual.refresh_from_db()
    latin_name_update.refresh_from_db()
    assert individual.full_name_latin == "Anna Kovalska"
    assert "Update successful" in latin_name_update.saved_logs


def test_update_individual_latin_name_rejects_non_latin_value(
    individual: Individual, latin_name_update: UniversalUpdate
) -> None:
    _write_column(latin_name_update, "full_name_latin", "Анна Ковальська")

    UniversalIndividualUpdateService(latin_name_update).execute()

    individual.refresh_from_db()
    latin_name_update.refresh_from_db()
    assert individual.full_name_latin is None
    assert (
        "Row: 2 - Invalid value Анна Ковальська for column full_name_latin: "
        "Only ASCII letters, spaces, hyphens, and apostrophes are allowed."
    ) in latin_name_update.saved_logs
    assert "Validation failed" in latin_name_update.saved_logs


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", None),
        (None, None),
        ("Anna O'Neil-Kovalska", None),
        ("  Anna Kovalska", None),
        ("Anna Kovalska  ", None),
        ("Anna   Kovalska", None),
        ("Anna\nKovalska", None),
        ("Anna\tKovalska", None),
        ("Anna\xa0Kovalska", None),
        (
            "Anna--Kovalska",
            (
                "Invalid value Anna--Kovalska for column full_name_latin: "
                "Only ASCII letters, spaces, hyphens, and apostrophes are allowed."
            ),
        ),
        (
            "Anna'''Kovalska",
            (
                "Invalid value Anna'''Kovalska for column full_name_latin: "
                "Only ASCII letters, spaces, hyphens, and apostrophes are allowed."
            ),
        ),
        (
            "Anna - ' - Kovalska",
            (
                "Invalid value Anna - ' - Kovalska for column full_name_latin: "
                "Only ASCII letters, spaces, hyphens, and apostrophes are allowed."
            ),
        ),
        (
            "Anna1",
            (
                "Invalid value Anna1 for column full_name_latin: "
                "Only ASCII letters, spaces, hyphens, and apostrophes are allowed."
            ),
        ),
    ],
)
def test_validate_latin_name(business_area: object, program: Program, value: str | None, expected: str | None) -> None:
    assert validate_latin_name(value, "full_name_latin", Individual, business_area, program) == expected


def test_handle_update_rejects_an_individual_without_a_household(
    universal_update_minimal: UniversalUpdate, individual: Individual
) -> None:
    # `execute()` never reaches this -- `validate()` aborts first. Called on its own, the guard
    # names the problem instead of letting a None reach bulk_update.
    individual.household = None
    individual.save(update_fields=["household"])
    service = UniversalIndividualUpdateService(universal_update_minimal, batch_size=1)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["unicef_id"])
    ws.append([individual.unicef_id])

    with pytest.raises(ValueError, match=f"Household not found for individual with unicef_id {individual.unicef_id}"):
        service.handle_update(ws, ["unicef_id"])


@pytest.mark.parametrize("value", ["", None])
def test_validate_country_accepts_empty(business_area: object, program: Program, value: str | None) -> None:
    ctx = _build_validation_context(business_area, program)
    assert validate_country(value, "country_origin", Household, business_area, program, ctx=ctx) is None


def test_validate_country_accepts_existing_country(business_area: object, program: Program, poland: Country) -> None:
    ctx = _build_validation_context(business_area, program)
    assert validate_country("Poland", "country_origin", Household, business_area, program, ctx=ctx) is None


def test_validate_country_rejects_unknown_country(business_area: object, program: Program) -> None:
    ctx = _build_validation_context(business_area, program)
    error = validate_country("Atlantis", "country_origin", Household, business_area, program, ctx=ctx)
    assert error == "Country not found for column country_origin and value Atlantis"


def test_handle_country_field_resolves_country_or_none(
    business_area: object, program: Program, individual: Individual, poland: Country
) -> None:
    ctx = _build_validation_context(business_area, program)
    assert handle_country_field(None, "country_origin", individual.household, business_area, program, ctx=ctx) is None
    assert handle_country_field("", "country_origin", individual.household, business_area, program, ctx=ctx) is None
    assert (
        handle_country_field("Poland", "country_origin", individual.household, business_area, program, ctx=ctx)
        == poland
    )


def test_handle_facility_field_resolves_facility_with_ctx(
    business_area: object, program: Program, individual: Individual, facility: Facility
) -> None:
    ctx = _build_validation_context(business_area, program)
    assert (
        handle_facility_field(
            facility.name,
            "facility",
            individual.household,
            business_area,
            program,
            ctx=ctx,
            admin_p_code=facility.admin_area.p_code,
        )
        == facility
    )


def test_get_generator_handler_renders_country_name_and_list(poland: Country) -> None:
    assert get_generator_handler(poland)(poland) == "Poland"
    assert get_generator_handler(["SEEING", "HEARING"])(["SEEING", "HEARING"]) == "SEEING,HEARING"


@pytest.mark.parametrize("value", ["", None])
def test_validate_email_accepts_empty(business_area: object, program: Program, value: str | None) -> None:
    assert validate_email(value, "email", Individual, business_area, program) is None


def test_validate_email_accepts_valid_address(business_area: object, program: Program) -> None:
    assert validate_email("person@example.org", "email", Individual, business_area, program) is None


def test_validate_email_rejects_invalid_address(business_area: object, program: Program) -> None:
    error = validate_email("not-an-email", "email", Individual, business_area, program)
    assert error == "not-an-email for column email is not a valid email address"


@pytest.mark.parametrize("value", ["", None, "2024-05-01"])
def test_validate_date_accepts_empty_and_valid_date(business_area: object, program: Program, value: str | None) -> None:
    assert validate_date(value, "first_registration_date", Individual, business_area, program) is None


def test_validate_date_rejects_invalid_string_and_type(business_area: object, program: Program) -> None:
    assert (
        validate_date("not-a-date", "first_registration_date", Individual, business_area, program)
        == "not-a-date for column first_registration_date is not a valid date"
    )
    bad_obj = object()
    assert (
        validate_date(bad_obj, "first_registration_date", Individual, business_area, program)
        == f"{bad_obj} for column first_registration_date is not a valid date"
    )


def test_handle_datetime_field_parses_or_returns_none(
    business_area: object, program: Program, individual: Individual
) -> None:
    assert handle_datetime_field(None, "first_registration_date", individual.household, business_area, program) is None
    assert handle_datetime_field("", "first_registration_date", individual.household, business_area, program) is None
    parsed = handle_datetime_field(
        "2024-05-01", "first_registration_date", individual.household, business_area, program
    )
    assert parsed is not None
    assert parsed.year == 2024
    assert parsed.month == 5
    assert parsed.day == 1


@pytest.mark.parametrize("value", ["", None, "1995-03-10"])
def test_validate_birth_date_accepts_empty_and_past_date(
    business_area: object, program: Program, value: str | None
) -> None:
    assert validate_birth_date(value, "birth_date", Individual, business_area, program) is None


def test_validate_birth_date_rejects_future_and_invalid_date(business_area: object, program: Program) -> None:
    assert (
        validate_birth_date("2999-01-01", "birth_date", Individual, business_area, program)
        == "2999-01-01 for column birth_date: Birth date must be in the past"
    )
    assert (
        validate_birth_date("bad-date", "birth_date", Individual, business_area, program)
        == "bad-date for column birth_date is not a valid date"
    )


@pytest.mark.parametrize("value", ["", None, 0, 5, 5.0, " 12 "])
def test_validate_integer_accepts_strict_integers(business_area: object, program: Program, value: Any) -> None:
    assert validate_integer(value, "size", Household, business_area, program) is None


@pytest.mark.parametrize("value", [True, False, 12.7, "12.7", "abc", object()])
def test_validate_integer_rejects_booleans_fractions_and_non_integers(
    business_area: object, program: Program, value: Any
) -> None:
    assert (
        validate_integer(value, "size", Household, business_area, program)
        == f"{value} for column size is not a valid integer"
    )


def test_validate_positive_integer_bounds_household_size(business_area: object, program: Program) -> None:
    assert validate_positive_integer(None, "size", Household, business_area, program) is None
    assert validate_positive_integer(1, "size", Household, business_area, program) is None
    assert (
        validate_positive_integer(0, "size", Household, business_area, program)
        == "0 for column size must be at least 1"
    )
    assert (
        validate_positive_integer(2147483648, "size", Household, business_area, program)
        == "2147483648 for column size must be at most 2147483647"
    )


def test_validate_integer_respects_model_field_bounds(business_area: object, program: Program) -> None:
    assert validate_integer(0, "children_count", Household, business_area, program) is None
    assert validate_integer(40000, "children_count", Household, business_area, program) is None
    assert (
        validate_integer(-1, "children_count", Household, business_area, program)
        == "-1 for column children_count must be at least 0"
    )
    assert validate_integer(0, "age_at_registration", Individual, business_area, program) is None
    assert validate_integer(32767, "age_at_registration", Individual, business_area, program) is None
    assert (
        validate_integer(40000, "age_at_registration", Individual, business_area, program)
        == "40000 for column age_at_registration must be at most 32767"
    )


def test_handle_integer_field_parses_strict_values(
    business_area: object, program: Program, individual: Individual
) -> None:
    assert handle_integer_field(None, "size", individual.household, business_area, program) is None
    assert handle_integer_field(5.0, "size", individual.household, business_area, program) == 5
    assert handle_integer_field(" 7 ", "size", individual.household, business_area, program) == 7


def test_validate_and_handle_multiselect_choices(
    business_area: object, program: Program, individual: Individual
) -> None:
    assert validate_multiselect_choices(None, "observed_disability", Individual, business_area, program) is None
    assert (
        validate_multiselect_choices("SEEING, HEARING", "observed_disability", Individual, business_area, program)
        is None
    )
    assert validate_multiselect_choices(["SEEING"], "observed_disability", Individual, business_area, program) is None
    invalid_error = validate_multiselect_choices(
        "SEEING,UNKNOWN", "observed_disability", Individual, business_area, program
    )
    assert invalid_error is not None
    assert "Invalid value SEEING,UNKNOWN for column observed_disability" in invalid_error
    empty_tokens_error = validate_multiselect_choices(",", "observed_disability", Individual, business_area, program)
    assert empty_tokens_error is not None
    assert handle_multiselect_field(None, "observed_disability", individual, business_area, program) is None
    assert handle_multiselect_field("SEEING, HEARING", "observed_disability", individual, business_area, program) == [
        "SEEING",
        "HEARING",
    ]
    assert handle_multiselect_field(["SEEING"], "observed_disability", individual, business_area, program) == ["SEEING"]


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_update_fixed_core_fields_end_to_end(individual: Individual, program: Program, poland: Country) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        unicef_ids=individual.unicef_id,
        individual_fields=[
            "email",
            "age_at_registration",
            "observed_disability",
            "seeing_disability",
            "first_registration_date",
        ],
        household_fields=[
            "country_origin",
            "children_count",
            "first_registration_date",
        ],
    )
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(
        [
            "unicef_id",
            "email",
            "age_at_registration",
            "observed_disability",
            "seeing_disability",
            "first_registration_date",
            "country_origin",
            "children_count",
            "hh__first_registration_date",
        ]
    )
    ws.append(
        [
            individual.unicef_id,
            "updated@example.org",
            0,
            "SEEING,HEARING",
            "SOME_DIFFICULTY",
            "2024-06-15",
            "Poland",
            0,
            "2024-06-01",
        ]
    )
    buf = BytesIO()
    wb.save(buf)
    universal_update.update_file.save("fixed_core.xlsx", ContentFile(buf.getvalue()))

    UniversalIndividualUpdateService(universal_update).execute()

    individual.refresh_from_db()
    individual.household.refresh_from_db()
    assert individual.email == "updated@example.org"
    assert individual.age_at_registration == 0
    assert list(individual.observed_disability) == ["SEEING", "HEARING"]
    assert individual.seeing_disability == "SOME_DIFFICULTY"
    assert str(individual.first_registration_date) == "2024-06-15"
    assert individual.household.country_origin == poland
    assert individual.household.children_count == 0
    assert individual.household.first_registration_date.date().isoformat() == "2024-06-01"


@pytest.fixture
def subdistrict(poland: Country, district: AreaType) -> AreaType:
    return AreaType.objects.create(name="Subdistrict", parent=district, country=poland, area_level=3)


@pytest.fixture
def village_area_type(poland: Country, subdistrict: AreaType) -> AreaType:
    return AreaType.objects.create(name="Village", parent=subdistrict, country=poland, area_level=4)


@pytest.fixture
def admin3(subdistrict: AreaType, admin2: Area) -> Area:
    return Area.objects.create(name="Kabul1-Sub", area_type=subdistrict, parent=admin2, p_code="AF111501")


@pytest.fixture
def admin4(village_area_type: AreaType, admin3: Area) -> Area:
    return Area.objects.create(name="Kabul1-Vil", area_type=village_area_type, parent=admin3, p_code="AF11150101")


@pytest.fixture
def other_admin1(state: AreaType) -> Area:
    return Area.objects.create(name="Herat", area_type=state, p_code="AF22")


@pytest.fixture
def other_admin2(district: AreaType, other_admin1: Area) -> Area:
    return Area.objects.create(name="Herat1", area_type=district, parent=other_admin1, p_code="AF2215")


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_update_admin_hierarchy_four_levels_valid(
    individual: Individual,
    program: Program,
    admin1: Area,
    admin2: Area,
    admin3: Area,
    admin4: Area,
) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        household_fields=["admin1", "admin2", "admin3", "admin4"],
    )
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["unicef_id", "admin1", "admin2", "admin3", "admin4"])
    ws.append([individual.unicef_id, admin1.p_code, admin2.p_code, admin3.p_code, admin4.p_code])
    buf = BytesIO()
    wb.save(buf)
    universal_update.update_file.save("admins_ok.xlsx", ContentFile(buf.getvalue()))

    UniversalIndividualUpdateService(universal_update).execute()

    individual.household.refresh_from_db()
    assert individual.household.admin1 == admin1
    assert individual.household.admin2 == admin2
    assert individual.household.admin3 == admin3
    assert individual.household.admin4 == admin4


def test_update_admin2_rejects_wrong_level(individual: Individual, program: Program, admin1: Area) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, household_fields=["admin2"])
    service = UniversalIndividualUpdateService(universal_update)

    errors = _validate_row(service, ["unicef_id", "admin2"], [individual.unicef_id, admin1.p_code])

    assert errors == [f"Row: 2 - Administrative area admin2 with p_code {admin1.p_code} has level 1, expected level 2"]


def test_update_admin2_rejects_parent_mismatch_with_incoming_admin1(
    individual: Individual, program: Program, other_admin1: Area, admin2: Area
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, household_fields=["admin1", "admin2"])
    service = UniversalIndividualUpdateService(universal_update)

    errors = _validate_row(
        service,
        ["unicef_id", "admin1", "admin2"],
        [individual.unicef_id, other_admin1.p_code, admin2.p_code],
    )

    assert errors == [
        (
            f"Row: 2 - Administrative area admin2 ({admin2.p_code}) does not belong to "
            f"parent admin1 ({other_admin1.p_code})"
        )
    ]


def test_update_admin2_rejects_parent_mismatch_with_existing_household_admin1(
    individual: Individual, program: Program, admin1: Area, other_admin2: Area
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, household_fields=["admin2"])
    service = UniversalIndividualUpdateService(universal_update)

    errors = _validate_row(service, ["unicef_id", "admin2"], [individual.unicef_id, other_admin2.p_code])

    assert errors == [
        (
            f"Row: 2 - Administrative area admin2 ({other_admin2.p_code}) does not belong to "
            f"parent admin1 ({admin1.p_code})"
        )
    ]


def test_update_admin2_rejects_when_parent_admin1_missing(
    individual: Individual, program: Program, admin2: Area
) -> None:
    individual.household.admin1 = None
    individual.household.save(update_fields=["admin1"])
    universal_update = UniversalUpdate.objects.create(program=program, household_fields=["admin2"])
    service = UniversalIndividualUpdateService(universal_update)

    errors = _validate_row(service, ["unicef_id", "admin2"], [individual.unicef_id, admin2.p_code])

    assert errors == [f"Row: 2 - Administrative area admin2 ({admin2.p_code}) requires parent admin1 to be set"]


def test_update_admin1_clears_existing_lower_levels(
    individual: Individual, program: Program, admin2: Area, other_admin1: Area
) -> None:
    individual.household.admin2 = admin2
    individual.household.save(update_fields=["admin2"])
    universal_update = UniversalUpdate.objects.create(program=program, household_fields=["admin1"])
    service = UniversalIndividualUpdateService(universal_update)

    headers = ["unicef_id", "admin1"]
    assert _validate_row(service, headers, [individual.unicef_id, other_admin1.p_code]) == []

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append([individual.unicef_id, other_admin1.p_code])
    with patch(
        "hope.apps.universal_update_script.universal_individual_update_service"
        ".universal_individual_update_service.populate_index"
    ):
        service.handle_update(ws, headers)

    individual.household.refresh_from_db()
    assert individual.household.admin1 == other_admin1
    assert individual.household.admin2 is None
    assert individual.household.admin3 is None
    assert individual.household.admin4 is None


@pytest.fixture
def flex_attrs_all_types(program: Program) -> dict[str, FlexibleAttribute]:
    dec_attr = FlexibleAttribute.objects.create(
        name="score_dec",
        type=FlexibleAttribute.DECIMAL,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
        label={"English(EN)": "Score"},
    )
    date_attr = FlexibleAttribute.objects.create(
        name="visit_date",
        type=FlexibleAttribute.DATE,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
        label={"English(EN)": "Visit Date"},
    )
    one_attr = FlexibleAttribute.objects.create(
        name="status_one",
        type=FlexibleAttribute.SELECT_ONE,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
        label={"English(EN)": "Status"},
    )
    many_attr = FlexibleAttribute.objects.create(
        name="tags_many",
        type=FlexibleAttribute.SELECT_MANY,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
        label={"English(EN)": "Tags"},
    )
    img_attr = FlexibleAttribute.objects.create(
        name="photo_flex",
        type=FlexibleAttribute.IMAGE,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
        label={"English(EN)": "Photo"},
    )
    c1 = FlexibleAttributeChoice.objects.create(list_name="l1", name="opt_a", label={"English(EN)": "A"})
    c2 = FlexibleAttributeChoice.objects.create(list_name="l1", name="opt_b", label={"English(EN)": "B"})
    one_attr.choices.add(c1, c2)
    many_attr.choices.add(c1, c2)

    pdu_dec_data = PeriodicFieldData.objects.create(
        subtype=PeriodicFieldData.DECIMAL, rounds_names=["R1"], number_of_rounds=1
    )
    pdu_dec = FlexibleAttribute.objects.create(
        name="pdu_dec",
        type=FlexibleAttribute.PDU,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
        program=program,
        pdu_data=pdu_dec_data,
        label={"English(EN)": "PDU Dec"},
    )
    pdu_date_data = PeriodicFieldData.objects.create(
        subtype=PeriodicFieldData.DATE, rounds_names=["R1"], number_of_rounds=1
    )
    pdu_date = FlexibleAttribute.objects.create(
        name="pdu_date",
        type=FlexibleAttribute.PDU,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
        program=program,
        pdu_data=pdu_date_data,
        label={"English(EN)": "PDU Date"},
    )
    pdu_bool_data = PeriodicFieldData.objects.create(
        subtype=PeriodicFieldData.BOOL, rounds_names=["R1"], number_of_rounds=1
    )
    pdu_bool = FlexibleAttribute.objects.create(
        name="pdu_bool",
        type=FlexibleAttribute.PDU,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
        program=program,
        pdu_data=pdu_bool_data,
        label={"English(EN)": "PDU Bool"},
    )
    return {
        "score_dec": dec_attr,
        "visit_date": date_attr,
        "status_one": one_attr,
        "tags_many": many_attr,
        "photo_flex": img_attr,
        "pdu_dec": pdu_dec,
        "pdu_date": pdu_date,
        "pdu_bool": pdu_bool,
    }


def test_validate_flex_field_handles_all_attribute_types(
    business_area: object,
    program: Program,
    flexible_attribute_individual: FlexibleAttribute,
    flexible_attribute_household: FlexibleAttribute,
    flex_attrs_all_types: dict[str, FlexibleAttribute],
) -> None:
    ctx = _build_validation_context(business_area, program)
    assert validate_flex_field(None, "muac", Individual, business_area, program, ctx=ctx) is None
    assert validate_flex_field("missing", "nonexistent_attr", Individual, business_area, program, ctx=ctx) == (
        "Flex field nonexistent_attr not found"
    )
    assert validate_flex_field("pic.jpg", "photo_flex", Individual, business_area, program, ctx=ctx) == (
        "Image flex field photo_flex cannot be updated via Universal Update"
    )
    assert validate_flex_field("42", "muac", Individual, business_area, program, ctx=ctx) is None
    assert validate_flex_field("12.5", "score_dec", Individual, business_area, program, ctx=ctx) is None
    assert validate_flex_field(True, "score_dec", Individual, business_area, program, ctx=ctx) == (
        "True for column score_dec is not a valid decimal"
    )
    assert validate_flex_field("NaN", "score_dec", Individual, business_area, program, ctx=ctx) == (
        "NaN for column score_dec is not a valid decimal"
    )
    assert validate_flex_field("bad", "score_dec", Individual, business_area, program, ctx=ctx) == (
        "bad for column score_dec is not a valid decimal"
    )
    assert validate_flex_field("2024-05-01", "visit_date", Individual, business_area, program, ctx=ctx) is None
    assert validate_flex_field("bad-date", "visit_date", Individual, business_area, program, ctx=ctx) == (
        "bad-date for column visit_date is not a valid date"
    )
    assert validate_flex_field("opt_a", "status_one", Individual, business_area, program, ctx=ctx) is None
    assert validate_flex_field(" opt_a ", "status_one", Individual, business_area, program, ctx=ctx) is None
    assert "Invalid value opt_z for column status_one" in (
        validate_flex_field("opt_z", "status_one", Individual, business_area, program, ctx=ctx) or ""
    )
    assert validate_flex_field("opt_a, opt_b", "tags_many", Household, business_area, program, ctx=ctx) is None
    assert validate_flex_field(["opt_a"], "tags_many", Household, business_area, program, ctx=ctx) is None
    assert "Invalid value opt_z for column tags_many" in (
        validate_flex_field("opt_z", "tags_many", Household, business_area, program, ctx=ctx) or ""
    )
    assert validate_flex_field("hello", "eggs", Household, business_area, program, ctx=ctx) is None
    assert validate_flex_field("3.14", "pdu_dec", Household, business_area, program, ctx=ctx) == (
        "PDU flex field pdu_dec cannot be updated via Universal Update"
    )
    assert validate_flex_field("2024-05-01", "pdu_date", Household, business_area, program, ctx=ctx) == (
        "PDU flex field pdu_date cannot be updated via Universal Update"
    )
    assert validate_flex_field("TRUE", "pdu_bool", Household, business_area, program, ctx=ctx) == (
        "PDU flex field pdu_bool cannot be updated via Universal Update"
    )


def test_handle_flex_field_casts_all_attribute_types(
    business_area: object,
    program: Program,
    individual: Individual,
    flexible_attribute_individual: FlexibleAttribute,
    flexible_attribute_household: FlexibleAttribute,
    flex_attrs_all_types: dict[str, FlexibleAttribute],
) -> None:
    ctx = _build_validation_context(business_area, program)
    hh = individual.household
    assert handle_flex_field(None, "flex_ind__muac", individual, business_area, program, ctx=ctx) is None
    assert handle_flex_field("raw", "flex_ind__unknown", individual, business_area, program, ctx=ctx) == "raw"
    assert handle_flex_field("25", "flex_ind__muac", individual, business_area, program, ctx=ctx) == 25
    assert handle_flex_field("12.5", "flex_ind__score_dec", individual, business_area, program, ctx=ctx) == 12.5
    assert (
        handle_flex_field("2024-05-01", "flex_ind__visit_date", individual, business_area, program, ctx=ctx)
        == "2024-05-01"
    )
    assert handle_flex_field("opt_a, opt_b", "flex_hh__tags_many", hh, business_area, program, ctx=ctx) == [
        "opt_a",
        "opt_b",
    ]
    assert handle_flex_field(" opt_a ", "flex_ind__status_one", individual, business_area, program, ctx=ctx) == "opt_a"
    assert handle_flex_field("NEW", "flex_hh__eggs", hh, business_area, program, ctx=ctx) == "NEW"


def test_validation_context_eliminates_db_queries_in_validators_and_handlers(
    individual: Individual,
    program: Program,
    poland: Country,
    admin1: Area,
    facility: Facility,
    flexible_attribute_individual: FlexibleAttribute,
    django_assert_num_queries,
) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        household_fields=["admin1", "country_origin", "facility"],
        individual_flex_fields_fields=["muac"],
    )
    service = UniversalIndividualUpdateService(universal_update)
    ctx = service.ctx
    assert isinstance(ctx, ValidationContext)

    with django_assert_num_queries(0):
        assert validate_admin(admin1.p_code, "admin1", Household, service.business_area, program, ctx=ctx) is None
        assert (
            handle_admin_field(admin1.p_code, "admin1", individual.household, service.business_area, program, ctx=ctx)
            == admin1
        )
        assert validate_country("Poland", "country_origin", Household, service.business_area, program, ctx=ctx) is None
        assert (
            handle_country_field(
                "Poland", "country_origin", individual.household, service.business_area, program, ctx=ctx
            )
            == poland
        )
        assert (
            validate_facility(
                facility.name,
                "facility",
                Household,
                service.business_area,
                program,
                admin_p_code=admin1.p_code,
                ctx=ctx,
            )
            is None
        )
        assert (
            handle_facility_field(
                facility.name,
                "facility",
                individual.household,
                service.business_area,
                program,
                admin_p_code=admin1.p_code,
                ctx=ctx,
            )
            == facility
        )
        assert validate_flex_field("15", "muac", Individual, service.business_area, program, ctx=ctx) is None


@pytest.fixture
def second_member_in_same_household(individual: Individual) -> Individual:
    return IndividualFactory(
        household=individual.household,
        program=individual.program,
        business_area=individual.business_area,
        registration_data_import=individual.registration_data_import,
        unicef_id="IND-00-0000.0099",
        given_name="Second",
        family_name="Member",
        sex=FEMALE,
        rdi_merge_status=Individual.MERGED,
    )


def test_validate_headers_reports_missing_required_columns(
    program: Program,
    national_id_type: DocumentType,
    account_type: AccountType,
) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        individual_fields=["given_name"],
        household_fields=["facility"],
    )
    universal_update.document_types.add(national_id_type)
    universal_update.account_types.add(account_type)
    service = UniversalIndividualUpdateService(universal_update)

    errors = service.validate_headers(["other_col"])

    assert "Missing required column header: unicef_id" in errors
    assert "Missing required column header: given_name" in errors
    assert "Missing required column header: facility" in errors
    assert "Missing required column header: facility_admin_p_code" in errors
    assert "Missing required column header: national_id_no_i_c" in errors
    assert "Missing required column header: national_id_country_i_c" in errors
    assert "Missing required column header: account__mobile__financial_institution_pk" in errors
    assert "Missing required column header: account__mobile__number" in errors


def test_validate_workbook_and_execute_handle_corrupted_xlsx(program: Program) -> None:
    universal_update = UniversalUpdate.objects.create(program=program)
    universal_update.update_file.save("corrupt.xlsx", ContentFile(b"not a valid zip file"))
    service = UniversalIndividualUpdateService(universal_update)

    assert service.validate_workbook() == ["Invalid or corrupted .xlsx file"]

    universal_update.clear_logs()
    service.execute()
    universal_update.refresh_from_db()
    assert "Validation failed" in universal_update.saved_logs
    assert "Invalid or corrupted .xlsx file" in universal_update.saved_logs


@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_validate_discards_fully_empty_rows_and_updates_valid_rows(individual: Individual, program: Program) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        individual_fields=["given_name"],
    )
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["unicef_id", "given_name"])
    ws.append([None, None])
    ws.append([individual.unicef_id, "Updated Name"])
    buf = BytesIO()
    wb.save(buf)
    universal_update.update_file.save("empty_ids.xlsx", ContentFile(buf.getvalue()))

    service = UniversalIndividualUpdateService(universal_update)
    assert service.validate_workbook() == []
    service.execute()
    individual.refresh_from_db()
    assert individual.given_name == "Updated Name"


def test_validate_reports_rows_with_data_but_missing_unicef_id(individual: Individual, program: Program) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        individual_fields=["given_name"],
    )
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["unicef_id", "given_name"])
    ws.append([None, "Orphan Row"])
    ws.append(["   ", "Whitespace ID"])
    buf = BytesIO()
    wb.save(buf)
    universal_update.update_file.save("missing_ids.xlsx", ContentFile(buf.getvalue()))

    service = UniversalIndividualUpdateService(universal_update)
    assert service.validate_workbook() == [
        "Row: 2 - unicef_id is missing",
        "Row: 3 - unicef_id is missing",
    ]
    service.execute()
    individual.refresh_from_db()
    assert individual.given_name == "Test Name"
    assert "Validation failed" in universal_update.logs


def test_validate_reports_duplicate_unicef_id_explicitly(individual: Individual, program: Program) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, individual_fields=["given_name"])
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["unicef_id", "given_name"])
    ws.append([individual.unicef_id, "First"])
    ws.append([individual.unicef_id, "Second"])
    service = UniversalIndividualUpdateService(universal_update)

    errors = service.validate(ws, ["unicef_id", "given_name"])

    assert errors == [
        f"Row: 2 - Duplicate unicef_id '{individual.unicef_id}' found on rows 2, 3",
        f"Row: 3 - Duplicate unicef_id '{individual.unicef_id}' found on rows 2, 3",
    ]


def test_validate_household_conflicts_distinguishes_blank_matching_and_conflicting_values(
    individual: Individual,
    second_member_in_same_household: Individual,
    program: Program,
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, household_fields=["address", "returnee"])
    service = UniversalIndividualUpdateService(universal_update)
    headers = ["unicef_id", "address", "returnee"]

    # Blank + non-blank -> no conflict
    wb_ok = openpyxl.Workbook()
    ws_ok = wb_ok.active
    ws_ok.append(headers)
    ws_ok.append([individual.unicef_id, "Main St", True])
    ws_ok.append([second_member_in_same_household.unicef_id, None, "TRUE"])
    assert service.validate(ws_ok, headers) == []

    # Distinct non-blank values -> conflict attributed to both rows
    wb_conflict = openpyxl.Workbook()
    ws_conflict = wb_conflict.active
    ws_conflict.append(headers)
    ws_conflict.append([individual.unicef_id, "Main St", "TRUE"])
    ws_conflict.append([second_member_in_same_household.unicef_id, "Other St", "TRUE"])
    errors = service.validate(ws_conflict, headers)

    hh_uid = individual.household.unicef_id
    assert errors == [
        f"Row: 2 - Conflicting household value for address across rows 2, 3 (household {hh_uid})",
        f"Row: 3 - Conflicting household value for address across rows 2, 3 (household {hh_uid})",
    ]


def test_validate_documents_checks_paired_number_and_multiple_existing_docs(
    universal_update_with_documents: UniversalUpdate,
    individual: Individual,
    two_national_id_documents: list[Document],
    poland: Country,
) -> None:
    service = UniversalIndividualUpdateService(universal_update_with_documents)
    headers = ["unicef_id", "national_id_no_i_c", "national_id_country_i_c"]

    missing_num_errors = _validate_row(service, headers, [individual.unicef_id, None, "Poland"])
    assert any("Document number is required for field national_id_no_i_c" in e for e in missing_num_errors)

    dup_doc_errors = _validate_row(service, headers, [individual.unicef_id, "DOC-99", "Poland"])
    assert any("Multiple documents with document type" in e for e in dup_doc_errors)


def test_validate_accounts_accepts_numeric_string_and_rejects_unknown_fi(
    universal_update_with_accounts: UniversalUpdate,
    individual: Individual,
    financial_institution: FinancialInstitution,
) -> None:
    service = UniversalIndividualUpdateService(universal_update_with_accounts)
    headers = [
        "unicef_id",
        "account__mobile__financial_institution_pk",
        "account__mobile__number",
    ]

    assert _validate_row(service, headers, [individual.unicef_id, str(financial_institution.id), "555"]) == []
    unknown_errors = _validate_row(service, headers, [individual.unicef_id, 999999, "555"])
    assert unknown_errors == [
        "Row: 2 - Financial institution with ID 999999 not found for field account__mobile__financial_institution_pk"
    ]


def test_template_columns_and_row_values_align(individual: Individual, program: Program, admin1: Area) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        individual_fields=["given_name"],
        household_fields=["admin1", "size"],
    )
    service = UniversalIndividualUpdateService(universal_update)
    row_dict = dict(zip(service.get_template_columns(), service.get_individual_row(individual), strict=True))

    assert row_dict == {
        "unicef_id": individual.unicef_id,
        "given_name": individual.given_name,
        "admin1": admin1.p_code,
        "size": individual.household.size,
    }


def test_validate_reports_errors_and_missing_individual_or_household(
    individual: Individual,
    program: Program,
    flexible_attribute_individual: FlexibleAttribute,
    flexible_attribute_household: FlexibleAttribute,
) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        individual_fields=["sex"],
        individual_flex_fields_fields=["muac"],
        household_flex_fields_fields=["eggs"],
    )
    service = UniversalIndividualUpdateService(universal_update)
    headers = ["unicef_id", "sex", "flex_ind__muac", "flex_hh__eggs"]
    assert _validate_row(service, headers, [individual.unicef_id, "BAD", 10, "OK"]) != []
    assert _validate_row(service, headers, [individual.unicef_id, "MALE", 10, "OK"]) == []

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append(["IND-MISSING", "MALE", 10, "OK"])
    assert service.validate(ws, headers) == ["Row: 2 - Individual with unicef_id IND-MISSING not found"]

    individual.household = None
    individual.save(update_fields=["household"])
    wb_no_hh = openpyxl.Workbook()
    ws_no_hh = wb_no_hh.active
    ws_no_hh.append(headers)
    ws_no_hh.append([individual.unicef_id, "MALE", 10, "OK"])
    assert service.validate(ws_no_hh, headers) == [
        f"Row: 2 - Household not found for individual with unicef_id {individual.unicef_id}"
    ]


def test_save_log_lines_writes_in_single_query_and_skips_empty(
    program: Program,
    django_assert_num_queries,
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program)
    universal_update.clear_logs()

    with django_assert_num_queries(0):
        universal_update.save_log_lines([])
    assert universal_update.saved_logs == ""

    with django_assert_num_queries(1):
        universal_update.save_log_lines(["Validation failed", "Row: 2 - Bad", "Row: 3 - Worse"])

    universal_update.refresh_from_db()
    assert universal_update.saved_logs == "Validation failed\nRow: 2 - Bad\nRow: 3 - Worse\n"


def test_validate_batches_individual_lookups_and_handles_blank_chunk(
    individual: Individual,
    second_member_in_same_household: Individual,
    program: Program,
    django_assert_num_queries,
) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        individual_fields=["given_name"],
        household_fields=["address"],
    )
    service = UniversalIndividualUpdateService(universal_update, batch_size=100)
    headers = ["unicef_id", "given_name", "address"]

    wb_blank = openpyxl.Workbook()
    ws_blank = wb_blank.active
    ws_blank.append(headers)
    ws_blank.append([None, None, None])
    assert service.validate(ws_blank, headers) == []

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append([individual.unicef_id, "Alice", "Street 1"])
    ws.append([second_member_in_same_household.unicef_id, "Bob", "Street 1"])

    # 1 save_logs + 3 lazy context preloads + 1 batched Individual select_related + 2 prefetches = 7 queries
    with django_assert_num_queries(7):
        assert service.validate(ws, headers) == []


def test_handle_update_merges_multi_member_household_updates_without_blank_overwrite(
    individual: Individual,
    second_member_in_same_household: Individual,
    program: Program,
    flexible_attribute_household: FlexibleAttribute,
) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        individual_fields=["given_name"],
        household_fields=["address", "returnee"],
        household_flex_fields_fields=["eggs"],
    )
    service = UniversalIndividualUpdateService(universal_update, batch_size=100)
    headers = ["unicef_id", "given_name", "address", "returnee", "flex_hh__eggs"]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append([individual.unicef_id, "FirstUpdated", "Merged Street", None, "yes"])
    ws.append([second_member_in_same_household.unicef_id, "SecondUpdated", None, "TRUE", None])

    recorded_household_batches: list[int] = []
    original_bulk_update = Household.objects.bulk_update

    def spy_bulk_update(objs, fields, **kwargs):
        if objs:
            recorded_household_batches.append(len(objs))
        return original_bulk_update(objs, fields, **kwargs)

    with (
        patch.object(Household.objects, "bulk_update", side_effect=spy_bulk_update),
        patch(
            "hope.apps.universal_update_script.universal_individual_update_service"
            ".universal_individual_update_service.populate_index"
        ),
    ):
        processed_ids = service.handle_update(ws, headers)

    assert len(processed_ids) == 2
    assert recorded_household_batches == [1]

    individual.refresh_from_db()
    second_member_in_same_household.refresh_from_db()
    household = individual.household
    household.refresh_from_db()

    assert individual.given_name == "FirstUpdated"
    assert second_member_in_same_household.given_name == "SecondUpdated"
    assert household.address == "Merged Street"
    assert household.returnee is True
    assert household.flex_fields["eggs"] == "yes"


def test_handle_update_recalculates_phone_validity_when_phone_fields_updated(
    individual: Individual,
    program: Program,
) -> None:
    individual.phone_no = "+48501234567"
    individual.phone_no_valid = False
    individual.phone_no_alternative = "not-a-phone"
    individual.phone_no_alternative_valid = True
    individual.save(update_fields=["phone_no", "phone_no_valid", "phone_no_alternative", "phone_no_alternative_valid"])

    universal_update = UniversalUpdate.objects.create(
        program=program,
        individual_fields=["phone_no"],
    )
    service = UniversalIndividualUpdateService(universal_update)
    headers = ["unicef_id", "phone_no"]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append([individual.unicef_id, "+48501234567"])

    with patch(
        "hope.apps.universal_update_script.universal_individual_update_service"
        ".universal_individual_update_service.populate_index"
    ):
        service.handle_update(ws, headers)

    individual.refresh_from_db()
    assert individual.phone_no == "+48501234567"
    assert individual.phone_no_valid is True
    assert individual.phone_no_alternative_valid is False


def test_admin_validator_and_handler_resolve_from_context(
    program: Program,
    admin1: Area,
    individual: Individual,
) -> None:
    ctx = _build_validation_context(program.business_area, program)
    assert validate_admin(admin1.p_code, "admin1", Household, program.business_area, program, ctx=ctx) is None
    assert (
        handle_admin_field(admin1.p_code, "admin1", individual.household, program.business_area, program, ctx=ctx)
        == admin1
    )
    assert handle_admin_field(None, "admin1", individual.household, program.business_area, program, ctx=ctx) is None
    assert handle_admin_field("", "admin1", individual.household, program.business_area, program, ctx=ctx) is None


def test_pdu_flex_field_is_rejected(
    program: Program,
) -> None:
    FlexibleAttribute.objects.create(
        name="pdu_field",
        type=FlexibleAttribute.PDU,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
        label={"English(EN)": "PDU Field"},
    )
    ctx = _build_validation_context(program.business_area, program)

    assert validate_flex_field("raw", "pdu_field", Individual, program.business_area, program, ctx=ctx) == (
        "PDU flex field pdu_field cannot be updated via Universal Update"
    )


def test_validate_reports_header_errors_household_flex_errors_and_multiple_individuals(
    individual: Individual,
    second_member_in_same_household: Individual,
    program: Program,
) -> None:
    FlexibleAttribute.objects.create(
        name="hh_count",
        type=FlexibleAttribute.INTEGER,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
        label={"English(EN)": "HH Count"},
    )
    universal_update = UniversalUpdate.objects.create(
        program=program,
        household_flex_fields_fields=["hh_count"],
    )
    service = UniversalIndividualUpdateService(universal_update)

    # Household flex field validation error
    assert _validate_row(service, ["unicef_id", "flex_hh__hh_count"], [individual.unicef_id, "not_an_int"]) == [
        "Row: 2 - not_an_int for column hh_count is not a valid integer"
    ]

    # Missing required column short-circuits validate()
    wb_missing = openpyxl.Workbook()
    ws_missing = wb_missing.active
    ws_missing.append(["unicef_id"])
    assert service.validate(ws_missing, ["unicef_id"]) == [
        "Missing required column header: flex_hh__hh_count",
    ]

    # Multiple individuals matching same unicef_id
    wb_multi = openpyxl.Workbook()
    ws_multi = wb_multi.active
    headers = ["unicef_id", "flex_hh__hh_count"]
    ws_multi.append(headers)
    ws_multi.append([individual.unicef_id, 5])
    with patch.object(
        service,
        "_fetch_individuals_by_unicef_id",
        return_value={individual.unicef_id: [individual, second_member_in_same_household]},
    ):
        assert service.validate(ws_multi, headers) == [
            f"Row: 2 - Multiple individuals with unicef_id {individual.unicef_id} found"
        ]


def test_model_driven_field_registry_resolves_types_choices_and_overrides(
    business_area: object,
    program: Program,
) -> None:
    assert len(individual_fields) == 36
    assert len(household_fields) == 47
    assert individual_fields["given_name"] == ("given_name", validate_max_length, None)
    assert household_fields["address"] == ("address", validate_max_length, None)
    assert individual_fields["preferred_language"] == ("preferred_language", validate_choices, handle_choices_field)
    assert individual_fields["first_registration_date"] == ("first_registration_date", validate_date, handle_date_field)
    assert household_fields["hh__first_registration_date"] == (
        "first_registration_date",
        validate_date,
        handle_datetime_field,
    )
    assert household_fields["hh__child_hoh"] == ("child_hoh", validate_boolean, handle_boolean_field)
    assert "child_hoh" not in household_fields
    assert household_fields["size"] == ("size", validate_positive_integer, handle_integer_field)
    assert household_fields["children_count"] == ("children_count", validate_integer, handle_integer_field)
    assert _resolve_field_spec(Individual, "id") == (None, None)

    assert validate_choices("en-us", "preferred_language", Individual, business_area, program) is None
    assert validate_choices("invalid-lang", "preferred_language", Individual, business_area, program) is not None
    assert (
        validate_choices("anything", "given_name", Individual, business_area, program)
        == "Invalid value anything for column given_name allowed values are []"
    )


def test_boolean_and_multiselect_primitives_and_strict_phone_validation(
    business_area: object,
    program: Program,
    individual: Individual,
) -> None:
    for raw, expected in [
        (True, True),
        (False, False),
        ("TRUE", True),
        ("true", True),
        ("1", True),
        ("FALSE", False),
        ("false", False),
        ("0", False),
    ]:
        assert validate_boolean(raw, "returnee", Household, business_area, program) is None
        assert handle_boolean_field(raw, "returnee", individual.household, business_area, program) is expected

    assert validate_boolean("yes", "returnee", Household, business_area, program) == (
        "yes for column returnee is not a valid boolean allowed values are TRUE or FALSE"
    )
    assert validate_choices("MALE ", "sex", Individual, business_area, program) is None
    assert handle_choices_field("MALE ", "sex", individual, business_area, program) == "MALE"
    assert (
        validate_multiselect_choices("SEEING; HEARING", "observed_disability", Individual, business_area, program)
        is None
    )
    assert (
        validate_multiselect_choices("seeing; HEARING", "observed_disability", Individual, business_area, program)
        is None
    )
    assert handle_multiselect_field("SEEING; HEARING", "observed_disability", individual, business_area, program) == [
        "SEEING",
        "HEARING",
    ]
    assert handle_multiselect_field("seeing; HEARING", "observed_disability", individual, business_area, program) == [
        "SEEING",
        "HEARING",
    ]
    assert handle_multiselect_field("a, b", "unknown", None, business_area, program) == ["a", "b"]
    # Universal Update keeps strict phone validation (parseable-but-invalid numbers are rejected)
    assert validate_phone_number("+48000000000", "phone_no", Individual, business_area, program) == (
        "+48000000000 for column phone_no is not a valid phone number"
    )


def test_flex_geopoint_validation_uses_shared_primitive(
    business_area: object,
    program: Program,
    individual: Individual,
) -> None:
    FlexibleAttribute.objects.create(
        name="gps_location",
        type=FlexibleAttribute.GEOPOINT,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
        label={"English(EN)": "GPS Location"},
    )
    ctx = _build_validation_context(business_area, program)
    assert validate_flex_field("12.345, -67.89", "gps_location", Household, business_area, program, ctx=ctx) is None
    assert validate_flex_field("bad-geo", "gps_location", Household, business_area, program, ctx=ctx) == (
        "bad-geo for column gps_location is not a valid geopoint"
    )
    assert handle_flex_field(
        "12.345, -67.89", "flex_hh__gps_location", individual.household, business_area, program, ctx=ctx
    ) == [12.345, -67.89]


def test_household_conflict_normalizes_boolean_spellings_by_field_type(
    individual: Individual,
    second_member_in_same_household: Individual,
    program: Program,
    facility: Facility,
    admin1: Area,
) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        household_fields=["returnee", "facility"],
    )
    service = UniversalIndividualUpdateService(universal_update)
    headers = ["unicef_id", "returnee", "facility", "facility_admin_p_code"]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append([individual.unicef_id, "true", facility.name, admin1.p_code])
    ws.append([second_member_in_same_household.unicef_id, 1, facility.name, admin1.p_code])

    assert service.validate(ws, headers) == []

    # Distinct boolean values still conflict
    wb_diff = openpyxl.Workbook()
    ws_diff = wb_diff.active
    ws_diff.append(headers)
    ws_diff.append([individual.unicef_id, "true", facility.name, admin1.p_code])
    ws_diff.append([second_member_in_same_household.unicef_id, 0, facility.name, admin1.p_code])

    errors = service.validate(ws_diff, headers)
    assert any("Conflicting household value for returnee" in e for e in errors)


def test_validate_documents_enforces_document_type_regex_validators_without_extra_queries(
    universal_update_with_documents: UniversalUpdate,
    national_id_type: DocumentType,
    individual: Individual,
    poland: Country,
    django_assert_num_queries,
) -> None:
    DocumentValidator.objects.create(type=national_id_type, regex=r"^NID-\d{4}$")
    service = UniversalIndividualUpdateService(universal_update_with_documents)
    headers = ["unicef_id", "national_id_no_i_c", "national_id_country_i_c"]

    # 1 save_logs save + 1 batched Individual select_related + 2 prefetches (documents, accounts)
    with django_assert_num_queries(4):
        assert _validate_row(service, headers, [individual.unicef_id, "NID-1234", "Poland"]) == []

    with django_assert_num_queries(4):
        errors = _validate_row(service, headers, [individual.unicef_id, "BAD-99", "Poland"])
    assert errors == ["Row: 2 - Document number BAD-99 for field national_id_no_i_c does not match required format"]


def test_fetch_individuals_by_unicef_id_skips_blank_ids(
    universal_update_minimal: UniversalUpdate,
    individual: Individual,
) -> None:
    service = UniversalIndividualUpdateService(universal_update_minimal)
    assert service._fetch_individuals_by_unicef_id([individual.unicef_id]) == {individual.unicef_id: [individual]}

    individual.unicef_id = ""
    individual.save(update_fields=["unicef_id"])
    assert service._fetch_individuals_by_unicef_id([""]) == {}


def test_handle_update_flushes_at_chunk_boundary_with_blank_row_before_members(
    individual: Individual,
    second_member_in_same_household: Individual,
    program: Program,
) -> None:
    other_household = HouseholdFactory(business_area=program.business_area, program=program)
    other_individual = other_household.head_of_household
    other_individual.unicef_id = "IND-OTHER-0001"
    other_individual.save(update_fields=["unicef_id"])
    household = individual.household
    household.address = "Old Address"
    household.save(update_fields=["address"])

    universal_update = UniversalUpdate.objects.create(
        program=program,
        individual_fields=["given_name"],
        household_fields=["address"],
    )
    service = UniversalIndividualUpdateService(universal_update, batch_size=2)
    headers = ["unicef_id", "given_name", "address"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append([None, None, None])
    ws.append([other_individual.unicef_id, "Other", None])
    ws.append([individual.unicef_id, "First", "New Address"])
    ws.append([second_member_in_same_household.unicef_id, "Second", None])

    with patch(
        "hope.apps.universal_update_script.universal_individual_update_service"
        ".universal_individual_update_service.populate_index"
    ):
        processed_ids = service.handle_update(ws, headers)

    assert processed_ids == [
        str(other_individual.id),
        str(individual.id),
        str(second_member_in_same_household.id),
    ]
    individual.refresh_from_db()
    second_member_in_same_household.refresh_from_db()
    household.refresh_from_db()
    assert individual.given_name == "First"
    assert second_member_in_same_household.given_name == "Second"
    assert household.address == "New Address"


def test_shared_household_fields_use_hh_prefix_and_update_independently(
    individual: Individual,
    program: Program,
) -> None:
    household = individual.household
    individual.child_hoh = False
    individual.save(update_fields=["child_hoh"])
    household.child_hoh = False
    household.save(update_fields=["child_hoh"])
    universal_update = UniversalUpdate.objects.create(
        program=program,
        individual_fields=["child_hoh", "first_registration_date"],
        household_fields=["child_hoh", "first_registration_date"],
    )
    service = UniversalIndividualUpdateService(universal_update)
    columns = service.get_template_columns()
    assert len(columns) == len(set(columns))
    assert {"child_hoh", "hh__child_hoh", "first_registration_date", "hh__first_registration_date"} <= set(columns)

    values = {
        "unicef_id": individual.unicef_id,
        "child_hoh": True,
        "first_registration_date": "2024-06-15",
        "hh__child_hoh": False,
        "hh__first_registration_date": "2024-06-01",
    }
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(columns)
    ws.append([values[column] for column in columns])
    assert service.validate(ws, columns) == []

    with patch(
        "hope.apps.universal_update_script.universal_individual_update_service"
        ".universal_individual_update_service.populate_index"
    ):
        service.handle_update(ws, columns)

    individual.refresh_from_db()
    household.refresh_from_db()
    assert individual.child_hoh is True
    assert household.child_hoh is False
    assert individual.first_registration_date.isoformat() == "2024-06-15"
    assert household.first_registration_date.date().isoformat() == "2024-06-01"


def test_template_generation_does_not_build_validation_context(
    individual: Individual,
    program: Program,
) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        unicef_ids=individual.unicef_id,
        individual_fields=["given_name"],
    )
    service = UniversalIndividualUpdateService(universal_update)

    with patch.object(service, "_build_validation_context") as build_context:
        service.generate_xlsx_template()

    build_context.assert_not_called()


def test_validate_reports_charfield_max_length_violation(
    individual: Individual,
    program: Program,
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, household_fields=["zip_code"])
    service = UniversalIndividualUpdateService(universal_update)
    headers = ["unicef_id", "zip_code"]

    assert _validate_row(service, headers, [individual.unicef_id, "123456789012"]) == []
    assert _validate_row(service, headers, [individual.unicef_id, "1234567890123"]) == [
        "Row: 2 - 1234567890123 for column zip_code must be at most 12 characters"
    ]


def test_validate_skips_household_field_without_validator(
    individual: Individual,
    program: Program,
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, household_fields=["address"])
    service = UniversalIndividualUpdateService(universal_update)
    service.household_fields = {"address": ("address", None, None)}

    assert _validate_row(service, ["unicef_id", "address"], [individual.unicef_id, "anything"]) == []


def test_validate_skips_individual_field_without_validator(
    individual: Individual,
    program: Program,
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, individual_fields=["given_name"])
    service = UniversalIndividualUpdateService(universal_update)
    service.individual_fields = {"given_name": ("given_name", None, None)}

    assert _validate_row(service, ["unicef_id", "given_name"], [individual.unicef_id, "anything"]) == []


def test_template_generation_renders_household_datetime_without_timezone_error(
    individual: Individual,
    program: Program,
) -> None:
    household = individual.household
    household.first_registration_date = timezone.now()
    household.save(update_fields=["first_registration_date"])
    household.refresh_from_db()

    universal_update = UniversalUpdate.objects.create(
        program=program,
        unicef_ids=individual.unicef_id,
        household_fields=["first_registration_date"],
    )
    template = UniversalIndividualUpdateService(universal_update).generate_xlsx_template()
    template.seek(0)
    workbook = openpyxl.load_workbook(template, data_only=True)
    ws = workbook.active
    headers = [cell.value for cell in ws[1]]
    row = dict(zip(headers, next(ws.iter_rows(min_row=2, max_row=2, values_only=True)), strict=True))

    assert row["hh__first_registration_date"] == household.first_registration_date.replace(tzinfo=None).isoformat()


def test_template_generation_strips_unicef_ids(
    individual: Individual,
    second_member_in_same_household: Individual,
    program: Program,
) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        unicef_ids=f" {individual.unicef_id} , {second_member_in_same_household.unicef_id} , ",
        individual_fields=["given_name"],
    )
    template = UniversalIndividualUpdateService(universal_update).generate_xlsx_template()
    template.seek(0)
    workbook = openpyxl.load_workbook(template, data_only=True)
    ws = workbook.active
    generated_ids = {row[0] for row in ws.iter_rows(min_row=2, values_only=True)}

    assert generated_ids == {individual.unicef_id, second_member_in_same_household.unicef_id}


def test_numeric_facility_and_admin_lookups_from_excel(
    individual: Individual,
    program: Program,
    state: AreaType,
) -> None:
    numeric_area = Area.objects.create(name="Numeric Area", area_type=state, p_code="12345")
    numeric_facility = FacilityFactory(
        name="77777",
        business_area=program.business_area,
        admin_area=numeric_area,
    )
    ctx = _build_validation_context(program.business_area, program)

    assert validate_admin(12345, "admin1", Household, program.business_area, program, ctx=ctx) is None
    assert (
        handle_admin_field(12345, "admin1", individual.household, program.business_area, program, ctx=ctx)
        == numeric_area
    )
    assert (
        validate_facility(
            77777,
            "facility",
            Household,
            program.business_area,
            program,
            ctx=ctx,
            admin_p_code=12345,
        )
        is None
    )
    assert (
        handle_facility_field(
            77777,
            "facility",
            individual.household,
            program.business_area,
            program,
            ctx=ctx,
            admin_p_code=12345,
        )
        == numeric_facility
    )


def test_handle_datetime_field_preserves_time_from_excel_datetime(
    individual: Individual,
    program: Program,
) -> None:
    aware = datetime(2024, 5, 1, 14, 30, tzinfo=UTC)
    naive = datetime(2024, 5, 1, 14, 30)

    assert (
        handle_datetime_field(aware, "first_registration_date", individual.household, program.business_area, program)
        == aware
    )
    assert handle_datetime_field(
        naive, "first_registration_date", individual.household, program.business_area, program
    ) == naive.replace(tzinfo=UTC)
    parsed = handle_datetime_field(
        "2024-05-01T14:30:00", "first_registration_date", individual.household, program.business_area, program
    )
    assert parsed is not None
    assert parsed.hour == 14


def test_validate_rejects_merged_admin_hierarchy_conflict_across_rows(
    individual: Individual,
    second_member_in_same_household: Individual,
    program: Program,
    admin2: Area,
    other_admin1: Area,
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, household_fields=["admin1", "admin2"])
    service = UniversalIndividualUpdateService(universal_update)
    headers = ["unicef_id", "admin1", "admin2"]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append([individual.unicef_id, other_admin1.p_code, None])
    ws.append([second_member_in_same_household.unicef_id, None, admin2.p_code])

    assert service.validate(ws, headers) == [
        (
            f"Row: 3 - Administrative area admin2 ({admin2.p_code}) does not belong to "
            f"parent admin1 ({other_admin1.p_code})"
        )
    ]


def test_handle_update_applies_merged_admin_values_across_rows(
    individual: Individual,
    second_member_in_same_household: Individual,
    program: Program,
    other_admin1: Area,
    other_admin2: Area,
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program, household_fields=["admin1", "admin2"])
    service = UniversalIndividualUpdateService(universal_update)
    headers = ["unicef_id", "admin1", "admin2"]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append([second_member_in_same_household.unicef_id, None, other_admin2.p_code])
    ws.append([individual.unicef_id, other_admin1.p_code, None])

    assert service.validate(ws, headers) == []
    with patch(
        "hope.apps.universal_update_script.universal_individual_update_service"
        ".universal_individual_update_service.populate_index"
    ):
        service.handle_update(ws, headers)

    individual.household.refresh_from_db()
    assert individual.household.admin1 == other_admin1
    assert individual.household.admin2 == other_admin2


def test_validate_reports_existing_child_mismatch_when_parent_unchanged(
    individual: Individual,
    program: Program,
    admin1: Area,
    other_admin2: Area,
) -> None:
    individual.household.admin1 = admin1
    individual.household.admin2 = other_admin2
    individual.household.save(update_fields=["admin1", "admin2"])
    universal_update = UniversalUpdate.objects.create(program=program, household_fields=["admin1"])
    service = UniversalIndividualUpdateService(universal_update)

    assert _validate_row(service, ["unicef_id", "admin1"], [individual.unicef_id, admin1.p_code]) == [
        (
            f"Row: 2 - Administrative area admin1 ({admin1.p_code}) does not match "
            f"existing child admin2 ({other_admin2.p_code})"
        )
    ]


def test_handle_update_requires_exactly_one_individual(
    universal_update_minimal: UniversalUpdate,
    individual: Individual,
) -> None:
    service = UniversalIndividualUpdateService(universal_update_minimal)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["unicef_id"])
    ws.append(["IND-MISSING"])
    with pytest.raises(ValueError, match="Individual with unicef_id IND-MISSING not found"):
        service.handle_update(ws, ["unicef_id"])

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["unicef_id"])
    ws.append([individual.unicef_id])
    with (
        patch.object(
            service,
            "_fetch_individuals_by_unicef_id",
            return_value={individual.unicef_id: [individual, individual]},
        ),
        pytest.raises(ValueError, match=f"Multiple individuals with unicef_id {individual.unicef_id} found"),
    ):
        service.handle_update(ws, ["unicef_id"])


def test_whole_floats_are_normalized_for_validation_and_flex_handling(
    individual: Individual,
    program: Program,
) -> None:
    choice = FlexibleAttributeChoice.objects.create(list_name="numbers", name="1", label={"English(EN)": "One"})
    numeric_choice = FlexibleAttribute.objects.create(
        name="numeric_choice",
        type=FlexibleAttribute.SELECT_ONE,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
        label={"English(EN)": "Numeric Choice"},
    )
    numeric_choice.choices.add(choice)
    FlexibleAttribute.objects.create(
        name="string_code",
        type=FlexibleAttribute.STRING,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
        label={"English(EN)": "String Code"},
    )
    universal_update = UniversalUpdate.objects.create(
        program=program,
        individual_flex_fields_fields=["numeric_choice", "string_code"],
    )
    service = UniversalIndividualUpdateService(universal_update)
    headers = ["unicef_id", "flex_ind__numeric_choice", "flex_ind__string_code"]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append([individual.unicef_id, 1.0, 123456.0])
    assert service.validate(ws, headers) == []

    with patch(
        "hope.apps.universal_update_script.universal_individual_update_service"
        ".universal_individual_update_service.populate_index"
    ):
        service.handle_update(ws, headers)

    individual.refresh_from_db()
    assert individual.flex_fields["numeric_choice"] == "1"
    assert individual.flex_fields["string_code"] == "123456"


def test_handle_documents_update_uses_document_type_id_without_extra_query(
    individual: Individual,
    program: Program,
    document_national_id: Document,
    django_assert_num_queries,
) -> None:
    universal_update = UniversalUpdate.objects.create(program=program)
    universal_update.document_types.add(document_national_id.type)
    service = UniversalIndividualUpdateService(universal_update)
    headers = ["unicef_id", "national_id_no_i_c", "national_id_country_i_c"]

    with django_assert_num_queries(1):
        documents_to_update, documents_to_create = service.handle_documents_update(
            (individual.unicef_id, "UPDATED-NR", "Poland"), headers, individual
        )

    assert documents_to_create == []
    assert len(documents_to_update) == 1
    assert documents_to_update[0].pk == document_national_id.pk
    assert documents_to_update[0].document_number == "UPDATED-NR"


def test_handle_documents_update_ignores_documents_of_other_types(
    individual: Individual,
    program: Program,
    document_national_id: Document,
) -> None:
    other_type = DocumentType.objects.create(key="other_doc", label="Other Doc")
    universal_update = UniversalUpdate.objects.create(program=program)
    universal_update.document_types.add(other_type)
    service = UniversalIndividualUpdateService(universal_update)
    country = document_national_id.country
    headers = ["unicef_id", "other_doc_no_i_c", "other_doc_country_i_c"]

    documents_to_update, documents_to_create = service.handle_documents_update(
        (individual.unicef_id, "OTHER-1", country.name), headers, individual
    )

    assert documents_to_update == []
    assert len(documents_to_create) == 1
    assert documents_to_create[0].type == other_type


def test_handle_account_update_skips_unchanged_accounts(
    universal_update_with_accounts: UniversalUpdate,
    individual: Individual,
    wallet: Account,
) -> None:
    service = UniversalIndividualUpdateService(universal_update_with_accounts)
    headers = [
        "unicef_id",
        "account__mobile__financial_institution_pk",
        "account__mobile__number",
        "account__mobile__provider",
    ]

    with (
        patch.object(Account, "save") as save_mock,
        patch.object(Account, "update_unique_field") as unique_mock,
    ):
        service.handle_account_update((individual.unicef_id, None, None, None), headers, individual)
    save_mock.assert_not_called()
    unique_mock.assert_not_called()

    with (
        patch.object(Account, "save") as save_mock,
        patch.object(Account, "update_unique_field") as unique_mock,
    ):
        service.handle_account_update(
            (individual.unicef_id, wallet.financial_institution_id, wallet.number, "Example Provider"),
            headers,
            individual,
        )
    save_mock.assert_not_called()
    unique_mock.assert_not_called()


def test_handle_update_with_invalid_admin_value_on_household_without_admins(
    individual: Individual,
    program: Program,
) -> None:
    individual.household.admin1 = None
    individual.household.admin2 = None
    individual.household.admin3 = None
    individual.household.admin4 = None
    individual.household.save(update_fields=["admin1", "admin2", "admin3", "admin4"])
    universal_update = UniversalUpdate.objects.create(program=program, household_fields=["admin1"])
    service = UniversalIndividualUpdateService(universal_update)
    headers = ["unicef_id", "admin1"]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    ws.append([individual.unicef_id, "INVALID"])
    with patch(
        "hope.apps.universal_update_script.universal_individual_update_service"
        ".universal_individual_update_service.populate_index"
    ):
        service.handle_update(ws, headers)

    individual.household.refresh_from_db()
    assert individual.household.admin1 is None


def test_generate_xlsx_template_reuses_fetched_queryset_without_per_row_queries(
    individual: Individual,
    second_member_in_same_household: Individual,
    program: Program,
    document_national_id: Document,
    account_type: AccountType,
    wallet: Account,
) -> None:
    universal_update = UniversalUpdate.objects.create(
        program=program,
        unicef_ids=individual.unicef_id,
        individual_fields=["given_name"],
    )
    universal_update.document_types.add(document_national_id.type)
    universal_update.account_types.add(account_type)
    service = UniversalIndividualUpdateService(universal_update)

    with CaptureQueriesContext(connection) as one_individual_queries:
        service.generate_xlsx_template()

    universal_update.unicef_ids = f"{individual.unicef_id}, {second_member_in_same_household.unicef_id}"
    with CaptureQueriesContext(connection) as two_individuals_queries:
        template = service.generate_xlsx_template()

    assert len(two_individuals_queries.captured_queries) == len(one_individual_queries.captured_queries)
    template.seek(0)
    workbook = openpyxl.load_workbook(template, data_only=True)
    assert workbook.active.max_row == 3
