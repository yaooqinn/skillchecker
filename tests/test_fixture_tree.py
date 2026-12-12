"""End to end on tests/fixtures/repo: the expected findings and independence from $HOME."""
import json
import os
import subprocess
import sys

import pytest

from conftest import FIXTURES
from skillchecker.cli import run

HOSTS = ["spec", "claude-code", "copilot", "hermes"]
ALL_HOSTS = ["spec", "claude-code", "codex", "copilot", "hermes", "vscode"]


def _key(f: dict) -> tuple:
    return (f["id"], f["path"], f["line"], f["host"], f["severity"])


def test_fixture_tree_gives_exactly_the_expected_findings():
    expected = json.loads((FIXTURES / "repo.expected.json").read_text())
    actual = [f.to_dict() for f in run(FIXTURES / "repo", HOSTS)]
    assert sorted(map(_key, actual), key=str) == sorted(map(_key, expected), key=str)


@pytest.mark.parametrize("fmt", ["text", "json", "sarif", "github", "azure"])
def test_every_format_of_the_fixture_tree_is_its_recorded_output(fmt):
    # Each file of the tree has one kind, so a file that gets every kind that matches it gives
    # the output, fingerprints included, that the first matching kind gave (#32). With every
    # host, regenerate: skillchecker lint repo --hosts <ALL> --format <fmt> in tests/fixtures.
    proc = subprocess.run([sys.executable, "-m", "skillchecker", "lint", "repo", "--hosts",
                           ",".join(ALL_HOSTS), "--format", fmt, "--fail-on", "never"],
                          cwd=FIXTURES, capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == (FIXTURES / f"repo.output.{fmt}").read_text(encoding="utf-8")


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
