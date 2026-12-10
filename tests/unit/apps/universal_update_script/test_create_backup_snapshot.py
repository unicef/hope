from io import BytesIO
import json
from typing import Callable, Tuple

from _pytest.monkeypatch import MonkeyPatch
from django.core.files.base import ContentFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from openpyxl import Workbook
import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    CountryFactory,
    HouseholdFactory,
    IndividualIdentityFactory,
    PartnerFactory,
    ProgramFactory,
)
from hope.apps.household.const import MALE, UNHCR, WFP
from hope.apps.universal_update_script.universal_individual_update_service.create_backup_snapshot import (
    create_and_save_snapshot_chunked,
    create_snapshot_content,
)
from hope.models import Area, AreaType, Country, Individual, Program, UniversalUpdate

pytestmark = pytest.mark.django_db()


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
    return AreaType.objects.create(name="District", parent=state, country=poland)


@pytest.fixture
def admin1(state: AreaType) -> Area:
    return Area.objects.create(name="Kabul", area_type=state, p_code="AF11")


@pytest.fixture
def admin2(district: AreaType) -> Area:
    return Area.objects.create(name="Kabul1", area_type=district, p_code="AF1115")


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


@pytest.fixture
def individuals(program: Program, admin1: Area, admin2: Area) -> Tuple[Individual, Individual]:
    household_1 = HouseholdFactory(
        unicef_id="HH-20-0000.0002",
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        admin1=admin1,
    )
    ind_1 = household_1.head_of_household
    ind_1.unicef_id = "IND-00-0000.0022"
    ind_1.sex = MALE
    ind_1.save(update_fields=["unicef_id", "sex"])

    household_2 = HouseholdFactory(
        unicef_id="HH-20-0000.0003",
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        admin1=admin1,
    )
    ind_2 = household_2.head_of_household
    ind_2.unicef_id = "IND-00-0000.0033"
    ind_2.sex = MALE
    ind_2.save(update_fields=["unicef_id", "sex"])
    return ind_1, ind_2


@pytest.fixture
def individual_with_identities(program: Program) -> Individual:
    household = HouseholdFactory(
        unicef_id="HH-20-0000.0004",
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
    )
    individual = household.head_of_household
    individual.unicef_id = "IND-00-0000.0044"
    individual.save(update_fields=["unicef_id"])
    IndividualIdentityFactory(
        individual=individual,
        partner=PartnerFactory(name=UNHCR),
        number="UNHCR-77",
        country=CountryFactory(iso_code3="UGA"),
    )
    IndividualIdentityFactory(
        individual=individual,
        partner=PartnerFactory(name=WFP),
        number="WFP-88",
        country=CountryFactory(iso_code3="KEN"),
    )
    return individual


def test_snapshot_json_contains_two_households(program: Program, individuals: Tuple[Individual]) -> None:
    log_message: Callable[[str], None] = lambda message_log: None
    backup_data = json.loads(
        create_snapshot_content(log_message, str(program.id), ["IND-00-0000.0022", "IND-00-0000.0033"])
    )
    assert isinstance(backup_data, list)
    assert len(backup_data) == 2


def test_snapshot_json_contains_individual_identities(program: Program, individual_with_identities: Individual) -> None:
    log_message: Callable[[str], None] = lambda message_log: None

    backup_data = json.loads(create_snapshot_content(log_message, str(program.id), ["IND-00-0000.0044"]))

    assert backup_data[0]["individuals"][0]["identities"] == [
        {"partner": "UNHCR", "number": "UNHCR-77", "country": "UGA"},
        {"partner": "WFP", "number": "WFP-88", "country": "KEN"},
    ]


def test_snapshot_json_reads_identity_partner_and_country_without_extra_queries(
    program: Program, individual_with_identities: Individual
) -> None:
    log_message: Callable[[str], None] = lambda message_log: None

    with CaptureQueriesContext(connection) as captured:
        create_snapshot_content(log_message, str(program.id), ["IND-00-0000.0044"])

    partner_queries = [query for query in captured.captured_queries if "account_partner" in query["sql"]]
    country_queries = [query for query in captured.captured_queries if "geo_country" in query["sql"]]
    assert len(partner_queries) == 1
    assert len(country_queries) == 1


def test_snapshot_json_generation_with_mocking(monkeypatch: MonkeyPatch, program: Program) -> None:
    uu = UniversalUpdate.objects.create(program=program, unicef_ids="IND-100")

    wb = Workbook()
    ws = wb.active
    ws.append(["unicef_id"])
    ws.append(["IND-100"])
    excel_bytes = BytesIO()
    wb.save(excel_bytes)
    excel_bytes.seek(0)

    uu.update_file.save("update.xlsx", ContentFile(excel_bytes.read()))
    uu.save()

    captured_unicef_ids = []

    def dummy_create_snapshot_content(log_message: Callable[[str], None], program_id: str, unicef_ids: [str]) -> str:
        captured_unicef_ids.extend(unicef_ids)
        return '{"dummy": "snapshot"}'

    monkeypatch.setattr(
        "hope.apps.universal_update_script.universal_individual_update_service.create_backup_snapshot.create_snapshot_content",
        dummy_create_snapshot_content,
    )
    create_and_save_snapshot_chunked(uu)
    assert captured_unicef_ids == ["IND-100"]
    backup_content = uu.backup_snapshot.read()
    assert backup_content.decode("utf-8") == '{"dummy": "snapshot"}'


def test_snapshot_json_too_many_unicef_ids(program: Program, individuals: Tuple[Individual]) -> None:
    log_message: Callable[[str], None] = lambda message_log: None
    with pytest.raises(Exception, match="Some unicef ids are not in the program"):
        create_snapshot_content(
            log_message,
            str(program.id),
            ["IND-00-0000.0022", "IND-00-0000.0033", "IND-00-0000.0044"],
        )


def test_snapshot_json_generation_no_unicef_id(monkeypatch: MonkeyPatch, program: Program) -> None:
    uu = UniversalUpdate.objects.create(program=program, unicef_ids="IND-100")

    wb = Workbook()
    excel_bytes = BytesIO()
    wb.save(excel_bytes)
    excel_bytes.seek(0)

    uu.update_file.save("update.xlsx", ContentFile(excel_bytes.read()))
    uu.save()

    captured_unicef_ids = []

    def dummy_create_snapshot_content(log_message: Callable[[str], None], program_id: str, unicef_ids: [str]) -> str:
        captured_unicef_ids.extend(unicef_ids)
        return '{"dummy": "snapshot"}'

    monkeypatch.setattr(
        "hope.apps.universal_update_script.universal_individual_update_service.create_backup_snapshot.create_snapshot_content",
        dummy_create_snapshot_content,
    )

    with pytest.raises(Exception, match="The column 'unicef_id' was not found in the header row."):
        create_and_save_snapshot_chunked(uu)


def test_snapshot_discards_empty_unicef_id_rows(monkeypatch: MonkeyPatch, program: Program) -> None:
    uu = UniversalUpdate.objects.create(program=program, unicef_ids="IND-100")

    wb = Workbook()
    ws = wb.active
    ws.append(["unicef_id"])
    ws.append(["  IND-100  "])
    ws.append([None])
    ws.append(["   "])
    ws.append([""])
    excel_bytes = BytesIO()
    wb.save(excel_bytes)
    excel_bytes.seek(0)

    uu.update_file.save("update_with_blanks.xlsx", ContentFile(excel_bytes.read()))
    uu.save()

    captured_unicef_ids: list[str] = []

    def dummy_create_snapshot_content(
        log_message: Callable[[str], None], program_id: str, unicef_ids: list[str]
    ) -> str:
        captured_unicef_ids.extend(unicef_ids)
        return "[]"

    monkeypatch.setattr(
        "hope.apps.universal_update_script.universal_individual_update_service.create_backup_snapshot.create_snapshot_content",
        dummy_create_snapshot_content,
    )
    create_and_save_snapshot_chunked(uu)
    assert captured_unicef_ids == ["IND-100"]


def test_snapshot_content_rejects_duplicate_unicef_ids(program: Program, individuals: Tuple[Individual]) -> None:
    log_message: Callable[[str], None] = lambda message_log: None
    with pytest.raises(ValueError, match=r"Duplicate unicef_ids found in update file: \['IND-00-0000\.0022'\]"):
        create_snapshot_content(
            log_message,
            str(program.id),
            ["IND-00-0000.0022", "IND-00-0000.0022"],
        )


def test_snapshot_content_removes_temporary_file(
    monkeypatch: MonkeyPatch,
    program: Program,
    individuals: Tuple[Individual],
) -> None:
    import os
    import tempfile

    created_paths: list[str] = []
    real_named_temp_file = tempfile.NamedTemporaryFile

    def tracking_named_temp_file(*args, **kwargs):
        handle = real_named_temp_file(*args, **kwargs)
        created_paths.append(handle.name)
        return handle

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", tracking_named_temp_file)

    create_snapshot_content(lambda _msg: None, str(program.id), ["IND-00-0000.0022"])

    assert len(created_paths) == 1
    assert not os.path.exists(created_paths[0])
