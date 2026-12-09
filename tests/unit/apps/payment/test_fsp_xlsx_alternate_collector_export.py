"""FSP delivery XLSX export must read per-collector values from the collector the payment is made to.

The household has a primary collector and an alternate collector, each with their own account,
document and individual flex field value. A payment made to the alternate collector has to be
exported with the alternate collector's data, not with the primary collector's data that also
sits in the household snapshot.
"""

import pytest

from extras.test_utils.factories import FlexibleAttributeFactory, ProgramFactory
from extras.test_utils.factories.household import (
    DocumentFactory,
    DocumentTypeFactory,
    HouseholdFactory,
    IndividualFactory,
    IndividualRoleInHouseholdFactory,
)
from extras.test_utils.factories.payment import (
    AccountFactory,
    AccountTypeFactory,
    DeliveryMechanismConfigFactory,
    DeliveryMechanismFactory,
    FinancialServiceProviderFactory,
    FinancialServiceProviderXlsxTemplateFactory,
    PaymentFactory,
    PaymentPlanFactory,
)
from hope.apps.household.const import ROLE_ALTERNATE, ROLE_PRIMARY
from hope.apps.payment.services.payment_household_snapshot_service import create_payment_plan_snapshot_data
from hope.apps.payment.xlsx.xlsx_payment_plan_delivery_export_service import XlsxPaymentPlanDeliveryExportService
from hope.models import FinancialServiceProviderXlsxTemplate, FlexibleAttribute

pytestmark = pytest.mark.django_db

FLEX_FIELD_NAME = "payee_note_i_f"
DOCUMENT_TYPE_KEY = "tax_id"

PRIMARY_ACCOUNT_NUMBER = "PRIMARY-ACC-001"
PRIMARY_BANK_BRANCH = "PRIMARY-BRANCH"
PRIMARY_DOCUMENT_NUMBER = "PRIMARY-DOC-001"
PRIMARY_FLEX_VALUE = "PRIMARY-FLEX"

ALTERNATE_ACCOUNT_NUMBER = "ALTERNATE-ACC-002"
ALTERNATE_WALLET_PROVIDER = "ALTERNATE-WALLET"
ALTERNATE_DOCUMENT_NUMBER = "ALTERNATE-DOC-002"
ALTERNATE_FLEX_VALUE = "ALTERNATE-FLEX"

PRIMARY_ACCOUNT_HEADERS = ["bank_branch", "financial_institution_name", "financial_institution_pk", "number"]
ALTERNATE_ACCOUNT_HEADERS = ["financial_institution_name", "financial_institution_pk", "number", "wallet_provider"]

PRIMARY_PAYMENT_ROW = {
    "role": ROLE_PRIMARY,
    FLEX_FIELD_NAME: PRIMARY_FLEX_VALUE,
    DOCUMENT_TYPE_KEY: PRIMARY_DOCUMENT_NUMBER,
    "bank_branch": PRIMARY_BANK_BRANCH,
    "number": PRIMARY_ACCOUNT_NUMBER,
    "financial_institution_name": "",
    "financial_institution_pk": "",
}
ALTERNATE_PAYMENT_ROW = {
    "role": ROLE_ALTERNATE,
    FLEX_FIELD_NAME: ALTERNATE_FLEX_VALUE,
    DOCUMENT_TYPE_KEY: ALTERNATE_DOCUMENT_NUMBER,
    "wallet_provider": ALTERNATE_WALLET_PROVIDER,
    "number": ALTERNATE_ACCOUNT_NUMBER,
    "financial_institution_name": "",
    "financial_institution_pk": "",
}

# The alternate payee's payment is created first, so it comes first by unicef_id. jsonb returns object keys
# shortest first, so its keys are followed by the one the primary payee's account adds.
MIXED_PLAN_ACCOUNT_HEADERS = [
    "number",
    "wallet_provider",
    "financial_institution_pk",
    "financial_institution_name",
    "bank_branch",
]
MIXED_PLAN_ALTERNATE_PAYEE_ROW = {
    "number": ALTERNATE_ACCOUNT_NUMBER,
    "wallet_provider": ALTERNATE_WALLET_PROVIDER,
    "financial_institution_pk": "",
    "financial_institution_name": "",
    "bank_branch": "",
}
MIXED_PLAN_PRIMARY_PAYEE_ROW = {
    "number": PRIMARY_ACCOUNT_NUMBER,
    "wallet_provider": "",
    "financial_institution_pk": "",
    "financial_institution_name": "",
    "bank_branch": PRIMARY_BANK_BRANCH,
}

# With a delivery mechanism config, a payee without an account gets only the required fields, while a payee with
# an account also gets the number and financial institution fields.
DELIVERY_REQUIRED_FIELDS = ["phone_no", "provider"]
REQUIRED_FIELDS_PLAN_ACCOUNT_HEADERS = [
    "phone_no",
    "provider",
    "financial_institution_pk",
    "financial_institution_name",
    "number",
]


@pytest.fixture
def program():
    return ProgramFactory()


@pytest.fixture
def account_type():
    return AccountTypeFactory(key="mobile_wallet", label="Mobile Wallet")


@pytest.fixture
def delivery_mechanism(account_type):
    return DeliveryMechanismFactory(code="mobile_money", name="Mobile Money", account_type=account_type)


@pytest.fixture
def fsp(delivery_mechanism):
    return FinancialServiceProviderFactory(delivery_mechanisms=[delivery_mechanism])


@pytest.fixture
def payment_plan(program, fsp, delivery_mechanism):
    return PaymentPlanFactory(
        program_cycle=program.cycles.first(),
        financial_service_provider=fsp,
        delivery_mechanism=delivery_mechanism,
    )


@pytest.fixture
def household(program):
    return HouseholdFactory(
        program=program,
        business_area=program.business_area,
        head_of_household__flex_fields={FLEX_FIELD_NAME: PRIMARY_FLEX_VALUE},
    )


@pytest.fixture
def primary_collector(household):
    return household.head_of_household


@pytest.fixture
def alternate_collector(household):
    individual = IndividualFactory(household=household, flex_fields={FLEX_FIELD_NAME: ALTERNATE_FLEX_VALUE})
    IndividualRoleInHouseholdFactory(household=household, individual=individual, role=ROLE_ALTERNATE)
    return individual


@pytest.fixture
def document_type():
    return DocumentTypeFactory(key=DOCUMENT_TYPE_KEY, label="Tax ID")


@pytest.fixture
def primary_document(primary_collector, document_type):
    return DocumentFactory(individual=primary_collector, type=document_type, document_number=PRIMARY_DOCUMENT_NUMBER)


@pytest.fixture
def alternate_document(alternate_collector, document_type):
    return DocumentFactory(
        individual=alternate_collector, type=document_type, document_number=ALTERNATE_DOCUMENT_NUMBER
    )


@pytest.fixture
def primary_account(primary_collector, account_type):
    return AccountFactory(
        individual=primary_collector,
        account_type=account_type,
        number=PRIMARY_ACCOUNT_NUMBER,
        data={"bank_branch": PRIMARY_BANK_BRANCH},
    )


@pytest.fixture
def alternate_account(alternate_collector, account_type):
    return AccountFactory(
        individual=alternate_collector,
        account_type=account_type,
        number=ALTERNATE_ACCOUNT_NUMBER,
        data={"wallet_provider": ALTERNATE_WALLET_PROVIDER},
    )


@pytest.fixture
def flexible_attribute():
    return FlexibleAttributeFactory(
        name=FLEX_FIELD_NAME,
        type=FlexibleAttribute.STRING,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
    )


@pytest.fixture
def payment(request, payment_plan, household, primary_collector, alternate_collector, fsp, delivery_mechanism):
    collector_by_type = {ROLE_PRIMARY: primary_collector, ROLE_ALTERNATE: alternate_collector}
    return PaymentFactory(
        parent=payment_plan,
        household=household,
        collector=collector_by_type[request.param],
        collector_type=request.param,
        financial_service_provider=fsp,
        delivery_type=delivery_mechanism,
    )


@pytest.fixture
def exported_payments(payment_plan):
    # Loaded the way the delivery export loads them, so building a row does not lazy-load related objects.
    return payment_plan.eligible_payments.select_related(
        "household_snapshot", "currency", "delivery_type", "financial_service_provider", "parent"
    ).order_by("unicef_id")


@pytest.fixture
def payment_with_snapshot(payment_plan, payment, exported_payments):
    create_payment_plan_snapshot_data(payment_plan)
    return exported_payments.get(pk=payment.pk)


@pytest.fixture
def payment_with_accounts_in_snapshot(payment_plan, payment, exported_payments, primary_account, alternate_account):
    create_payment_plan_snapshot_data(payment_plan)
    return exported_payments.get(pk=payment.pk)


@pytest.fixture
def payment_with_documents_in_snapshot(payment_plan, payment, exported_payments, primary_document, alternate_document):
    create_payment_plan_snapshot_data(payment_plan)
    return exported_payments.get(pk=payment.pk)


@pytest.fixture
def payment_with_accounts_and_documents_in_snapshot(
    payment_plan, payment, exported_payments, primary_account, alternate_account, primary_document, alternate_document
):
    create_payment_plan_snapshot_data(payment_plan)
    return exported_payments.get(pk=payment.pk)


@pytest.fixture
def payment_with_snapshot_only_alternate_has_account(payment_plan, payment, exported_payments, alternate_account):
    create_payment_plan_snapshot_data(payment_plan)
    return exported_payments.get(pk=payment.pk)


# The export service reads the account headers when it is created, so it is built after the snapshot.
@pytest.fixture
def export_service(payment_plan, payment_with_snapshot, flexible_attribute):
    return XlsxPaymentPlanDeliveryExportService(payment_plan)


@pytest.fixture
def export_service_with_accounts_and_documents(
    payment_plan, payment_with_accounts_and_documents_in_snapshot, flexible_attribute
):
    return XlsxPaymentPlanDeliveryExportService(payment_plan)


@pytest.fixture
def xlsx_template(flexible_attribute, document_type):
    return FinancialServiceProviderXlsxTemplateFactory(
        columns=["account_data"],
        core_fields=["role"],
        flex_fields=[FLEX_FIELD_NAME],
        document_types=[DOCUMENT_TYPE_KEY],
    )


@pytest.fixture
def account_xlsx_template():
    return FinancialServiceProviderXlsxTemplateFactory(
        columns=["account_data"], core_fields=[], flex_fields=[], document_types=[]
    )


@pytest.fixture
def second_household(program):
    return HouseholdFactory(program=program, business_area=program.business_area)


@pytest.fixture
def second_household_primary_account(second_household, account_type):
    return AccountFactory(
        individual=second_household.head_of_household,
        account_type=account_type,
        number=PRIMARY_ACCOUNT_NUMBER,
        data={"bank_branch": PRIMARY_BANK_BRANCH},
    )


@pytest.fixture
def alternate_payee_payment(payment_plan, household, alternate_collector, alternate_account, fsp, delivery_mechanism):
    return PaymentFactory(
        parent=payment_plan,
        household=household,
        collector=alternate_collector,
        collector_type=ROLE_ALTERNATE,
        financial_service_provider=fsp,
        delivery_type=delivery_mechanism,
    )


# Requests alternate_payee_payment so that payment is always created first: a trigger assigns unicef_id
# in creation order.
@pytest.fixture
def primary_payee_payment(
    payment_plan, second_household, second_household_primary_account, fsp, delivery_mechanism, alternate_payee_payment
):
    return PaymentFactory(
        parent=payment_plan,
        household=second_household,
        collector=second_household.head_of_household,
        collector_type=ROLE_PRIMARY,
        financial_service_provider=fsp,
        delivery_type=delivery_mechanism,
    )


@pytest.fixture
def mixed_payees_plan(payment_plan, alternate_payee_payment, primary_payee_payment):
    create_payment_plan_snapshot_data(payment_plan)
    return payment_plan


@pytest.fixture
def mixed_payees_export_service(mixed_payees_plan):
    return XlsxPaymentPlanDeliveryExportService(mixed_payees_plan)


@pytest.fixture
def mixed_payees_exported_payments(mixed_payees_plan, exported_payments):
    return list(exported_payments)


@pytest.fixture
def delivery_mechanism_config(fsp, delivery_mechanism):
    return DeliveryMechanismConfigFactory(
        fsp=fsp, delivery_mechanism=delivery_mechanism, required_fields=DELIVERY_REQUIRED_FIELDS
    )


@pytest.fixture
def payee_without_account_payment(payment_plan, household, primary_collector, fsp, delivery_mechanism):
    return PaymentFactory(
        parent=payment_plan,
        household=household,
        collector=primary_collector,
        collector_type=ROLE_PRIMARY,
        financial_service_provider=fsp,
        delivery_type=delivery_mechanism,
    )


# Requests payee_without_account_payment so that payment is always created first: a trigger assigns unicef_id
# in creation order.
@pytest.fixture
def payee_with_account_payment(
    payment_plan,
    second_household,
    second_household_primary_account,
    fsp,
    delivery_mechanism,
    payee_without_account_payment,
):
    return PaymentFactory(
        parent=payment_plan,
        household=second_household,
        collector=second_household.head_of_household,
        collector_type=ROLE_PRIMARY,
        financial_service_provider=fsp,
        delivery_type=delivery_mechanism,
    )


@pytest.fixture
def required_fields_plan(
    payment_plan, delivery_mechanism_config, payee_without_account_payment, payee_with_account_payment
):
    create_payment_plan_snapshot_data(payment_plan)
    return payment_plan


@pytest.fixture
def required_fields_plan_exported_payments(required_fields_plan, exported_payments):
    return list(exported_payments)


@pytest.mark.parametrize(
    ("payment", "expected_account_number"),
    [
        pytest.param(ROLE_ALTERNATE, ALTERNATE_ACCOUNT_NUMBER, id="alternate"),
        pytest.param(ROLE_PRIMARY, PRIMARY_ACCOUNT_NUMBER, id="primary"),
    ],
    indirect=["payment"],
)
def test_account_value_comes_from_the_collector_the_payment_is_made_to(
    payment_with_accounts_in_snapshot, expected_account_number
):
    snapshot_data = payment_with_accounts_in_snapshot.household_snapshot.snapshot_data
    assert snapshot_data["primary_collector"]["account_data"]["number"] == PRIMARY_ACCOUNT_NUMBER
    assert snapshot_data["alternate_collector"]["account_data"]["number"] == ALTERNATE_ACCOUNT_NUMBER

    value = FinancialServiceProviderXlsxTemplate.get_account_value_from_payment(
        payment_with_accounts_in_snapshot, "number"
    )

    assert value == expected_account_number


@pytest.mark.parametrize(
    ("payment", "expected_document_number"),
    [
        pytest.param(ROLE_ALTERNATE, ALTERNATE_DOCUMENT_NUMBER, id="alternate"),
        pytest.param(ROLE_PRIMARY, PRIMARY_DOCUMENT_NUMBER, id="primary"),
    ],
    indirect=["payment"],
)
def test_document_number_comes_from_the_collector_the_payment_is_made_to(
    payment_with_documents_in_snapshot, expected_document_number
):
    snapshot_data = payment_with_documents_in_snapshot.household_snapshot.snapshot_data
    primary_document = snapshot_data["primary_collector"]["documents"][0]
    alternate_document = snapshot_data["alternate_collector"]["documents"][0]
    assert (primary_document["type"], primary_document["document_number"]) == (
        DOCUMENT_TYPE_KEY,
        PRIMARY_DOCUMENT_NUMBER,
    )
    assert (alternate_document["type"], alternate_document["document_number"]) == (
        DOCUMENT_TYPE_KEY,
        ALTERNATE_DOCUMENT_NUMBER,
    )

    value = FinancialServiceProviderXlsxTemplate.get_column_value_from_payment(
        payment_with_documents_in_snapshot, DOCUMENT_TYPE_KEY, {}, [DOCUMENT_TYPE_KEY]
    )

    assert value == expected_document_number


@pytest.mark.parametrize(
    ("payment", "expected_flex_value"),
    [
        pytest.param(ROLE_ALTERNATE, ALTERNATE_FLEX_VALUE, id="alternate"),
        pytest.param(ROLE_PRIMARY, PRIMARY_FLEX_VALUE, id="primary"),
    ],
    indirect=["payment"],
)
def test_individual_flex_field_comes_from_the_collector_the_payment_is_made_to(
    export_service, payment_with_snapshot, expected_flex_value
):
    snapshot_data = payment_with_snapshot.household_snapshot.snapshot_data
    assert snapshot_data["primary_collector"]["flex_fields"][FLEX_FIELD_NAME] == PRIMARY_FLEX_VALUE
    assert snapshot_data["alternate_collector"]["flex_fields"][FLEX_FIELD_NAME] == ALTERNATE_FLEX_VALUE

    value = export_service._get_flex_field_by_name(FLEX_FIELD_NAME, payment_with_snapshot)

    assert value == expected_flex_value


@pytest.mark.parametrize(
    ("payment", "expected_role"),
    [
        pytest.param(ROLE_ALTERNATE, ROLE_ALTERNATE, id="alternate"),
        pytest.param(ROLE_PRIMARY, ROLE_PRIMARY, id="primary"),
    ],
    indirect=["payment"],
)
def test_role_core_field_reports_the_role_of_the_collector_the_payment_is_made_to(
    payment_with_snapshot, primary_collector, alternate_collector, expected_role
):
    snapshot_data = payment_with_snapshot.household_snapshot.snapshot_data
    assert snapshot_data["primary_collector"]["id"] == str(primary_collector.id)
    assert snapshot_data["alternate_collector"]["id"] == str(alternate_collector.id)

    value = FinancialServiceProviderXlsxTemplate.get_column_from_core_field(payment_with_snapshot, "role", {}, {})

    assert value == expected_role


@pytest.mark.parametrize(
    ("payment", "expected_headers"),
    [
        pytest.param(ROLE_ALTERNATE, ALTERNATE_ACCOUNT_HEADERS, id="alternate"),
        pytest.param(ROLE_PRIMARY, PRIMARY_ACCOUNT_HEADERS, id="primary"),
    ],
    indirect=["payment"],
)
def test_account_headers_come_from_the_collector_the_payment_is_made_to(
    payment_plan, payment_with_accounts_in_snapshot, expected_headers, django_assert_num_queries
):
    snapshot_data = payment_with_accounts_in_snapshot.household_snapshot.snapshot_data
    assert snapshot_data["primary_collector"]["account_data"]["bank_branch"] == PRIMARY_BANK_BRANCH
    assert snapshot_data["alternate_collector"]["account_data"]["wallet_provider"] == ALTERNATE_WALLET_PROVIDER

    with django_assert_num_queries(1):
        headers = XlsxPaymentPlanDeliveryExportService.get_account_fields_headers(payment_plan.eligible_payments)

    assert sorted(headers) == expected_headers


@pytest.mark.parametrize("payment", [pytest.param(ROLE_ALTERNATE, id="alternate")], indirect=True)
def test_account_headers_come_from_the_alternate_collector_when_only_they_have_an_account(
    payment_plan, payment_with_snapshot_only_alternate_has_account, django_assert_num_queries
):
    snapshot_data = payment_with_snapshot_only_alternate_has_account.household_snapshot.snapshot_data
    assert snapshot_data["primary_collector"]["account_data"] == {}
    assert snapshot_data["alternate_collector"]["account_data"]["number"] == ALTERNATE_ACCOUNT_NUMBER

    with django_assert_num_queries(1):
        headers = XlsxPaymentPlanDeliveryExportService.get_account_fields_headers(payment_plan.eligible_payments)

    assert sorted(headers) == ALTERNATE_ACCOUNT_HEADERS


@pytest.mark.parametrize(
    ("payment", "expected_row"),
    [
        pytest.param(ROLE_ALTERNATE, ALTERNATE_PAYMENT_ROW, id="alternate"),
        pytest.param(ROLE_PRIMARY, PRIMARY_PAYMENT_ROW, id="primary"),
    ],
    indirect=["payment"],
)
def test_payment_row_takes_collector_columns_from_the_collector_the_payment_is_made_to(
    export_service_with_accounts_and_documents,
    xlsx_template,
    payment_with_accounts_and_documents_in_snapshot,
    expected_row,
    django_assert_num_queries,
):
    snapshot_data = payment_with_accounts_and_documents_in_snapshot.household_snapshot.snapshot_data
    assert snapshot_data["primary_collector"]["account_data"]["number"] == PRIMARY_ACCOUNT_NUMBER
    assert snapshot_data["alternate_collector"]["account_data"]["number"] == ALTERNATE_ACCOUNT_NUMBER
    headers = export_service_with_accounts_and_documents.prepare_headers(xlsx_template)

    with django_assert_num_queries(0):
        row = export_service_with_accounts_and_documents.get_payment_row(
            payment_with_accounts_and_documents_in_snapshot
        )

    assert dict(zip(headers, row, strict=True)) == expected_row


def test_account_headers_of_a_plan_paying_both_collector_types_include_every_payees_account_fields(
    mixed_payees_plan, django_assert_num_queries
):
    with django_assert_num_queries(1):
        headers = XlsxPaymentPlanDeliveryExportService.get_account_fields_headers(mixed_payees_plan.eligible_payments)

    assert headers == MIXED_PLAN_ACCOUNT_HEADERS


def test_payment_rows_of_a_plan_paying_both_collector_types_hold_each_payees_own_account_values(
    mixed_payees_export_service, account_xlsx_template, mixed_payees_exported_payments, django_assert_num_queries
):
    alternate_payee_payment, primary_payee_payment = mixed_payees_exported_payments
    assert (alternate_payee_payment.collector_type, primary_payee_payment.collector_type) == (
        ROLE_ALTERNATE,
        ROLE_PRIMARY,
    )
    headers = mixed_payees_export_service.prepare_headers(account_xlsx_template)

    with django_assert_num_queries(0):
        alternate_payee_row = mixed_payees_export_service.get_payment_row(alternate_payee_payment)
        primary_payee_row = mixed_payees_export_service.get_payment_row(primary_payee_payment)

    assert dict(zip(headers, alternate_payee_row, strict=True)) == MIXED_PLAN_ALTERNATE_PAYEE_ROW
    assert dict(zip(headers, primary_payee_row, strict=True)) == MIXED_PLAN_PRIMARY_PAYEE_ROW


def test_account_headers_keep_the_fixed_account_columns_last_when_only_a_later_payee_has_an_account(
    required_fields_plan, required_fields_plan_exported_payments, django_assert_num_queries
):
    payee_without_account_payment, payee_with_account_payment = required_fields_plan_exported_payments
    first_account_data = payee_without_account_payment.household_snapshot.snapshot_data["primary_collector"][
        "account_data"
    ]
    later_account_data = payee_with_account_payment.household_snapshot.snapshot_data["primary_collector"][
        "account_data"
    ]
    assert set(first_account_data) == set(DELIVERY_REQUIRED_FIELDS)
    assert later_account_data["number"] == PRIMARY_ACCOUNT_NUMBER

    with django_assert_num_queries(1):
        headers = XlsxPaymentPlanDeliveryExportService.get_account_fields_headers(
            required_fields_plan.eligible_payments
        )

    assert headers == REQUIRED_FIELDS_PLAN_ACCOUNT_HEADERS
