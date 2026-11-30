from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone as dj_timezone
from flags.models import FlagState
import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    CurrencyFactory,
    FinancialServiceProviderFactory,
    PaymentPlanFactory,
)
from hope.apps.account.actor_snapshot import ActorSnapshot
from hope.apps.core.api.mixins import BaseAPI
from hope.contrib.api.serializers.vision import PaymentPlanCallbackRequestSerializer, PaymentPlanPayloadSerializer
from hope.contrib.vision.api import VisionAPI, VisionAPIError, VisionAPIMissingCredentialsError
from hope.contrib.vision.choices import VisionErrorCode, VisionLogEntryType, VisionStatus
from hope.contrib.vision.services import VisionService
from hope.models import BusinessArea, PaymentPlan


@pytest.fixture(autouse=True)
def mock_vision_env_vars(settings) -> None:
    settings.VISION_API_URL = "https://test.example.com/"
    settings.VISION_CLIENT_ID = "test-client"
    settings.VISION_CLIENT_SECRET = "test-secret"
    settings.VISION_TOKEN_GRANT_TYPE = "client_credentials"
    settings.VISION_DEFAULT_TIMEOUT = 60


@pytest.fixture
def vision_api_payment_plan_factory(db) -> Callable[..., PaymentPlan]:
    def create_payment_plan(
        *,
        unicef_id: str = "PP001",
        currency_code: str = "USD",
        currency_vision_code: str | None = None,
        created_at: datetime = datetime(2025, 1, 1),
        exchange_rate: Decimal | None = Decimal("1.25000000"),
    ) -> PaymentPlan:
        business_area = BusinessAreaFactory(code="FI01")
        currency = CurrencyFactory(code=currency_code, vision_code=currency_vision_code or currency_code)
        financial_service_provider = FinancialServiceProviderFactory(
            name="Head Vendor Name",
            vision_vendor_number="V100004",
        )
        payment_plan = PaymentPlanFactory(
            unicef_id=unicef_id,
            name="Monthly payment plan testing the content length",
            status=PaymentPlan.Status.IN_REVIEW,
            business_area=business_area,
            program_cycle__program__business_area=business_area,
            currency=currency,
            financial_service_provider=financial_service_provider,
            total_entitled_quantity="10000.00",
            total_entitled_quantity_usd="10000.00",
            exchange_rate=exchange_rate,
        )
        PaymentPlan.objects.filter(pk=payment_plan.pk).update(created_at=created_at)
        payment_plan.created_at = created_at
        return payment_plan

    return create_payment_plan


@pytest.fixture(
    params=[
        ("7700410", "FAM"),
        ("7700430", "INC"),
        ("7700999", ""),
        ("", ""),
        (None, ""),
    ]
)
def payment_plan_with_gl_code(request, vision_api_payment_plan_factory) -> tuple[PaymentPlan, str]:
    gl_code, expected_code = request.param
    payment_plan = vision_api_payment_plan_factory()
    data_collecting_type = payment_plan.program_cycle.program.data_collecting_type
    if gl_code is None:
        data_collecting_type.payee_type = None
        data_collecting_type.save(update_fields=["payee_type"])
    else:
        payee_type = data_collecting_type.payee_type
        payee_type.gl_code = gl_code
        payee_type.save(update_fields=["gl_code"])
    return payment_plan, expected_code


@pytest.fixture
def payment_plan_without_exchange_rate(vision_api_payment_plan_factory) -> PaymentPlan:
    return vision_api_payment_plan_factory(exchange_rate=None)


@pytest.fixture
def closure_payment_plan(vision_api_payment_plan_factory) -> PaymentPlan:
    payment_plan = vision_api_payment_plan_factory(unicef_id="PP-CLOSURE")
    payment_plan.status = PaymentPlan.Status.CLOSED
    payment_plan.internal_data = {
        "vision": {
            "status": VisionStatus.RELEASED.value,
            "sent": True,
            "vision_id": "V12345",
            "log": [],
        }
    }
    payment_plan.save(update_fields=["status", "internal_data"])
    return payment_plan


@pytest.fixture
def closed_payment_plan_without_vision_id(vision_api_payment_plan_factory) -> PaymentPlan:
    payment_plan = vision_api_payment_plan_factory(unicef_id="PP-NO-VISION-ID")
    payment_plan.status = PaymentPlan.Status.CLOSED
    payment_plan.internal_data = {"vision": {"sent": True, "status": VisionStatus.RELEASED.value, "log": []}}
    payment_plan.save(update_fields=["status", "internal_data"])
    return payment_plan


@pytest.fixture(params=[403, 500])
def non_json_oauth_error_response(request: pytest.FixtureRequest) -> MagicMock:
    response = MagicMock(status_code=request.param, ok=False, reason="Upstream error", text="<html>error page</html>")
    response.json.side_effect = ValueError("No JSON")
    return response


@pytest.fixture
def callback_payment_plan(vision_api_payment_plan_factory) -> PaymentPlan:
    FlagState.objects.get_or_create(name="VISION_INTEGRATION_ACTIVE", condition="boolean", value="True")
    payment_plan = vision_api_payment_plan_factory(unicef_id="PP044")
    payment_plan.business_area.vision_integration_active = True
    payment_plan.business_area.save(update_fields=["vision_integration_active"])
    VisionService.set_status(payment_plan, VisionStatus.WAITING_FOR_CALLBACK)
    payment_plan.save(update_fields=["internal_data"])
    creator = payment_plan.created_by
    creator.first_name = "Anna"
    creator.last_name = "Nowak"
    creator.job_title = "Stored Title"
    creator.save(update_fields=["first_name", "last_name", "job_title"])
    return payment_plan


@pytest.fixture
def released_callback_payment_plan(callback_payment_plan: PaymentPlan) -> PaymentPlan:
    VisionService.set_status(callback_payment_plan, VisionStatus.RELEASED)
    callback_payment_plan.save(update_fields=["internal_data"])
    return callback_payment_plan


def test_missing_vision_url_raises_error(settings) -> None:
    settings.VISION_API_URL = ""
    with pytest.raises(VisionAPIMissingCredentialsError):
        VisionAPI()


def test_urls_are_built_from_a_base_with_a_trailing_slash() -> None:
    api = VisionAPI()

    assert api.token_url == "https://test.example.com/v1/OAuthService/GenerateToken"
    assert api.payment_plan_creation_url == "https://test.example.com/ps/ezcash/PaymentPlan"


def test_ensure_token_skips_when_valid() -> None:
    api = VisionAPI()
    api._token_expiry = dj_timezone.now() + timedelta(hours=1)
    with patch.object(api, "_acquire_token") as mock_acquire:
        api._ensure_token()
        mock_acquire.assert_not_called()


def test_ensure_token_acquires_when_expired() -> None:
    api = VisionAPI()
    api._token_expiry = dj_timezone.now() - timedelta(hours=1)
    with patch.object(api, "_acquire_token") as mock_acquire:
        api._ensure_token()
        mock_acquire.assert_called_once()


def test_no_auth_header_before_token() -> None:
    api = VisionAPI()
    assert api._client.headers.get("Authorization") is None or "None" not in api._client.headers.get(
        "Authorization", ""
    )


def test_acquire_token_sets_bearer() -> None:
    api = VisionAPI()
    token_response = MagicMock(
        status_code=200,
        ok=True,
        json=lambda: {
            "access_token": "oauth-token-123",
            "expires_in": "3600",
        },
    )
    with patch.object(api._client, "post", return_value=token_response) as mock_post:
        api._acquire_token()
    # Token acquisition posts to the OAuth endpoint only, never to the Payment Plan endpoint.
    mock_post.assert_called_once_with(
        api.token_url,
        data={
            "client_id": "test-client",
            "client_secret": "test-secret",
            "grant_type": "client_credentials",
        },
        timeout=60,
    )
    assert mock_post.call_args.args[0] != api.payment_plan_creation_url
    assert api._client.headers["Authorization"] == "Bearer oauth-token-123"
    assert api._token_expiry is not None
    # Expiry is timezone-aware and shortened by the safety buffer.
    assert api._token_expiry.tzinfo is not None
    assert api._token_expiry <= dj_timezone.now() + timedelta(seconds=3600 - 60)


def test_acquire_token_401_raises_error() -> None:
    api = VisionAPI()
    token_response = MagicMock(
        status_code=401,
        ok=False,
        json=lambda: {"ErrorCode": "401", "Error": "Unauthorized"},
    )
    with patch.object(api._client, "post", return_value=token_response), pytest.raises(VisionAPIError) as error:
        api._acquire_token()
    assert "HTTP 401" in str(error.value)


def test_acquire_token_missing_access_token_raises_error() -> None:
    api = VisionAPI()
    token_response = MagicMock(status_code=200, ok=True, json=lambda: {"expires_in": 3600})
    with patch.object(api._client, "post", return_value=token_response), pytest.raises(VisionAPIError):
        api._acquire_token()


def test_acquire_token_non_dict_response_raises_error() -> None:
    api = VisionAPI()
    token_response = MagicMock(status_code=200, ok=True, json=lambda: ["token"])
    with patch.object(api._client, "post", return_value=token_response), pytest.raises(VisionAPIError):
        api._acquire_token()


@pytest.mark.parametrize("expires_in", ["not-a-number", None])
def test_acquire_token_invalid_expires_in_raises_error(expires_in: str | None) -> None:
    api = VisionAPI()
    token_response = MagicMock(
        status_code=200,
        ok=True,
        json=lambda: {"access_token": "oauth-token-123", "expires_in": expires_in},
    )
    with patch.object(api._client, "post", return_value=token_response), pytest.raises(VisionAPIError):
        api._acquire_token()


def test_acquire_token_non_json_response_raises_error() -> None:
    api = VisionAPI()
    token_response = MagicMock(status_code=200, ok=True, text="<html>not json</html>")
    token_response.json.side_effect = ValueError("No JSON")
    with patch.object(api._client, "post", return_value=token_response), pytest.raises(VisionAPIError) as error:
        api._acquire_token()
    assert "HTTP 200" in str(error.value)
    assert "<html>" not in str(error.value)


def test_acquire_token_missing_credentials_raises_error(settings) -> None:
    settings.VISION_CLIENT_ID = ""
    api = VisionAPI()
    with patch.object(api._client, "post") as mock_post, pytest.raises(VisionAPIMissingCredentialsError):
        api._acquire_token()
    mock_post.assert_not_called()


def _make_mock_payment_plan(**overrides) -> MagicMock:
    defaults = {
        "unicef_id": "PP001",
        "name": "Monthly payment plan testing the content length",
        "status": PaymentPlan.Status.IN_REVIEW,
        "business_area_id": "ba-1",
        "currency_id": "usd-1",
        "total_entitled_quantity": "10000.00",
        "total_entitled_quantity_usd": "10000.00",
        "created_at": datetime(2025, 1, 1),
    }
    fields = {**defaults, **overrides}
    pp = MagicMock()
    for k, v in fields.items():
        setattr(pp, k, v)
    pp.business_area.code = fields.get("_business_area_code", "FI01")
    pp.currency.code = fields.get("_currency_code", "USD")
    pp.currency.vision_code = fields.get("_currency_vision_code", pp.currency.code)
    pp.financial_service_provider.name = fields.get("_fsp_name", "Head Vendor Name")
    pp.financial_service_provider.vision_vendor_number = fields.get("_vision_vendor_number", "V100004")
    pp.internal_data = {}
    pp.vision_status = "WAITING_FOR_CALLBACK"
    return pp


@patch("hope.contrib.vision.api.VisionAPI._acquire_token")
@patch("hope.contrib.vision.api.VisionAPI._post")
def test_send_payment_plan(mock_post, mock_acquire_token, vision_api_payment_plan_factory) -> None:
    mock_post.return_value = ({"status": "ok"}, 200)
    api = VisionAPI()
    pp = vision_api_payment_plan_factory(unicef_id="PP001")
    result = api.send_payment_plan(pp)
    assert result == {"status": "ok"}
    mock_acquire_token.assert_called_once()
    mock_post.assert_called_once_with(
        "https://test.example.com/ps/ezcash/PaymentPlan",
        {
            "businessArea": "FI01",
            "vendorNumber": "V100004",
            "payplanSno": "PP001",
            "payplanDesc": "Monthly payment plan testing the content length",
            "currency": "USD",
            "authAmt": "10000.00",
            "authAmtUsd": "10000.00",
            "exchangeRate": "1.25000000",
            "headVendor": "Head Vendor Name",
            "glCode": "FAM",
        },
    )


@pytest.fixture
def office_payment_plan(vision_api_payment_plan_factory) -> PaymentPlan:
    payment_plan = vision_api_payment_plan_factory()
    parent_business_area = BusinessAreaFactory(code="FI00")
    office = payment_plan.business_area
    office.parent = parent_business_area
    office.save(update_fields=["parent"])
    return payment_plan


@pytest.fixture
def office_payment_plan_with_unsplit_parent(office_payment_plan: PaymentPlan) -> PaymentPlan:
    parent_business_area = office_payment_plan.business_area.parent
    assert parent_business_area is not None
    BusinessArea.objects.filter(pk=parent_business_area.pk).update(is_split=False)
    parent_business_area.refresh_from_db(fields=["is_split"])
    return office_payment_plan


def test_payment_plan_payload_uses_office_code_when_parent_is_not_split(
    office_payment_plan_with_unsplit_parent: PaymentPlan,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(0):
        payload = PaymentPlanPayloadSerializer(office_payment_plan_with_unsplit_parent).data

    assert payload["businessArea"] == "FI01"


@patch("hope.contrib.vision.api.VisionAPI._acquire_token")
@patch("hope.contrib.vision.api.VisionAPI._post")
def test_send_payment_plan_from_office_uses_parent_business_area(
    mock_post,
    mock_acquire_token,
    office_payment_plan,
) -> None:
    mock_post.return_value = ({"status": "ok"}, 200)

    VisionAPI().send_payment_plan(office_payment_plan)

    assert mock_post.call_args.args[1]["businessArea"] == "FI00"


@patch("hope.contrib.vision.api.VisionAPI._acquire_token")
@patch("hope.contrib.vision.api.VisionAPI._post")
def test_notify_payment_plan_status_from_office_uses_parent_business_area(
    mock_post,
    mock_acquire_token,
    office_payment_plan,
) -> None:
    mock_post.return_value = ({"status": "ok"}, 200)

    VisionAPI().notify_payment_plan_status(office_payment_plan, "REJECTED")

    assert mock_post.call_args.args[1]["businessArea"] == "FI00"


def test_payment_plan_payload_includes_null_exchange_rate(
    payment_plan_without_exchange_rate,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(0):
        payload = PaymentPlanPayloadSerializer(payment_plan_without_exchange_rate).data

    assert payload["exchangeRate"] is None


def test_payment_plan_payload_maps_gl_code(
    payment_plan_with_gl_code: tuple[PaymentPlan, str],
    django_assert_num_queries,
) -> None:
    payment_plan, expected_code = payment_plan_with_gl_code

    with django_assert_num_queries(0):
        payload = PaymentPlanPayloadSerializer(payment_plan).data

    assert payload["glCode"] == expected_code


@patch("hope.contrib.vision.api.VisionAPI._acquire_token")
@patch("hope.contrib.vision.api.VisionAPI._post")
def test_send_payment_plan_with_different_currency(
    mock_post,
    mock_acquire_token,
    vision_api_payment_plan_factory,
) -> None:
    mock_post.return_value = ({"status": "ok"}, 200)
    api = VisionAPI()
    pp = vision_api_payment_plan_factory(
        unicef_id="PP003",
        currency_code="EUR",
    )
    result = api.send_payment_plan(pp)
    assert result == {"status": "ok"}
    mock_post.assert_called_once_with(
        "https://test.example.com/ps/ezcash/PaymentPlan",
        {
            "businessArea": "FI01",
            "vendorNumber": "V100004",
            "payplanSno": "PP003",
            "payplanDesc": "Monthly payment plan testing the content length",
            "currency": "EUR",
            "authAmt": "10000.00",
            "authAmtUsd": "10000.00",
            "exchangeRate": "1.25000000",
            "headVendor": "Head Vendor Name",
            "glCode": "FAM",
        },
    )


@patch("hope.contrib.vision.api.VisionAPI._acquire_token")
@patch("hope.contrib.vision.api.VisionAPI._post")
def test_send_payment_plan_sends_vision_code_not_code(
    mock_post, mock_acquire_token, vision_api_payment_plan_factory
) -> None:
    mock_post.return_value = ({"status": "ok"}, 200)
    api = VisionAPI()
    pp = vision_api_payment_plan_factory(
        unicef_id="PP004",
        currency_code="SYP",
        currency_vision_code="SYP01",
        created_at=datetime(2025, 3, 1),
    )
    result = api.send_payment_plan(pp)
    assert result == {"status": "ok"}
    sent_payload = mock_post.call_args[0][1]
    assert sent_payload["currency"] == "SYP01"


def test_vision_api_error_is_raised(vision_api_payment_plan_factory) -> None:
    with patch("hope.contrib.vision.api.VisionAPI._acquire_token"):
        with patch("hope.contrib.vision.api.VisionAPI._post") as mock_post:
            mock_post.side_effect = BaseAPI.APIError("boom")
            api = VisionAPI()
            pp = vision_api_payment_plan_factory()
            with pytest.raises(VisionAPIError):
                api.send_payment_plan(pp)
            pp.refresh_from_db(fields=["internal_data"])
            assert "vision" in pp.internal_data
            entry = pp.internal_data["vision"]["log"][0]
            assert entry["type"] == VisionLogEntryType.API_CALL.value
            assert datetime.fromisoformat(entry["timestamp"])
            assert entry["response"]["error"] == "boom"
            assert pp.vision_status == "SEND_FAILED"


def test_send_payment_plan_logs_4xx_error(vision_api_payment_plan_factory) -> None:
    with patch("hope.contrib.vision.api.VisionAPI._acquire_token"):
        with patch("hope.contrib.vision.api.VisionAPI._post") as mock_post:
            mock_post.side_effect = BaseAPI.APIError(
                'VisionAPI Invalid response: <Response [400]>, b\'{"error": "bad request"}\', https://test.example.com/ps/ezcash/PaymentPlan'
            )
            api = VisionAPI()
            pp = vision_api_payment_plan_factory()
            with pytest.raises(VisionAPIError):
                api.send_payment_plan(pp)
            pp.refresh_from_db(fields=["internal_data"])
            assert "vision" in pp.internal_data
            assert len(pp.internal_data["vision"]["log"]) == 1
            entry = pp.internal_data["vision"]["log"][0]
            assert entry["type"] == VisionLogEntryType.API_CALL.value
            assert entry["payload"]["payplanSno"] == "PP001"
            assert "400" in entry["response"]["error"]
            assert pp.vision_status == "SEND_FAILED"


def test_send_payment_plan_persists_missing_credentials_failure(
    settings,
    vision_api_payment_plan_factory,
    django_assert_num_queries,
) -> None:
    settings.VISION_CLIENT_ID = ""
    api = VisionAPI()
    payment_plan = vision_api_payment_plan_factory()

    with django_assert_num_queries(4), pytest.raises(VisionAPIMissingCredentialsError):
        api.send_payment_plan(payment_plan)

    payment_plan.refresh_from_db(fields=["internal_data"])
    assert payment_plan.vision_status == VisionStatus.SEND_FAILED.value
    assert payment_plan.vision_data["log"][0]["response"] == {"error": "Vision API credentials are not configured"}


@patch("hope.contrib.vision.api.VisionAPI._acquire_token")
@patch("hope.contrib.vision.api.VisionAPI._post")
def test_send_payment_plan_logs_payload_and_response(
    mock_post,
    mock_acquire_token,
    vision_api_payment_plan_factory,
) -> None:
    mock_post.return_value = ({"status": "ok", "messageId": "msg-42"}, 200)
    api = VisionAPI()
    pp = vision_api_payment_plan_factory(unicef_id="PP042")
    VisionService.set_status(pp, VisionStatus.WAITING_FOR_CALLBACK)
    pp.save(update_fields=["internal_data"])
    result = api.send_payment_plan(pp)
    pp.refresh_from_db(fields=["internal_data"])
    assert result == {"status": "ok", "messageId": "msg-42"}
    assert "vision" in pp.internal_data
    assert pp.internal_data["vision"]["sent"] is True
    assert set(pp.internal_data["vision"]) == {"log", "sent", "status"}
    assert pp.internal_data["vision"]["status"] == "WAITING_FOR_CALLBACK"
    assert len(pp.internal_data["vision"]["log"]) == 1
    entry = pp.internal_data["vision"]["log"][0]
    assert entry["type"] == VisionLogEntryType.API_CALL.value
    assert datetime.fromisoformat(entry["timestamp"])
    assert entry["payload"]["payplanSno"] == "PP042"
    assert entry["response"]["messageId"] == "msg-42"


@patch("hope.contrib.vision.api.VisionAPI._acquire_token")
@patch("hope.contrib.vision.api.VisionAPI._post")
def test_notify_payment_plan_status_uses_payment_plan_endpoint_without_changing_workflow_state(
    mock_post,
    mock_acquire_token,
    vision_api_payment_plan_factory,
    django_assert_num_queries,
) -> None:
    mock_post.return_value = ({"status": "ok"}, 200)
    payment_plan = vision_api_payment_plan_factory(unicef_id="PP-STATUS")
    payment_plan.internal_data = {
        "vision": {
            "status": VisionStatus.NOT_SENT.value,
            "log": [],
        }
    }
    payment_plan.save(update_fields=["internal_data"])

    with django_assert_num_queries(4):
        response = VisionAPI().notify_payment_plan_status(payment_plan, "REJECTED")

    payment_plan.refresh_from_db(fields=["internal_data"])
    assert response == {"status": "ok"}
    payload = mock_post.call_args.args[1]
    assert mock_post.call_args.args[0] == "https://test.example.com/ps/ezcash/PaymentPlan"
    assert payload["payplanSno"] == "PP-STATUS"
    assert payload["status"] == "REJECTED"
    assert payment_plan.vision_status == VisionStatus.NOT_SENT.value
    assert payment_plan.vision_data["log"][0]["type"] == VisionLogEntryType.STATUS_NOTIFICATION.value


def test_notify_payment_plan_status_logs_missing_credentials_without_changing_workflow_state(
    settings,
    vision_api_payment_plan_factory,
    django_assert_num_queries,
) -> None:
    settings.VISION_CLIENT_ID = ""
    payment_plan = vision_api_payment_plan_factory()

    with django_assert_num_queries(4), pytest.raises(VisionAPIMissingCredentialsError):
        VisionAPI().notify_payment_plan_status(payment_plan, "ABORTED")

    payment_plan.refresh_from_db(fields=["internal_data"])
    assert payment_plan.vision_status == VisionStatus.NOT_SENT.value
    entry = payment_plan.vision_data["log"][0]
    assert entry["type"] == VisionLogEntryType.STATUS_NOTIFICATION.value
    assert entry["response"] == {"error": "Vision API credentials are not configured"}


@patch("hope.contrib.vision.api.VisionAPI._acquire_token")
@patch("hope.contrib.vision.api.VisionAPI._post")
def test_notify_payment_plan_status_logs_api_error(
    mock_post,
    mock_acquire_token,
    vision_api_payment_plan_factory,
    django_assert_num_queries,
) -> None:
    mock_post.side_effect = BaseAPI.APIError("status update failed")
    payment_plan = vision_api_payment_plan_factory()

    with django_assert_num_queries(4), pytest.raises(VisionAPIError, match="status update failed"):
        VisionAPI().notify_payment_plan_status(payment_plan, "REJECTED")

    payment_plan.refresh_from_db(fields=["internal_data"])
    assert payment_plan.vision_status == VisionStatus.NOT_SENT.value
    assert payment_plan.vision_data["log"][0]["response"] == {"error": "status update failed"}


@patch("hope.contrib.vision.api.VisionAPI._acquire_token")
@patch("hope.contrib.vision.api.VisionAPI._post")
def test_notify_payment_plan_closure_posts_reconciliation_to_payment_plan_endpoint(
    mock_post,
    mock_acquire_token,
    closure_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    mock_post.return_value = ({"status": "ok"}, 200)
    closure_date = datetime(2026, 11, 9, 10, 30, tzinfo=timezone.utc)

    with django_assert_num_queries(4):
        response = VisionAPI().notify_payment_plan_closure(
            closure_payment_plan,
            total_amount_reconciled=Decimal("8500.50"),
            closure_date=closure_date,
        )

    closure_payment_plan.refresh_from_db(fields=["internal_data"])
    assert response == {"status": "ok"}
    assert mock_post.call_args.args[0] == "https://test.example.com/ps/ezcash/PaymentPlan"
    assert mock_post.call_args.args[1] == {
        "businessArea": "FI01",
        "vendorNumber": "V100004",
        "payplanSno": "PP-CLOSURE",
        "payplanDesc": "Monthly payment plan testing the content length",
        "currency": "USD",
        "authAmt": "10000.00",
        "authAmtUsd": "10000.00",
        "exchangeRate": "1.25000000",
        "headVendor": "Head Vendor Name",
        "glCode": "FAM",
        "visionPayplanSno": "V12345",
        "reconAmt": "8500.50",
        "reconDate": "20261109",
    }
    assert closure_payment_plan.vision_status == VisionStatus.RELEASED.value
    entry = closure_payment_plan.vision_data["log"][0]
    assert entry["type"] == VisionLogEntryType.CLOSURE_NOTIFICATION.value
    # The response is persisted in the plan's internal_data vision log, not just returned.
    assert entry["response"] == {"status": "ok"}
    assert entry["payload"] == mock_post.call_args.args[1]


@patch("hope.contrib.vision.api.VisionAPI._acquire_token")
@patch("hope.contrib.vision.api.VisionAPI._post")
def test_notify_payment_plan_closure_saves_error_response_in_internal_data(
    mock_post,
    mock_acquire_token,
    closure_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    mock_post.side_effect = BaseAPI.APIError("closure endpoint failed")

    with django_assert_num_queries(4), pytest.raises(VisionAPIError, match="closure endpoint failed"):
        VisionAPI().notify_payment_plan_closure(
            closure_payment_plan,
            total_amount_reconciled=Decimal("8500.50"),
            closure_date=datetime(2026, 11, 9, 10, 30, tzinfo=timezone.utc),
        )

    closure_payment_plan.refresh_from_db(fields=["internal_data"])
    entry = closure_payment_plan.vision_data["log"][0]
    assert entry["type"] == VisionLogEntryType.CLOSURE_NOTIFICATION.value
    assert entry["response"] == {"error": "closure endpoint failed"}
    assert entry["payload"] == mock_post.call_args.args[1]
    assert entry["payload"]["payplanSno"] == "PP-CLOSURE"
    # A failed closure notification must not change the Vision workflow status.
    assert closure_payment_plan.vision_status == VisionStatus.RELEASED.value


@patch("hope.contrib.vision.api.VisionAPI._acquire_token")
@patch("hope.contrib.vision.api.VisionAPI._post")
def test_notify_payment_plan_closure_without_vision_id_sends_empty_value(
    mock_post,
    mock_acquire_token,
    closed_payment_plan_without_vision_id: PaymentPlan,
    django_assert_num_queries,
) -> None:
    mock_post.return_value = ({"status": "ok"}, 200)
    with django_assert_num_queries(4):
        VisionAPI().notify_payment_plan_closure(
            closed_payment_plan_without_vision_id,
            total_amount_reconciled=Decimal("8500.50"),
            closure_date=datetime(2026, 11, 9, 10, 30, tzinfo=timezone.utc),
        )
    assert mock_post.call_args.args[1]["visionPayplanSno"] == ""
    closed_payment_plan_without_vision_id.refresh_from_db(fields=["internal_data"])
    entry = closed_payment_plan_without_vision_id.vision_data["log"][0]
    assert entry["type"] == VisionLogEntryType.CLOSURE_NOTIFICATION.value


def test_notify_payment_plan_closure_logs_non_json_oauth_error(
    non_json_oauth_error_response: MagicMock,
    closed_payment_plan_without_vision_id: PaymentPlan,
    django_assert_num_queries,
) -> None:
    api = VisionAPI()
    with (
        patch.object(api._client, "post", return_value=non_json_oauth_error_response) as mock_post,
        django_assert_num_queries(4),
        pytest.raises(VisionAPIError) as error,
    ):
        api.notify_payment_plan_closure(
            closed_payment_plan_without_vision_id,
            total_amount_reconciled=Decimal("8500.50"),
            closure_date=datetime(2026, 11, 9, 10, 30, tzinfo=timezone.utc),
        )

    mock_post.assert_called_once()
    assert mock_post.call_args.args[0] == api.token_url
    closed_payment_plan_without_vision_id.refresh_from_db(fields=["internal_data"])
    entry = closed_payment_plan_without_vision_id.vision_data["log"][0]
    assert entry["type"] == VisionLogEntryType.CLOSURE_NOTIFICATION.value
    assert f"HTTP {non_json_oauth_error_response.status_code}" in entry["response"]["error"]
    assert "<html>" not in entry["response"]["error"]
    assert entry["response"]["error"] == str(error.value)


@patch("hope.contrib.vision.api.VisionAPI._acquire_token")
@patch("hope.contrib.vision.api.VisionAPI._post")
def test_send_payment_plan_already_sent_raises_error(
    mock_post,
    mock_acquire_token,
    vision_api_payment_plan_factory,
) -> None:
    api = VisionAPI()
    pp = vision_api_payment_plan_factory(unicef_id="PP042")
    pp.internal_data = {"vision": {"sent": True}}
    with pytest.raises(VisionAPIError):
        api.send_payment_plan(pp)
    mock_acquire_token.assert_not_called()
    mock_post.assert_not_called()


def test_callback_view_gets_payment_plan_with_related_data(
    vision_api_payment_plan_factory,
    django_assert_num_queries,
) -> None:
    from hope.contrib.vision.views import PaymentPlanCallbackView

    payment_plan = vision_api_payment_plan_factory(unicef_id="PP-LOOKUP")

    with django_assert_num_queries(1):
        selected_payment_plan = PaymentPlanCallbackView._get_payment_plan("PP-LOOKUP")

    assert selected_payment_plan.pk == payment_plan.pk
    assert selected_payment_plan.business_area_id == payment_plan.business_area_id
    assert selected_payment_plan.created_by_id == payment_plan.created_by_id
    assert "business_area" in selected_payment_plan._state.fields_cache
    assert "created_by" in selected_payment_plan._state.fields_cache


@patch("hope.models.APILogEntry.objects.create")
@patch("hope.contrib.vision.views.PaymentPlanCallbackView._get_payment_plan")
def test_callback_view_success_without_fc_acknowledges_plan_creation(mock_get, mock_log_entry) -> None:
    from rest_framework.test import APIRequestFactory, force_authenticate

    from hope.contrib.vision.views import PaymentPlanCallbackView

    mock_pp = _make_mock_payment_plan(unicef_id="PP-0060-26-00000454")
    mock_get.return_value = mock_pp
    mock_user = MagicMock()
    mock_token = MagicMock()
    mock_token.grants = ["API_VISION_PP_CREATE"]

    payload = {
        "messageId": "AGq-RTcgCjPqE1ifiuEVurDEWwJh",
        "payplanSno": "PP-0060-26-00000454",
        "vision_payplanSno": "00001520",
        "status": "SUCCESS",
        "error_message": "SUCCESS",
        "timestamp": "20261001133415",
        "additional_detail": {"source": "Vision"},
    }
    factory = APIRequestFactory()
    request = factory.post(
        "/api/rest/systems/vision/payment-plan-callback/",
        payload,
        format="json",
    )
    force_authenticate(request, user=mock_user, token=mock_token)

    view = PaymentPlanCallbackView.as_view()
    response = view(request)

    assert response.status_code == 200
    mock_get.assert_called_once_with("PP-0060-26-00000454")
    mock_pp.save.assert_called_once_with(update_fields=["internal_data"])
    assert response.data == {
        "status": "OK",
        "messageId": "AGq-RTcgCjPqE1ifiuEVurDEWwJh",
        "payplanSno": "PP-0060-26-00000454",
        "message": "Callback received",
    }
    assert "vision" in mock_pp.internal_data
    entry = mock_pp.internal_data["vision"]["log"][0]
    assert entry["type"] == VisionLogEntryType.PUSH_NOTIFICATION.value
    assert datetime.fromisoformat(entry["timestamp"])
    assert entry["payload"] == payload
    assert entry["response"]["status"] == "OK"
    assert entry["response"]["message"] == "Callback received"
    assert mock_pp.internal_data["vision"]["sent"] is True
    assert mock_pp.internal_data["vision"]["vision_id"] == "00001520"
    assert mock_pp.internal_data["vision"]["status"] == VisionStatus.PP_CREATED.value


@patch("hope.models.APILogEntry.objects.create")
@patch("hope.contrib.vision.views.PaymentPlanCallbackView._get_payment_plan")
def test_callback_view_empty_status_does_not_confirm_plan_creation(mock_get, mock_log_entry) -> None:
    from rest_framework.test import APIRequestFactory, force_authenticate

    from hope.contrib.vision.views import PaymentPlanCallbackView

    mock_pp = _make_mock_payment_plan(unicef_id="PP-0060-24-0000002a")
    mock_get.return_value = mock_pp
    mock_user = MagicMock()
    mock_token = MagicMock()
    mock_token.grants = ["API_VISION_PP_CREATE"]
    request = APIRequestFactory().post(
        "/api/rest/systems/vision/payment-plan-callback/",
        {
            "messageId": "msg-created",
            "payplanSno": "PP-0060-24-0000002a",
            "vision_payplanSno": "00000110",
            "status": "",
            "fc_numbers": [],
        },
        format="json",
    )
    force_authenticate(request, user=mock_user, token=mock_token)

    response = PaymentPlanCallbackView.as_view()(request)

    assert response.status_code == 200
    assert response.data == {
        "status": "OK",
        "messageId": "msg-created",
        "payplanSno": "PP-0060-24-0000002a",
        "message": "Callback received",
    }
    vision_data = mock_pp.internal_data["vision"]
    assert vision_data["sent"] is True
    assert "vision_id" not in vision_data
    assert vision_data["status"] == VisionStatus.CALLBACK_FAILED.value
    assert vision_data["error_code"] == VisionErrorCode.VISION_STATUS_FAILED.value
    entry = vision_data["log"][0]
    assert entry["payload"] == {
        "messageId": "msg-created",
        "payplanSno": "PP-0060-24-0000002a",
        "vision_payplanSno": "00000110",
        "status": "",
        "fc_numbers": [],
    }
    assert entry["response"] == response.data
    assert datetime.fromisoformat(entry["timestamp"])
    mock_pp.save.assert_called_once_with(update_fields=["internal_data"])


@patch("hope.models.APILogEntry.objects.create")
@patch("hope.contrib.vision.views.PaymentPlanCallbackView._release_actor_snapshot")
@patch("hope.contrib.vision.views.PaymentPlanCallbackView._get_payment_plan")
def test_callback_view_success_with_fc_numbers(mock_get, mock_release_actor_snapshot, mock_log_entry) -> None:
    from rest_framework.test import APIRequestFactory, force_authenticate

    from hope.contrib.vision.views import PaymentPlanCallbackView

    mock_pp = _make_mock_payment_plan(unicef_id="PP044")
    mock_get.return_value = mock_pp
    actor_snapshot = ActorSnapshot(name="Anna Nowak", job_title="Finance Officer", job_title_source="AD")
    mock_release_actor_snapshot.return_value = actor_snapshot
    mock_user = MagicMock()
    mock_token = MagicMock()
    mock_token.grants = ["API_VISION_PP_CREATE"]

    factory = APIRequestFactory()
    request = factory.post(
        "/api/rest/systems/vision/payment-plan-callback/",
        {
            "messageId": "msg-002",
            "payplanSno": "PP044",
            "vision_payplanSno": "00000063",
            "business_area": "0060",
            "status": "SUCCESS",
            "error_message": "",
            "fc_numbers": ["FC123", "FC456"],
            "timestamp": "20260525122706",
        },
        format="json",
    )
    force_authenticate(request, user=mock_user, token=mock_token)

    view = PaymentPlanCallbackView.as_view()
    with patch("hope.contrib.vision.views.VisionService.process_callback") as mock_process_callback:
        response = view(request)

    assert response.status_code == 200
    assert response.data == {
        "status": "OK",
        "messageId": "msg-002",
        "payplanSno": "PP044",
        "message": "Callback received",
    }
    mock_process_callback.assert_called_once_with(
        mock_pp,
        vision_payment_plan_id="00000063",
        vision_result="SUCCESS",
        fc_numbers=["FC123", "FC456"],
        actor_snapshot=actor_snapshot,
    )
    mock_pp.save.assert_called_once_with(update_fields=["internal_data"])


@pytest.mark.parametrize("current_status", [VisionStatus.WAITING_FOR_CALLBACK, VisionStatus.PP_CREATED])
@patch("hope.models.APILogEntry.objects.create")
@patch("hope.contrib.vision.views.PaymentPlanCallbackView._get_payment_plan")
def test_callback_view_success_missing_vision_payplan_sno(mock_get, mock_log_entry, current_status) -> None:
    from rest_framework.test import APIRequestFactory, force_authenticate

    from hope.contrib.vision.views import PaymentPlanCallbackView

    mock_pp = _make_mock_payment_plan(unicef_id="PP045")
    mock_pp.vision_status = current_status.value
    mock_get.return_value = mock_pp
    mock_user = MagicMock()
    mock_token = MagicMock()
    mock_token.grants = ["API_VISION_PP_CREATE"]

    factory = APIRequestFactory()
    request = factory.post(
        "/api/rest/systems/vision/payment-plan-callback/",
        {
            "messageId": "msg-003",
            "payplanSno": "PP045",
            "status": "SUCCESS",
        },
        format="json",
    )
    force_authenticate(request, user=mock_user, token=mock_token)

    view = PaymentPlanCallbackView.as_view()
    response = view(request)

    assert response.status_code == 400
    assert response.data == {
        "status": "KO",
        "messageId": "msg-003",
        "payplanSno": "PP045",
        "message": "vision_payplanSno is required",
    }
    mock_get.assert_called_once_with("PP045")
    mock_pp.save.assert_called_once_with(update_fields=["internal_data"])
    entry = mock_pp.internal_data["vision"]["log"][0]
    assert entry["type"] == VisionLogEntryType.PUSH_NOTIFICATION.value
    assert entry["payload"]["payplanSno"] == "PP045"
    assert entry["response"]["status"] == "KO"
    assert mock_pp.internal_data["vision"]["status"] == "CALLBACK_FAILED"


@patch("hope.models.APILogEntry.objects.create")
@patch("hope.contrib.vision.views.PaymentPlanCallbackView._get_payment_plan")
def test_callback_view_missing_vision_id_preserves_released_state(mock_get, mock_log_entry) -> None:
    from rest_framework.test import APIRequestFactory, force_authenticate

    from hope.contrib.vision.views import PaymentPlanCallbackView

    mock_pp = _make_mock_payment_plan(unicef_id="PP045")
    mock_pp.internal_data = {"vision": {"status": "RELEASED"}}
    mock_pp.vision_status = "RELEASED"
    mock_get.return_value = mock_pp
    mock_user = MagicMock()
    mock_token = MagicMock()
    mock_token.grants = ["API_VISION_PP_CREATE"]
    request = APIRequestFactory().post(
        "/api/rest/systems/vision/payment-plan-callback/",
        {
            "messageId": "msg-released-duplicate",
            "payplanSno": "PP045",
            "status": "SUCCESS",
        },
        format="json",
    )
    force_authenticate(request, user=mock_user, token=mock_token)

    response = PaymentPlanCallbackView.as_view()(request)

    assert response.status_code == 400
    assert response.data["message"] == "vision_payplanSno is required"
    assert mock_pp.internal_data["vision"]["status"] == "RELEASED"
    assert len(mock_pp.internal_data["vision"]["log"]) == 1
    mock_pp.save.assert_called_once_with(update_fields=["internal_data"])


@pytest.mark.parametrize(
    ("payment_plan_status", "vision_status"),
    [
        (PaymentPlan.Status.LOCKED_FSP, VisionStatus.WAITING_FOR_CALLBACK),
        (PaymentPlan.Status.ABORTED, VisionStatus.PP_CREATED),
    ],
)
@patch("hope.models.APILogEntry.objects.create")
@patch("hope.contrib.vision.views.PaymentPlanCallbackView._get_payment_plan")
def test_callback_view_missing_vision_id_preserves_plan_after_review(
    mock_get, mock_log_entry, payment_plan_status, vision_status
) -> None:
    from rest_framework.test import APIRequestFactory, force_authenticate

    from hope.contrib.vision.views import PaymentPlanCallbackView

    mock_pp = _make_mock_payment_plan(unicef_id="PP045", status=payment_plan_status)
    mock_pp.internal_data = {"vision": {"status": vision_status.value}}
    mock_pp.vision_status = vision_status.value
    mock_get.return_value = mock_pp
    mock_token = MagicMock()
    mock_token.grants = ["API_VISION_PP_CREATE"]
    request = APIRequestFactory().post(
        "/api/rest/systems/vision/payment-plan-callback/",
        {"messageId": "msg-late", "payplanSno": "PP045", "status": "SUCCESS"},
        format="json",
    )
    force_authenticate(request, user=MagicMock(), token=mock_token)

    response = PaymentPlanCallbackView.as_view()(request)

    assert response.status_code == 400
    assert response.data["message"] == "vision_payplanSno is required"
    assert mock_pp.internal_data["vision"]["status"] == vision_status.value
    assert len(mock_pp.internal_data["vision"]["log"]) == 1
    mock_pp.save.assert_called_once_with(update_fields=["internal_data"])


@patch("hope.models.APILogEntry.objects.create")
@patch("hope.contrib.vision.views.PaymentPlanCallbackView._get_payment_plan")
def test_callback_view_not_found_returns_404(mock_get, mock_log_entry) -> None:
    from rest_framework.test import APIRequestFactory, force_authenticate

    from hope.contrib.vision.views import PaymentPlanCallbackView
    from hope.models import PaymentPlan

    mock_get.side_effect = PaymentPlan.DoesNotExist
    mock_user = MagicMock()
    mock_token = MagicMock()
    mock_token.grants = ["API_VISION_PP_CREATE"]

    factory = APIRequestFactory()
    request = factory.post(
        "/api/rest/systems/vision/payment-plan-callback/",
        {"payplanSno": "UNKNOWN", "messageId": "abc123"},
        format="json",
    )
    force_authenticate(request, user=mock_user, token=mock_token)

    view = PaymentPlanCallbackView.as_view()
    response = view(request)

    assert response.status_code == 404
    assert response.data == {
        "status": "KO",
        "messageId": "abc123",
        "payplanSno": "UNKNOWN",
        "message": "Payment plan not found",
    }


@patch("hope.models.APILogEntry.objects.create")
@patch("hope.contrib.vision.views.PaymentPlanCallbackView._get_payment_plan")
def test_callback_view_non_success_status(mock_get, mock_log_entry) -> None:
    from rest_framework.test import APIRequestFactory, force_authenticate

    from hope.contrib.vision.views import PaymentPlanCallbackView

    mock_pp = _make_mock_payment_plan(unicef_id="PP043")
    mock_get.return_value = mock_pp
    mock_user = MagicMock()
    mock_token = MagicMock()
    mock_token.grants = ["API_VISION_PP_CREATE"]

    factory = APIRequestFactory()
    request = factory.post(
        "/api/rest/systems/vision/payment-plan-callback/",
        {
            "messageId": "msg-001",
            "payplanSno": "PP043",
            "vision_payplanSno": "00000062",
            "status": "ERROR",
            "error_message": "something went wrong",
        },
        format="json",
    )
    force_authenticate(request, user=mock_user, token=mock_token)

    view = PaymentPlanCallbackView.as_view()
    response = view(request)

    assert response.status_code == 200
    mock_get.assert_called_once_with("PP043")
    mock_pp.save.assert_called_once_with(update_fields=["internal_data"])
    assert response.data == {
        "status": "OK",
        "messageId": "msg-001",
        "payplanSno": "PP043",
        "message": "Callback received",
    }
    assert "vision" in mock_pp.internal_data
    entry = mock_pp.internal_data["vision"]["log"][0]
    assert entry["type"] == VisionLogEntryType.PUSH_NOTIFICATION.value
    assert entry["payload"]["payplanSno"] == "PP043"
    assert entry["payload"]["error_message"] == "something went wrong"
    assert entry["response"]["status"] == "OK"
    assert "vision_id" not in mock_pp.internal_data["vision"]
    assert mock_pp.internal_data["vision"]["sent"] is True
    assert mock_pp.internal_data["vision"]["status"] == "CALLBACK_FAILED"
    assert mock_pp.internal_data["vision"]["error_code"] == "VISION_STATUS_FAILED"
    assert "fc_numbers" not in mock_pp.internal_data["vision"]


@patch("hope.models.APILogEntry.objects.create")
@patch("hope.contrib.vision.views.PaymentPlanCallbackView._get_payment_plan")
def test_callback_view_unauthenticated(mock_get, mock_log_entry) -> None:
    from rest_framework.test import APIRequestFactory

    from hope.contrib.vision.views import PaymentPlanCallbackView

    factory = APIRequestFactory()
    request = factory.post(
        "/api/rest/systems/vision/payment-plan-callback/",
        {"payplanSno": "PP043"},
        format="json",
    )

    view = PaymentPlanCallbackView.as_view()
    response = view(request)

    assert response.status_code in (401, 403)
    mock_get.assert_not_called()


@patch("hope.models.APILogEntry.objects.create")
@patch("hope.contrib.vision.views.PaymentPlanCallbackView._get_payment_plan")
def test_callback_view_missing_payplan_sno(mock_get, mock_log_entry) -> None:
    from rest_framework.test import APIRequestFactory, force_authenticate

    from hope.contrib.vision.views import PaymentPlanCallbackView

    mock_user = MagicMock()
    mock_token = MagicMock()
    mock_token.grants = ["API_VISION_PP_CREATE"]

    factory = APIRequestFactory()
    request = factory.post(
        "/api/rest/systems/vision/payment-plan-callback/",
        {"messageId": "msg-001"},
        format="json",
    )
    force_authenticate(request, user=mock_user, token=mock_token)

    view = PaymentPlanCallbackView.as_view()
    response = view(request)

    assert response.status_code == 400
    assert response.data == {
        "status": "KO",
        "messageId": "msg-001",
        "payplanSno": "",
        "message": "Invalid callback payload",
    }
    mock_get.assert_not_called()


@pytest.mark.parametrize("vision_result", ["SUCCESS", "FC CREATE"])
@patch("hope.apps.account.actor_snapshot.MicrosoftGraphAPI")
def test_release_actor_snapshot_arrange_success_with_fc_act_build_assert_creator_snapshot_from_ad(
    mock_graph, callback_payment_plan: PaymentPlan, vision_result: str
) -> None:
    from hope.contrib.vision.views import PaymentPlanCallbackView

    mock_graph.return_value.get_user_data.return_value = {"jobTitle": "Finance Officer"}
    serializer = PaymentPlanCallbackRequestSerializer(
        data={"payplanSno": "PP044", "vision_payplanSno": "00000063", "status": vision_result, "fc_numbers": ["FC123"]}
    )
    serializer.is_valid()

    snapshot = PaymentPlanCallbackView._release_actor_snapshot(serializer)

    assert snapshot == ActorSnapshot(name="Anna Nowak", job_title="Finance Officer", job_title_source="AD")


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"payplanSno": "PP044", "status": "SUCCESS", "fc_numbers": []}, id="creation_acknowledgement"),
        pytest.param({"payplanSno": "PP044", "status": "FC CREATE", "fc_numbers": []}, id="fc_create_without_numbers"),
        pytest.param({"payplanSno": "PP044", "status": "FAILED", "fc_numbers": ["FC123"]}, id="failure"),
        pytest.param({"payplanSno": "PP-MISSING", "status": "SUCCESS", "fc_numbers": ["FC123"]}, id="unknown_plan"),
        pytest.param({"payplanSno": "PP044", "status": "SUCCESS", "fc_numbers": ["FC123"]}, id="missing_vision_id"),
    ],
)
@patch("hope.apps.account.actor_snapshot.MicrosoftGraphAPI")
def test_release_actor_snapshot_arrange_non_releasing_callback_act_build_assert_none_without_ad_lookup(
    mock_graph, payload: dict, callback_payment_plan: PaymentPlan
) -> None:
    from hope.contrib.vision.views import PaymentPlanCallbackView

    serializer = PaymentPlanCallbackRequestSerializer(data=payload)
    serializer.is_valid()

    snapshot = PaymentPlanCallbackView._release_actor_snapshot(serializer)

    assert snapshot is None
    mock_graph.assert_not_called()


@patch("hope.apps.account.actor_snapshot.MicrosoftGraphAPI")
def test_release_actor_snapshot_arrange_already_released_plan_act_build_assert_none_without_ad_lookup(
    mock_graph, released_callback_payment_plan: PaymentPlan
) -> None:
    from hope.contrib.vision.views import PaymentPlanCallbackView

    serializer = PaymentPlanCallbackRequestSerializer(
        data={"payplanSno": "PP044", "vision_payplanSno": "00000063", "status": "SUCCESS", "fc_numbers": ["FC123"]}
    )
    serializer.is_valid()

    snapshot = PaymentPlanCallbackView._release_actor_snapshot(serializer)

    assert snapshot is None
    mock_graph.assert_not_called()
