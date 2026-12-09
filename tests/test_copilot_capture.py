"""The copilot-capture CI job and the two scripts it runs: tests/copilot_fetch.py, which fetches
the pinned Copilot CLI by integrity, and the render check of tests/copilot_golden.py, which
renders each `render` case with the texts the CLI wrote and compares the result with the
section the CLI sent. No test here runs the real CLI or reaches the network: the registry
record and the tarball are local files, and the CLI texts are stand-ins.
"""
import base64
import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

import copilot_fetch
import copilot_golden
from copilot_cases import CLI_PACKAGE, CLI_TARBALL, CLI_VERSION, Case, skill

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


# --- The job ---

def test_ci_regenerates_the_captures_with_the_fetched_cli_and_compares_them():
    """The job runs on pull requests too, fetches the CLI with the script below, regenerates
    every case into an empty directory with the render check, and compares the two trees. It
    keeps nothing: no artifact, no cache."""
    workflow = yaml.safe_load(WORKFLOW.read_text("utf-8"))
    events = workflow[True]  # YAML 1.1 reads the key `on` as true
    assert "pull_request" in events and events["push"] == {"branches": ["main"]}
    job = workflow["jobs"]["copilot-capture"]
    assert job["runs-on"] == "ubuntu-latest" and "if" not in job
    assert [s["with"]["python-version"] for s in job["steps"]
            if s.get("uses", "").startswith("actions/setup-python")] == ["3.13"]
    assert not [s for s in job["steps"] if "upload-artifact" in s.get("uses", "")
                or "cache" in s.get("uses", "")]
    texts = [s["run"] for s in job["steps"] if "run" in s]
    runs = [shlex.split(t) for t in texts]
    fetch = ["python", "tests/copilot_fetch.py", "$RUNNER_TEMP/copilot"]
    golden = ["python", "tests/copilot_golden.py", "--copilot", "$RUNNER_TEMP/copilot",
              "--out", "$RUNNER_TEMP/captures", "--check-render"]  # every case: no --only
    compare = ["diff", "-r", "tests/fixtures/copilot-index", "$RUNNER_TEMP/captures"]
    assert fetch in runs and golden in runs and compare in runs
    assert runs.index(fetch) < runs.index(golden) < runs.index(compare)
    # The namespace is checked before the capture, so a runner that blocks it fails there.
    [userns] = [i for i, t in enumerate(texts) if "unshare -rn" in t]
    assert userns < runs.index(golden)


# --- Fetching the CLI by integrity ---

def integrity(data: bytes) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


def tarball(executable: bytes, link: bool = False) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, data in (("package/package.json", b"{}"), ("package/LICENSE.md", b"terms")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        info = tarfile.TarInfo("package/copilot")
        if link:
            info.type, info.linkname = tarfile.SYMTYPE, "/bin/sh"
            tar.addfile(info)
        else:
            info.size, info.mode = len(executable), 0o755
            tar.addfile(info, io.BytesIO(executable))
    return out.getvalue()


EXECUTABLE = b"#!/bin/sh\necho stand-in\n"


@pytest.fixture
def registry(tmp_path, monkeypatch):
    """A registry record and a tarball as local files, with the pins set to them; returns a
    function that rewrites either before the fetch."""
    served = tmp_path / "served"
    served.mkdir()
    data = tarball(EXECUTABLE)
    tgz = served / "cli.tgz"
    monkeypatch.setattr(copilot_fetch, "CLI_TARBALL", tgz.as_uri())
    monkeypatch.setattr(copilot_fetch, "CLI_INTEGRITY", integrity(data))
    monkeypatch.setattr(copilot_fetch, "CLI_SHA256", hashlib.sha256(EXECUTABLE).hexdigest())
    record = served / "record.json"

    def serve(tar: bytes = data, listed: str | None = None, url: str | None = None) -> str:
        tgz.write_bytes(tar)
        record.write_text(json.dumps({"name": CLI_PACKAGE, "version": CLI_VERSION, "dist": {
            "tarball": url or tgz.as_uri(), "integrity": listed or integrity(data)}}), "utf-8")
        return record.as_uri()
    return serve


def test_the_registry_record_and_the_pins_name_the_one_tarball():
    assert copilot_fetch.REGISTRY == f"https://registry.npmjs.org/{CLI_PACKAGE}/{CLI_VERSION}"
    assert CLI_TARBALL.startswith("https://registry.npmjs.org/")


def test_the_fetch_writes_the_pinned_executable_and_nothing_else(registry, tmp_path):
    dest = tmp_path / "out" / "copilot"
    dest.parent.mkdir()
    copilot_fetch.fetch(dest, registry())
    assert dest.read_bytes() == EXECUTABLE
    assert sorted(p.name for p in dest.parent.iterdir()) == ["copilot"]
    if os.name == "posix":
        assert os.access(dest, os.X_OK)


@pytest.mark.parametrize("change,message", [
    (lambda serve: serve(listed=integrity(b"another tarball")), "the registry lists"),
    (lambda serve: serve(url="https://registry.npmjs.org/other.tgz"), "the registry lists"),
    (lambda serve: serve(tar=tarball(b"another executable")), "the tarball's integrity"),
])
def test_the_fetch_stops_on_a_record_or_a_tarball_other_than_the_pins(registry, tmp_path,
                                                                      change, message):
    dest = tmp_path / "out" / "copilot"
    dest.parent.mkdir()
    with pytest.raises(SystemExit) as stop:
        copilot_fetch.fetch(dest, change(registry))
    assert message in str(stop.value)
    assert list(dest.parent.iterdir()) == []


@pytest.mark.parametrize("link", [False, True])
def test_the_fetch_stops_on_an_executable_other_than_the_pinned_one(registry, tmp_path,
                                                                    monkeypatch, link):
    data = tarball(b"#!/bin/sh\necho other\n", link=link)
    monkeypatch.setattr(copilot_fetch, "CLI_INTEGRITY", integrity(data))
    dest = tmp_path / "out" / "copilot"
    dest.parent.mkdir()
    with pytest.raises(SystemExit) as stop:
        copilot_fetch.fetch(dest, registry(tar=data, listed=integrity(data)))
    assert "package/copilot" in str(stop.value)
    assert list(dest.parent.iterdir()) == []


# --- The render check, with the texts the CLI wrote ---

TEXTS = {f"builtin/{n}/description": f"\ue000 stand-in for {n} &amp; more"
         for n in ("customize-cloud-agent", "github-pr-media", "pr-stack")}
TEXTS["names-line/prefix"] = "\ue001 stand-in prefix: "
CASE = {"c": Case({"repo/.github/skills/a/SKILL.md": skill("a", "Mine & yours.")})}


def sent(texts: dict) -> str:
    """The section the CLI would send for CASE, written out by hand."""
    entry = ("<skill>\n  <name>{}</name>\n  <description>{}</description>\n"
             "  <location>{}</location>\n</skill>\n")
    return ("<skill>\n<available_skills>\n" + entry.format("a", "Mine &amp; yours.", "project")
            + "".join(entry.format(n, texts[f"builtin/{n}/description"], "builtin")
                      for n in ("customize-cloud-agent", "github-pr-media", "pr-stack"))
            + "</available_skills>\n</skill>")


def test_the_render_check_passes_when_the_rendered_section_is_the_one_sent(capsys):
    docs = {"c": {"section_digest": copilot_golden.digest(sent(TEXTS))}}
    copilot_golden.check_render(docs, TEXTS, CASE)
    out = capsys.readouterr().out
    assert "c: the rendered section is the one sent" in out and "stand-in" not in out


def test_the_render_check_stops_on_another_section_and_shows_digests_only(capsys):
    other = {**TEXTS, "builtin/pr-stack/description": "\ue000 another text"}
    docs = {"c": {"section_digest": copilot_golden.digest(sent(other))}}
    with pytest.raises(SystemExit) as stop:
        copilot_golden.check_render(docs, TEXTS, CASE)
    message = str(stop.value) + capsys.readouterr().out
    assert copilot_golden.digest(sent(TEXTS))["sha256"] in message
    assert copilot_golden.digest(sent(other))["sha256"] in message
    assert "stand-in" not in message and "another text" not in message


def test_the_render_check_stops_when_no_capture_gave_a_text_it_needs():
    docs = {"c": {"section_digest": copilot_golden.digest(sent(TEXTS))}}
    texts = {k: v for k, v in TEXTS.items() if k != "builtin/github-pr-media/description"}
    with pytest.raises(SystemExit) as stop:
        copilot_golden.check_render(docs, texts, CASE)
    assert "builtin/github-pr-media/description" in str(stop.value)


def test_the_render_check_skips_cases_the_renderer_does_not_render():
    cases = {"c": Case(CASE["c"].files, renderer="outside")}
    copilot_golden.check_render({"c": {"section_digest": None}}, TEXTS, cases)


# --- A failed capture shows no CLI output ---

def userns() -> bool:
    if not (sys.platform.startswith("linux") and shutil.which("unshare") and shutil.which("ip")):
        return False
    return subprocess.run(["unshare", "-rn", "true"], capture_output=True).returncode == 0


@pytest.mark.skipif(not userns(), reason="needs `unshare -rn` and `ip` (Linux)")
def test_a_failed_capture_reports_the_cli_output_by_digest_only(tmp_path):
    stub = tmp_path / "copilot"
    stub.write_text("#!/bin/sh\necho 'text the CLI wrote' >&2\nexit 3\n", encoding="utf-8")
    stub.chmod(0o755)
    with pytest.raises(SystemExit) as stop:
        copilot_golden.capture("c", CASE["c"], stub, tmp_path / "cache")
    message = str(stop.value)
    assert "exited 3" in message and "text the CLI wrote" not in message
    assert copilot_golden.digest("text the CLI wrote\n")["sha256"] in message
