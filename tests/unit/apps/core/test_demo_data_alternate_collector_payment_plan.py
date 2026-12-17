import pytest

from extras.test_utils.factories import (
    AccountTypeFactory,
    BusinessAreaFactory,
    DeliveryMechanismFactory,
    DocumentTypeFactory,
    ProgramFactory,
    UserFactory,
)
from hope.apps.core.management.commands.demo_data.payment import generate_alternate_collector_payment_plan
from hope.apps.household.const import ROLE_ALTERNATE, ROLE_PRIMARY
from hope.apps.payment.xlsx.xlsx_payment_list_delivery_export_service import XlsxPaymentListDeliveryExportService
from hope.models import AccountType, BusinessArea, DeliveryMechanism, DocumentType, PaymentList, Program, User

pytestmark = pytest.mark.django_db

PAYMENT_PLAN_NAME = "Alternate Collector Export Payment Plan"


@pytest.fixture
def business_area() -> BusinessArea:
    return BusinessAreaFactory(slug="afghanistan", name="Afghanistan")


@pytest.fixture
def root_user() -> User:
    return UserFactory(username="root")


@pytest.fixture
def program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area, name="Test Program", status=Program.ACTIVE)


@pytest.fixture
def tax_id_document_type() -> DocumentType:
    return DocumentTypeFactory(key="tax_id", label="Tax ID")


@pytest.fixture
def bank_account_type() -> AccountType:
    return AccountTypeFactory(key="bank", label="Bank")


@pytest.fixture
def transfer_delivery_mechanism(bank_account_type: AccountType) -> DeliveryMechanism:
    return DeliveryMechanismFactory(code="transfer", name="Transfer", account_type=bank_account_type)


@pytest.mark.parametrize(
    ("collector_type", "expected_collector_columns"),
    [
        pytest.param(
            ROLE_ALTERNATE,
            (
                "ALTPAID Alternate",
                ROLE_ALTERNATE,
                "ALTPAID-ALTERNATE-DOC",
                "ALTPAID-ALTERNATE-ACC",
                "ALTPAID-ALTERNATE-BRANCH",
                "ALTPAID-ALTERNATE-FLEX",
            ),
            id="alternate_collector_paid",
        ),
        pytest.param(
            ROLE_PRIMARY,
            (
                "PRIMPAID Primary",
                ROLE_PRIMARY,
                "PRIMPAID-PRIMARY-DOC",
                "PRIMPAID-PRIMARY-ACC",
                "PRIMPAID-PRIMARY-BRANCH",
                "PRIMPAID-PRIMARY-FLEX",
            ),
            id="primary_collector_paid",
        ),
    ],
)
def test_seeded_plan_exports_the_paid_collectors_own_data(
    root_user: User,
    program: Program,
    tax_id_document_type: DocumentType,
    transfer_delivery_mechanism: DeliveryMechanism,
    collector_type: str,
    expected_collector_columns: tuple[str, ...],
    django_assert_num_queries,
) -> None:
    generate_alternate_collector_payment_plan()

    payment_list = PaymentList.objects.select_related(
        "payment_plan__financial_service_provider", "delivery_mechanism"
    ).get(name=PAYMENT_PLAN_NAME)
    # Each collector type is paid exactly once in the seeded plan; loaded the way the delivery export loads payments.
    payment = payment_list.eligible_payments.select_related(
        "household_snapshot", "currency", "delivery_type", "financial_service_provider", "parent"
    ).get(collector_type=collector_type)
    export_service = XlsxPaymentListDeliveryExportService(payment_list)
    headers = export_service.prepare_headers(
        export_service.get_template(payment_list.financial_service_provider, payment_list.delivery_mechanism)
    )
    with django_assert_num_queries(0):
        row = dict(zip(headers, export_service.get_payment_row(payment), strict=True))

    assert (
        row["collector_name"],
        row["role"],
        row["tax_id"],
        row["number"],
        row["bank_branch"],
        row["payee_note_i_f"],
    ) == expected_collector_columns
