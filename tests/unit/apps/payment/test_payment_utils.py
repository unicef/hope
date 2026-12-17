from datetime import date, datetime
from decimal import Decimal
from unittest.mock import Mock, patch

from django.utils import timezone
import pytest
from test_utils.factories.core import CurrencyFactory

from extras.test_utils.factories import FollowUpInstructionFactory, PaymentPlanFactory
from hope.apps.core.exchange_rates.api import ExchangeRateClientDummy
from hope.apps.core.exchange_rates.models import ExchangeRates
from hope.apps.payment.utils import get_number_of_samples, get_quantity_in_usd
from hope.models import FollowUpInstruction, PaymentPlan

pytestmark = pytest.mark.django_db


@pytest.fixture
def currency():
    return CurrencyFactory()


@pytest.fixture(params=[PaymentPlanFactory, FollowUpInstructionFactory], ids=["payment-plan", "instruction"])
def rate_owner(request) -> PaymentPlan | FollowUpInstruction:
    return request.param(exchange_rate=Decimal(70), exchange_rate_last_changed_on=date(2026, 1, 1))


def test_apply_exchange_rate_quantizes_and_sets_change_date(rate_owner, django_assert_num_queries) -> None:
    applied_on = date(2026, 1, 2)

    with django_assert_num_queries(0):
        rate = rate_owner.apply_exchange_rate(72.123456789, applied_on)

    assert rate == Decimal("72.12345679")
    assert rate_owner.exchange_rate == rate
    assert rate_owner.exchange_rate_last_changed_on == applied_on


def test_apply_exchange_rate_preserves_date_when_rounded_rate_is_unchanged(rate_owner) -> None:
    original_date = rate_owner.exchange_rate_last_changed_on

    rate = rate_owner.apply_exchange_rate(70.000000004, date(2026, 1, 2))

    assert rate == Decimal("70.00000000")
    assert rate_owner.exchange_rate == Decimal(70)
    assert rate_owner.exchange_rate_last_changed_on == original_date


@pytest.mark.parametrize(
    ("rate", "message"),
    [
        (0.0, "positive and finite"),
        (-1.0, "positive and finite"),
        (float("nan"), "positive and finite"),
        (float("inf"), "positive and finite"),
        (Decimal("0.000000001"), "positive and finite"),
        (Decimal("1e30"), "fit eight decimal places"),
    ],
)
def test_apply_exchange_rate_rejects_invalid_values(rate_owner, rate, message) -> None:
    original_date = rate_owner.exchange_rate_last_changed_on

    with pytest.raises(ValueError, match=message):
        rate_owner.apply_exchange_rate(rate, date(2026, 1, 2))

    assert rate_owner.exchange_rate == Decimal(70)
    assert rate_owner.exchange_rate_last_changed_on == original_date


def test_get_quantity_in_usd_returns_none_for_none_amount(currency, django_assert_num_queries) -> None:
    with django_assert_num_queries(0):
        result = get_quantity_in_usd(
            amount=None,  # type: ignore[arg-type]
            currency=currency,
            exchange_rate=2,
            currency_exchange_date=timezone.now(),
        )
        assert result is None


def test_get_quantity_in_usd_returns_zero_for_zero_amount(currency, django_assert_num_queries) -> None:
    with django_assert_num_queries(0):
        result = get_quantity_in_usd(
            amount=Decimal(0),
            currency=currency,
            exchange_rate=2,
            currency_exchange_date=timezone.now(),
        )
        assert result == Decimal(0)


def test_get_quantity_in_usd_uses_provided_client_for_falsy_exchange_rate(currency, django_assert_num_queries) -> None:
    exchange_rates_client = Mock()
    exchange_rates_client.get_exchange_rate_for_currency_code.return_value = 2

    with django_assert_num_queries(0):
        result = get_quantity_in_usd(
            amount=Decimal(10),
            currency=currency,
            exchange_rate=0,
            currency_exchange_date=timezone.now(),
            exchange_rates_client=exchange_rates_client,
        )

    exchange_rates_client.get_exchange_rate_for_currency_code.assert_called_once()
    assert result == Decimal("5.00")


@patch("hope.apps.payment.utils.ExchangeRates")
def test_get_quantity_in_usd_creates_exchange_rates_client_for_falsy_exchange_rate(
    exchange_rates_cls: Mock, currency, django_assert_num_queries
) -> None:
    exchange_rates_client = Mock()
    exchange_rates_client.get_exchange_rate_for_currency_code.return_value = 4
    exchange_rates_cls.return_value = exchange_rates_client

    with django_assert_num_queries(0):
        result = get_quantity_in_usd(
            amount=Decimal(12),
            currency=currency,
            exchange_rate=0,
            currency_exchange_date=timezone.now(),
        )

    exchange_rates_cls.assert_called_once()
    exchange_rates_client.get_exchange_rate_for_currency_code.assert_called_once()
    assert result == Decimal("3.00")


def test_get_quantity_in_usd_returns_none_when_lookup_returns_none(currency, django_assert_num_queries) -> None:
    exchange_rates_client = Mock()
    exchange_rates_client.get_exchange_rate_for_currency_code.return_value = None

    with django_assert_num_queries(0):
        result = get_quantity_in_usd(
            amount=Decimal(12),
            currency=currency,
            exchange_rate=0,
            currency_exchange_date=timezone.now(),
            exchange_rates_client=exchange_rates_client,
        )

    exchange_rates_client.get_exchange_rate_for_currency_code.assert_called_once()
    assert result is None


@patch("hope.apps.payment.utils.ExchangeRates")
def test_get_quantity_in_usd_does_not_lookup_when_exchange_rate_provided(
    exchange_rates_cls: Mock, currency, django_assert_num_queries
) -> None:
    with django_assert_num_queries(0):
        result = get_quantity_in_usd(
            amount=Decimal(10),
            currency=currency,
            exchange_rate=2,
            currency_exchange_date=timezone.now(),
        )

        exchange_rates_cls.assert_not_called()
        assert result == Decimal("5.00")


@pytest.fixture
def dummy_exchange_rates() -> ExchangeRates:
    # The committed feed behind USE_DUMMY_EXCHANGE_RATES: 2800 per USD for SYP, 28 for SYP01.
    return ExchangeRates(api_client=ExchangeRateClientDummy())


def test_get_quantity_in_usd_converts_the_active_syp_at_the_new_denomination_rate(
    currency_syp, dummy_exchange_rates
) -> None:
    result = get_quantity_in_usd(
        amount=Decimal(2800),
        currency=currency_syp,
        exchange_rate=None,
        currency_exchange_date=datetime(2026, 9, 1),
        exchange_rates_client=dummy_exchange_rates,
    )

    assert result == Decimal("100.00")


def test_get_quantity_in_usd_converts_the_deprecated_syp_at_the_old_denomination_rate(
    currency_syp_deprecated, dummy_exchange_rates
) -> None:
    result = get_quantity_in_usd(
        amount=Decimal(2800),
        currency=currency_syp_deprecated,
        exchange_rate=None,
        currency_exchange_date=datetime(2026, 9, 1),
        exchange_rates_client=dummy_exchange_rates,
    )

    assert result == Decimal("1.00")


@pytest.mark.parametrize(
    ("sample_count", "confidence_interval", "margin_of_error", "expected"),
    [
        (100, 0.95, 0.05, 100),
        (1000, 0.95, 0.05, 417),
        (10000, 0.95, 0.05, 555),
        (1000, 0.99, 0.01, 1000),
        (1000, 0.95, 0.5, 6),
        (5, 0.95, 0.05, 5),
        (1, 0.95, 0.05, 1),
    ],
)
def test_get_number_of_samples(
    sample_count: int, confidence_interval: float, margin_of_error: float, expected: int
) -> None:
    result = get_number_of_samples(sample_count, confidence_interval, margin_of_error)
    assert result == expected


def test_get_number_of_samples_zero_margin_of_error_uses_fallback() -> None:
    result = get_number_of_samples(100, 0.95, 0)
    assert result > 0


def test_get_number_of_samples_never_exceeds_population() -> None:
    result = get_number_of_samples(10, 0.99, 0.01)
    assert result <= 10
