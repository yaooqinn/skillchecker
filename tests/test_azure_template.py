"""The Azure Pipelines template's bash step, run with bash -e the way the agent runs it."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
TEMPLATE = yaml.safe_load((REPO / "templates" / "azure-pipelines.yml").read_text(encoding="utf-8"))
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")


def _step(tmp_path: Path, paths: str, fail_on: str = "error") -> subprocess.CompletedProcess:
    step = next(s for s in TEMPLATE["steps"] if "bash" in s)
    script = tmp_path / "step.sh"
    script.write_text(step["bash"], encoding="utf-8")
    env = {**os.environ, "AGENT_TEMPDIRECTORY": str(tmp_path),
           # The template's UsePythonVersion task puts a `python` first on PATH.
           "PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"],
           "SC_PATHS": paths, "SC_HOSTS": "spec", "SC_CONFIG": "", "SC_FAIL_ON": fail_on,
           "SC_PACKAGE": str(REPO),
           # The step installs from the package index, so it runs without the test network guard.
           "PYTHONPATH": ""}
    return subprocess.run([BASH, "--noprofile", "--norc", "-eo", "pipefail", str(script)],
                          cwd=REPO, env=env, capture_output=True, text=True, timeout=600)


def test_the_template_passes_a_clean_tree(tmp_path):
    proc = _step(tmp_path, "tests/fixtures/clean")
    assert proc.returncode == 0, proc.stderr
    assert "##vso[task.logissue" not in proc.stdout


def test_the_template_fails_on_errors_and_prints_azure_logging_commands(tmp_path):
    proc = _step(tmp_path, "tests/fixtures/clean\r\ntests/fixtures/repo\r\n")
    assert proc.returncode == 1, proc.stderr
    issues = [line for line in proc.stdout.splitlines() if line.startswith("##vso[task.logissue")]
    assert any("type=error;sourcepath=tests/fixtures/repo/" in line for line in issues)


def test_every_parameter_reaches_the_step():
    step = next(s for s in TEMPLATE["steps"] if "bash" in s)
    used = " ".join(str(v) for v in step["env"].values())
    for name in {p["name"] for p in TEMPLATE["parameters"]} - {"pythonVersion"}:
        assert f"parameters.{name}" in used, name


def test_the_template_rejects_empty_paths(tmp_path):
    proc = _step(tmp_path, " \r\n")
    assert proc.returncode == 2
    assert "##vso[task.logissue type=error]skillchecker: the paths parameter is empty" in proc.stdout


def test_the_template_leaves_other_files_in_the_agent_temp_directory_alone(tmp_path):
    kept = tmp_path / "skillchecker-venv" / "keep.txt"
    kept.parent.mkdir()
    kept.write_text("from another step\n", encoding="utf-8")
    assert _step(tmp_path, "tests/fixtures/clean").returncode == 0
    assert kept.exists()
