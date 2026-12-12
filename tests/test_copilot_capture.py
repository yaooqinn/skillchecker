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
import re
import shlex
import sys
import tarfile
import urllib.error
from pathlib import Path

import pytest
import yaml

import copilot_fetch
import copilot_golden
from copilot_cases import CLI_PACKAGE, CLI_TARBALL, CLI_VERSION, GH, Case, Link, skill
from helpers import REQUIRE_USERNS, needs_symlinks, needs_userns

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


# --- The job ---

def test_ci_regenerates_the_captures_with_the_fetched_cli_and_compares_them():
    """The real CLI's texts stay in the runner's temporary directory and out of the log, the
    run-time capture runs with the real CLI, and a failure of any step fails the job, which runs
    before a pull request merges."""
    workflow = yaml.safe_load(WORKFLOW.read_text("utf-8"))
    events = workflow[True]  # YAML 1.1 reads the key `on` as true
    assert "pull_request" in events and events["push"] == {"branches": ["main"]}
    job = workflow["jobs"]["copilot-capture"]
    assert job["runs-on"] == "ubuntu-latest" and "if" not in job
    assert "continue-on-error" not in job
    assert [s["with"]["python-version"] for s in job["steps"]
            if s.get("uses", "").startswith("actions/setup-python")] == ["3.13"]
    assert not [s for s in job["steps"] if "upload-artifact" in s.get("uses", "")
                or "cache" in s.get("uses", "")]
    assert not [s for s in job["steps"] if "if" in s or "continue-on-error" in s]
    steps = [s for s in job["steps"] if "run" in s]
    runs = [shlex.split(s["run"]) for s in steps]
    fetch = ["python", "tests/copilot_fetch.py", "$RUNNER_TEMP/copilot"]
    tests = ["python", "-m", "pytest", "-q", "-rs", "tests/test_copilot_capture.py",
             "tests/test_copilot_cli.py", "tests/test_eval_trigger_copilot.py"]
    golden = ["python", "tests/copilot_golden.py", "--copilot", "$RUNNER_TEMP/copilot",
              "--out", "$RUNNER_TEMP/captures", "--check-render"]  # every case: no --only
    compare = ["diff", "-qr", "tests/fixtures/copilot-index", "$RUNNER_TEMP/captures"]
    [userns] = [i for i, s in enumerate(steps) if "unshare -rn true" in s["run"]]
    assert "sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0" in steps[userns]["run"]
    assert fetch in runs and tests in runs and golden in runs and compare in runs
    assert runs.index(fetch) < userns < runs.index(tests) < runs.index(golden) \
        < runs.index(compare)
    assert steps[runs.index(tests)]["env"] == {REQUIRE_USERNS: "1",
                                               "SKILLCHECKER_COPILOT": "${{ runner.temp }}/copilot"}
    assert steps[runs.index(golden)]["env"] == {"TMPDIR": "${{ runner.temp }}"}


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

    def serve(tar: bytes = data, listed: str | None = None, url: str | None = None,
              **identity) -> str:
        tgz.write_bytes(tar)
        record.write_text(json.dumps({
            "name": CLI_PACKAGE, "version": CLI_VERSION, **identity,
            "dist": {"tarball": url or tgz.as_uri(), "integrity": listed or integrity(data)}}),
            "utf-8")
        return record.as_uri()
    return serve


def test_the_registry_record_and_the_pins_name_the_one_tarball():
    assert copilot_fetch.REGISTRY == f"https://registry.npmjs.org/{CLI_PACKAGE}/{CLI_VERSION}"
    assert CLI_TARBALL.startswith("https://registry.npmjs.org/")


def test_the_fetch_writes_the_pinned_executable_and_nothing_else(registry, tmp_path,
                                                                 monkeypatch):
    read = []
    extractfile = tarfile.TarFile.extractfile
    monkeypatch.setattr(tarfile.TarFile, "extractfile",
                        lambda tar, member: read.append(member.name) or extractfile(tar, member))
    for name in ("extract", "extractall"):
        monkeypatch.setattr(tarfile.TarFile, name, None)  # nothing is unpacked to disk
    dest = tmp_path / "out" / "copilot"
    dest.parent.mkdir()
    copilot_fetch.fetch(dest, registry())
    assert read == ["package/copilot"]
    assert dest.read_bytes() == EXECUTABLE
    assert sorted(p.name for p in dest.parent.iterdir()) == ["copilot"]
    if os.name == "posix":
        assert os.access(dest, os.X_OK)


@pytest.mark.parametrize("change,message", [
    (lambda serve: serve(listed=integrity(b"another tarball")), "the registry lists"),
    (lambda serve: serve(url="https://registry.npmjs.org/other.tgz"), "the registry lists"),
    (lambda serve: serve(name="@github/other"), "another name"),
    (lambda serve: serve(version="0.0.1"), "another version"),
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


def flaky_tarball(monkeypatch, failures: int) -> list:
    """Make the first `failures` downloads of the tarball fail as a dropped connection does;
    returns the URLs opened."""
    opened, urlopen = [], copilot_fetch.urllib.request.urlopen

    def opening(url, timeout):
        opened.append(url)
        if url == copilot_fetch.CLI_TARBALL and opened.count(url) <= failures:
            raise urllib.error.URLError("connection reset")
        return urlopen(url, timeout=timeout)
    monkeypatch.setattr(copilot_fetch.urllib.request, "urlopen", opening)
    return opened


def test_a_failed_or_slow_download_is_begun_again(registry, tmp_path, monkeypatch, capsys):
    opened = flaky_tarball(monkeypatch, copilot_fetch.ATTEMPTS - 1)
    dest = tmp_path / "out" / "copilot"
    dest.parent.mkdir()
    copilot_fetch.fetch(dest, registry())
    assert dest.read_bytes() == EXECUTABLE
    assert opened.count(copilot_fetch.CLI_TARBALL) == copilot_fetch.ATTEMPTS
    assert "connection reset" in capsys.readouterr().err


def test_the_fetch_stops_when_no_download_finishes_in_time(registry, tmp_path, monkeypatch,
                                                            capsys):
    opened = flaky_tarball(monkeypatch, 0)
    monkeypatch.setattr(copilot_fetch, "DEADLINE", -1)  # every download runs past it
    dest = tmp_path / "out" / "copilot"
    dest.parent.mkdir()
    with pytest.raises(SystemExit) as stop:
        copilot_fetch.fetch(dest, registry())
    assert f"in {copilot_fetch.ATTEMPTS} tries" in str(stop.value)
    assert opened.count(copilot_fetch.CLI_TARBALL) == copilot_fetch.ATTEMPTS
    assert capsys.readouterr().err.count("seconds") == copilot_fetch.ATTEMPTS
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


def test_main_checks_every_render_case_it_captured(tmp_path, monkeypatch, capsys):
    """With --check-render, the script stops when any one `render` case's section is not the
    one sent, after writing the captures; without it, it does not check."""
    cases = {"a": CASE["c"], "b": CASE["c"], "out": Case(CASE["c"].files, renderer="outside")}
    other = {**TEXTS, "builtin/pr-stack/description": "\ue000 another text"}
    sections = {"a": sent(TEXTS), "b": sent(other), "out": sent(other)}
    cli = tmp_path / "copilot"
    cli.write_bytes(b"stand-in")
    monkeypatch.setattr(copilot_golden, "CLI_SHA256", hashlib.sha256(b"stand-in").hexdigest())
    monkeypatch.setattr(copilot_golden, "CASES", cases)
    monkeypatch.setattr(copilot_golden, "capture", lambda name, case, copilot, cache: (
        {"section": None, "load_errors": [], "request": REQUEST,
         "section_digest": copilot_golden.digest(sections[name])}, TEXTS))
    out = tmp_path / "captures"
    argv = ["copilot_golden.py", "--copilot", str(cli), "--out", str(out)]
    monkeypatch.setattr(sys, "argv", argv)
    copilot_golden.main()
    assert sorted(p.name for p in out.iterdir()) == ["a.json", "b.json", "out.json"]
    monkeypatch.setattr(sys, "argv", [*argv, "--check-render"])
    with pytest.raises(SystemExit) as stop:
        copilot_golden.main()
    assert str(stop.value).startswith("b: the rendered section is ")
    assert "a: the rendered section is the one sent" in capsys.readouterr().out


def test_the_render_check_skips_cases_the_renderer_does_not_render():
    cases = {"c": Case(CASE["c"].files, renderer="outside")}
    copilot_golden.check_render({"c": {"section_digest": None}}, TEXTS, cases)


# --- The parts a capture keeps as the CLI sent them ---

REQUEST = {"path": "/v1/chat/completions", "fields": ["messages", "model", "tools"],
           "section_in": {"message": 0, "role": "system"}, "tools": ["bash", "skill"]}


def template(description: str = "Mine &amp; yours.", name: str = "a",
             location: str = "project", names: str = "") -> str:
    """The section of CASE as a fixture keeps it, with the given entry for skill `a`, and the
    names line `names` if any."""
    section, _ = copilot_golden.copilot_cli.redact_section(sent(TEXTS))
    if names:
        section = section.replace(copilot_golden.copilot_cli.TAIL, copilot_golden.placeholder(
            "names-line/prefix") + names + copilot_golden.copilot_cli.TAIL)
    return section.replace("<name>a</name>\n  <description>Mine &amp; yours.</description>\n"
                           "  <location>project</location>",
                           f"<name>{name}</name>\n  <description>{description}</description>\n"
                           f"  <location>{location}</location>")


def run_main(tmp_path, monkeypatch, doc: dict, renderer: str) -> Path:
    """Run the script on CASE, with `renderer`, as if the CLI sent what `doc` keeps; the
    folder it writes to."""
    cli = tmp_path / "copilot"
    cli.write_bytes(b"stand-in")
    monkeypatch.setattr(copilot_golden, "CLI_SHA256", hashlib.sha256(b"stand-in").hexdigest())
    monkeypatch.setattr(copilot_golden, "CASES", {"c": Case(CASE["c"].files, renderer=renderer)})
    monkeypatch.setattr(copilot_golden, "capture", lambda name, case, copilot, cache: (
        {"request": REQUEST, "load_errors": [], **doc}, TEXTS))
    out = tmp_path / "captures"
    monkeypatch.setattr(sys, "argv",
                        ["copilot_golden.py", "--copilot", str(cli), "--out", str(out)])
    copilot_golden.main()
    return out


@pytest.mark.parametrize("renderer", ["render", "refuse", "outside"])
@pytest.mark.parametrize("section", [template(), template(names="a, pr-stack\n")],
                         ids=["entries", "names-line"])
def test_a_capture_keeps_the_probe_text_the_cli_sent(tmp_path, monkeypatch, renderer, section):
    out = run_main(tmp_path, monkeypatch, {"section": section}, renderer)
    assert json.loads((out / "c.json").read_text(encoding="utf-8"))["section"] == section


@needs_symlinks
def test_a_case_states_entries_only_for_skill_files_the_renderer_refuses():
    refused = "repo/.github/skills/r/SKILL.md"  # frontmatter that is not a mapping
    files = {**CASE["c"].files, refused: "---\n- a list\n---\nA & B.\n"}
    assert copilot_golden.listed(Case(files, listed={refused: ("r", "A & B.")})) == {
        ("project", "a"): {"Mine &amp; yours."}, ("project", "r"): {"A &amp; B."}}
    linked = {"repo/probe.md": skill("linked", "Linked."),
              "repo/.github/skills/alias/SKILL.md": Link("../../../probe.md")}
    assert copilot_golden.listed(Case(linked)) == {("project", "linked"): {"Linked."}}
    for path in ("repo/.github/skills/absent/SKILL.md", "repo/.github/skills/a/SKILL.md"):
        with pytest.raises(ValueError, match=re.escape(path)):
            copilot_golden.listed(Case(files, listed={path: ("x", "X.")}))


@needs_symlinks
def test_a_skill_reached_through_a_directory_link_is_kept_under_the_links_name():
    # No name in the frontmatter: the CLI names the skill after the folder it reaches it by.
    case = Case({"repo/shared/actual/SKILL.md": skill(None, "Mine & yours."),
                 "repo/.github/skills/a": Link("../../shared/actual")})
    copilot_golden.check_kept("c", case, {"request": REQUEST, "section": template()})


@needs_symlinks
def test_a_skill_file_linked_through_a_directory_link_is_read_where_the_os_reads_it():
    files = {"repo/data/probe.md": skill("p", "Probe."), "repo/current": Link("data")}
    through = {**files, f"{GH}/p/SKILL.md": Link("../../../current/probe.md")}
    assert copilot_golden.listed(Case(through)) == {("project", "p"): {"Probe."}}


@needs_symlinks
@pytest.mark.skipif(os.name == "nt", reason="Windows folds a '..' with the name before it first")
def test_a_skill_file_link_through_a_missing_folder_is_not_read():
    # The CLI runs on Linux, which looks up `missing` before it takes the `..`.
    files = {"repo/data/probe.md": skill("p", "Probe."),
             f"{GH}/p/SKILL.md": Link("../../../missing/../data/probe.md")}
    assert copilot_golden.listed(Case(files)) == {}


@needs_symlinks
def test_a_skill_file_link_out_of_the_case_is_not_read(tmp_path):
    # Only the case's own files are probe text.
    (tmp_path / "SKILL.md").write_text(skill("outside", "Not the case's."), encoding="utf-8")
    assert copilot_golden.listed(Case({f"{GH}/o/SKILL.md": Link(str(tmp_path / "SKILL.md"))})) == {}


FOREIGN = "A note the CLI added"


@pytest.mark.parametrize("renderer", ["render", "refuse", "outside"])
@pytest.mark.parametrize("doc", [
    pytest.param({"section": template(f"Mine &amp; yours. {FOREIGN}.")}, id="description"),
    pytest.param({"section": template(FOREIGN)}, id="description-replaced"),
    # Only the description the probe wrote, as the CLI escapes it, is the probe's text: not
    # its body, no text, or the same text spelled with another reference.
    pytest.param({"section": template("Body.")}, id="description-from-the-body"),
    pytest.param({"section": template("")}, id="description-empty"),
    pytest.param({"section": template("Mine &#38; yours.")}, id="description-respelled"),
    # A probe's text is its own entry's, at its own location.
    pytest.param({"section": template(location="user")}, id="location"),
    pytest.param({"section": template(names="a, cli-added\n")}, id="names-line"),
    pytest.param({"section": template().replace(copilot_golden.placeholder(
        "builtin/pr-stack/description"), FOREIGN)}, id="built-in-description"),
    pytest.param({"section": template(copilot_golden.placeholder("builtin/cli-added/description"),
                                      name="cli-added", location="builtin")},
                 id="built-in-unknown"),
    # A built-in skill sent as a project or personal one keeps its description as text.
    pytest.param({"section": template(FOREIGN, name="pr-stack")}, id="built-in-as-project"),
    pytest.param({"section": template(FOREIGN, name="pr-stack", location="user")},
                 id="built-in-as-personal"),
    pytest.param({"section": template(), "request": {**REQUEST, "fields": ["messages", FOREIGN]}},
                 id="field"),
    pytest.param({"section": template(), "request": {**REQUEST, "tools": ["bash", FOREIGN]}},
                 id="tool"),
    pytest.param({"section": template(),
                  "request": {**REQUEST, "section_in": {"message": 0, "role": FOREIGN}}},
                 id="role")])
def test_a_capture_stops_before_writing_text_the_probe_did_not_write(tmp_path, monkeypatch,
                                                                     capsys, doc, renderer):
    with pytest.raises(SystemExit) as stop:
        run_main(tmp_path, monkeypatch, doc, renderer)
    message = str(stop.value) + "".join(capsys.readouterr())
    assert message.startswith("c: ") and FOREIGN not in message
    assert re.search(r"'sha256': '[0-9a-f]{64}'", message), message  # shown by digest
    assert not (tmp_path / "captures" / "c.json").exists()


# --- A failed capture shows no CLI output ---

@pytest.mark.parametrize("setting", ["COPILOT", "COPILOT_OFFLINE", "LD_PRELOAD"])
def test_a_case_sets_only_the_settings_it_may(tmp_path, setting):
    case = Case(CASE["c"].files, env={setting: "x", "SKILL_CHAR_BUDGET": "1"})
    with pytest.raises(SystemExit) as stop:
        copilot_golden.capture("c", case, tmp_path / "copilot", tmp_path / "cache")
    assert f"the case sets ['{setting}']" in str(stop.value)
    assert not (tmp_path / "cache").exists()  # stopped before any process


@needs_userns
def test_the_cli_runs_with_only_loopback_and_a_failure_shows_output_by_digest(tmp_path):
    # The stub runs as the CLI: it exits 4 in this test's network namespace and 5 when it sees
    # an interface other than loopback. It sends the stand-in a request whose bad header the
    # stand-in's error output quotes, and writes to its own stderr, then exits 3.
    outside = os.readlink("/proc/self/ns/net")
    stub = tmp_path / "copilot"
    stub.write_text(f"""#!/bin/bash
[ "$(readlink /proc/self/ns/net)" = '{outside}' ] && exit 4
[ "$(ip -o link show | wc -l)" = 1 ] && ip -o link show | grep -q ' lo:' || exit 5
exec 3<>/dev/tcp/127.0.0.1/{copilot_golden.PORT}
printf 'POST /v1/x HTTP/1.1\\r\\nContent-Length: header-sentinel\\r\\n\\r\\n' >&3
cat <&3 > /dev/null
echo 'text the CLI wrote' >&2
exit 3
""", encoding="utf-8")
    stub.chmod(0o755)
    with pytest.raises(SystemExit) as stop:
        copilot_golden.capture("c", CASE["c"], stub, tmp_path / "cache")
    message = str(stop.value)
    assert "exited 3" in message, message
    assert "text the CLI wrote" not in message and "header-sentinel" not in message
    assert copilot_golden.digest("text the CLI wrote\n")["sha256"] in message
    # The stand-in's error output, which quotes the header, is there, by digest only.
    assert re.search(r"'stand-in': \{'sha256': '[0-9a-f]{64}', 'utf16_len': [1-9]", message)
