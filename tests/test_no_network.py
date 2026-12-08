"""The network guard every test runs under (no_network in conftest.py) reaches the Python
processes a test starts."""
import socket
import subprocess
import sys

CONNECT = ("import socket, sys\n"
           "with socket.socket() as s:\n"
           "    s.settimeout(5)\n"
           "    s.connect((sys.argv[1], int(sys.argv[2])))\n")


def _connect(host: str, port: int) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", CONNECT, host, str(port)], capture_output=True,
                          text=True, timeout=60)


def test_a_child_process_cannot_connect_to_an_address_that_is_not_loopback():
    proc = _connect("192.0.2.1", 9)  # TEST-NET-1 (RFC 5737): reserved for documentation
    assert proc.returncode == 1
    assert "OSError: test guard: no connection to 192.0.2.1" in proc.stderr


def test_a_child_process_can_connect_to_loopback():
    with socket.create_server(("127.0.0.1", 0)) as server:
        proc = _connect(*server.getsockname())
    assert proc.returncode == 0, proc.stderr
