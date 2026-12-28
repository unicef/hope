from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any, Self
from uuid import uuid4

from django.conf import settings
from django.utils import timezone
from kombu import Connection, Producer
from kombu.entity import PERSISTENT_DELIVERY_MODE

# Declared by HDE's stream-listener. Never declare it here: RabbitMQ refuses a declaration with other settings.
EXCHANGE = "django-streaming-broadcast"
ROUTING_KEY = "hde.biographic.individuals"

# A message still queued after that long is dropped, so it has to outlast any HDE outage.
MESSAGE_TTL = timedelta(days=14)

CONNECT_TIMEOUT_SECONDS = 10
CONFIRM_TIMEOUT_SECONDS = 30
# Limits every other wait on the connection, also the one for RabbitMQ's answer when closing it.
SOCKET_TIMEOUT_SECONDS = 30


class HdeBrokerConnectionError(Exception):
    """RabbitMQ is unreachable or stopped responding, so trying other messages now makes no sense."""


class HdeBroker:
    """Connection to the RabbitMQ that carries individual changes to the Deduplication Engine (HDE).

    Contract: docs/src/biographic/integration/hope-changes.md in the hope-dedup-engine repository.
    """

    def __init__(self) -> None:
        self._connection = Connection(
            settings.DEDUPLICATION_ENGINE_BROKER_URL,
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            transport_options={
                # Without confirms a publish succeeds even if RabbitMQ never stored the message.
                "confirm_publish": True,
                # Without these a RabbitMQ that stops responding blocks the worker for hours.
                "read_timeout": SOCKET_TIMEOUT_SECONDS,
                "write_timeout": SOCKET_TIMEOUT_SECONDS,
            },
        )

    def __enter__(self) -> Self:
        with self._translate_connection_errors():
            self._connection.connect()
        return self

    def __exit__(self, *args: object) -> None:
        self._connection.release()

    def publish(self, payload: dict[str, Any]) -> None:
        """Send one message in django-streaming's envelope. Raises unless RabbitMQ confirms it."""
        body = {"id": str(uuid4()), "timestamp": timezone.now().isoformat(), "payload": payload}
        # A refused message closes its channel, so each message gets its own.
        with self._translate_connection_errors(), self._connection.channel() as channel:
            Producer(channel, serializer="json").publish(
                body,
                exchange=EXCHANGE,
                routing_key=ROUTING_KEY,
                delivery_mode=PERSISTENT_DELIVERY_MODE,
                expiration=MESSAGE_TTL.total_seconds(),
                headers={"x-retries": 0},
                confirm_timeout=CONFIRM_TIMEOUT_SECONDS,
            )

    @contextmanager
    def _translate_connection_errors(self) -> Iterator[None]:
        try:
            yield
        except self._connection.connection_errors as exc:
            # repr, because a timeout has no text of its own.
            raise HdeBrokerConnectionError(f"Connection to HDE's RabbitMQ failed: {exc!r}") from exc
