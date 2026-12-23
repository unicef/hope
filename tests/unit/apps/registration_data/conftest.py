from collections.abc import Callable, Iterator
from typing import Any

from kombu import Connection, Exchange, Queue
from kombu.message import Message
import pytest


@pytest.fixture
def hde_queue(settings: Any) -> Iterator[Queue]:
    """HDE's queue on an in-memory broker, bound the way HDE's stream-listener binds it."""
    settings.DEDUPLICATION_ENGINE_BROKER_URL = "memory://"
    with Connection("memory://") as connection:
        queue = Queue(
            "hope-dedup-engine:biographic_changes",
            Exchange("django-streaming-broadcast", type="topic"),
            routing_key="hde.biographic.individuals",
        )(connection.channel())
        queue.declare()
        queue.purge()
        yield queue
        queue.delete()


@pytest.fixture
def receive_from_hde_queue(hde_queue: Queue) -> Callable[[], list[Message]]:
    """Take all messages waiting in HDE's queue, oldest first."""

    def receive() -> list[Message]:
        return list(iter(lambda: hde_queue.get(no_ack=True), None))

    return receive
