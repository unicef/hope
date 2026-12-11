import pytest

from extras.test_utils.factories import DataCollectingTypeFactory, ProgramFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import BeneficiaryGroup, BusinessArea, DataCollectingType, Program

pytestmark = pytest.mark.django_db()


def create_program(
    business_area: BusinessArea,
    name: str,
    status: str = Program.ACTIVE,
    dct_type: str = DataCollectingType.Type.STANDARD,
    beneficiary_group: str = "Main Menu",
) -> Program:
    return ProgramFactory(
        business_area=business_area,
        name=name,
        status=status,
        data_collecting_type=DataCollectingTypeFactory(type=dct_type),
        beneficiary_group=BeneficiaryGroup.objects.get(name=beneficiary_group),
    )


def programme_url(program: Program) -> str:
    return f"/{program.business_area.slug}/programs/{program.code}/details/{program.code}"


@pytest.fixture
def social_worker_program(business_area: BusinessArea) -> Program:
    return create_program(
        business_area, "Worker Program", dct_type=DataCollectingType.Type.SOCIAL, beneficiary_group="People"
    )


@pytest.fixture
def normal_program(business_area: BusinessArea) -> Program:
    return create_program(business_area, "Normal Program")


@pytest.fixture
def draft_program(business_area: BusinessArea) -> Program:
    return create_program(business_area, "Draft Program", status=Program.DRAFT)


@pytest.fixture
def finished_program(business_area: BusinessArea) -> Program:
    return create_program(business_area, "Finished Program", status=Program.FINISHED)


@pytest.mark.parametrize(
    ("program_fixture", "beneficiary_group"),
    [
        pytest.param("social_worker_program", "People", id="social-worker"),
        pytest.param("normal_program", "Main Menu", id="normal"),
    ],
)
def test_programme_drawer_order(
    request: pytest.FixtureRequest,
    login: HopeTestBrowser,
    program_fixture: str,
    beneficiary_group: str,
) -> None:
    program = request.getfixturevalue(program_fixture)

    login.open(programme_url(program))

    login.assert_exact_text(program.name, 'h5[data-cy="page-header-title"]')
    expected_menu_items = [
        "Country Dashboard",
        "Registration Data Import",
        beneficiary_group,
        "Programme Details",
        "Targeting",
        "Payment Module",
        "Payment Verification",
        "Grievance",
        "Accountability",
        "Programme Users",
        "Programme Log",
    ]
    login.assert_exact_text("\n".join(expected_menu_items), 'div[data-cy="drawer-items"]')


def test_all_programmes_drawer_order(business_area: BusinessArea, login: HopeTestBrowser) -> None:
    login.open(f"/{business_area.slug}/programs/all/list")

    login.assert_exact_text("Programme Management", 'h5[data-cy="page-header-title"]')
    expected_menu_items = [
        "Country Dashboard",
        "Programmes",
        "Managerial Console",
        "Grievance",
        "Activity Log",
        "Country Search",
    ]
    login.assert_exact_text("\n".join(expected_menu_items), 'div[data-cy="drawer-items"]')


@pytest.mark.parametrize("program_fixture", ["draft_program", "finished_program"])
def test_inactive_programme_shows_inactive_subheader(
    request: pytest.FixtureRequest, login: HopeTestBrowser, program_fixture: str
) -> None:
    program = request.getfixturevalue(program_fixture)

    login.open(programme_url(program))

    login.assert_exact_text(program.name, 'h5[data-cy="page-header-title"]')
    login.assert_exact_text("Programme Inactive", 'div[data-cy="program-inactive-subheader"]')


def test_active_programme_has_no_inactive_subheader(normal_program: Program, login: HopeTestBrowser) -> None:
    login.open(programme_url(normal_program))

    login.assert_exact_text(normal_program.name, 'h5[data-cy="page-header-title"]')
    expected_menu_items = [
        "Country Dashboard",
        "Registration Data Import",
        "Main Menu",
        "Programme Details",
        "Targeting",
        "Payment Module",
        "Payment Verification",
        "Grievance",
        "Accountability",
        "Programme Users",
        "Programme Log",
    ]
    login.assert_exact_text("\n".join(expected_menu_items), 'div[data-cy="drawer-items"]')
    login.assert_element_absent('div[data-cy="program-inactive-subheader"]')


@pytest.mark.parametrize("program_fixture", ["draft_program", "finished_program"])
def test_global_program_filter_switches_to_inactive_programme(
    request: pytest.FixtureRequest, login: HopeTestBrowser, program_fixture: str
) -> None:
    program = request.getfixturevalue(program_fixture)

    login.select_global_program(program.name)

    login.assert_exact_text(program.name, 'h5[data-cy="page-header-title"]')
    login.assert_exact_text(program.name, 'button[data-cy="global-program-filter"]')
    login.assert_exact_text("Programme Inactive", 'div[data-cy="program-inactive-subheader"]')


def test_global_program_filter_switches_between_active_and_all_programmes(
    normal_program: Program, login: HopeTestBrowser
) -> None:
    login.select_global_program(normal_program.name)
    login.assert_exact_text(normal_program.name, 'h5[data-cy="page-header-title"]')
    programme_menu_items = [
        "Country Dashboard",
        "Registration Data Import",
        "Main Menu",
        "Programme Details",
        "Targeting",
        "Payment Module",
        "Payment Verification",
        "Grievance",
        "Accountability",
        "Programme Users",
        "Programme Log",
    ]
    login.assert_exact_text("\n".join(programme_menu_items), 'div[data-cy="drawer-items"]')
    login.assert_element_absent('div[data-cy="program-inactive-subheader"]')

    login.select_global_program("All Programmes")

    login.assert_exact_text("Programme Management", 'h5[data-cy="page-header-title"]')
    all_programmes_menu_items = [
        "Country Dashboard",
        "Programmes",
        "Managerial Console",
        "Grievance",
        "Activity Log",
        "Country Search",
    ]
    login.assert_exact_text("\n".join(all_programmes_menu_items), 'div[data-cy="drawer-items"]')
