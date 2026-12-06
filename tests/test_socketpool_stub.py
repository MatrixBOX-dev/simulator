import errno
import socket
from types import SimpleNamespace

import pytest

from matrixbox_simulator.device.cpstubs.socketpool import SocketPool, _Socket

# What Python sets as errno for WSAEWOULDBLOCK on Windows, which isn't EAGAIN.
WINDOWS_EWOULDBLOCK = 140


class WindowsLikeSocket:
    """Raises the would-block error the way a Windows host socket does."""

    def _would_block(self, *_arguments: object) -> None:
        error = BlockingIOError(WINDOWS_EWOULDBLOCK, "WSAEWOULDBLOCK")
        raise error

    accept = recv = recv_into = send = sendall = _would_block


@pytest.fixture
def radio() -> SimpleNamespace:
    return SimpleNamespace(connected=True)


@pytest.mark.parametrize(
    ("method", "arguments"),
    [
        ("accept", ()),
        ("recv", (1024,)),
        ("recv_into", (bytearray(8),)),
        ("send", (b"hi",)),
        ("sendall", (b"hi",)),
    ],
)
def test_windows_would_block_is_raised_as_eagain(
    radio: SimpleNamespace, method: str, arguments: tuple
) -> None:
    wrapped = _Socket(WindowsLikeSocket(), radio)  # ty: ignore[invalid-argument-type]

    with pytest.raises(OSError) as raised:
        getattr(wrapped, method)(*arguments)

    assert raised.value.errno == errno.EAGAIN


def test_non_blocking_accept_without_client_raises_eagain(
    radio: SimpleNamespace,
) -> None:
    pool = SocketPool(radio)
    with pool.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        server.setblocking(False)

        with pytest.raises(OSError) as raised:
            server.accept()

    assert raised.value.errno == errno.EAGAIN


def test_accepted_client_is_wrapped(radio: SimpleNamespace) -> None:
    pool = SocketPool(radio)
    with pool.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]

        with socket.create_connection(("127.0.0.1", port)):
            client, _ = server.accept()
            client.setblocking(False)

            with pytest.raises(OSError) as raised:
                client.recv_into(bytearray(8))

            client.close()

    assert isinstance(client, _Socket)
    assert raised.value.errno == errno.EAGAIN
