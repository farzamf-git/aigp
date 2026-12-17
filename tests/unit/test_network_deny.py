"""F9.2: the root conftest refuses IP connections unless a test is marked allow_network."""

import socket

import pytest


@pytest.mark.finding("F9.2")
def test_ip_connections_are_refused_by_default():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(RuntimeError, match="mark it allow_network"):
            sock.connect(("192.0.2.1", 443))  # TEST-NET-1: never routed
        with pytest.raises(RuntimeError, match="mark it allow_network"):
            sock.connect_ex(("192.0.2.1", 443))


@pytest.mark.allow_network
def test_marked_tests_may_use_a_local_socket():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.create_connection(server.getsockname(), timeout=1):
            pass
