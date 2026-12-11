"""`skillchecker eval trigger --host copilot` end to end: the command line, the decision order
across the arms, the system text, the manifest and the report, against a stub of the Copilot
CLI and a local model server on 127.0.0.1.

The CLI's texts here are stand-ins that each hold SENTINEL, which no output, file or message may
show; the stub executable is pinned by its SHA-256. Most tests replace the capture with one that
gives the stand-ins, so they run on every platform; one runs the stub in the capture's
namespaces. Only the last test runs the real CLI, in CI's copilot-capture job, which passes it
in SKILLCHECKER_COPILOT.
"""
import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import helpers
import test_copilot_cli
from hermes_cases import skill
from helpers import needs_symlinks, needs_userns
from skillchecker.cli import main
from skillchecker.llm import copilot_cli, copilot_index, trigger
from llm_server import Reply
from test_eval_trigger import KEY, exit_code, router, rows, run, write_tree

SENTINEL = "cli-sentinel"
INSTRUCTIONS = f"<skills_instructions>\nPick a skill ({SENTINEL} instructions).\n</skills_instructions>"
TEXTS = {
    "skill/description": f"Load a skill ({SENTINEL} tool).\n{INSTRUCTIONS}\nEnd ({SENTINEL} tail).",
    "skill/parameters/properties/skill/description": f"The skill ({SENTINEL} parameter).",
    "builtin/customize-cloud-agent/description": f"{SENTINEL} customize &amp; more",
    "builtin/github-pr-media/description": f"{SENTINEL} media",
    "builtin/pr-stack/description": f"{SENTINEL} stack",
    "names-line/prefix": f"{SENTINEL} prefix: ",
}
PLACEHOLDERS = {cli_id: f'<cli-text id="{cli_id}"/>' for cli_id in TEXTS}
INSTRUCTIONS_PLACEHOLDER = '<cli-text id="skill/description/skills_instructions"/>'
BUILTINS = ("customize-cloud-agent", "github-pr-media", "pr-stack")
ROUTING = ("No tool can be called here. List the skills you would invoke with the skill tool "
           "before replying to the user's message. Do not answer the message. Reply with JSON "
           "only: {\"skills\": [\"<skill-name>\", ...]}, or {\"skills\": []} when no skill applies.")

GH, AG = ".github/skills", ".agents/skills"
BASE = {
    f"{GH}/deploy/SKILL.md": skill("deploy", "Deploy the service"),
    f"{GH}/csv/SKILL.md": skill("csv-clean", "Clean a CSV file"),
    f"{AG}/sql/SKILL.md": skill("sql-lint", "Lint SQL files"),
}
# Only the candidate's list holds "to staging".
CAND = {**BASE, f"{GH}/deploy/SKILL.md": skill("deploy", "Deploy the service to staging")}
SHOULD = [{"id": f"d{i}", "text": f"Deploy build {i}", "expected": ["deploy"]} for i in range(5)]
NONE = [{"id": "n1", "text": "What does git rebase do?", "expected": []}]
HIDDEN = "disable-model-invocation: true\n"
# A description the CLI does not load: over 1,024 UTF-16 code units.
TOO_LONG = "x" * 1025


def pins(texts: dict) -> dict:
    return {cli_id: copilot_cli.digest(text) for cli_id, text in texts.items()}


def hidden(name: str, description: str = "Hidden.") -> str:
    return f"---\nname: {name}\ndescription: {description}\n{HIDDEN}---\nBody.\n"


@dataclass
class World:
    root: Path  # the trusted root
    base: Path
    cand: Path
    requests: Path
    out: Path
    copilot: Path
    captures: list = field(default_factory=list)

    def argv(self, url: str, *extra: str, repeats: str = "1") -> list[str]:
        return ["eval", "trigger", "--host", "copilot", "--copilot", str(self.copilot),
                "--trusted-root", str(self.root), "--baseline", str(self.base),
                "--candidate", str(self.cand), "--requests", str(self.requests),
                "--endpoint", f"local=openai-chat,{url},key=TRIGGER_KEY,cap=max_tokens",
                "--router", "local:m", "--repeats", repeats, "--out", str(self.out),
                "--jobs", "1", *extra]


def stub_executable(tmp_path: Path, monkeypatch, content: bytes = b"#!/bin/sh\nexit 0\n") -> Path:
    exe = tmp_path / "copilot"
    exe.write_bytes(content)
    exe.chmod(0o755)
    monkeypatch.setattr(copilot_cli, "CLI_SHA256", hashlib.sha256(content).hexdigest())
    return exe


def make_world(tmp_path: Path, monkeypatch) -> World:
    """Two repository roots and the requests in a trusted root, the key, and the cache below
    tmp_path; no executable yet."""
    root = tmp_path / "ws"
    w = World(root, root / "base", root / "pr", root / "requests.jsonl", tmp_path / "run",
              tmp_path / "copilot")
    write_tree(w.base, BASE)
    write_tree(w.cand, CAND)
    w.requests.write_text(rows(SHOULD + NONE), encoding="utf-8", newline="\n")
    monkeypatch.setenv("TRIGGER_KEY", KEY)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))
    return w


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    """make_world, with a pinned stub executable whose capture gives the stand-in texts."""
    w = make_world(tmp_path, monkeypatch)
    w.copilot = stub_executable(tmp_path, monkeypatch)
    monkeypatch.setattr(copilot_cli, "CLI_TEXT", pins(TEXTS))
    monkeypatch.setattr(copilot_cli, "capture",
                        lambda copilot: w.captures.append(copilot) or dict(TEXTS))
    return w


def wins(arm: str, user: str) -> list[str]:
    """The candidate loads deploy for every deploy request; the baseline never does."""
    return ["deploy"] if arm == "candidate" and user.startswith("Deploy") else []


def report(world: World) -> dict:
    return json.loads((world.out / "trigger.json").read_text(encoding="utf-8"))


def files_text(*folders: Path) -> str:
    """Every file below the folders, as text."""
    return "".join(p.read_text(encoding="utf-8", errors="replace")
                   for folder in folders if folder.exists()
                   for p in sorted(folder.rglob("*")) if p.is_file())


def no_cli_text(*shown: str) -> None:
    for text in shown:
        assert SENTINEL not in text


def section(arm: Path) -> str:
    """The list the CLI would send for a session at `arm`, with the stand-in texts."""
    return copilot_index.render(arm, TEXTS)


# -- the command line -------------------------------------------------------------------------


def test_a_passing_run_exits_0_and_writes_the_report(world, capsys):
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 0, err
    doc = json.loads(out)
    assert doc == report(world)
    assert doc["complete"] is True and doc["verdict"] == "pass"
    [r] = doc["routers"]
    assert r["paired"] == {"wins": 5, "losses": 0, "ties": 0, "d": 5, "p_value": 1.0}
    assert len(server.requests) == 12  # 6 requests x 2 arms x 1 repeat
    assert len(world.captures) == 1


def test_copilot_needs_the_copilot_executable(world, capsys):
    argv = world.argv("http://127.0.0.1:9")
    i = argv.index("--copilot")
    code, err = exit_code(capsys, argv[:i] + argv[i + 2:])
    assert code == 2 and "--host copilot needs --copilot" in err


@pytest.mark.parametrize("option", ["--hermes-src", "--hermes-python"])
def test_a_hermes_option_with_copilot_exits_2(world, capsys, option):
    code, err = exit_code(capsys, world.argv("http://127.0.0.1:9", option, "x"))
    assert code == 2 and f"{option} is for --host hermes" in err


def test_the_copilot_option_with_hermes_exits_2(world, capsys, tmp_path):
    argv = world.argv("http://127.0.0.1:9", "--hermes-src", str(tmp_path),
                      "--hermes-python", "python")
    argv[argv.index("copilot")] = "hermes"
    code, err = exit_code(capsys, argv)
    assert code == 2 and "--copilot is for --host copilot" in err


@pytest.mark.parametrize("missing", ["--hermes-src", "--hermes-python"])
def test_hermes_still_needs_its_source_and_interpreter(world, capsys, tmp_path, missing):
    argv = world.argv("http://127.0.0.1:9", "--hermes-src", str(tmp_path),
                      "--hermes-python", "python")
    argv[argv.index("copilot")] = "hermes"
    i = argv.index("--copilot")
    del argv[i:i + 2]
    i = argv.index(missing)
    del argv[i:i + 2]
    code, err = exit_code(capsys, argv)
    assert code == 2 and f"--host hermes needs {missing}" in err


def test_a_relative_copilot_path_is_taken_from_the_current_directory(world, capsys, monkeypatch):
    monkeypatch.chdir(world.copilot.parent)
    argv = world.argv("http://127.0.0.1:9", "--dry-run")
    argv[argv.index("--copilot") + 1] = world.copilot.name
    code, _, err = run(capsys, argv)
    assert code == 0, err
    [given] = world.captures
    assert given.is_absolute() and given.samefile(world.copilot)


@pytest.mark.parametrize("name", [p for p in helpers.TOO_LONG if p.id != "long-path"])
@pytest.mark.parametrize("option", ["--copilot", "--requests"])
def test_a_path_too_long_to_look_up_exits_2_with_zero_calls(world, capsys, tmp_path, option,
                                                            name):
    with router(wins) as server:
        code, err = exit_code(capsys, world.argv(server.url, option, str(tmp_path / name)))
    assert code == 2, err
    assert server.requests == []
    # Python, not the OS, refuses a path over 32,767 characters on Windows.
    shown = option if os.name == "nt" and len(name) > 32767 else ""
    assert err.splitlines()[-1].startswith(f"skillchecker: {shown}"), err[:300]


def test_a_copilot_path_too_long_from_the_current_directory_exits_2(world, capsys, monkeypatch,
                                                                    tmp_path):
    # It fits as given, but not joined to the working directory, which is how it is opened.
    monkeypatch.chdir(tmp_path)
    given = "../" * 10913 + "copilot"
    assert len(given) <= 32767 < len(str(Path.cwd() / given))
    with router(wins) as server:
        code, err = exit_code(capsys, world.argv(server.url, "--copilot", given))
    assert code == 2, err
    assert err.startswith("skillchecker: --copilot"), err[:300]
    assert server.requests == []


@needs_symlinks
def test_a_copilot_path_through_more_links_than_python_follows_exits_2(world, capsys,
                                                                       monkeypatch, tmp_path):
    # Over Python's recursion limit: the executable is opened as given, not resolved first.
    monkeypatch.chdir(tmp_path)
    for i in range(1100):
        (tmp_path / f"f{i}").symlink_to(f"f{i + 1}")
    with router(wins) as server:
        code, err = exit_code(capsys, world.argv(server.url, "--copilot", "f0"))
    assert code == 2, err
    assert err.startswith("skillchecker: --copilot"), err[:300]
    assert server.requests == []


# -- the decision order -----------------------------------------------------------------------


def test_the_cli_texts_are_read_before_either_arm(world, capsys):
    # An arm the renderer refuses, and an executable that is not the pinned one: the CLI's
    # check comes first.
    write_tree(world.cand, {f"{GH}/odd/SKILL.md": "---\nname: odd\n---\nNo description.\n"})
    world.copilot.write_bytes(b"#!/bin/sh\necho another\n")
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2
    # Within the 300 characters an error keeps: the package and version, and the SHA-256 found.
    assert err.startswith("skillchecker: --copilot: the Copilot CLI is `package/copilot` of "
                          "@github/copilot-linux-x64@1.0.123; this file is not the pinned "
                          "Copilot CLI, its SHA-256 is "
                          + hashlib.sha256(world.copilot.read_bytes()).hexdigest())
    assert server.requests == [] and world.captures == [] and not world.out.exists()


def test_a_failed_capture_exits_2_by_its_reason_without_cli_text(world, capsys, monkeypatch):
    def fail(copilot):
        raise copilot_cli.CopilotCliError("one-skill probe: the Copilot CLI exited 3")
    monkeypatch.setattr(copilot_cli, "capture", fail)
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url))
    assert code == 2
    assert "one-skill probe: the Copilot CLI exited 3" in err
    assert server.requests == [] and not world.out.exists()


@pytest.mark.parametrize("arm", ["baseline", "candidate"])
def test_an_arm_the_renderer_refuses_exits_2_naming_the_arm_path_and_reason(world, capsys, arm):
    folder = world.base if arm == "baseline" else world.cand
    write_tree(folder, {f"{GH}/odd/SKILL.md": "---\nname: odd\n---\nNo description.\n"})
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2
    assert f"--{arm}: no description key: {GH}/odd/SKILL.md" in err
    assert server.requests == [] and not world.out.exists()


@pytest.mark.skipif(os.name == "nt", reason="a path over 260 characters")
def test_a_refusal_keeps_its_reason_under_a_long_path(world, capsys):
    # An error message is cut to 300 characters: the reason comes before the path.
    deep = "/".join(c * 90 for c in "abc")
    write_tree(world.cand, {f"{GH}/{deep}/odd/SKILL.md": "---\nname: odd\n---\nNo description.\n"})
    code, _, err = run(capsys, world.argv("http://127.0.0.1:9"))
    assert code == 2
    assert err.startswith(f"skillchecker: --candidate: no description key: {GH}/{'a' * 90}")


def test_a_name_that_disappears_without_a_load_error_exits_2(world, capsys):
    write_tree(world.cand, {f"{GH}/deploy/SKILL.md": skill("ship", "Deploy the service")})
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2
    assert "the arms do not list the same skills" in err
    assert "listed only in the baseline: ['deploy']" in err
    assert "listed only in the candidate: ['ship']" in err
    assert server.requests == []


def test_a_name_whose_copy_fails_to_load_in_another_folder_exits_2(world, capsys):
    # The candidate's deploy fails to load, but in another folder than the baseline's.
    shutil.rmtree(world.cand / GH / "deploy")
    write_tree(world.cand, {f"{GH}/moved/SKILL.md": skill("deploy", TOO_LONG)})
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2 and "listed only in the baseline: ['deploy']" in err


def test_a_request_for_a_name_neither_arm_lists_exits_2(world, capsys):
    for arm in (world.base, world.cand):
        write_tree(arm, {f"{GH}/quiet/SKILL.md": hidden("quiet")})
    world.requests.write_text(rows([*SHOULD, {"id": "q", "text": "Be quiet", "expected": ["quiet"]},
                                    *NONE]), encoding="utf-8")
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2 and "expected 'quiet' is not a skill either arm lists" in err
    assert server.requests == []


def test_a_request_may_expect_a_built_in_skill(world, capsys):
    world.requests.write_text(rows([*SHOULD, {"id": "s", "text": "Stack my PRs",
                                              "expected": ["pr-stack"]}, *NONE]), encoding="utf-8")
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 0, err
    table = {row["skill"]: row for row in json.loads(out)["routers"][0]["skills"]}
    assert table["pr-stack"]["should_load"] == 1 and table["pr-stack"]["changed"] is False


def test_the_request_file_is_checked_before_a_regression_without_calls(world, capsys):
    write_tree(world.cand, {f"{GH}/deploy/SKILL.md": skill("deploy", TOO_LONG)})
    world.requests.write_text(rows(SHOULD), encoding="utf-8")  # no no-skill request
    code, _, err = run(capsys, world.argv("http://127.0.0.1:9"))
    assert code == 2 and "no no-skill request" in err
    assert not world.out.exists()


def test_a_skill_that_fails_to_load_in_the_candidate_is_a_regression_before_any_call(
        world, capsys, monkeypatch):
    write_tree(world.cand, {f"{GH}/deploy/SKILL.md": skill("deploy", TOO_LONG)})
    monkeypatch.delenv("TRIGGER_KEY")  # no key is read
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 1, err
    doc = json.loads(out)
    assert doc == report(world)
    assert sorted(p.name for p in world.out.iterdir()) == ["trigger.json"]
    assert doc["verdict"] == "regression"
    assert doc["reason"] == "a skill the baseline lists fails to load in the candidate"
    assert doc["name_changes"] == [{
        "skill": "deploy",
        "baseline": {"state": "listed", "folder": f"{GH}/deploy"},
        "candidate": {"state": "not loaded", "folder": f"{GH}/deploy",
                      "error": "a description over 1024 UTF-16 code units"}}]
    assert server.requests == []


def test_a_regression_without_calls_applies_even_when_the_candidate_lists_nothing(world, capsys):
    # Hidden skills take the built-ins' names, so a list without deploy is empty.
    quiet = {f"{GH}/{name}/SKILL.md": hidden(name) for name in BUILTINS}
    write_tree(world.base, {**quiet})
    write_tree(world.cand, {**quiet, f"{GH}/deploy/SKILL.md": skill("deploy", TOO_LONG)})
    for arm in (world.base, world.cand):
        shutil.rmtree(arm / GH / "csv")
        shutil.rmtree(arm / ".agents")
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 1, err
    assert report(world)["verdict"] == "regression"
    assert server.requests == []


def test_an_empty_list_exits_2(world, capsys):
    # The candidate hides deploy, and hidden skills take the built-ins' names: it lists nothing.
    quiet = {f"{GH}/{name}/SKILL.md": hidden(name) for name in BUILTINS}
    for arm in (world.base, world.cand):
        shutil.rmtree(arm / GH / "csv")
        shutil.rmtree(arm / ".agents")
        write_tree(arm, quiet)
    write_tree(world.cand, {f"{GH}/deploy/SKILL.md": hidden("deploy", "Deploy the service")})
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2
    assert "--candidate: no skill to list: ." in err
    assert server.requests == [] and not world.out.exists()


def test_no_visible_change_exits_0_without_reading_a_key_or_calling(world, capsys, monkeypatch):
    # The copy moves to another root, and a hidden skill's description changes: the lists are
    # the same.
    shutil.rmtree(world.cand / GH / "csv")
    write_tree(world.cand, {f"{AG}/csv/SKILL.md": skill("csv-clean", "Clean a CSV file"),
                            f"{GH}/deploy/SKILL.md": skill("deploy", "Deploy the service")})
    write_tree(world.base, {f"{GH}/quiet/SKILL.md": hidden("quiet", "One")})
    write_tree(world.cand, {f"{GH}/quiet/SKILL.md": hidden("quiet", "Two")})
    monkeypatch.delenv("TRIGGER_KEY")
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
        assert code == 0, err
        doc = json.loads(out)
        assert doc == report(world)
        assert sorted(p.name for p in world.out.iterdir()) == ["trigger.json"]
        shutil.rmtree(world.out)
        code, out, err = run(capsys, world.argv(server.url, "--dry-run"))
    assert code == 0, err
    assert "no visible change" in out
    assert not world.out.exists()
    assert doc["verdict"] == "no visible change"
    assert doc["reason"] == "the rendered lists are identical"
    assert server.requests == []


@pytest.mark.parametrize("change", ["fails to load", "no visible change"])
def test_a_resumed_run_takes_neither_shortcut_and_compares_its_manifest(world, capsys, change):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
        assert code == 0, err
        if change == "fails to load":
            write_tree(world.cand, {f"{GH}/deploy/SKILL.md": skill("deploy", TOO_LONG)})
        else:
            write_tree(world.cand, BASE)
        code, _, err = run(capsys, world.argv(server.url, "--resume"))
    assert code == 2
    assert "the manifest" in err and "does not match" in err
    assert len(server.requests) == 12


def test_resume_with_another_cli_exits_2(world, capsys, monkeypatch, tmp_path):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
        assert code == 0, err
        stub_executable(tmp_path, monkeypatch, b"#!/bin/sh\nexit 1\n")
        code, _, err = run(capsys, world.argv(server.url, "--resume"))
    assert code == 2 and "does not match" in err
    assert len(server.requests) == 12


def test_resume_after_a_copy_moved_without_a_visible_change_exits_2(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
        assert code == 0, err
        before = section(world.cand)
        # csv-clean moves to another root: the list is the same, its row's folder is not.
        shutil.rmtree(world.cand / GH / "csv")
        write_tree(world.cand, {f"{AG}/csv/SKILL.md": skill("csv-clean", "Clean a CSV file")})
        assert section(world.cand) == before
        code, _, err = run(capsys, world.argv(server.url, "--resume"))
    assert code == 2 and "does not match" in err
    assert len(server.requests) == 12


def test_resume_with_the_same_inputs_sends_only_what_is_missing(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
        assert code == 0, err
        for stored in sorted((world.out / "calls").iterdir())[:3]:
            stored.unlink()
        code, _, err = run(capsys, world.argv(server.url, "--resume"))
    assert code == 0, err
    assert len(server.requests) == 15


# -- what is scored ---------------------------------------------------------------------------


def test_a_skill_that_now_loads_is_scored_as_changed(world, capsys):
    write_tree(world.base, {f"{GH}/deploy/SKILL.md": skill("deploy", TOO_LONG)})
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 0, err
    doc = json.loads(out)
    table = {row["skill"]: row for row in doc["routers"][0]["skills"]}
    assert table["deploy"]["changed"] is True and table["csv-clean"]["changed"] is False
    assert doc["name_changes"] == [{
        "skill": "deploy",
        "baseline": {"state": "not loaded", "folder": f"{GH}/deploy",
                     "error": "a description over 1024 UTF-16 code units"},
        "candidate": {"state": "listed", "folder": f"{GH}/deploy"}}]


def test_a_skill_hidden_in_one_arm_is_scored_as_changed(world, capsys):
    write_tree(world.cand, {f"{GH}/csv/SKILL.md": hidden("csv-clean", "Clean a CSV file")})
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 0, err
    doc = json.loads(out)
    table = {row["skill"]: row for row in doc["routers"][0]["skills"]}
    assert table["csv-clean"]["changed"] is True
    assert doc["verdict"] == "inconclusive"  # a changed skill with no should-load request
    assert doc["name_changes"] == [{
        "skill": "csv-clean", "baseline": {"state": "listed", "folder": f"{GH}/csv"},
        "candidate": {"state": "hidden", "folder": f"{GH}/csv"}}]


def test_a_name_hidden_in_one_arm_and_absent_in_the_other_is_reported_only(world, capsys):
    write_tree(world.cand, {f"{GH}/quiet/SKILL.md": hidden("quiet")})
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 0, err
    doc = json.loads(out)
    assert "quiet" not in {row["skill"] for row in doc["routers"][0]["skills"]}
    assert {"skill": "quiet", "baseline": {"state": "absent"},
            "candidate": {"state": "hidden", "folder": f"{GH}/quiet"}} in doc["name_changes"]


def test_shadowed_hidden_and_not_loaded_copies_are_reported(world, capsys):
    write_tree(world.cand, {f"{AG}/deploy/SKILL.md": skill("deploy", "Another copy"),
                            f"{GH}/quiet/SKILL.md": hidden("quiet"),
                            f"{GH}/broken/SKILL.md": "No frontmatter.\n"})
    write_tree(world.base, {f"{GH}/broken/SKILL.md": "No frontmatter.\n"})
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 0, err
    copies = json.loads(out)["copies"]
    assert copies["candidate"] == {
        "hidden": [{"skill": "quiet", "folder": f"{GH}/quiet"}],
        "not_loaded": [{"folder": f"{GH}/broken", "error": "no frontmatter"}],
        "shadowed": [{"skill": "deploy", "folder": f"{AG}/deploy", "by": f"{GH}/deploy"}]}
    assert copies["baseline"] == {
        "hidden": [], "not_loaded": [{"folder": f"{GH}/broken", "error": "no frontmatter"}],
        "shadowed": []}


def test_a_project_skill_named_like_a_built_in_replaces_it(world, capsys):
    for arm in (world.base, world.cand):
        write_tree(arm, {f"{GH}/stack/SKILL.md": skill("pr-stack", "Our own stack")})
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 0, err
    rows_ = {s["skill"]: s for s in json.loads(out)["manifest"]["skills"]}
    assert rows_["pr-stack"]["baseline"] == {"state": "entry", "location": "project",
                                             "folder": f"{GH}/stack",
                                             "description": "Our own stack"}


# -- the system text, the manifest and the report ---------------------------------------------


def test_each_request_is_routed_with_the_cli_instructions_and_the_rendered_list(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 0, err
    for request in server.requests:
        body = request.json()
        assert set(body) == {"model", "messages", "max_tokens"}  # no tools
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        arm = world.cand if "to staging" in system else world.base
        assert system == f"{INSTRUCTIONS}\n\n{section(arm)}\n\n{ROUTING}"
        assert user in {item["text"] for item in SHOULD + NONE}


def test_the_manifest_names_the_cli_and_holds_digests_of_its_texts(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 0, err
    m = json.loads((world.out / "manifest.json").read_text(encoding="utf-8"))
    assert m["copilot_cli"] == {"package": "@github/copilot-linux-x64", "version": "1.0.123",
                                "sha256": copilot_cli.CLI_SHA256}
    assert "hermes_commit" not in m
    assert m["section_sha256"] == {
        arm: hashlib.sha256(section(path).encode("utf-8")).hexdigest()
        for arm, path in (("baseline", world.base), ("candidate", world.cand))}
    by_name = {s["skill"]: s for s in m["skills"]}
    assert sorted(by_name) == sorted(["csv-clean", "deploy", "sql-lint", *BUILTINS])
    assert by_name["deploy"]["changed"] is True and by_name["sql-lint"]["changed"] is False
    assert by_name["deploy"]["candidate"] == {
        "state": "entry", "location": "project", "folder": f"{GH}/deploy",
        "description": "Deploy the service to staging"}
    cli_id = "builtin/pr-stack/description"
    assert by_name["pr-stack"]["baseline"] == {
        "state": "entry", "location": "builtin",
        "description": {"cli_text": cli_id, **pins(TEXTS)[cli_id]}}


def test_a_name_on_the_names_line_is_listed_and_its_row_says_so(world, capsys):
    # 14 long descriptions push the last skills and the built-ins to the names line.
    long = {f"{GH}/l{i:02d}/SKILL.md": skill(f"l{i:02d}", "y" * 1000) for i in range(14)}
    for arm in (world.base, world.cand):
        write_tree(arm, long)
    # sql-lint changes on the names line, which shows its name only: no visible change.
    write_tree(world.cand, {f"{AG}/sql/SKILL.md": skill("sql-lint", "Lint SQL files, strictly")})
    with router(lambda arm, user: ["pr-stack", "zz-unknown"] if user.startswith("What")
                else wins(arm, user)) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 0, err
    doc = json.loads(out)
    by_name = {s["skill"]: s for s in doc["manifest"]["skills"]}
    assert by_name["pr-stack"]["baseline"] == {"state": "names line", "location": "builtin"}
    assert by_name["sql-lint"]["candidate"] == {"state": "names line", "location": "project",
                                                "folder": f"{AG}/sql"}
    assert by_name["sql-lint"]["changed"] is False and by_name["deploy"]["changed"] is True
    # A name on the names line counts under its name; an unknown one in the bucket.
    loaded = doc["routers"][0]["confusion"]["no_skill"]["loaded"]
    assert [row["skill"] for row in loaded] == ["pr-stack", None]


def test_the_confusion_table_counts_a_hidden_name_in_the_bucket(world, capsys):
    for arm in (world.base, world.cand):
        write_tree(arm, {f"{GH}/quiet/SKILL.md": hidden("quiet")})
    with router(lambda arm, user: ["quiet", "customize-cloud-agent"] if user.startswith("What")
                else wins(arm, user)) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 0, err
    loaded = json.loads(out)["routers"][0]["confusion"]["no_skill"]["loaded"]
    assert [row["skill"] for row in loaded] == ["customize-cloud-agent", None]


def test_the_text_report_names_the_cli_and_the_changes(world, capsys):
    write_tree(world.base, {f"{GH}/quiet/SKILL.md": hidden("quiet")})
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url))
    assert code == 0, err
    lines = out.splitlines()
    assert lines[0] == (f"Copilot CLI: @github/copilot-linux-x64@1.0.123, SHA-256 "
                        f"{copilot_cli.CLI_SHA256}")
    assert f"in the baseline: skill quiet ({GH}/quiet): hidden" in lines
    assert ("skill quiet: hidden in the baseline (.github/skills/quiet), absent in the "
            "candidate") in lines
    assert "verdict: pass" in lines
    no_cli_text(out, err)


# -- no CLI text in any output ----------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["text", "json"])
@pytest.mark.parametrize("layout", ["entries", "names line"])
def test_no_output_or_file_holds_a_cli_text(world, capsys, tmp_path, fmt, layout):
    log = tmp_path / "requests.log"
    # The built-ins as entries, or 14 long descriptions that push them to the names line.
    if layout == "names line":
        long = {f"{GH}/l{i:02d}/SKILL.md": skill(f"l{i:02d}", "y" * 1000) for i in range(14)}
        for arm in (world.base, world.cand):
            write_tree(arm, long)
    sent_texts = [INSTRUCTIONS] + ([TEXTS["names-line/prefix"]] if layout == "names line" else
                                   [TEXTS[f"builtin/{name}/description"] for name in BUILTINS])
    with router(lambda arm, user: ["pr-stack"] if user.startswith("What")
                else wins(arm, user)) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", fmt, "--log", str(log)))
        sent = [r.json()["messages"][0]["content"] for r in server.requests]
    assert code == 0, err
    # The routers get the texts...
    assert all(text in s for s in sent for text in sent_texts)
    # ...and nothing skillchecker writes or prints holds one.
    no_cli_text(out, err, files_text(world.out), log.read_text(encoding="utf-8"))
    logged = [json.loads(line)["body"]["messages"][0]["content"]
              for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(logged) == 12
    assert all(s.startswith(INSTRUCTIONS_PLACEHOLDER + "\n\n<skill>\n") for s in logged)
    shown = ([PLACEHOLDERS["names-line/prefix"]] if layout == "names line" else
             [PLACEHOLDERS[f"builtin/{name}/description"] for name in BUILTINS])
    assert all(p in s for s in logged for p in shown)


def entry(name: str, description: str, location: str = "project") -> str:
    """A list entry, as the CLI writes it."""
    return (f"<skill>\n  <name>{name}</name>\n  <description>{description}</description>\n"
            f"  <location>{location}</location>\n</skill>\n")


def budget_edge() -> dict:
    """Skills that, with the baseline's, leave room in the list's 15,000 UTF-16 units for the
    first built-in skill's entry with its stand-in description and no more: in the candidate,
    whose deploy description is longer, it goes to the names line, and so it would in the
    baseline with a placeholder, which is longer than the stand-in."""
    first = entry("customize-cloud-agent", TEXTS["builtin/customize-cloud-agent/description"],
                  "builtin")
    assert len(PLACEHOLDERS["builtin/customize-cloud-agent/description"]) > len(
        TEXTS["builtin/customize-cloud-agent/description"])
    room = 15_000 - len(first) - sum(len(entry(n, d)) for n, d in (
        ("csv-clean", "Clean a CSV file"), ("deploy", "Deploy the service"),
        ("sql-lint", "Lint SQL files")))
    files = {}
    for i in range(13):
        files[f"{GH}/f{i:02d}/SKILL.md"] = skill(f"f{i:02d}", "y" * 1000)
        room -= len(entry(f"f{i:02d}", "y" * 1000))
    files[f"{GH}/f13/SKILL.md"] = skill("f13", "y" * (room - len(entry("f13", ""))))
    return files


def test_the_log_is_the_request_sent_with_placeholders_where_the_budget_ends(world, capsys,
                                                                             tmp_path):
    for arm in (world.base, world.cand):
        write_tree(arm, budget_edge())
    log = tmp_path / "requests.log"
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json", "--log",
                                                str(log)))
        bodies = [r.json() for r in server.requests]
    assert code == 0, err
    logged = [json.loads(line)["body"] for line in log.read_text(encoding="utf-8").splitlines()]

    def redacted(body: dict) -> dict:
        system = body["messages"][0]["content"].replace(INSTRUCTIONS, INSTRUCTIONS_PLACEHOLDER)
        for cli_id in ("names-line/prefix", *(f"builtin/{n}/description" for n in BUILTINS)):
            system = system.replace(TEXTS[cli_id], PLACEHOLDERS[cli_id])
        return {**body, "messages": [{**body["messages"][0], "content": system},
                                     *body["messages"][1:]]}

    # With one job, the log's lines are the requests sent, in order, each with its list cut
    # where the CLI's texts cut it and its texts replaced by placeholders.
    assert len({b["messages"][0]["content"] for b in bodies}) == 2
    assert logged == [redacted(b) for b in bodies]
    no_cli_text(log.read_text(encoding="utf-8"))
    first = {s["skill"]: s for s in json.loads(out)["manifest"]["skills"]}["customize-cloud-agent"]
    assert first["baseline"]["state"] == "entry" and first["candidate"]["state"] == "names line"
    assert first["changed"] is True


def test_a_log_that_is_the_cache_file_is_refused(world, capsys, tmp_path):
    cache = (tmp_path / "xdg-cache" / "skillchecker" / "copilot"
             / f"{copilot_cli.CLI_SHA256}.json")
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url, "--log", str(cache)))
    assert code == 2
    assert "--copilot: the cache path is inside" in err
    assert world.captures == [] and server.requests == [] and not cache.exists()


def test_no_repr_of_the_prepared_run_holds_a_cli_text(world):
    args = trigger._parser().parse_args(world.argv("http://127.0.0.1:9")[1:])
    prepared = trigger._prepare_copilot(args, os.path.realpath(world.root))
    assert INSTRUCTIONS in prepared.system["baseline"]  # what is sent holds them
    no_cli_text(repr(prepared), str(prepared))


def test_a_dry_run_shows_placeholders_and_writes_no_cache(world, capsys, tmp_path):
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--dry-run"))
    assert code == 0, err
    assert server.requests == [] and not world.out.exists()
    assert not (tmp_path / "xdg-cache").exists()
    assert f"system | {INSTRUCTIONS_PLACEHOLDER}" in err
    assert PLACEHOLDERS["builtin/pr-stack/description"] in err
    no_cli_text(out, err)


@pytest.mark.parametrize("where", ["regression", "no visible change", "stopped"])
def test_reports_of_runs_that_end_early_hold_no_cli_text(world, capsys, where):
    if where == "regression":
        write_tree(world.cand, {f"{GH}/deploy/SKILL.md": skill("deploy", TOO_LONG)})
    elif where == "no visible change":
        write_tree(world.cand, BASE)

    def fail_one(arm, user):  # a protocol error stops the run after its first call
        return Reply(body=b"OK\r\n", headers={"Content-Type": "text/plain"})

    with router(fail_one if where == "stopped" else wins) as server:
        code, out, err = run(capsys, world.argv(server.url))
    assert code == {"regression": 1, "no visible change": 0, "stopped": 2}[where]
    assert (world.out / "trigger.json").is_file()
    no_cli_text(out, err, files_text(world.out))


def test_the_cache_holds_the_texts_outside_the_run(world, capsys, tmp_path):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 0, err
    if os.name == "posix":
        cache = (tmp_path / "xdg-cache" / "skillchecker" / "copilot"
                 / f"{copilot_cli.CLI_SHA256}.json")
        assert json.loads(cache.read_text(encoding="utf-8"))["texts"] == TEXTS
        assert world.out not in cache.parents and world.root not in cache.parents


@pytest.mark.parametrize("inside", ["trusted root", "out"])
def test_a_cache_inside_the_trusted_root_or_the_run_is_refused(world, capsys, monkeypatch, inside):
    folder = world.root if inside == "trusted root" else world.out
    monkeypatch.setenv("XDG_CACHE_HOME", str(folder / "cache"))
    code, _, err = run(capsys, world.argv("http://127.0.0.1:9", "--dry-run"))
    assert code == 2
    assert "--copilot: the cache path is inside" in err and f"is inside {folder};" in err
    assert world.captures == []


# -- the capture's namespaces, with a stub CLI ------------------------------------------------


@needs_userns
def test_a_run_with_a_stub_cli_in_the_capture_namespaces(tmp_path, monkeypatch, capsys):
    world = make_world(tmp_path, monkeypatch)  # the real capture, with this test's pins
    stub = tmp_path / "stub"
    stub.mkdir()
    world.copilot = test_copilot_cli.stub_cli(stub, monkeypatch, {"requests": [
        test_copilot_cli.request(test_copilot_cli.body(sections=[test_copilot_cli.section(TEXTS)],
                                                       tools=[test_copilot_cli.tool(TEXTS)]))]})
    monkeypatch.setattr(copilot_cli, "CLI_TEXT", pins(TEXTS))
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url))
    assert code == 0, err
    assert len(test_copilot_cli.runs(stub)) == len(copilot_cli.PROBES)
    assert all(r.json()["messages"][0]["content"].startswith(INSTRUCTIONS) for r in server.requests)
    no_cli_text(out, err, files_text(world.out))


# -- the real CLI, in CI's copilot-capture job ------------------------------------------------

REAL_CLI = os.environ.get("SKILLCHECKER_COPILOT", "")


def pinned_cli_run(world: World, log: Path, capfd) -> tuple:
    """Run the command with the real CLI and return only what a failure may show: the exit
    code, whether every request held the instructions element, the ids of the texts a run of
    24 characters of which is in the output, the run directory or the log, and the type of an
    error. The texts stay in this frame, which no failure report shows."""
    try:
        try:
            with router(wins) as server:
                code = main(world.argv(server.url, "--log", str(log)))
                sent = [r.json()["messages"][0]["content"] for r in server.requests]
        finally:
            # Taken before anything is reported, so pytest has no output of the run to show.
            shown = "".join(capfd.readouterr()) + files_text(world.out) + (
                log.read_text(encoding="utf-8") if log.exists() else "")
        texts = dict(copilot_cli.read_texts(Path(REAL_CLI)))  # from the cache
        description = texts["skill/description"]
        start = description.index("<skills_instructions>")
        end = description.index("</skills_instructions>") + len("</skills_instructions>")
        routed = len(sent) == 12 and all(s.startswith(description[start:end] + "\n\n<skill>\n")
                                         for s in sent)
        leaked = sorted(cli_id for cli_id, text in texts.items()
                        if any(window in shown for window in test_copilot_cli.windows(text, 24)))
        return code, routed, leaked, None
    except Exception as exc:  # reported by its type only: its message may quote a text
        return None, False, [], type(exc).__name__


@pytest.mark.skipif(not REAL_CLI, reason="needs the pinned Copilot CLI in SKILLCHECKER_COPILOT")
def test_a_run_with_the_pinned_cli(tmp_path, monkeypatch, capfd):
    from copilot_cases import CLI_TEXT
    world = make_world(tmp_path, monkeypatch)
    world.copilot = Path(REAL_CLI)
    monkeypatch.setattr(copilot_cli, "CLI_TEXT", CLI_TEXT)
    code, routed, leaked, error = pinned_cli_run(world, tmp_path / "requests.log", capfd)
    assert (code, routed, leaked, error) == (0, True, [], None)
