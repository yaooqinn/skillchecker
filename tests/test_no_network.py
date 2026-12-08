"""The network guard (no_network in conftest.py) reaches a Python process a test starts through
a sitecustomize on PYTHONPATH."""
import socket
import subprocess
import sys

import pytest

CONNECT = ("import socket, sys\n"
           "with socket.socket() as s:\n"
           "    s.settimeout(5)\n"
           "    s.connect((sys.argv[1], int(sys.argv[2])))\n")


def _connect(host: str, port: int, before: str = "") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", before + CONNECT, host, str(port)],
                          capture_output=True, text=True, timeout=60)


def test_a_child_process_cannot_connect_to_an_address_that_is_not_loopback():
    proc = _connect("192.0.2.1", 9)  # TEST-NET-1 (RFC 5737): reserved for documentation
    assert proc.returncode == 1
    assert "OSError: test guard: no connection to 192.0.2.1" in proc.stderr


def test_a_child_process_can_connect_to_loopback():
    with socket.create_server(("127.0.0.1", 0)) as server:
        proc = _connect(*server.getsockname())
    assert proc.returncode == 0, proc.stderr


@pytest.fixture(scope="module")
def earlier_pythonpath(tmp_path_factory):
    """A PYTHONPATH set before no_network runs, holding a module and a sitecustomize of its own
    (module scope: set up before the function-scoped no_network)."""
    path = tmp_path_factory.mktemp("earlier")
    (path / "earlier_module.py").write_text("")
    (path / "sitecustomize.py").write_text("import sys\nsys.earlier_hook_ran = True\n")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("PYTHONPATH", str(path))
        yield path


def test_a_child_process_keeps_the_pythonpath_and_startup_hook_it_had(earlier_pythonpath):
    before = ("import sys\n"
              "import earlier_module\n"
              "print('earlier hook ran:', getattr(sys, 'earlier_hook_ran', False))\n")
    proc = _connect("192.0.2.1", 9, before)
    assert proc.stdout == "earlier hook ran: True\n", proc.stderr
    assert "OSError: test guard: no connection to 192.0.2.1" in proc.stderr
