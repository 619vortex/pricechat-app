"""No test can reach a live Ollama or its proxies (tests/conftest.py)."""

import socket

import httpx
import pytest


@pytest.mark.parametrize("port", [11434, 11435, 11436])
def test_a_connection_to_ollama_is_refused(port: int) -> None:
    with pytest.raises(OSError, match="test guard"):
        socket.create_connection(("127.0.0.1", port), 2)
    with pytest.raises(httpx.ConnectError):
        httpx.get(f"http://127.0.0.1:{port}/api/tags", timeout=2)


def test_other_ports_still_work() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        socket.create_connection(s.getsockname(), 2).close()
