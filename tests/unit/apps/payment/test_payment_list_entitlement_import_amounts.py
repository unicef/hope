"""The amounts in the entitlement XLSX: numbers are saved, unreadable or negative ones reject the whole file."""

from decimal import Decimal
from io import BytesIO
from typing import Any, Callable

from django.contrib.contenttypes.models import ContentType
import pytest
from rest_framework import status
from rest_framework.response import Response
from rest_framework.reverse import reverse

from extras.test_utils.factories import (
    CurrencyFactory,
    PaymentFactory,
    PaymentListFactory,
    PaymentPlanFactory,
    ProgramFactory,
    UserFactory,
)
from hope.apps.account.permissions import Permissions
from hope.apps.payment.services.payment_household_snapshot_service import create_payment_list_snapshot_data
from hope.apps.payment.xlsx.xlsx_payment_list_export_service import XlsxPaymentListExportService
from hope.apps.payment.xlsx.xlsx_payment_list_import_service import XlsxPaymentListImportService
from hope.models import Payment, PaymentList

pytestmark = pytest.mark.django_db


@pytest.fixture
def payment_list() -> PaymentList:
    program = ProgramFactory()
    payment_plan = PaymentPlanFactory(
        cycle=program.cycles.first(), currency=CurrencyFactory(code="PLN"), exchange_rate=Decimal(2)
    )
    return PaymentListFactory(
        payment_plan=payment_plan, program_cycle=payment_plan.cycle, status=PaymentList.Status.LOCKED
    )


@pytest.fixture
def payments(payment_list: PaymentList) -> list[Payment]:
    PaymentFactory.create_batch(2, parent=payment_list, entitlement_quantity=100, entitlement_quantity_usd=50)
    create_payment_list_snapshot_data(payment_list)
    return list(payment_list.eligible_payments.order_by("unicef_id"))


@pytest.fixture
def make_file(payment_list: PaymentList, payments: list[Payment]) -> Callable[[Any, Any], BytesIO]:
    def _make_file(first_amount: Any, second_amount: Any) -> BytesIO:
        workbook = XlsxPaymentListExportService(payment_list).generate_workbook()
        # K is the entitlement_quantity column; the rows are ordered by unicef_id, like the payments fixture
        workbook.active["K2"] = first_amount
        workbook.active["K3"] = second_amount
        file = BytesIO()
        workbook.save(file)
        file.seek(0)
        file.name = "entitlements.xlsx"
        return file

    return _make_file


@pytest.fixture
def upload(
    payment_list: PaymentList,
    api_client: Callable,
    create_user_role_with_permissions: Callable,
    django_capture_on_commit_callbacks: Callable,
) -> Callable[[BytesIO], Response]:
    # cached per process, so looking them up only in the first test would change its query count
    ContentType.objects.get_for_models(PaymentList, Payment)
    program = payment_list.program
    user = UserFactory()
    create_user_role_with_permissions(
        user, [Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS], program.business_area, program
    )
    client = api_client(user)
    url = reverse(
        "api:payments:payment-lists-entitlement-import-xlsx",
        kwargs={
            "business_area_slug": program.business_area.slug,
            "program_code": program.code,
            "pk": payment_list.pk,
        },
    )

    def _upload(file: BytesIO) -> Response:
        with django_capture_on_commit_callbacks(execute=True):
            return client.post(url, {"file": file}, format="multipart")

    return _upload


def saved_amounts(payment_list: PaymentList) -> list[Decimal]:
    return list(payment_list.eligible_payments.order_by("unicef_id").values_list("entitlement_quantity", flat=True))


def invalid_amount_error(cell: str, payment: Payment, amount: Any) -> dict[str, str]:
    return {
        "sheet": "Payment List",
        "coordinates": cell,
        "message": (
            f"Payment {payment.unicef_id}: Entitlement quantity {amount} "
            "must be a number greater than or equal to zero, or empty."
        ),
    }


@pytest.mark.parametrize("amount", ["1,234.50", "1 234.50", "150 USD", "#N/A", "nan", "inf", True, -50])
def test_invalid_amount_rejects_the_whole_file(
    payment_list: PaymentList,
    payments: list[Payment],
    make_file: Callable,
    upload: Callable,
    django_assert_num_queries: Callable,
    amount: Any,
) -> None:
    file = make_file(200, amount)

    with django_assert_num_queries(23):
        response = upload(file)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json() == [invalid_amount_error("K3", payments[1], amount)]
    assert saved_amounts(payment_list) == [Decimal("100.00"), Decimal("100.00")]


def test_invalid_amount_as_the_only_change_is_the_only_error(
    payment_list: PaymentList,
    payments: list[Payment],
    make_file: Callable,
    upload: Callable,
    django_assert_num_queries: Callable,
) -> None:
    file = make_file(100, "150 USD")

    with django_assert_num_queries(23):
        response = upload(file)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json() == [invalid_amount_error("K3", payments[1], "150 USD")]
    assert saved_amounts(payment_list) == [Decimal("100.00"), Decimal("100.00")]


def test_every_invalid_amount_is_reported(
    payment_list: PaymentList,
    payments: list[Payment],
    make_file: Callable,
    upload: Callable,
    django_assert_num_queries: Callable,
) -> None:
    file = make_file("1,234.50", "150 USD")

    with django_assert_num_queries(23):
        response = upload(file)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json() == [
        invalid_amount_error("K2", payments[0], "1,234.50"),
        invalid_amount_error("K3", payments[1], "150 USD"),
    ]
    assert saved_amounts(payment_list) == [Decimal("100.00"), Decimal("100.00")]


@pytest.mark.parametrize("blank", [None, "   "], ids=["empty", "spaces"])
def test_blank_amount_keeps_the_entitlement(
    payment_list: PaymentList,
    make_file: Callable,
    upload: Callable,
    django_assert_num_queries: Callable,
    blank: str | None,
) -> None:
    file = make_file(200, blank)

    with django_assert_num_queries(104):
        response = upload(file)

    assert response.status_code == status.HTTP_200_OK
    assert saved_amounts(payment_list) == [Decimal("200.00"), Decimal("100.00")]


@pytest.mark.parametrize(
    ("first_amount", "second_amount", "expected"),
    [
        (200, "1234.50", [Decimal("200.00"), Decimal("1234.50")]),
        (0, 200, [Decimal("0.00"), Decimal("200.00")]),
    ],
)
def test_numbers_are_saved(
    payment_list: PaymentList,
    make_file: Callable,
    upload: Callable,
    django_assert_num_queries: Callable,
    first_amount: Any,
    second_amount: Any,
    expected: list[Decimal],
) -> None:
    file = make_file(first_amount, second_amount)

    with django_assert_num_queries(104):
        response = upload(file)

    assert response.status_code == status.HTTP_200_OK
    assert saved_amounts(payment_list) == expected


def test_import_of_a_not_validated_file_stops_at_an_invalid_amount(
    payment_list: PaymentList,
    make_file: Callable,
    django_assert_num_queries: Callable,
) -> None:
    service = XlsxPaymentListImportService(payment_list, make_file(200, "150 USD"))
    service.open_workbook()

    with django_assert_num_queries(1), pytest.raises(ValueError, match="Entitlement quantity 150 USD must be a number"):
        service.import_payment_list()

    assert saved_amounts(payment_list) == [Decimal("100.00"), Decimal("100.00")]
