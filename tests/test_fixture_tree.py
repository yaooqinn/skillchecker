"""End to end on tests/fixtures/repo: the expected findings and independence from $HOME."""
import json
import os
import subprocess
import sys

from conftest import FIXTURES
from skillchecker.cli import run

HOSTS = ["spec", "claude-code", "copilot", "hermes"]


def _key(f: dict) -> tuple:
    return (f["id"], f["path"], f["line"], f["host"], f["severity"])


def test_fixture_tree_gives_exactly_the_expected_findings():
    expected = json.loads((FIXTURES / "repo.expected.json").read_text())
    actual = [f.to_dict() for f in run(FIXTURES / "repo", HOSTS)]
    assert sorted(map(_key, actual), key=str) == sorted(map(_key, expected), key=str)


def test_clean_tree_has_no_findings():
    assert run(FIXTURES / "clean") == []


def test_output_does_not_depend_on_home(tmp_path):
    outputs = []
    for home in ("h1", "h2"):
        (tmp_path / home).mkdir()
        env = {**os.environ, "HOME": str(tmp_path / home)}
        proc = subprocess.run([sys.executable, "-m", "skillchecker", "lint", str(FIXTURES / "repo"),
                               "--hosts", ",".join(HOSTS), "--format", "sarif"],
                              env=env, capture_output=True, text=True)
        assert proc.returncode == 1, proc.stderr
        outputs.append(proc.stdout)
    assert outputs[0] == outputs[1]
