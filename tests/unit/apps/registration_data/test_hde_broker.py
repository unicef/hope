from collections.abc import Callable
from datetime import datetime
from typing import Any
from unittest.mock import patch
from uuid import UUID

from amqp.exceptions import MessageNacked, RecoverableConnectionError
from kombu import Connection
from kombu.message import Message
import pytest

from hope.apps.registration_data.api.hde_broker import HdeBroker, HdeBrokerConnectionError

PAYLOAD = {"business_area": "afghanistan", "program_code": "abc1", "items": [{"op": "delete", "reference_pk": "cw-1"}]}


@pytest.fixture
def unreachable_broker(settings: Any) -> None:
    settings.DEDUPLICATION_ENGINE_BROKER_URL = "amqp://guest:guest@127.0.0.1:1//"


def test_publish_wraps_payload_in_django_streaming_envelope(
    receive_from_hde_queue: Callable[[], list[Message]],
) -> None:
    with HdeBroker() as broker:
        broker.publish(PAYLOAD)

    (message,) = receive_from_hde_queue()
    body = message.decode()
    assert set(body) == {"id", "timestamp", "payload"}
    assert str(UUID(body["id"])) == body["id"]
    assert datetime.fromisoformat(body["timestamp"]).tzinfo is not None
    assert body["payload"] == PAYLOAD


def test_publish_sends_persistent_message_that_expires_after_14_days(
    receive_from_hde_queue: Callable[[], list[Message]],
) -> None:
    with HdeBroker() as broker:
        broker.publish(PAYLOAD)

    (message,) = receive_from_hde_queue()
    assert message.properties["delivery_mode"] == 2
    assert message.properties["expiration"] == "1209600000"
    assert message.headers["x-retries"] == 0


def test_entering_unreachable_broker_raises_connection_error(unreachable_broker: None) -> None:
    with pytest.raises(HdeBrokerConnectionError), HdeBroker():
        pass


def test_publish_raises_connection_error_when_connection_is_lost(hde_queue: Any) -> None:
    with (
        patch(
            "kombu.transport.memory.Channel.basic_publish", side_effect=RecoverableConnectionError("connection lost")
        ),
        HdeBroker() as broker,
        pytest.raises(HdeBrokerConnectionError, match="connection lost"),
    ):
        broker.publish(PAYLOAD)


def test_publish_names_the_cause_when_broker_stops_responding(hde_queue: Any) -> None:
    with (
        patch("kombu.transport.memory.Channel.basic_publish", side_effect=TimeoutError()),
        patch("kombu.transport.memory.Transport.connection_errors", (OSError,)),
        HdeBroker() as broker,
        pytest.raises(HdeBrokerConnectionError, match=r"Connection to HDE's RabbitMQ failed: TimeoutError\(\)"),
    ):
        broker.publish(PAYLOAD)


def test_publish_raises_when_broker_refuses_message(hde_queue: Any) -> None:
    with (
        patch("kombu.transport.memory.Channel.basic_publish", side_effect=MessageNacked()),
        HdeBroker() as broker,
        pytest.raises(MessageNacked),
    ):
        broker.publish(PAYLOAD)


def test_broker_connection_waits_for_publisher_confirms(hde_queue: Any) -> None:
    with (
        patch("hope.apps.registration_data.api.hde_broker.Connection", wraps=Connection) as connection_class,
        HdeBroker(),
    ):
        pass

    assert connection_class.call_args.kwargs["transport_options"] == {
        "confirm_publish": True,
        "read_timeout": 30,
        "write_timeout": 30,
    }
