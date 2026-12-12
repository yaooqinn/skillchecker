"""The run-time capture of the texts GitHub Copilot CLI writes into its skill list
(skillchecker.llm.copilot_cli): the executable check, the capture in a network namespace with
only loopback, the checks against CLI_TEXT, and the private cache. Every failure raises
CopilotCliError, on which the command exits 2, and no message or output holds a text the CLI
wrote.

The CLI here is a stub executable whose SHA-256 the test pins, and the requests are stubs whose
texts the test pins: no test reaches the network. Only the last test runs the real CLI, in CI's
copilot-capture job, which passes it in SKILLCHECKER_COPILOT.
"""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

import copilot_golden
from copilot_cases import CASES
from helpers import needs_fifo, needs_symlinks, needs_userns
from skillchecker.llm import copilot_cli
from skillchecker.llm.copilot_cli import CopilotCliError

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "copilot-index"
BUILTINS = ("customize-cloud-agent", "github-pr-media", "pr-stack")
POSIX = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")

# Stand-ins for the six texts. Each holds SENTINEL, which no message or output may show.
SENTINEL = "cli-sentinel"
STUB = {
    "skill/description": f"Load a skill ({SENTINEL} 1).\n<skills_instructions>\nUse it.\n"
                         "</skills_instructions>",
    "skill/parameters/properties/skill/description": f"The skill ({SENTINEL} 2).",
    "builtin/customize-cloud-agent/description": f"{SENTINEL} 3 &amp; more",
    "builtin/github-pr-media/description": f"{SENTINEL} 4",
    "builtin/pr-stack/description": f"{SENTINEL} 5",
    "names-line/prefix": f"{SENTINEL} 6 prefix: ",
}


def pins(texts: dict) -> dict:
    return {cli_id: copilot_cli.digest(text) for cli_id, text in texts.items()}


@pytest.fixture(autouse=True)
def pinned(monkeypatch, tmp_path):
    """The stand-ins are the pinned texts, and the cache is below tmp_path."""
    monkeypatch.setattr(copilot_cli, "CLI_TEXT", pins(STUB))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))


def no_text(*shown: str) -> None:
    for text in shown:
        assert SENTINEL not in text, text


def entry(name: str, description: str, location: str) -> str:
    return (f"<skill>\n  <name>{name}</name>\n  <description>{description}</description>\n"
            f"  <location>{location}</location>\n</skill>\n")


def section(texts: dict = STUB) -> str:
    """A section that holds every text: the built-ins as entries, and a names line."""
    return ("<skill>\n<available_skills>\n" + entry("probe", "A probe.", "project")
            + "".join(entry(n, texts[f"builtin/{n}/description"], "builtin") for n in BUILTINS)
            + texts["names-line/prefix"] + "s014, s015\n</available_skills>\n</skill>")


def tool(texts: dict = STUB) -> dict:
    return {"name": "skill", "description": texts["skill/description"],
            "parameters": {"type": "object", "properties": {"skill": {
                "type": "string",
                "description": texts["skill/parameters/properties/skill/description"]}},
                "required": ["skill"]}}


def body(sections: list | None = None, tools: list | None = None) -> dict:
    sections = [section()] if sections is None else sections
    tools = [tool()] if tools is None else tools
    return {"model": "capture-model",
            "messages": [{"role": "system", "content": "Before.\n" + "\n".join(sections)
                          + "\nAfter."}, {"role": "user", "content": "Say hello."}],
            "tools": [{"type": "function", "function": {"name": "bash", "parameters": {}}},
                      *({"type": "function", "function": t} for t in tools)]}


def request(doc: dict | None = None, method: str = "POST",
            path: str = "/v1/chat/completions") -> dict:
    return {"method": method, "path": path,
            "body": json.dumps(body() if doc is None else doc)}


def stub_executable(tmp_path: Path, monkeypatch, content: bytes = b"#!/bin/sh\nexit 0\n") -> Path:
    exe = tmp_path / "copilot"
    exe.write_bytes(content)
    exe.chmod(0o755)
    monkeypatch.setattr(copilot_cli, "CLI_SHA256", hashlib.sha256(content).hexdigest())
    return exe


# --- The probe trees and the pins ---

def test_the_probes_are_capture_cases_the_renderer_renders():
    assert sorted(copilot_cli.PROBES) == ["budget-over", "one-skill"]
    for name, files in copilot_cli.PROBES.items():
        case = CASES[name]
        assert case.files == files and case.renderer == "render" and case.section
        assert case.cwd == "repo" and case.env == {}


def test_the_committed_captures_of_the_probes_give_every_pinned_text():
    from copilot_cases import CLI_TEXT
    found = {}
    for name in copilot_cli.PROBES:
        doc = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
        found.update(doc["cli_text"])
        assert doc["skill_tool"]["description"] == CLI_TEXT["skill/description"]
    assert set(found) | {"skill/description", "skill/parameters/properties/skill/description"} \
        == set(CLI_TEXT)


def test_the_tests_and_the_renderer_use_the_package_pins():
    import copilot_cases
    from skillchecker.llm import copilot_index
    for pin in ("CLI_VERSION", "CLI_PACKAGE", "CLI_TARBALL", "CLI_INTEGRITY", "CLI_SHA256"):
        assert getattr(copilot_cases, pin) is getattr(copilot_cli, pin)
    assert copilot_index.CLI_VERSION == copilot_cli.CLI_VERSION


# --- The executable ---

def test_a_missing_executable_is_refused(tmp_path):
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(tmp_path / "copilot")
    assert "cannot be read" in str(stop.value) and str(tmp_path / "copilot") in str(stop.value)
    assert f"{copilot_cli.CLI_PACKAGE}@{copilot_cli.CLI_VERSION}" in str(stop.value)


def test_a_relative_executable_path_is_named_as_the_absolute_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(Path("copilot"))
    assert "cannot be read" in str(stop.value)
    assert str(stop.value).endswith(f": {tmp_path / 'copilot'}")


def test_a_directory_is_not_the_executable(tmp_path):
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(tmp_path)
    assert "not a file" in str(stop.value)
    assert f"{copilot_cli.CLI_PACKAGE}@{copilot_cli.CLI_VERSION}" in str(stop.value)


@needs_fifo
def test_a_fifo_is_not_the_executable_and_does_not_block(tmp_path):
    os.mkfifo(tmp_path / "copilot")
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(tmp_path / "copilot")
    assert "not a file" in str(stop.value)


def test_an_executable_off_its_pinned_sha256_is_refused(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(copilot_cli, "capture", lambda copilot: calls.append(copilot))
    exe = tmp_path / "copilot"
    exe.write_bytes(b"#!/bin/sh\necho another CLI\n")
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    message = str(stop.value)
    # The package and version to fetch, and the SHA-256 found, come first: an error message is
    # cut to 300 characters, and the path last.
    assert message.startswith(f"the Copilot CLI is `package/copilot` of "
                              f"{copilot_cli.CLI_PACKAGE}@{copilot_cli.CLI_VERSION}; ")
    assert message.index(hashlib.sha256(exe.read_bytes()).hexdigest()) < message.index(str(exe))
    assert "another CLI" not in message
    assert calls == []


# --- The checks, on stub requests ---

def test_the_texts_are_taken_from_the_request_by_structure():
    assert copilot_cli.texts_of_requests([request()]) == STUB


@pytest.mark.parametrize("requests,count", [
    ([], 0),
    ([request(), request()], 2),
    ([request(method="GET")], 1),
    ([request(path="/v1/responses")], 1),
    ([{**request(), "body": None}], 1),  # a body that did not arrive whole
])
def test_a_run_that_sends_other_than_one_whole_request_is_refused(requests, count):
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.texts_of_requests(requests)
    assert f"sent {count} requests, not one whole POST to /v1/chat/completions" in str(stop.value)
    no_text(str(stop.value))


@pytest.mark.parametrize("doc,reason", [
    (body(sections=[]), "expected one skill section and one skill tool, got 0 and 1"),
    (body(tools=[]), "expected one skill section and one skill tool, got 1 and 0"),
    (body(sections=[section(), section()]), "2 skill sections in one message"),
    (body(tools=[tool(), tool()]), "2 skill tools"),
    ({"messages": "x"}, "the request does not have the expected shape"),
    (body(sections=[section().replace("<available_skills>\n", "<available_skills>\nnote\n")]),
     "unexpected text after the entries"),
    (body(tools=[{**tool(), "extra": f"{SENTINEL}"}]),
     "the skill tool does not have the expected shape"),
])
def test_a_request_of_another_shape_is_refused(doc, reason):
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.texts_of_requests([request(doc)])
    assert reason in str(stop.value)
    no_text(str(stop.value))


def test_a_section_in_two_messages_is_refused():
    doc = body()
    doc["messages"].append({"role": "system", "content": section()})
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.texts_of_requests([request(doc)])
    assert "the skill section is in 2 messages" in str(stop.value)


def test_a_built_in_whose_name_is_not_a_name_is_refused_without_showing_it():
    prose = f"Use this {SENTINEL} now"
    doc = body(sections=[section().replace("<name>pr-stack</name>", f"<name>{prose}</name>")])
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.texts_of_requests([request(doc)])
    assert "unexpected text after the entries" in str(stop.value)
    no_text(str(stop.value))


def test_a_built_in_name_longer_than_a_name_is_refused_without_showing_it():
    long_name = "x" * 64 + "y"
    doc = body(sections=[section().replace("<name>pr-stack</name>", f"<name>{long_name}</name>")])
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.texts_of_requests([request(doc)])
    assert long_name not in str(stop.value)


def test_a_built_in_listed_twice_is_refused():
    twice = entry("pr-stack", f"{SENTINEL} other", "builtin")
    prefix = STUB["names-line/prefix"]
    doc = body(sections=[section().replace(prefix, twice + prefix)])
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.texts_of_requests([request(doc)])
    assert "the built-in skill pr-stack is listed twice" in str(stop.value)
    no_text(str(stop.value))


def test_a_lone_surrogate_is_a_text_off_its_pin_not_a_crash():
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.check_texts({**STUB, "names-line/prefix": "\ud800: "})
    assert "names-line/prefix is not the text" in str(stop.value)


def test_a_text_off_its_pin_is_refused_by_id_and_digest():
    other = {**STUB, "builtin/pr-stack/description": f"{SENTINEL} another"}
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.check_texts(other)
    message = str(stop.value)
    assert "builtin/pr-stack/description" in message
    assert copilot_cli.digest(other["builtin/pr-stack/description"])["sha256"] in message
    no_text(message)


def test_a_text_no_pin_names_is_refused():
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.check_texts({**STUB, "builtin/discover-resources/description": SENTINEL})
    assert "builtin/discover-resources/description" in str(stop.value)
    no_text(str(stop.value))


@pytest.mark.parametrize("missing", sorted(STUB))
def test_each_pinned_text_must_be_found(missing):
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.check_texts({k: v for k, v in STUB.items() if k != missing})
    assert missing in str(stop.value)
    no_text(str(stop.value))


@pytest.mark.parametrize("description", [
    "No element.", "<skills_instructions>a</skills_instructions><skills_instructions>b"
    "</skills_instructions>", "</skills_instructions>a<skills_instructions>"])
def test_the_tool_description_holds_exactly_one_instructions_element(description, monkeypatch):
    texts = {**STUB, "skill/description": description}
    monkeypatch.setattr(copilot_cli, "CLI_TEXT", pins(texts))
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.check_texts(texts)
    assert "exactly one <skills_instructions> element" in str(stop.value)


def test_the_texts_show_ids_and_digests_only():
    texts = copilot_cli.check_texts(STUB)
    assert dict(texts) == STUB
    no_text(repr(texts), str(texts), f"{texts}")
    assert '<cli-text id="names-line/prefix"/>' in repr(texts)


# --- The cache ---

@pytest.fixture
def captured(monkeypatch):
    """Replace the capture with one that gives the stand-ins; returns the list of its calls."""
    calls = []
    monkeypatch.setattr(copilot_cli, "capture", lambda copilot: calls.append(copilot) or dict(STUB))
    return calls


def cache_path(base: Path) -> Path:
    return base / "skillchecker" / "copilot" / f"{copilot_cli.CLI_SHA256}.json"


def write_cache(tmp_path: Path, content: str, mode: int = 0o600) -> Path:
    """A cache file as a run leaves it (mode 0600), holding `content`."""
    path = cache_path(tmp_path / "xdg-cache")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, "utf-8")
    path.chmod(mode)
    return path


def good_cache() -> str:
    return json.dumps({"cli_sha256": copilot_cli.CLI_SHA256, "texts": STUB})


# Elsewhere, where its privacy cannot be checked or its folders opened without following a
# link, the cache is neither read nor written.
posix_cache = pytest.mark.skipif(not copilot_cli.ANCHORED,
                                 reason="the cache is read and written on POSIX systems only")


def test_the_texts_are_cached_privately_and_read_on_the_next_run(tmp_path, monkeypatch,
                                                                captured, capfd):
    exe = stub_executable(tmp_path, monkeypatch)
    assert dict(copilot_cli.read_texts(exe)) == STUB
    path = cache_path(tmp_path / "xdg-cache")
    if copilot_cli.ANCHORED:
        assert json.loads(path.read_text("utf-8"))["texts"] == STUB
        assert path.stat().st_mode & 0o777 == 0o600
        assert sorted(p.name for p in path.parent.iterdir()) == [path.name]  # no temporary file
    else:
        assert not (tmp_path / "xdg-cache").exists()
    assert dict(copilot_cli.read_texts(exe)) == STUB
    # Read where its privacy can be checked (POSIX), and captured anew elsewhere.
    assert len(captured) == (1 if copilot_cli.ANCHORED else 2)
    out = capfd.readouterr()
    no_text(out.out, out.err)


@posix_cache
@pytest.mark.parametrize("xdg", [None, "", "relative/cache"])
def test_without_an_absolute_xdg_cache_home_the_cache_is_below_home(xdg, tmp_path, monkeypatch,
                                                                   captured):
    exe = stub_executable(tmp_path, monkeypatch)
    if xdg is None:
        monkeypatch.delenv("XDG_CACHE_HOME")
    else:
        monkeypatch.setenv("XDG_CACHE_HOME", xdg)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    copilot_cli.read_texts(exe)
    assert cache_path(tmp_path / "home" / ".cache").is_file()


@posix_cache
@pytest.mark.parametrize("content", [
    "not json", "[]", json.dumps({"texts": STUB}),
    json.dumps({"cli_sha256": "0" * 64, "texts": STUB}),
    json.dumps({"cli_sha256": None, "texts": {**STUB, "names-line/prefix": "other: "}}),
    json.dumps({"cli_sha256": None, "texts": {k: v for k, v in STUB.items()
                                              if k != "names-line/prefix"}}),
    json.dumps({"cli_sha256": None, "texts": {**STUB, "names-line/prefix": "\ud800: "}}),
])
def test_a_cache_that_is_malformed_or_off_its_pins_is_captured_anew(content, tmp_path,
                                                                    monkeypatch, captured):
    exe = stub_executable(tmp_path, monkeypatch)
    path = write_cache(tmp_path, content.replace("null", json.dumps(copilot_cli.CLI_SHA256)))
    assert dict(copilot_cli.read_texts(exe)) == STUB
    assert len(captured) == 1
    assert json.loads(path.read_text("utf-8"))["texts"] == STUB


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes")
def test_a_cache_others_can_read_is_captured_anew_and_made_private(tmp_path, monkeypatch,
                                                                  captured):
    exe = stub_executable(tmp_path, monkeypatch)
    path = write_cache(tmp_path, good_cache(), mode=0o644)
    assert dict(copilot_cli.read_texts(exe)) == STUB
    assert len(captured) == 1 and path.stat().st_mode & 0o777 == 0o600


def test_a_cache_that_cannot_be_read_is_captured_anew(tmp_path, monkeypatch, captured):
    exe = stub_executable(tmp_path, monkeypatch)
    path = write_cache(tmp_path, good_cache())
    real_open = os.open

    def refuse(file, *args, **kwargs):
        if os.fspath(file) in (str(path), path.name):
            raise PermissionError(13, "Permission denied")
        return real_open(file, *args, **kwargs)
    monkeypatch.setattr(copilot_cli.os, "open", refuse)
    assert dict(copilot_cli.read_texts(exe)) == STUB
    assert len(captured) == 1


def test_a_warm_cache_does_not_pass_another_executable(tmp_path, monkeypatch, captured):
    exe = stub_executable(tmp_path, monkeypatch)
    write_cache(tmp_path, good_cache())
    exe.write_bytes(b"#!/bin/sh\necho another\n")
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "is not the pinned Copilot CLI" in str(stop.value) and captured == []


@pytest.mark.skipif(os.name != "posix", reason="the cache is read on POSIX systems only")
def test_a_dry_run_reads_a_warm_cache(tmp_path, monkeypatch, captured):
    exe = stub_executable(tmp_path, monkeypatch)
    write_cache(tmp_path, good_cache())
    assert dict(copilot_cli.read_texts(exe, write_cache=False)) == STUB
    assert captured == []


@pytest.mark.skipif(os.name != "posix", reason="POSIX owners")
def test_a_cache_of_another_user_is_captured_anew(tmp_path, monkeypatch, captured):
    exe = stub_executable(tmp_path, monkeypatch)
    write_cache(tmp_path, good_cache())
    monkeypatch.setattr(copilot_cli.os, "getuid", lambda: os.stat(tmp_path).st_uid + 1)
    assert dict(copilot_cli.read_texts(exe, write_cache=False)) == STUB
    assert len(captured) == 1


def test_a_cache_too_large_to_be_one_is_captured_anew(tmp_path, monkeypatch, captured):
    exe = stub_executable(tmp_path, monkeypatch)
    write_cache(tmp_path, good_cache() + " " * copilot_cli.CACHE_LIMIT)
    assert dict(copilot_cli.read_texts(exe, write_cache=False)) == STUB
    assert len(captured) == 1


@posix_cache
@needs_symlinks
def test_the_protected_folders_are_checked_again_before_the_write_even_from_a_generator(
        tmp_path, monkeypatch):
    # The trusted root becomes a link to the cache's folder while the capture runs.
    exe = stub_executable(tmp_path, monkeypatch)
    (tmp_path / "root").mkdir()

    def capture(copilot):
        (tmp_path / "root").rmdir()
        (tmp_path / "root").symlink_to(tmp_path / "xdg-cache", target_is_directory=True)
        return dict(STUB)
    monkeypatch.setattr(copilot_cli, "capture", capture)
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe, protected=(p for p in [tmp_path / "root"]))
    assert f"inside {tmp_path / 'root'}" in str(stop.value)
    assert not cache_path(tmp_path / "xdg-cache").exists()


@posix_cache
@needs_symlinks
def test_the_cache_path_is_checked_again_before_the_write(tmp_path, monkeypatch):
    # A link put on the path while the capture runs.
    exe = stub_executable(tmp_path, monkeypatch)
    (tmp_path / "elsewhere").mkdir()

    def capture(copilot):
        (tmp_path / "xdg-cache").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
        return dict(STUB)
    monkeypatch.setattr(copilot_cli, "capture", capture)
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "symbolic link" in str(stop.value)
    assert not any(p.is_file() for p in (tmp_path / "elsewhere").rglob("*"))


@pytest.mark.skipif(os.name != "posix", reason="POSIX HOME")
def test_an_empty_home_without_xdg_cache_home_is_refused(tmp_path, monkeypatch, captured):
    exe = stub_executable(tmp_path, monkeypatch)
    monkeypatch.delenv("XDG_CACHE_HOME")
    monkeypatch.setenv("HOME", "")
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "HOME is not set" in str(stop.value) and captured == []


@needs_fifo
def test_a_cache_that_is_not_a_regular_file_is_captured_anew(tmp_path, monkeypatch, captured):
    exe = stub_executable(tmp_path, monkeypatch)
    path = cache_path(tmp_path / "xdg-cache")
    path.parent.mkdir(parents=True)
    os.mkfifo(path)  # reading it would block
    assert dict(copilot_cli.read_texts(exe)) == STUB
    assert path.is_file() and len(captured) == 1


def test_a_dry_run_writes_no_cache(tmp_path, monkeypatch, captured):
    exe = stub_executable(tmp_path, monkeypatch)
    assert dict(copilot_cli.read_texts(exe, write_cache=False)) == STUB
    assert not (tmp_path / "xdg-cache").exists()


@pytest.mark.parametrize("inside", ["root", "out"])
def test_a_cache_inside_the_trusted_root_or_out_is_refused(inside, tmp_path, monkeypatch,
                                                           captured):
    exe = stub_executable(tmp_path, monkeypatch)
    protected = {"root": tmp_path / "root", "out": tmp_path / "out"}
    monkeypatch.setenv("XDG_CACHE_HOME", str(protected[inside] / "cache"))
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe, protected=list(protected.values()))
    assert f"inside {protected[inside]}" in str(stop.value)
    assert captured == [] and not (protected[inside] / "cache").exists()


@needs_symlinks
@pytest.mark.parametrize("link", ["xdg-cache", "xdg-cache/skillchecker"])
def test_a_cache_path_with_a_symbolic_link_on_it_is_refused(link, tmp_path, monkeypatch,
                                                            captured):
    exe = stub_executable(tmp_path, monkeypatch)
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / link).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / link).symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "symbolic link" in str(stop.value) and str(tmp_path / link) in str(stop.value)
    assert captured == [] and list((tmp_path / "elsewhere").iterdir()) == []


@posix_cache
def test_a_cache_that_cannot_be_written_is_refused(tmp_path, monkeypatch, captured):
    exe = stub_executable(tmp_path, monkeypatch)
    (tmp_path / "xdg-cache").write_text("a file, not a directory")
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "cannot write the cache" in str(stop.value)
    no_text(str(stop.value))


@posix_cache
def test_a_failed_write_leaves_the_cache_as_it_was(tmp_path, monkeypatch, captured):
    exe = stub_executable(tmp_path, monkeypatch)
    path = cache_path(tmp_path / "xdg-cache")
    path.parent.mkdir(parents=True)
    path.write_text("old", "utf-8")

    def fail(src, dst, **dir_fds):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(copilot_cli.os, "replace", fail)
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "No space left on device" in str(stop.value)
    assert path.read_text("utf-8") == "old"
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name]


def _swap_for_a_link(folder: Path, target: Path) -> Path:
    """Move `folder` aside and put a link to `target` in its place; the folder's new path."""
    moved = folder.with_name(folder.name + ".moved")
    folder.rename(moved)
    folder.symlink_to(target, target_is_directory=True)
    return moved


@posix_cache
def test_a_link_put_on_the_cache_path_after_its_check_is_not_read_through(tmp_path, monkeypatch,
                                                                         captured):
    # A warm cache elsewhere, which a link on the path would lead to.
    exe = stub_executable(tmp_path, monkeypatch)
    write_cache(tmp_path / "elsewhere", good_cache())
    (tmp_path / "xdg-cache/skillchecker").mkdir(parents=True)
    real_cache_file = copilot_cli.cache_file

    def check_then_swap(protected):
        path = real_cache_file(protected)
        _swap_for_a_link(tmp_path / "xdg-cache/skillchecker",
                         tmp_path / "elsewhere/xdg-cache/skillchecker")
        return path
    monkeypatch.setattr(copilot_cli, "cache_file", check_then_swap)
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe, write_cache=False)
    assert "symbolic link" in str(stop.value) and captured == []


@posix_cache
def test_the_cache_is_written_in_the_folder_checked_whatever_its_name_leads_to_later(
        tmp_path, monkeypatch, captured):
    # The cache's folder is swapped for a link after the temporary file is made: the rename
    # stays in the folder that was checked.
    exe = stub_executable(tmp_path, monkeypatch)
    (tmp_path / "elsewhere/copilot").mkdir(parents=True)
    moved, real_dump = [], json.dump

    def swap_then_dump(*args, **kwargs):
        if not moved:
            moved.append(_swap_for_a_link(tmp_path / "xdg-cache/skillchecker",
                                          tmp_path / "elsewhere"))
        return real_dump(*args, **kwargs)
    monkeypatch.setattr(json, "dump", swap_then_dump)
    assert dict(copilot_cli.read_texts(exe)) == STUB
    path = cache_path(tmp_path / "xdg-cache").relative_to(tmp_path / "xdg-cache/skillchecker")
    assert json.loads((moved[0] / path).read_text("utf-8"))["texts"] == STUB
    assert sorted(p.name for p in (moved[0] / path).parent.iterdir()) == [path.name]
    assert list((tmp_path / "elsewhere/copilot").iterdir()) == []


@posix_cache
@pytest.mark.parametrize("which", ["top", "above", "folder", "folder by a link"])
def test_each_folder_opened_is_checked_against_the_protected_ones(tmp_path, which):
    # By what the folder is, not by its name: the walk does not rely on the check by name.
    path = cache_path(tmp_path / "xdg-cache")
    path.parent.mkdir(parents=True)
    (tmp_path / "alias").symlink_to(path.parent, target_is_directory=True)
    protected = {"top": Path(path.anchor), "above": tmp_path, "folder": path.parent,
                 "folder by a link": tmp_path / "alias"}[which]
    for create in (False, True):
        with pytest.raises(CopilotCliError) as stop:
            copilot_cli._open_folder(path, [tmp_path / "elsewhere", protected], create)
        assert f"the cache path is inside {protected};" in str(stop.value)
    fd = copilot_cli._open_folder(path, [tmp_path / "elsewhere"], create=False)
    assert fd is not None and os.path.samestat(os.fstat(fd), os.stat(path.parent))
    os.close(fd)


# --- The capture: the namespace and the CLI ---

# An `unshare` that makes no namespace: it drops its options and runs the command.
NO_NAMESPACE = '#!/bin/sh\nwhile [ "${1#-}" != "$1" ]; do shift; done\nexec "$@"\n'
DOES_NOTHING = "#!/bin/sh\nexit 0\n"


def fake_tools(tmp_path: Path, scripts: dict, real: tuple = ()) -> Path:
    """A directory of stand-ins for unshare, ip and git: each script by name (None: absent),
    the real tool for each name in `real`, and a script that does nothing for the rest."""
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("unshare", "ip", "git"):
        script = scripts.get(name, DOES_NOTHING)
        if name in real:
            (tools / name).symlink_to(str(shutil.which(name)))
        elif script is not None:
            (tools / name).write_text(script)
            (tools / name).chmod(0o755)
    return tools


def ran(tmp_path: Path) -> bytes:
    """A pinned stub that records that it ran."""
    return f"#!/bin/sh\necho run >> {tmp_path / 'runs'}\n".encode()


@POSIX
@pytest.mark.parametrize("missing", ["unshare", "ip", "git"])
def test_a_missing_tool_is_refused(missing, tmp_path, monkeypatch):
    exe = stub_executable(tmp_path, monkeypatch)
    monkeypatch.setenv("PATH", str(fake_tools(tmp_path, {missing: None})))
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert f"needs `{missing}`" in str(stop.value)


@POSIX
def test_no_capture_runs_when_the_namespace_cannot_be_made(tmp_path, monkeypatch):
    exe = stub_executable(tmp_path, monkeypatch, ran(tmp_path))
    blocked = ("#!/bin/sh\necho 'unshare: write failed /proc/self/uid_map: blocked here' >&2\n"
               "exit 1\n")
    monkeypatch.setenv("PATH", str(fake_tools(tmp_path, {"unshare": blocked})))
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "`unshare --user" in str(stop.value) and "blocked here" in str(stop.value)
    assert not (tmp_path / "runs").exists()


@POSIX
@pytest.mark.parametrize("slow", ["unshare", "git"])
def test_a_setup_step_that_hangs_is_stopped(slow, tmp_path, monkeypatch):
    monkeypatch.setattr(copilot_cli, "SETUP_TIMEOUT", 1)
    exe = stub_executable(tmp_path, monkeypatch, ran(tmp_path))
    scripts = {"unshare": NO_NAMESPACE, slow: f"#!/bin/sh\nexec {shutil.which('sleep')} 30\n"}
    monkeypatch.setenv("PATH", str(fake_tools(tmp_path, scripts)))
    start = time.monotonic()
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "ran past 1 seconds" in str(stop.value) and time.monotonic() - start < 20
    assert not (tmp_path / "runs").exists()


@POSIX
@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_no_cli_runs_outside_a_new_network_namespace(tmp_path, monkeypatch):
    exe = stub_executable(tmp_path, monkeypatch, ran(tmp_path))
    monkeypatch.setenv("PATH", str(fake_tools(tmp_path, {"unshare": NO_NAMESPACE},
                                              real=("git",))))
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "not in a new network namespace" in str(stop.value)
    assert not (tmp_path / "runs").exists()


@POSIX
@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
@pytest.mark.skipif(sys.platform.startswith("linux") and
                    [n for _, n in socket.if_nameindex()] == ["lo"],
                    reason="the machine has no interface but loopback")
def test_no_cli_runs_where_an_interface_other_than_loopback_is_up(tmp_path, monkeypatch):
    # No new namespace, taken for one: the capture's own check of the interfaces stops it.
    monkeypatch.setattr(copilot_cli, "_own_netns", lambda: "net:[0]")
    exe = stub_executable(tmp_path, monkeypatch, ran(tmp_path))
    monkeypatch.setenv("PATH", str(fake_tools(tmp_path, {"unshare": NO_NAMESPACE},
                                              real=("git",))))
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "an interface other than loopback" in str(stop.value)
    assert not (tmp_path / "runs").exists()


@needs_userns
def test_temporary_files_that_cannot_be_written_are_refused(tmp_path, monkeypatch):
    exe = stub_executable(tmp_path, monkeypatch, ran(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "no-such-dir"))
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "temporary files cannot be written" in str(stop.value)


def stub_cli(tmp_path: Path, monkeypatch, plan: dict) -> Path:
    """A stub of the CLI, pinned: it records the path it runs as, then exits 4 outside a new
    network namespace, 5 when it sees an interface other than loopback, 6 when it is not
    offline or sees a variable of the caller's environment, and 7 when not started in a git
    repository; then it writes `say` to its output, starts a `linger` process that outlives it
    (recording its pid), sleeps, sends `requests` to the provider and exits `exit`."""
    (tmp_path / "plan.json").write_text(json.dumps(plan), "utf-8")
    outside = os.readlink("/proc/self/ns/net")
    script = f"""#!{sys.executable}
import json, os, socket, subprocess, sys, time, urllib.request
plan = json.load(open({str(tmp_path / "plan.json")!r}))
with open({str(tmp_path / "runs")!r}, "a") as f:
    f.write(os.path.realpath(sys.argv[0]) + "\\n")
if os.readlink("/proc/self/ns/net") == {outside!r}:
    sys.exit(4)
if [n for _, n in socket.if_nameindex()] != ["lo"]:
    sys.exit(5)
if os.environ.get("COPILOT_OFFLINE") != "true" or "CALLER_SECRET" in os.environ:
    sys.exit(6)
if not os.path.isdir(".git"):
    sys.exit(7)
print(plan.get("say", ""), flush=True)
print(plan.get("say", ""), file=sys.stderr, flush=True)
if plan.get("linger"):
    # A process in its own session that outlives the stub; it records its pid as the host
    # sees it (`/proc` is the host's).
    subprocess.Popen([sys.executable, "-c", "import os, time; "
                      "open({str(tmp_path / 'lingering')!r}, 'a').write("
                      "os.readlink('/proc/self') + chr(10)); time.sleep(300)"],
                     start_new_session=True)
    time.sleep(1)
time.sleep(plan.get("sleep", 0))
base = os.environ["COPILOT_PROVIDER_BASE_URL"].rsplit("/v1", 1)[0]
for r in plan.get("requests", []):
    data = r["body"].encode() if r["body"] is not None else None
    try:
        urllib.request.urlopen(urllib.request.Request(base + r["path"], data=data,
                                                      method=r["method"]), timeout=30).read()
    except Exception:
        pass
sys.exit(plan.get("exit", 0))
"""
    return stub_executable(tmp_path, monkeypatch, script.encode())


def runs(tmp_path: Path) -> list:
    """The paths the stub ran as, one per run."""
    path = tmp_path / "runs"
    return path.read_text().splitlines() if path.exists() else []


@needs_userns
def test_the_cli_runs_offline_in_a_loopback_namespace_and_its_output_is_not_shown(
        tmp_path, monkeypatch, capfd):
    monkeypatch.setenv("CALLER_SECRET", "x")
    exe = stub_cli(tmp_path, monkeypatch, {"say": f"{SENTINEL} said", "requests": [request()]})
    texts = copilot_cli.read_texts(exe)
    assert dict(texts) == STUB
    assert len(runs(tmp_path)) == len(copilot_cli.PROBES)
    out = capfd.readouterr()
    no_text(out.out, out.err)


@needs_userns
def test_the_run_is_of_a_private_copy_of_the_checked_bytes(tmp_path, monkeypatch):
    # The given file need not be executable: the copy that runs is the one checked.
    exe = stub_cli(tmp_path, monkeypatch, {"requests": [request()]})
    exe.chmod(0o644)
    copilot_cli.read_texts(exe)
    assert runs(tmp_path) and all(Path(r) != exe.resolve() for r in runs(tmp_path))


@needs_userns
def test_an_executable_changed_after_its_check_is_not_run(tmp_path, monkeypatch):
    exe = stub_cli(tmp_path, monkeypatch, {"requests": [request()]})
    real_cache_file = copilot_cli.cache_file

    def change_then_cache_file(protected):  # runs after the check, before the capture
        exe.write_bytes(exe.read_bytes() + b"# changed\n")
        return real_cache_file(protected)
    monkeypatch.setattr(copilot_cli, "cache_file", change_then_cache_file)
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "is not the pinned Copilot CLI" in str(stop.value) and runs(tmp_path) == []


@needs_userns
def test_a_pinned_file_that_cannot_run_is_refused_by_its_error(tmp_path, monkeypatch):
    exe = stub_executable(tmp_path, monkeypatch, b"\x7fELF not a program")
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "the Copilot CLI could not be started: Exec format error" in str(stop.value)


@needs_userns
def test_loopback_setup_that_hangs_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(copilot_cli, "SETUP_TIMEOUT", 1)
    exe = stub_executable(tmp_path, monkeypatch, ran(tmp_path))
    hang = f"#!/bin/sh\nexec {shutil.which('sleep')} 30\n"
    monkeypatch.setenv("PATH", str(fake_tools(tmp_path, {"ip": hang},
                                              real=("unshare", "git"))))
    start = time.monotonic()
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "loopback could not be brought up in the network namespace (ran past 1 seconds)" \
        in str(stop.value)
    assert time.monotonic() - start < 20 and runs(tmp_path) == []


@needs_userns
def test_tools_found_through_a_relative_path_entry_still_run(tmp_path, monkeypatch):
    exe = stub_cli(tmp_path, monkeypatch, {"requests": [request()]})
    fake_tools(tmp_path, {}, real=("unshare", "ip", "git"))
    monkeypatch.setenv("PATH", f"bin{os.pathsep}{os.environ['PATH']}")
    monkeypatch.chdir(tmp_path)
    assert dict(copilot_cli.read_texts(exe)) == STUB


@needs_userns
@pytest.mark.parametrize("given", ["copilot", "./copilot"])
def test_a_relative_executable_path_is_the_file_checked_not_one_on_path(given, tmp_path,
                                                                       monkeypatch):
    stub_cli(tmp_path, monkeypatch, {"requests": [request()]})
    other = tmp_path / "bin" / "copilot"  # an unchecked `copilot` on PATH
    other.parent.mkdir()
    other.write_text(f"#!/bin/sh\necho other >> {tmp_path / 'runs'}\nexit 9\n")
    other.chmod(0o755)
    monkeypatch.setenv("PATH", f"{other.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.chdir(tmp_path)
    assert dict(copilot_cli.read_texts(Path(given))) == STUB
    assert "other" not in runs(tmp_path)


def alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


@needs_userns
@pytest.mark.parametrize("exit_status", [0, 3])
def test_every_process_the_cli_started_is_stopped_when_it_ends(exit_status, tmp_path,
                                                               monkeypatch):
    exe = stub_cli(tmp_path, monkeypatch, {"linger": True, "requests": [request()],
                                           "exit": exit_status})
    try:
        copilot_cli.read_texts(exe)
    except CopilotCliError:
        assert exit_status != 0
    pids = [int(p) for p in (tmp_path / "lingering").read_text().split()]
    deadline = time.monotonic() + 10
    while any(alive(p) for p in pids) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert pids and not any(alive(p) for p in pids)


@needs_userns
@pytest.mark.parametrize("plan,reason", [
    ({"exit": 3, "say": SENTINEL, "requests": [request()]}, "the Copilot CLI exited 3"),
    ({"requests": []}, "sent 0 requests"),
    ({"requests": [request(), request()]}, "sent 2 requests"),
    ({"requests": [request(method="PUT")]}, "sent 1 requests"),
    ({"requests": [request(body(sections=[]))]}, "expected one skill section"),
    ({"requests": [request(body(tools=[tool({**STUB, "skill/description": SENTINEL})]))]},
     "skill/description is not the text"),
])
def test_a_failed_capture_is_refused_by_its_stage_and_status(plan, reason, tmp_path,
                                                             monkeypatch, capfd):
    exe = stub_cli(tmp_path, monkeypatch, plan)
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert reason in str(stop.value)
    assert str(stop.value).startswith("one-skill probe: ") or "budget-over" in str(stop.value)
    out = capfd.readouterr()
    no_text(str(stop.value), out.out, out.err)
    assert not (tmp_path / "xdg-cache").exists()


@needs_userns
def test_a_cli_that_runs_past_the_timeout_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(copilot_cli, "TIMEOUT", 2)
    exe = stub_cli(tmp_path, monkeypatch, {"sleep": 120, "requests": [request()]})
    start = time.monotonic()
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.read_texts(exe)
    assert "ran past 2 seconds" in str(stop.value)
    assert time.monotonic() - start < 60


# --- The real CLI, in CI's copilot-capture job ---

REAL_CLI = os.environ.get("SKILLCHECKER_COPILOT")


# A run of 24 characters of the texts is in the repository: the element's closing tag, and a
# common phrase in Hermes's own prompt. A copied sentence is longer.
def windows(text: str, size: int = 32) -> set:
    return {text[i:i + size] for i in range(max(1, len(text) - size + 1))}


def leaked_ids(texts, shown: str) -> list:
    """The ids of the texts a run of 32 characters of which is in `shown` or in a tracked file.
    The texts and the output stay in this frame: a failure report (such as pytest's
    --showlocals) shows the test's locals, which hold only the ids."""
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True,
                             check=True).stdout.decode().split("\0")
    contents = [(ROOT / p).read_bytes().decode("utf-8", "replace") for p in tracked
                if p and (ROOT / p).is_file()]
    return sorted(cli_id for cli_id, text in (texts or {}).items()
                  if any(window in shown or any(window in c for c in contents)
                         for window in windows(text)))


@pytest.mark.skipif(not REAL_CLI, reason="needs the pinned Copilot CLI in SKILLCHECKER_COPILOT")
def test_the_pinned_cli_gives_its_texts_at_run_time(tmp_path, monkeypatch, capfd):
    from copilot_cases import CLI_TEXT
    monkeypatch.setattr(copilot_cli, "CLI_TEXT", CLI_TEXT)
    texts = None  # CliTexts, whose repr shows placeholders only
    try:
        texts = copilot_cli.read_texts(Path(REAL_CLI), protected=[ROOT])
        digests = pins(dict(texts))  # compared alone: pytest would show the call's argument
        assert digests == CLI_TEXT
        # With them, the renderer gives each `render` case's section as the CLI sent it. A
        # mismatch is reported by its message, which names the case and digests: the frame
        # that raised it holds the rendered section, and a failure report could show it.
        docs = {name: json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))
                for name in CASES}
        try:
            copilot_golden.check_render(docs, texts, CASES)
            mismatch = None
        except (SystemExit, Exception) as stop:  # whatever stops it, by its message alone
            mismatch = f"{type(stop).__name__}: {stop}"
        assert mismatch is None, mismatch
        path = cache_path(tmp_path / "xdg-cache")
        assert path.stat().st_mode & 0o777 == 0o600
        monkeypatch.setattr(copilot_cli, "capture",
                            lambda copilot: pytest.fail("not from the cache"))
        assert copilot_cli.read_texts(Path(REAL_CLI), protected=[ROOT]) == texts
    finally:
        # Taken before any failure is reported, so pytest has no output of the run to show.
        leaked = leaked_ids(texts, "".join(capfd.readouterr()))
    # No text the CLI wrote is in the output or in any file of the repository.
    assert not leaked
