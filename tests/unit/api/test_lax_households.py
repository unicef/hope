from collections.abc import Callable

import pytest
from rest_framework import status
from rest_framework.reverse import reverse
from rest_framework.test import APIClient

from extras.test_utils.factories import (
    APITokenFactory,
    AreaFactory,
    AreaTypeFactory,
    BusinessAreaFactory,
    CountryFactory,
    FlexibleAttributeFactory,
    HouseholdFactory,
    PendingIndividualFactory,
    RegistrationDataImportFactory,
    RoleAssignmentFactory,
    RoleFactory,
    UserFactory,
)
from hope.api.endpoints.rdi.stored_images import get_stored_image_directory
from hope.apps.program.collision_detectors import IdentificationKeyCollisionDetector
from hope.models import (
    Area,
    BusinessArea,
    Country,
    Facility,
    FlexibleAttribute,
    Household,
    PendingHousehold,
    PendingIndividual,
    Program,
    RegistrationDataImport,
)
from hope.models.currency import Currency
from hope.models.grant import Grant

pytestmark = pytest.mark.django_db


# ── Core fixtures ──────────────────────────────────────────────────────


@pytest.fixture
def business_area() -> BusinessArea:
    return BusinessAreaFactory(slug="afghanistan")


@pytest.fixture
def rdi(business_area: BusinessArea) -> RegistrationDataImport:
    return RegistrationDataImportFactory(
        business_area=business_area,
        number_of_individuals=0,
        number_of_households=0,
        status=RegistrationDataImport.LOADING,
        program__status=Program.DRAFT,
    )


@pytest.fixture
def program(rdi: RegistrationDataImport) -> Program:
    return rdi.program


@pytest.fixture
def pakistan_country() -> Country:
    return CountryFactory(name="Pakistan", short_name="Pakistan", iso_code2="PK", iso_code3="PAK", iso_num="0586")


@pytest.fixture
def api_client(business_area: BusinessArea) -> APIClient:
    user = UserFactory()
    role = RoleFactory(name="API Role", permissions=[Grant.API_RDI_CREATE.name])
    RoleAssignmentFactory(user=user, role=role, business_area=business_area)
    token = APITokenFactory(user=user, grants=[Grant.API_RDI_CREATE.name])
    token.valid_for.set([business_area])
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Token " + token.key)
    return client


@pytest.fixture
def lax_households_url(business_area: BusinessArea, rdi: RegistrationDataImport) -> str:
    return reverse("api:rdi-push-lax-households", args=[business_area.slug, str(rdi.id)])


@pytest.fixture
def file_directory(rdi: RegistrationDataImport) -> str:
    return get_stored_image_directory(rdi.business_area.slug, rdi.program.code)


@pytest.fixture
def file_prefix(rdi: RegistrationDataImport, file_directory: str) -> str:
    return f"{rdi.program.start_date.year}/{file_directory}"


@pytest.fixture
def stored_image(store_image: Callable[[str], str], file_prefix: str) -> str:
    return store_image(f"{file_prefix}CW_image.png")


@pytest.fixture
def missing_image(file_prefix: str) -> str:
    return f"{file_prefix}does_not_exist.png"


# ── Individual fixtures ────────────────────────────────────────────────


@pytest.fixture
def head_of_household(rdi: RegistrationDataImport) -> PendingIndividual:
    return PendingIndividualFactory(
        individual_id="IND001",
        registration_data_import=rdi,
        program=rdi.program,
        business_area=rdi.business_area,
    )


@pytest.fixture
def keyed_head_of_household(rdi: RegistrationDataImport) -> PendingIndividual:
    return PendingIndividualFactory(
        individual_id="IND003",
        registration_data_import=rdi,
        program=rdi.program,
        business_area=rdi.business_area,
        identification_key="IND-KEY-001",
    )


@pytest.fixture
def primary_collector(rdi: RegistrationDataImport) -> PendingIndividual:
    return PendingIndividualFactory(
        individual_id="IND002",
        registration_data_import=rdi,
        program=rdi.program,
        business_area=rdi.business_area,
    )


@pytest.fixture
def alternate_collector(rdi: RegistrationDataImport) -> PendingIndividual:
    return PendingIndividualFactory(
        individual_id="IND003",
        registration_data_import=rdi,
        program=rdi.program,
        business_area=rdi.business_area,
    )


@pytest.fixture
def second_hoh(rdi: RegistrationDataImport) -> PendingIndividual:
    return PendingIndividualFactory(
        individual_id="IND004",
        registration_data_import=rdi,
        program=rdi.program,
        business_area=rdi.business_area,
    )


# ── Admin area fixtures ───────────────────────────────────────────────


@pytest.fixture
def admin1(afghanistan_country: Country) -> Area:
    admin_type = AreaTypeFactory(country=afghanistan_country, area_level=1)
    return AreaFactory(parent=None, p_code="AF01", area_type=admin_type)


@pytest.fixture
def admin2(admin1: Area, afghanistan_country: Country) -> Area:
    admin_type = AreaTypeFactory(country=afghanistan_country, area_level=2, parent=admin1.area_type)
    return AreaFactory(parent=admin1, p_code="AF0101", area_type=admin_type)


@pytest.fixture
def admin3(admin2: Area, afghanistan_country: Country) -> Area:
    admin_type = AreaTypeFactory(country=afghanistan_country, area_level=3, parent=admin2.area_type)
    return AreaFactory(parent=admin2, p_code="AF010101", area_type=admin_type)


@pytest.fixture
def admin4(admin3: Area, afghanistan_country: Country) -> Area:
    admin_type = AreaTypeFactory(country=afghanistan_country, area_level=4, parent=admin3.area_type)
    return AreaFactory(parent=admin3, p_code="AF01010101", area_type=admin_type)


# ── Collision fixture ──────────────────────────────────────────────────


@pytest.fixture
def collision_program(program: Program) -> Program:
    program.collision_detector = IdentificationKeyCollisionDetector
    program.save(update_fields=["collision_detector"])
    return program


@pytest.fixture
def existing_collision_household(business_area: BusinessArea, collision_program: Program) -> Household:
    return HouseholdFactory(
        business_area=business_area,
        program=collision_program,
        identification_key="COLLISION-KEY-001",
    )


@pytest.fixture
def household_image_flex_attribute() -> FlexibleAttribute:
    return FlexibleAttributeFactory(
        name="household_photo_h_f",
        label={"English(EN)": "Household Photo"},
        type=FlexibleAttribute.IMAGE,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
    )


# ── Tests ──────────────────────────────────────────────────────────────


def test_create_household_success(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    alternate_collector: PendingIndividual,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 3,
        "consent_sharing": ["UNICEF", "PRIVATE_PARTNER"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "alternate_collector_id": alternate_collector.unicef_id,
        "members": [
            head_of_household.unicef_id,
            primary_collector.unicef_id,
            alternate_collector.unicef_id,
        ],
        "originating_id": "KOB#123#123",
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["processed"] == 1
    assert response.data["accepted"] == 1
    assert response.data["errors"] == 0

    household = PendingHousehold.objects.get(id=response.data["results"][0]["pk"])
    assert household.country.iso_code2 == "AF"
    assert household.country_origin.iso_code2 == "AF"
    assert household.size == 3
    assert sorted(household.consent_sharing) == sorted(["UNICEF", "PRIVATE_PARTNER"])
    assert household.village == "Test Village"
    assert household.originating_id == "KOB#123#123"
    assert household.head_of_household == head_of_household
    assert household.primary_collector == primary_collector
    assert household.alternate_collector == alternate_collector


def test_create_multiple_households_success(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    pakistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    alternate_collector: PendingIndividual,
    second_hoh: PendingIndividual,
) -> None:
    payloads = [
        {
            "country": "AF",
            "country_origin": "AF",
            "size": 3,
            "consent_sharing": ["UNICEF"],
            "village": "Village 1",
            "head_of_household_id": head_of_household.unicef_id,
            "primary_collector_id": primary_collector.unicef_id,
            "alternate_collector_id": alternate_collector.unicef_id,
            "members": [head_of_household.unicef_id, primary_collector.unicef_id],
        },
        {
            "country": "PK",
            "country_origin": "AF",
            "size": 1,
            "consent_sharing": ["UNICEF", "PRIVATE_PARTNER"],
            "village": "Village 2",
            "head_of_household_id": second_hoh.unicef_id,
            "primary_collector_id": primary_collector.unicef_id,
            "members": [head_of_household.unicef_id],
        },
    ]

    response = api_client.post(lax_households_url, payloads, format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["processed"] == 2
    assert response.data["accepted"] == 2
    assert response.data["errors"] == 0


def test_create_household_with_validation_errors(
    api_client: APIClient,
    lax_households_url: str,
) -> None:
    payloads = [
        {
            "country": "INVALID_COUNTRY",
            "size": -1,
            "head_of_household_id": "NON_EXISTENT_ID",
            "primary_collector_id": "NON_EXISTENT_ID",
            "members": [],
        },
    ]

    response = api_client.post(lax_households_url, payloads, format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["processed"] == 1
    assert response.data["accepted"] == 0
    assert response.data["errors"] == 1


def test_create_households_mixed_success_and_errors(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
) -> None:
    payloads = [
        {
            "country": "AF",
            "country_origin": "AF",
            "size": 1,
            "consent_sharing": ["UNICEF"],
            "village": "Valid Village",
            "head_of_household_id": head_of_household.unicef_id,
            "primary_collector_id": primary_collector.unicef_id,
            "members": [head_of_household.unicef_id],
        },
        {
            "country": "INVALID_COUNTRY",
            "size": -1,
            "head_of_household_id": "NON_EXISTENT_ID",
            "primary_collector_id": "NON_EXISTENT_ID",
            "members": [],
        },
    ]

    response = api_client.post(lax_households_url, payloads, format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["processed"] == 2
    assert response.data["accepted"] == 1
    assert response.data["errors"] == 1


def test_household_with_admin_areas(
    api_client: APIClient,
    lax_households_url: str,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    alternate_collector: PendingIndividual,
    admin1: Area,
    admin2: Area,
    admin3: Area,
    admin4: Area,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 2,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "alternate_collector_id": alternate_collector.unicef_id,
        "members": [head_of_household.unicef_id, primary_collector.unicef_id],
        "admin1": admin1.p_code,
        "admin2": admin2.p_code,
        "admin3": admin3.p_code,
        "admin4": admin4.p_code,
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["processed"] == 1
    assert response.data["accepted"] == 1
    assert response.data["errors"] == 0

    household = PendingHousehold.objects.get(id=response.data["results"][0]["pk"])
    assert household.admin1 == admin1
    assert household.admin2 == admin2
    assert household.admin3 == admin3
    assert household.admin4 == admin4


def test_colliding_household_is_saved_as_pending_for_merge(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    keyed_head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    existing_collision_household: Household,
    rdi: RegistrationDataImport,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": keyed_head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [keyed_head_of_household.unicef_id],
        "identification_key": "COLLISION-KEY-001",
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 1
    pending_hh = PendingHousehold.objects.get(registration_data_import=rdi, identification_key="COLLISION-KEY-001")
    keyed_head_of_household.refresh_from_db()
    assert keyed_head_of_household.household == pending_hh
    existing_collision_household.refresh_from_db()
    assert existing_collision_household.village != "Test Village"
    assert not rdi.extra_hh_rdis.exists()


def test_create_household_with_consent_sign_references_stored_file(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    stored_image: str,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id],
        "consent_sign": stored_image,
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 1

    household = PendingHousehold.objects.get(id=response.data["results"][0]["pk"])
    assert household.consent_sign.name == stored_image


def test_create_household_with_file_of_another_program_returns_error(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    store_image: Callable[[str], str],
    file_directory: str,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id],
        "consent_sign": store_image("2025/other-area/zz99/CW_hh_1_consent_sign.png"),
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 0
    assert response.data["results"][0]["consent_sign"] == [f"File name must start with '<year>/{file_directory}'."]


def test_create_household_with_missing_consent_sign_file_returns_error(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    missing_image: str,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id],
        "consent_sign": missing_image,
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 0
    assert response.data["errors"] == 1
    assert response.data["results"][0]["consent_sign"] == [f"File '{missing_image}' does not exist in storage."]


def test_create_household_with_empty_consent_sign(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id],
        "consent_sign": "",
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 1
    household = PendingHousehold.objects.get(id=response.data["results"][0]["pk"])
    assert not household.consent_sign


def test_household_with_image_flex_field(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    household_image_flex_attribute: FlexibleAttribute,
    stored_image: str,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id],
        "household_photo": stored_image,
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 1

    household = PendingHousehold.objects.get(id=response.data["results"][0]["pk"])
    assert household.flex_fields["household_photo_h_f"] == stored_image


def test_household_with_missing_image_flex_field_file_returns_error(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    household_image_flex_attribute: FlexibleAttribute,
    missing_image: str,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id],
        "household_photo": missing_image,
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 0
    assert response.data["errors"] == 1
    assert response.data["results"][0] == {
        "flex_fields": {"household_photo_h_f": [f"File '{missing_image}' does not exist in storage."]}
    }


def test_household_with_empty_image_flex_field(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    household_image_flex_attribute: FlexibleAttribute,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id],
        "household_photo": "",
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 1


def test_household_create_validation_facility_area(
    api_client: APIClient,
    lax_households_url: str,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    afghanistan_country: Country,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id],
        "facility_name": "NEW Org",
    }
    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert (
        "This field is required when facility_name is provided." in response.json()["results"][0]["facility_admin_area"]
    )


def test_create_household_with_currency(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    currency_usd: Currency,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id, primary_collector.unicef_id],
        "currency": "USD",
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 1
    assert response.data["errors"] == 0

    household = PendingHousehold.objects.get(id=response.data["results"][0]["pk"])
    assert household.currency == currency_usd
    assert household.currency.code == "USD"


def test_create_household_without_currency_is_null(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id, primary_collector.unicef_id],
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 1
    assert response.data["errors"] == 0

    household = PendingHousehold.objects.get(id=response.data["results"][0]["pk"])
    assert household.currency is None


@pytest.mark.parametrize(("code", "expected_queries"), [("SYP", 15), ("SYP01", 17)])
def test_create_household_resolves_the_currency_code_to_the_active_row(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    currency_syp: Currency,
    code: str,
    expected_queries: int,
    django_assert_num_queries,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id, primary_collector.unicef_id],
        "currency": code,
    }

    with django_assert_num_queries(expected_queries):
        response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    household = PendingHousehold.objects.get(id=response.data["results"][0]["pk"])
    assert household.currency == currency_syp


def test_create_household_with_a_retired_currency_is_rejected(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    currency_retired: Currency,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id, primary_collector.unicef_id],
        "currency": "VEF",
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 0
    assert response.data["results"] == [{"currency": ["Object with code=VEF does not exist."]}]
    assert not PendingHousehold.objects.exists()


def test_household_create_facility(
    api_client: APIClient,
    lax_households_url: str,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    admin1: Area,
    afghanistan_country: Country,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id],
        "facility_name": "NEW Org Lax TEST",
        "facility_admin_area": "AF01",
    }
    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 1
    assert Facility.objects.count() == 1
    assert PendingHousehold.objects.first().facility.name == "NEW ORG LAX TEST"
    assert Facility.objects.first().name == "NEW ORG LAX TEST"
    assert Facility.objects.first().admin_area.p_code == "AF01"


@pytest.fixture
def collector_of_other_business_area() -> PendingIndividual:
    other_business_area = BusinessAreaFactory(name="Ukraine", slug="ukraine", code="0070")
    other_rdi = RegistrationDataImportFactory(
        business_area=other_business_area,
        status=RegistrationDataImport.LOADING,
        program__status=Program.DRAFT,
        program__business_area=other_business_area,
    )
    return PendingIndividualFactory(
        individual_id="IND999",
        registration_data_import=other_rdi,
        program=other_rdi.program,
        business_area=other_business_area,
    )


def test_create_household_with_collector_of_other_business_area_is_denied(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    collector_of_other_business_area: PendingIndividual,
) -> None:
    household_data = {
        "country": "AF",
        "size": 1,
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": collector_of_other_business_area.unicef_id,
        "members": [head_of_household.unicef_id],
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 0
    assert response.data["errors"] == 1
    assert not PendingHousehold.objects.filter(village="Test Village").exists()


@pytest.mark.parametrize("identification_key", ["", "   "])
def test_create_household_with_blank_identification_key_is_rejected(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    rdi: RegistrationDataImport,
    identification_key: str,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 1,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [head_of_household.unicef_id],
        "identification_key": identification_key,
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 0
    assert response.data["errors"] == 1
    assert not PendingHousehold.objects.filter(registration_data_import=rdi).exists()


def test_create_household_with_identification_key_and_member_without_one_is_rejected(
    api_client: APIClient,
    lax_households_url: str,
    afghanistan_country: Country,
    keyed_head_of_household: PendingIndividual,
    head_of_household: PendingIndividual,
    primary_collector: PendingIndividual,
    rdi: RegistrationDataImport,
) -> None:
    household_data = {
        "country": "AF",
        "country_origin": "AF",
        "size": 2,
        "consent_sharing": ["UNICEF"],
        "village": "Test Village",
        "head_of_household_id": keyed_head_of_household.unicef_id,
        "primary_collector_id": primary_collector.unicef_id,
        "members": [keyed_head_of_household.unicef_id, head_of_household.unicef_id],
        "identification_key": "HH-KEY-001",
    }

    response = api_client.post(lax_households_url, [household_data], format="json")

    assert response.status_code == status.HTTP_201_CREATED, str(response.json())
    assert response.data["accepted"] == 0
    assert response.data["errors"] == 1
    assert not PendingHousehold.objects.filter(registration_data_import=rdi).exists()
