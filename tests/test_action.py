"""The composite action's shell steps, run with bash the way the runner runs them."""
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from conftest import FIXTURES

REPO = Path(__file__).resolve().parent.parent
STEPS = {s.get("name"): s for s in yaml.safe_load((REPO / "action.yml").read_text())["runs"]["steps"]}
BASH = shutil.which("bash")


def _runs_the_package(python: str | None) -> bool:
    return python is not None and subprocess.run(
        [python, "-I", "-c", "import sys; sys.exit(sys.version_info < (3, 10))"]).returncode == 0


# The OS's own Python when it can run the package; macOS ships 3.9, so it falls back to this one.
SYSTEM_PYTHON = next(p for p in (shutil.which("python3", path="/usr/bin:/bin"), sys.executable)
                     if _runs_the_package(p))

pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")


def _step(name: str, tmp_path: Path, env: dict, cwd: Path) -> subprocess.CompletedProcess:
    script = tmp_path / f"{name.replace(' ', '-')}.sh"
    script.write_text(STEPS[name]["run"])
    files = {"GITHUB_ENV": tmp_path / "github_env", "GITHUB_OUTPUT": tmp_path / "github_output"}
    for f in files.values():
        f.touch()
    full = {"HOME": str(tmp_path), "RUNNER_TEMP": str(tmp_path / "runner_temp"),
            "GITHUB_ACTION_PATH": str(REPO), **{k: str(v) for k, v in files.items()}, **env}
    (tmp_path / "runner_temp").mkdir(exist_ok=True)
    # The runner's default bash invocation for `shell: bash`.
    return subprocess.run([BASH, "--noprofile", "--norc", "-eo", "pipefail", str(script)],
                          cwd=cwd, env=full, capture_output=True, text=True, timeout=600)


def _bin_with(tmp_path: Path, **links: str) -> str:
    """A PATH of a directory holding only `links` (name -> target), then /usr/bin:/bin."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    for name, target in links.items():
        (bindir / name).symlink_to(target)
    return f"{bindir}:/usr/bin:/bin"


def _path_with_python(tmp_path: Path) -> str:
    """A PATH whose python is SYSTEM_PYTHON."""
    if os.name == "nt":  # a Windows PATH: the directory that holds python.exe
        return str(Path(SYSTEM_PYTHON).parent)
    return _bin_with(tmp_path, python=SYSTEM_PYTHON)


posix_stubs = pytest.mark.skipif(os.name == "nt", reason="stub interpreters are POSIX shell "
                                                         "scripts and links on a POSIX PATH")


def _installed_python(tmp_path: Path) -> str:
    env = dict(line.split("=", 1) for line in (tmp_path / "github_env").read_text().splitlines())
    return env["SKILLCHECKER_PYTHON"]


def test_install_ignores_modules_in_the_working_directory(tmp_path):
    work = tmp_path / "checkout"
    work.mkdir()
    for module in ("venv", "pip"):
        (work / f"{module}.py").write_text(
            f"open({str(tmp_path / 'hijacked')!r}, 'w').write('{module}')\nraise SystemExit(3)\n")
    proc = _step("Install skillchecker", tmp_path, {"PATH": _path_with_python(tmp_path)}, work)
    assert proc.returncode == 0, proc.stderr
    assert not (tmp_path / "hijacked").exists()
    version = subprocess.run([_installed_python(tmp_path), "-m", "skillchecker", "lint", "--help"],
                             capture_output=True, text=True)
    assert version.returncode == 0


@posix_stubs
def test_install_uses_python3_when_there_is_no_python(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "python3").symlink_to(SYSTEM_PYTHON)
    path = str(bindir)
    assert shutil.which("python", path=path) is None, "this test needs a PATH without python"
    proc = _step("Install skillchecker", tmp_path, {"PATH": path}, tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert Path(_installed_python(tmp_path)).exists()


@posix_stubs
def test_install_skips_a_python_older_than_3_10(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    old = bindir / "python"  # stands in for Python 2 or 3.9: it cannot run the package
    old.write_text("#!/bin/sh\necho 'Python 3.9' >&2\nexit 1\n")
    old.chmod(0o755)
    (bindir / "python3").symlink_to(SYSTEM_PYTHON)
    proc = _step("Install skillchecker", tmp_path, {"PATH": f"{bindir}:/usr/bin:/bin"}, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert Path(_installed_python(tmp_path)).exists()


def test_install_replaces_an_existing_environment(tmp_path):
    stale = tmp_path / "runner_temp" / "skillchecker-venv" / "stale.txt"
    stale.parent.mkdir(parents=True)
    stale.write_text("from an earlier run\n")
    proc = _step("Install skillchecker", tmp_path, {"PATH": _path_with_python(tmp_path)},
                 tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert not stale.exists()


@posix_stubs
def test_install_without_a_usable_python_reports_exit_code_2(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("python", "python3"):  # found first, and neither runs
        stub = bindir / name
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(0o755)
    proc = _step("Install skillchecker", tmp_path, {"PATH": f"{bindir}:/usr/bin:/bin"}, tmp_path)
    assert proc.returncode != 0
    assert "needs Python 3.10 or later" in proc.stdout
    assert (tmp_path / "github_output").read_text() == "exit-code=2\n"


@posix_stubs
def test_install_failure_after_python_selection_reports_exit_code_2(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    python = bindir / "python"
    python.write_text('#!/bin/sh\n[ "$2" = "-c" ] && exit 0\nexit 1\n')
    python.chmod(0o755)
    proc = _step("Install skillchecker", tmp_path, {"PATH": f"{bindir}:/usr/bin:/bin"}, tmp_path)
    assert proc.returncode != 0
    assert (tmp_path / "github_output").read_text() == "exit-code=2\n"


def _run(tmp_path: Path, paths: str, cwd: Path = REPO, fmt: str = "text",
         fail_on: str = "error", python: str = sys.executable) -> subprocess.CompletedProcess:
    env = {"PATH": os.environ["PATH"], "SKILLCHECKER_PYTHON": python,
           "INPUT_PATHS": paths, "INPUT_HOSTS": "spec", "INPUT_FORMAT": fmt,
           "INPUT_CONFIG": "", "INPUT_FAIL_ON": fail_on}
    return _step("Run skillchecker", tmp_path, env, cwd)


def test_run_lints_every_path_of_a_multiline_input(tmp_path):
    proc = _run(tmp_path, "tests/fixtures/clean\ntests/fixtures/repo\n")
    assert proc.returncode == 1, proc.stderr
    assert "tests/fixtures/repo/.agents/skills/" in proc.stdout
    assert "exit-code=1" in (tmp_path / "github_output").read_text()


def test_run_splits_a_multiline_input_with_crlf_line_ends(tmp_path):
    proc = _run(tmp_path, "tests/fixtures/clean\r\ntests/fixtures/repo\r\n")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "tests/fixtures/repo/.agents/skills/" in proc.stdout


def test_run_treats_paths_as_paths_not_options(tmp_path):
    proc = _run(tmp_path, "--help")
    assert proc.returncode == 2
    assert "not a directory" in proc.stdout + proc.stderr and "usage" not in proc.stdout


def test_run_rejects_empty_paths(tmp_path):
    proc = _run(tmp_path, " \n ")
    assert proc.returncode == 2
    assert "the paths input is empty" in proc.stdout + proc.stderr


def test_a_clean_tree_passes_through_the_run_step(tmp_path):
    proc = _run(tmp_path, str(FIXTURES / "clean"), cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "exit-code=0" in (tmp_path / "github_output").read_text()


def _crlf_python(tmp_path: Path) -> str:
    """An interpreter that ends lines with CRLF, as Python on Windows does on a pipe."""
    if os.name == "nt":
        return sys.executable
    script = tmp_path / "crlf.py"
    script.write_text("import subprocess, sys\n"
                      "proc = subprocess.run([sys.executable, *sys.argv[1:]], stdout=subprocess.PIPE)\n"
                      "sys.stdout.buffer.write(proc.stdout.replace(b'\\n', b'\\r\\n'))\n"
                      "sys.exit(proc.returncode)\n")
    # A shell wrapper, not a '#!' line: the kernel splits a '#!' line at a space in the path.
    wrapper = tmp_path / "crlf-python"
    wrapper.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(script))} "$@"\n')
    wrapper.chmod(0o755)
    return str(wrapper)


@pytest.mark.parametrize("line_end", ["LF", "CRLF"])
def test_run_stops_workflow_commands_around_output_that_is_not_annotations(tmp_path, line_end):
    python = _crlf_python(tmp_path) if line_end == "CRLF" else sys.executable
    proc = _run(tmp_path, "tests/fixtures/repo", python=python)
    first, *body, last = proc.stdout.splitlines()
    token = first.removeprefix("::stop-commands::")
    assert first.startswith("::stop-commands::") and len(token) >= 32
    assert last == f"::{token}::"
    assert any(line.startswith("tests/fixtures/repo/") for line in body)


def test_run_prints_annotations_as_workflow_commands(tmp_path):
    proc = _run(tmp_path, "tests/fixtures/repo", fmt="github")
    assert proc.returncode == 1
    *annotations, summary = proc.stdout.splitlines()
    assert annotations and all(line.startswith(("::error ", "::warning ", "::notice "))
                               for line in annotations)
    # The run summary is a plain log line: no annotation on every run.
    assert summary.startswith("skillchecker: ") and " files checked (" in summary


@pytest.mark.parametrize("fmt, fail_on, name", [("::warning::injected", "error", "format"),
                                                ("github", "::warning::injected", "fail-on")])
def test_run_rejects_an_unknown_choice_without_echoing_it(tmp_path, fmt, fail_on, name):
    proc = _run(tmp_path, "tests/fixtures/clean", fmt=fmt, fail_on=fail_on)
    assert proc.returncode == 2
    assert f"::error::skillchecker: unknown {name} input" in proc.stdout
    assert "injected" not in proc.stdout + proc.stderr
    assert "exit-code=2" in (tmp_path / "github_output").read_text()
