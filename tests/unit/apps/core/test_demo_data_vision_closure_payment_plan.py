from decimal import Decimal
from uuid import UUID

import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    CurrencyFactory,
    DeliveryMechanismFactory,
    HouseholdFactory,
    PaymentPlanPurposeFactory,
    ProgramCycleFactory,
    ProgramFactory,
    UserFactory,
)
from hope.apps.core.management.commands.demo_data.payment import generate_vision_closure_payment_plan
from hope.models import BusinessArea, Household, PaymentPlan, Program, User

pytestmark = pytest.mark.django_db


@pytest.fixture
def afghanistan() -> BusinessArea:
    return BusinessAreaFactory(slug="afghanistan", name="Afghanistan")


@pytest.fixture
def root_user() -> User:
    return UserFactory(username="root")


@pytest.fixture
def program(afghanistan: BusinessArea) -> Program:
    program = ProgramFactory(business_area=afghanistan, name="Test Program", status=Program.ACTIVE)
    program.payment_plan_purposes.add(PaymentPlanPurposeFactory())
    ProgramCycleFactory(program=program)
    return program


@pytest.fixture
def household(afghanistan: BusinessArea, program: Program) -> Household:
    return HouseholdFactory(pk=UUID("aa000000-0000-0000-0000-000000000001"), business_area=afghanistan, program=program)


@pytest.fixture
def cash_and_currency() -> None:
    DeliveryMechanismFactory(code="cash", name="Cash")
    CurrencyFactory(code="AFN", name="Afghan Afghani")


def test_generate_vision_closure_payment_plan_creates_reconciled_vision_plan_ready_for_closure(
    root_user: User, household: Household, cash_and_currency: None
) -> None:
    generate_vision_closure_payment_plan()

    payment_plan = PaymentPlan.objects.get(name="Vision Closure Payment Plan")
    assert payment_plan.status == PaymentPlan.Status.READY_FOR_CLOSURE
    assert payment_plan.payment_lists.get().status == "READY_FOR_CLOSURE"
    assert payment_plan.sent_to_vision is True
    assert payment_plan.vision_data["vision_id"] == "999999"
    assert payment_plan.is_reconciled is True
    assert payment_plan.total_delivered_quantity == Decimal("200.00")
