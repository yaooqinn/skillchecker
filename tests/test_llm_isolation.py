"""`lint` must never load the model-call layer: it reads no key and calls no model."""
import subprocess
import sys

from conftest import FIXTURES


def test_lint_never_imports_the_model_call_layer():
    # The child gets the same network guard as the tests: lint looks up and connects to nothing.
    code = ("import socket, sys\n"
            "def no_network(*args, **kwargs):\n"
            "    raise OSError('test guard: no network for lint')\n"
            "socket.getaddrinfo = socket.socket.connect = socket.socket.connect_ex = no_network\n"
            "from skillchecker.cli import main\n"
            f"code = main(['lint', {str(FIXTURES / 'clean')!r}, '--hosts', 'spec'])\n"
            "print(code, sorted(m for m in sys.modules if m.startswith('skillchecker.llm')))\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         check=True).stdout
    assert out.splitlines()[-1] == "0 []"
