import enum
from collections.abc import Callable


class SendResult(enum.StrEnum):
    OK = "ok"
    # send buffer full: peer is alive but not keeping up (backpressure)
    AGAIN = "again"
    # socket closed, connection refused or errored
    DEAD = "dead"


class Transport:
    def __init__(self, url: str):
        self.url = url

        # invoked from a transport worker thread when an established
        # connection to the peer is lost; receivers must only schedule work,
        # never perform socket operations in the callback
        self.on_disconnect: Callable[[], None] | None = None

    def bind(self) -> None: ...

    def connect(self, timeout: float) -> None:
        """Connect to the peer; raises when it refuses, or when there is no
        connection after ``timeout`` seconds."""

    def close(self) -> None: ...

    def send(self, data: bytes) -> SendResult: ...

    def recv(self) -> bytes | None: ...

    def recv_fd(self) -> int: ...

    def send_fd(self) -> int: ...
