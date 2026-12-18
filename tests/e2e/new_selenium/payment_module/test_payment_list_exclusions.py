from collections.abc import Callable
import datetime as dt

from dateutil.relativedelta import relativedelta
import pytest

from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.factories import (
    CurrencyFactory,
    DataCollectingTypeFactory,
    DeliveryMechanismFactory,
    FinancialServiceProviderFactory,
    HouseholdFactory,
    IndividualFactory,
    PaymentFactory,
    PaymentListFactory,
)
from extras.test_utils.factories.program import ProgramFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import (
    BeneficiaryGroup,
    BusinessArea,
    DataCollectingType,
    Household,
    Individual,
    PaymentList,
    Program,
)

from .conftest import payment_list_url

pytestmark = pytest.mark.django_db()


def _member(household: Household | None, program: Program, sex: str, age: int) -> Individual:
    return IndividualFactory(
        household=household,
        program=program,
        business_area=program.business_area,
        sex=sex,
        birth_date=dt.date.today() - relativedelta(years=age, months=6),
    )


def _locked_payment_list(business_area: BusinessArea, dct_type: str, beneficiary_group: str) -> PaymentList:
    """LOCKED plan with two households: the first one is excluded by the tests.

    First:  1 female child, 1 female adult, 2 male children, 1 male adult (5 members).
    Second: 4 female children, 1 female adult, 1 male child (6 members).
    """
    program = ProgramFactory(
        status=Program.ACTIVE,
        business_area=business_area,
        data_collecting_type=DataCollectingTypeFactory(type=dct_type),
        beneficiary_group=BeneficiaryGroup.objects.get(name=beneficiary_group),
    )
    delivery_mechanism = DeliveryMechanismFactory(code="cash", name="Cash")
    fsp = FinancialServiceProviderFactory()
    fsp.delivery_mechanisms.set([delivery_mechanism])
    currency = CurrencyFactory(code="PLN")
    payment_list = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        plan_type=PaymentList.PlanType.REGULAR,
        business_area=business_area,
        program_cycle=program.cycles.first(),
        dispersion_start_date=dt.date.today(),
        financial_service_provider=fsp,
        delivery_mechanism=delivery_mechanism,
        currency=currency,
    )
    members = (
        [("MALE", 12), ("MALE", 14), ("FEMALE", 5), ("FEMALE", 30), ("MALE", 30)],
        [("MALE", 2), ("FEMALE", 3), ("FEMALE", 5), ("FEMALE", 7), ("FEMALE", 9), ("FEMALE", 35)],
    )
    for household_members in members:
        (head_sex, head_age), *others = household_members
        head = _member(None, program, head_sex, head_age)
        household = HouseholdFactory(
            head_of_household=head,
            size=len(household_members),
            business_area=business_area,
            program=program,
        )
        for sex, age in others:
            _member(household, program, sex, age)
        PaymentFactory(parent=payment_list, household=household, collector=head, currency=currency, excluded=False)
    payment_list.update_population_count_fields()
    payment_list.update_money_fields()
    return payment_list


@pytest.fixture
def locked_household_payment_list(business_area: BusinessArea) -> PaymentList:
    return _locked_payment_list(business_area, DataCollectingType.Type.STANDARD, "Main Menu")


@pytest.fixture
def locked_people_payment_list(business_area: BusinessArea) -> PaymentList:
    return _locked_payment_list(business_area, DataCollectingType.Type.SOCIAL, "People")


def excluded_household(payment_list: PaymentList) -> Household:
    return payment_list.payment_items.get(household__size=5).household


def household_id(household: Household) -> str:
    return household.unicef_id


def adult_male_member_id(household: Household) -> str:
    return household.individuals.get(sex="MALE", birth_date__lte=dt.date.today() - relativedelta(years=18)).unicef_id


@pytest.mark.parametrize(
    ("payment_list_fixture", "ids_input", "excluded_id", "before", "after"),
    [
        pytest.param(
            "locked_household_payment_list",
            '[data-cy="input-households-ids"] input',
            household_id,
            {
                "Female Children": "5",
                "Female Adults": "2",
                "Male Children": "3",
                "Male Adults": "1",
                "Total Number of Items Groups": "2",
                "Targeted Items": "11",
            },
            {
                "Female Children": "4",
                "Female Adults": "1",
                "Male Children": "1",
                "Male Adults": "0",
                "Total Number of Items Groups": "1",
                "Targeted Items": "6",
            },
            id="households",
        ),
        pytest.param(
            "locked_people_payment_list",
            '[data-cy="input-beneficiaries-ids"] input',
            adult_male_member_id,
            {
                "Female Children": "5",
                "Female Adults": "2",
                "Male Children": "3",
                "Male Adults": "1",
                "Total Number of People": "2",
            },
            {
                "Female Children": "4",
                "Female Adults": "1",
                "Male Children": "1",
                "Male Adults": "0",
                "Total Number of People": "1",
            },
            id="people",
        ),
    ],
)
def test_save_exclusion_updates_payment_list_summary(
    request: pytest.FixtureRequest,
    login: HopeTestBrowser,
    payment_list_fixture: str,
    ids_input: str,
    excluded_id: Callable[[Household], str],
    before: dict[str, str],
    after: dict[str, str],
) -> None:
    payment_list = request.getfixturevalue(payment_list_fixture)
    household = excluded_household(payment_list)
    login.open(payment_list_url(payment_list))
    login.assert_exact_text("LOCKED", 'div[data-cy="status-container"]')
    assert_labels(login, before)

    login.wait_for_element_clickable('button[data-cy="button-create-exclusions"]').click()
    login.type('textarea[data-cy="input-exclusionReason"]', "Reason e2e Test")
    login.type(ids_input, excluded_id(household))
    login.wait_for_element_clickable('button[data-cy="button-apply-exclusions"]').click()
    login.wait_for_element_clickable('button[data-cy="button-save-exclusions"]').click()

    assert_labels(login, after)
    payment_list.refresh_from_db()
    assert payment_list.exclusion_reason == "Reason e2e Test"
    assert list(payment_list.payment_items.filter(excluded=True).values_list("household", flat=True)) == [household.pk]


def test_exclusions_cannot_be_created_for_accepted_payment_list(
    login: HopeTestBrowser,
    accepted_payment_list_without_payments: PaymentList,
) -> None:
    login.open(payment_list_url(accepted_payment_list_without_payments))
    login.assert_exact_text("ACCEPTED", 'div[data-cy="status-container"]')

    login.assert_element_present('button[data-cy="button-create-exclusions"]:disabled')
    login.hover_on_element('span:has(> button[data-cy="button-create-exclusions"])')
    login.assert_exact_text(
        "Items Groups can only be excluded from a Payment List in status open or locked", '[role="tooltip"]'
    )
