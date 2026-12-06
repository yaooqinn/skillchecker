"""`lint` must never load the model-call layer: it reads no key and calls no model."""
import subprocess
import sys

from conftest import FIXTURES


def test_lint_never_imports_the_model_call_layer():
    code = ("import sys\n"
            "from skillchecker.cli import main\n"
            f"code = main(['lint', {str(FIXTURES / 'clean')!r}, '--hosts', 'spec'])\n"
            "print(code, sorted(m for m in sys.modules if m.startswith('skillchecker.llm')))\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         check=True).stdout
    assert out.splitlines()[-1] == "0 []"
