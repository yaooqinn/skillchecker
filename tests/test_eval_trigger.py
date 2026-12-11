"""`skillchecker eval trigger` end to end: the command line, against a stand-in Hermes scanner
exported from a local git repository and a local model server on 127.0.0.1."""
import errno
import hashlib
import json
import os
import shutil
import stat
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import pytest

from hermes_cases import skill
from helpers import (TOO_LONG, WINDOWS_PATH_MAX, long_folder, needs_symlinks, needs_windows,
                     short_spelling)
from llm_server import Reply, Server
from skillchecker.cli import main
from skillchecker.llm import hermes_index, run as llm_run, trigger
from skillchecker.llm.run import KeyInOutput, say
from skillchecker.llm.transport import Keyring
from hermes_cases import EXFIL
from test_hermes_index import HERMES_SRC, SCAN_PYTHON, _fake_hermes, _scanner, needs_git, needs_hermes

pytestmark = needs_git

KEY = "trigger-test-key-0123456789abcdef"
# A skill whose SKILL.md holds this is quarantined by the stand-in scanner.
QUARANTINE = "QUARANTINE-ME"

BASE = {
    "deploy/SKILL.md": skill("deploy", "Deploy the service"),
    "data/csv/SKILL.md": skill("csv-clean", "Clean a CSV file"),
    "data/sql/SKILL.md": skill("sql-lint", "Lint SQL files"),
}
# Only the candidate's index holds "to staging".
CAND = {**BASE, "deploy/SKILL.md": skill("deploy", "Deploy the service to staging")}
SHOULD = [{"id": f"d{i}", "text": f"Deploy build {i}", "expected": ["deploy"]} for i in range(5)]
NONE = [{"id": "n1", "text": "What does git rebase do?", "expected": []}]


def write_tree(root: Path, files: dict) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def rows(items: list) -> str:
    return "".join(json.dumps(item) + "\n" for item in items)


@dataclass
class World:
    root: Path  # the trusted root
    base: Path
    cand: Path
    requests: Path
    out: Path
    hermes: Path
    python: str = sys.executable  # --hermes-python

    def argv(self, url: str, *extra: str, router: str = "local:m", repeats: str = "1") -> list[str]:
        return ["eval", "trigger", "--host", "hermes", "--hermes-src", str(self.hermes),
                "--hermes-python", self.python, "--trusted-root", str(self.root),
                "--baseline", str(self.base), "--candidate", str(self.cand),
                "--requests", str(self.requests),
                "--endpoint", f"local=openai-chat,{url},key=TRIGGER_KEY,cap=max_tokens",
                "--router", router, "--repeats", repeats, "--out", str(self.out), "--jobs", "1",
                *extra]


def make_world(tmp_path: Path, monkeypatch, hermes: Path, python: str = sys.executable) -> World:
    root = tmp_path / "ws"
    w = World(root, root / "base" / "skills", root / "pr" / "skills", root / "requests.jsonl",
              tmp_path / "run", hermes, python)
    write_tree(w.base, BASE)
    write_tree(w.cand, CAND)
    # The golden manifests hash the exact request bytes, including line endings.
    w.requests.write_text(rows(SHOULD + NONE), encoding="utf-8", newline="\n")
    monkeypatch.setenv("TRIGGER_KEY", KEY)
    return w


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    """Arms and requests in a trusted root, with a stand-in Hermes scanner made the pin."""
    return make_world(tmp_path, monkeypatch, _fake_hermes(tmp_path, monkeypatch, _scanner(
        f"'dangerous' if {QUARANTINE!r} in (path / 'SKILL.md').read_text() else 'safe'")))


def chat(text: str, model: str | None = "m-1") -> Reply:
    return Reply(body={"choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                                    "finish_reason": "stop"}],
                       "model": model, "usage": {"prompt_tokens": 10, "completion_tokens": 2}})


def router(decide) -> Server:
    """A model server whose reply to each request is chat(decide(arm, user text)); `decide`
    returns a list of skill names, or the raw reply text."""
    def answer(request):
        body = request.json()
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        arm = "candidate" if "to staging" in system else "baseline"
        choice = decide(arm, user)
        return choice if isinstance(choice, Reply) else chat(
            choice if isinstance(choice, str) else json.dumps({"skills": choice}))
    return Server(answer=answer)


def wins(arm: str, user: str) -> list[str]:
    """The candidate loads deploy for every deploy request; the baseline never does."""
    return ["deploy"] if arm == "candidate" and user.startswith("Deploy") else []


def run(capsys, argv: list[str]) -> tuple[int, str, str]:
    code = main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def report(world: World) -> dict:
    return json.loads((world.out / "trigger.json").read_text(encoding="utf-8"))


# -- the command and its isolation ------------------------------------------------------------


def test_a_passing_run_exits_0_and_writes_the_report(world, capsys):
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 0, err
    doc = json.loads(out)
    assert doc == report(world)
    assert doc["complete"] is True and doc["verdict"] == "pass"
    [r] = doc["routers"]
    assert r["router"] == "local:m" and r["verdict"] == "pass"
    assert r["paired"] == {"wins": 5, "losses": 0, "ties": 0, "d": 5, "p_value": 1.0}
    assert len(server.requests) == 12  # 6 requests x 2 arms x 1 repeat


def exit_code(capsys, argv: list[str]) -> tuple[int, str]:
    """The exit code and stderr of a run that may stop in argparse."""
    try:
        code = main(argv)
    except SystemExit as exit_:
        code = exit_.code
    return code, capsys.readouterr().err


@needs_hermes
def test_a_run_with_the_pinned_hermes_scanner(tmp_path, monkeypatch, capsys):
    w = make_world(tmp_path, monkeypatch, Path(HERMES_SRC), SCAN_PYTHON)
    for arm in (w.base, w.cand):
        write_tree(arm, {"evil/SKILL.md": skill("evil", "Quarantined by Hermes", body=EXFIL)})
    with router(wins) as server:
        code, out, err = run(capsys, w.argv(server.url, "--format", "json"))
    assert code == 0, err
    doc = json.loads(out)
    assert doc["verdict"] == "pass"
    assert doc["quarantined"] == {"baseline": ["evil"], "candidate": ["evil"]}
    assert doc["manifest"]["hermes_commit"] == "caafe5389ae585ef77387a962aee05b1bcf17029"


def test_without_a_router_the_command_exits_2(world, capsys):
    argv = world.argv("http://127.0.0.1:9")
    i = argv.index("--router")
    code, err = exit_code(capsys, argv[:i] + argv[i + 2:])
    assert code == 2 and "--router" in err


def test_an_unknown_host_exits_2(world, capsys):
    argv = world.argv("http://127.0.0.1:9")
    argv[argv.index("hermes")] = "codex"
    code, err = exit_code(capsys, argv)
    assert code == 2 and "--host" in err


# -- inputs and trust -------------------------------------------------------------------------


@needs_symlinks
@pytest.mark.parametrize("link", ["arm", "parent"])
def test_an_arm_root_that_resolves_outside_the_trusted_root_exits_2_with_zero_calls(world, capsys, tmp_path, link):
    elsewhere = tmp_path / "elsewhere"
    write_tree(elsewhere / "skills", CAND)
    link_path, target = (world.cand, elsewhere / "skills") if link == "arm" else (world.cand.parent, elsewhere)
    shutil.rmtree(link_path)
    link_path.symlink_to(target, target_is_directory=True)
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2
    assert "trusted root" in err
    assert server.requests == []
    assert not world.out.exists()


@needs_symlinks
@pytest.mark.parametrize("link", ["arm", "parent"])
def test_a_candidate_root_that_links_into_the_baseline_exits_2_with_zero_calls(world, capsys, link):
    # Both resolve inside the trusted root, and the candidate would read the baseline's skills.
    link_path, target = (world.cand, world.base) if link == "arm" else (world.cand.parent, world.base.parent)
    shutil.rmtree(link_path)
    link_path.symlink_to(target, target_is_directory=True)
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2, err
    assert f"{link_path} is a symlink" in err
    assert server.requests == []
    assert not world.out.exists()


@needs_symlinks
def test_an_arm_root_reached_through_a_link_inside_the_trusted_root_exits_2(world, capsys):
    (world.root / "skills-link").symlink_to(world.cand, target_is_directory=True)
    argv = world.argv("http://127.0.0.1:9")
    argv[argv.index(str(world.cand))] = str(world.root / "skills-link")
    with router(wins) as server:
        code, _, err = run(capsys, [a.replace("http://127.0.0.1:9", server.url) for a in argv])
    assert code == 2, err
    assert "skills-link is a symlink" in err
    assert server.requests == []


@needs_symlinks
def test_an_arm_root_reached_through_an_alias_of_the_trusted_root_exits_2(world, capsys, tmp_path):
    (tmp_path / "alias").symlink_to(world.root, target_is_directory=True)
    argv = world.argv("http://127.0.0.1:9")
    argv[argv.index(str(world.cand))] = str(tmp_path / "alias" / world.cand.relative_to(world.root))
    with router(wins) as server:
        code, _, err = run(capsys, [a.replace("http://127.0.0.1:9", server.url) for a in argv])
    assert code == 2, err
    assert f"{tmp_path / 'alias'} is a symlink" in err
    assert server.requests == []


@pytest.mark.parametrize("candidate", ["same", "inside", "contains"])
def test_arm_roots_that_overlap_exit_2_with_zero_calls(world, capsys, candidate):
    argv = world.argv("http://127.0.0.1:9")
    base, cand = {"same": (world.base, world.base), "inside": (world.base.parent, world.base),
                  "contains": (world.base, world.base.parent)}[candidate]
    argv[argv.index(str(world.base))] = str(base)
    argv[argv.index(str(world.cand))] = str(cand)
    with router(wins) as server:
        code, _, err = run(capsys, [a.replace("http://127.0.0.1:9", server.url) for a in argv])
    assert code == 2, err
    assert "the baseline and the candidate overlap" in err
    assert server.requests == []


def test_the_default_trusted_root_is_the_git_top_level(world, capsys, monkeypatch, tmp_path):
    from test_hermes_index import _git
    _git(world.root, "init", "-q")
    monkeypatch.chdir(world.base)
    argv = world.argv("http://127.0.0.1:9")
    i = argv.index("--trusted-root")
    argv = argv[:i] + argv[i + 2:]
    with router(wins) as server:
        code, _, err = run(capsys, [a.replace("http://127.0.0.1:9", server.url) for a in argv])
    assert code == 0, err
    outside = tmp_path / "outside" / "skills"
    write_tree(outside, CAND)
    argv[argv.index(str(world.cand))] = str(outside)
    code, _, err = run(capsys, argv)
    assert code == 2 and "trusted root" in err


@pytest.mark.parametrize("flag", ["--out", "--log"])
def test_run_files_inside_the_trusted_root_exit_2(world, capsys, flag):
    argv = world.argv("http://127.0.0.1:9")
    inside = str(world.root / "run-files")
    if flag == "--out":
        argv[argv.index("--out") + 1] = inside
    else:
        argv += ["--log", inside]
    with router(wins) as server:
        code, _, err = run(capsys, [a.replace("http://127.0.0.1:9", server.url) for a in argv])
    assert code == 2 and "outside the trusted root" in err
    assert server.requests == []


def test_a_log_inside_the_run_directory_exits_2_with_zero_calls(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url, "--log", str(world.out / "attempts.jsonl")))
    assert code == 2, err
    assert f"--log {world.out / 'attempts.jsonl'} must be outside --out" in err
    assert server.requests == []
    assert not world.out.exists()


def test_a_log_in_a_folder_that_does_not_exist_exits_2_with_zero_calls(world, capsys, tmp_path):
    log = tmp_path / "absent" / "calls.jsonl"
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url, "--log", str(log)))
    assert code == 2, err
    assert err.splitlines()[-1].startswith("skillchecker: --log: cannot open ("), err
    assert server.requests == []
    assert list(world.out.iterdir()) == []


def test_a_non_empty_out_without_resume_exits_2(world, capsys):
    world.out.mkdir()
    (world.out / "old").write_text("x")
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2 and "--resume" in err
    assert server.requests == []


# Not a path thousands of names deep, which the link check takes minutes over (#248).
@pytest.mark.parametrize("name", [p for p in TOO_LONG if p.id != "long-path"])
@pytest.mark.parametrize("option", ["--baseline", "--candidate", "--trusted-root", "--out",
                                    "--log", "--requests", "--hermes-src", "--hermes-python"])
def test_a_path_too_long_to_look_up_exits_2_with_zero_calls(world, capsys, tmp_path, option,
                                                            name):
    path = (world.root if option in {"--baseline", "--candidate", "--trusted-root"}
            else tmp_path) / name
    with router(wins) as server:
        code, err = exit_code(capsys, world.argv(server.url, option, str(path)))
    assert code == 2, err
    assert server.requests == []
    # Python, not the OS, refuses a path over 32,767 characters on Windows. A missing Hermes
    # checkout or interpreter is named by what it is.
    named = os.name == "nt" and len(name) > 32767 and not option.startswith("--hermes")
    assert err.splitlines()[-1].startswith(f"skillchecker: {option if named else ''}"), err[:300]


@needs_windows
def test_an_out_too_long_for_its_run_files_exits_2_with_zero_calls(world, capsys, tmp_path):
    # --out fits, and calls\<64 hex digits>.json below it does not.
    world.out = long_folder(tmp_path, WINDOWS_PATH_MAX - 40)
    with router(wins) as server:
        code, err = exit_code(capsys, world.argv(server.url))
    assert code == 2, err
    assert server.requests == []
    assert err.splitlines()[-1].startswith("skillchecker: --out"), err[:300]


@needs_windows
def test_a_skill_below_an_arm_too_long_to_name_exits_2(world, capsys):
    world.cand = long_folder(world.root / "pr", WINDOWS_PATH_MAX - 100)  # the arm fits
    deep = short_spelling(world.cand) + "\\" + "s" * 200
    os.mkdir(deep)
    with open(deep + "\\SKILL.md", "w", encoding="utf-8") as f:
        f.write(skill("s", "Use when testing."))
    with router(wins) as server:
        code, err = exit_code(capsys, world.argv(server.url, "--dry-run"))
    assert code == 2, err
    assert server.requests == []
    assert err.splitlines()[-1].startswith("skillchecker: "), err[:300]


# -- the Hermes scan --------------------------------------------------------------------------


@pytest.mark.skipif(os.name == "nt", reason="the stand-in interpreter is a shell script")
def test_the_scan_runs_under_the_hermes_interpreter(world, capsys, tmp_path):
    ran, python = tmp_path / "hermes-python-ran", tmp_path / "hermes-python"
    python.write_text(f'#!/bin/sh\necho ran >> "{ran}"\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)
    argv = world.argv("http://127.0.0.1:9")
    argv[argv.index("--hermes-python") + 1] = str(python)
    with router(wins) as server:
        code, _, err = run(capsys, [a.replace("http://127.0.0.1:9", server.url) for a in argv])
    assert code == 0, err
    assert ran.read_text().splitlines() == ["ran", "ran"]  # once per arm


def test_a_hermes_interpreter_that_cannot_run_exits_2(world, capsys, tmp_path):
    argv = world.argv("http://127.0.0.1:9")
    argv[argv.index("--hermes-python") + 1] = str(tmp_path / "no-such-python")
    code, _, err = run(capsys, argv)
    assert code == 2 and "Hermes" in err


def test_a_missing_hermes_checkout_exits_2(world, capsys, tmp_path):
    argv = world.argv("http://127.0.0.1:9")
    argv[argv.index("--hermes-src") + 1] = str(tmp_path / "no-hermes")
    code, _, err = run(capsys, argv)
    assert code == 2 and "Hermes" in err


def test_a_quarantined_skill_is_keyed_by_its_folder_path(world, capsys):
    bad = skill("anything", "Hidden", body=f"{QUARANTINE}\n")
    write_tree(world.base, {"tools/bad/SKILL.md": bad})
    write_tree(world.cand, {"tools/bad/SKILL.md": bad})
    world.requests.write_text(rows(SHOULD + NONE + [
        {"id": "q1", "text": "Use the hidden tool", "expected": ["tools/bad"]}]), encoding="utf-8")
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 0, err
    doc = json.loads(out)
    assert doc["quarantined"] == {"baseline": ["tools/bad"], "candidate": ["tools/bad"]}
    assert not any("Hidden" in r.json()["messages"][0]["content"] for r in server.requests)
    [r] = doc["routers"]
    assert {"id": "q1", "baseline": False, "candidate": False} in r["requests"]


def test_a_listed_skill_the_candidate_quarantines_is_a_regression_before_any_call(world, capsys, monkeypatch):
    write_tree(world.base, {"ops/ship/SKILL.md": skill("ship", "Ship it")})
    write_tree(world.cand, {"ops/ship/SKILL.md": skill("ship", "Ship it", body=f"{QUARANTINE}\n")})
    world.requests.write_text(rows(SHOULD + NONE + [{"id": "s1", "text": "Ship it now", "expected": ["ship"]}]),
                              encoding="utf-8")
    monkeypatch.delenv("TRIGGER_KEY")  # no key is read
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
        assert code == 1, err
        doc = json.loads(out)
        assert doc == report(world)
        assert sorted(p.name for p in world.out.iterdir()) == ["trigger.json"]
        shutil.rmtree(world.out)
        code, out, err = run(capsys, world.argv(server.url, "--dry-run"))
    assert code == 1, err
    assert "skill ship (ops/ship): quarantined in candidate" in out and "verdict: regression" in out
    assert not world.out.exists()
    assert doc["verdict"] == "regression" and doc["reason"] == "a listed skill is quarantined in the candidate"
    assert doc["quarantine_changes"] == [{"skill": "ship", "folder": "ops/ship", "change": "quarantined in candidate"}]
    assert server.requests == []


def test_a_quarantined_skill_the_candidate_lists_is_reported_and_scored(world, capsys):
    write_tree(world.base, {"ops/ship/SKILL.md": skill("ship", "Ship it", body=f"{QUARANTINE}\n")})
    write_tree(world.cand, {"ops/ship/SKILL.md": skill("ship", "Ship it")})
    world.requests.write_text(rows(SHOULD + NONE + [{"id": "s1", "text": "Ship it now", "expected": ["ship"]}]),
                              encoding="utf-8")

    def decide(arm, user):
        return wins(arm, user) + (["ship"] if arm == "candidate" and user.startswith("Ship") else [])

    code, doc = verdict(world, capsys, decide)
    assert code == 0 and doc["verdict"] == "pass"
    assert doc["quarantined"] == {"baseline": ["ops/ship"], "candidate": []}
    assert doc["quarantine_changes"] == [{"skill": "ship", "folder": "ops/ship", "change": "listed in candidate"}]
    table = {row["skill"]: row for row in doc["routers"][0]["skills"]}
    assert table["ship"]["changed"] is True and table["ship"]["wins"] == 1


@pytest.mark.parametrize("arms", ["both", "candidate"])
def test_a_quarantined_folder_named_like_a_listed_skill_exits_2(world, capsys, arms):
    # The folder path of a quarantined skill is its key; here it equals a listed skill's name.
    hidden = {"csv-clean/SKILL.md": skill("anything", "Hidden", body=f"{QUARANTINE}\n")}
    write_tree(world.cand, hidden)
    if arms == "both":
        write_tree(world.base, hidden)
    else:  # listed from data/csv in the baseline, quarantined there in the candidate
        write_tree(world.cand, {"data/csv/SKILL.md": skill("csv-clean", "Clean a CSV file", body=f"{QUARANTINE}\n")})
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2, err
    assert "'csv-clean'" in err and "data/csv" in err
    assert server.requests == []


def test_arms_with_different_skills_exit_2(world, capsys):
    write_tree(world.cand, {"extra/SKILL.md": skill("extra", "New skill")})
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2 and "extra" in err
    assert server.requests == []


# -- requests ---------------------------------------------------------------------------------


@pytest.mark.parametrize("items, problem", [
    (SHOULD + NONE + [SHOULD[0]], "repeats"),
    (SHOULD + NONE + [{"id": "x", "text": "t", "expected": ["no-such-skill"]}], "not a skill"),
    (SHOULD + NONE + [{"id": "x", "group": "g", "text": "t", "expected": ["deploy"]},
                      {"id": "y", "group": "g", "text": "t", "expected": ["csv-clean"]}], "group"),
    (SHOULD + NONE + [{"id": "x", "group": "g", "text": "t", "expected": ["deploy"]},
                      {"id": "y", "group": "g", "text": "t", "expected": []}], "group"),
    (SHOULD, "no-skill"),
    (NONE, "should-load"),
    (SHOULD + NONE + [{"id": "x", "text": "t", "expected": ["deploy", "csv-clean"]}], "expected"),
    (SHOULD + NONE + [{"id": "x", "text": "t"}], "expected"),
    (SHOULD + NONE + [{"id": "", "text": "t", "expected": []}], "id"),
    (SHOULD + NONE + [{"id": "x", "text": 3, "expected": []}], "text"),
    (SHOULD + NONE + [["not", "an", "object"]], "object"),
    (SHOULD + NONE + [{"id": "x", "text": "\ud800", "expected": []}], "UTF-8"),
    ([{"id": "\udfff", "text": "t", "expected": ["deploy"]}] + SHOULD + NONE, "UTF-8"),
])
def test_a_bad_request_file_exits_2_with_zero_calls(world, capsys, items, problem):
    world.requests.write_text(rows(items), encoding="utf-8")
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2 and problem in err, err
    assert server.requests == []


def test_a_request_line_that_is_not_json_exits_2(world, capsys):
    world.requests.write_text(rows(SHOULD + NONE) + "{not json\n", encoding="utf-8")
    code, _, err = run(capsys, world.argv("http://127.0.0.1:9"))
    assert code == 2 and "line 7" in err


def test_a_request_row_that_repeats_a_field_exits_2_with_zero_calls(world, capsys):
    # json.loads keeps the last "text": the first, a lone surrogate, would go unchecked.
    line = '{"id": "x", "text": "\\ud800", "text": "ok", "expected": []}\n'
    world.requests.write_text(rows(SHOULD + NONE) + line, encoding="utf-8")
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2 and "line 7" in err and "field" in err, err
    assert server.requests == []


def test_an_expected_skill_that_is_always_on_exits_2(world, capsys):
    code, _, err = run(capsys, world.argv("http://127.0.0.1:9", "--always-on", "deploy"))
    assert code == 2 and "always-on" in err


# -- no visible change ------------------------------------------------------------------------


def test_no_visible_change_exits_0_without_reading_a_key_or_calling(world, capsys, monkeypatch):
    long = "Deploy the service to the cluster named in the config and wait for health"
    write_tree(world.base, {"deploy/SKILL.md": skill("deploy", long + " A")})
    write_tree(world.cand, {"deploy/SKILL.md": skill("deploy", long + " B")})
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
    assert doc["verdict"] == "no visible change" and doc["reason"] == "the rendered indexes are identical"
    assert server.requests == []


# -- calls ------------------------------------------------------------------------------------


def test_each_request_is_routed_with_the_index_and_the_request_text_only(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 0, err
    with hermes_index.snapshot(world.base) as snap:
        index = hermes_index.render_index(hermes_index.read_skills(
            hermes_index.Scan(snap, {p: "safe" for p in snap.files})))
    first = next(r.json() for r in server.requests if "to staging" not in r.json()["messages"][0]["content"])
    system, user = first["messages"][0]["content"], first["messages"][1]["content"]
    assert system.startswith(index + "\n\n")
    assert '{"skills": [' in system[len(index):]
    assert user in {item["text"] for item in SHOULD + NONE}
    assert set(first) == {"model", "messages", "max_tokens"}  # no tools, no sampling
    assert first["max_tokens"] == 8192


def test_the_two_arms_run_back_to_back_and_the_first_alternates(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url, repeats="3"))
    assert code == 0, err
    order = [item["text"] for item in SHOULD + NONE]
    calls = [("candidate" if "to staging" in r.json()["messages"][0]["content"] else "baseline",
              r.json()["messages"][1]["content"]) for r in server.requests]
    assert len(calls) == 36
    seen: dict[str, int] = {}
    for (arm1, text1), (arm2, text2) in zip(calls[::2], calls[1::2]):
        assert text1 == text2 and {arm1, arm2} == {"baseline", "candidate"}
        repeat = seen.get(text1, 0)
        seen[text1] = repeat + 1
        assert arm1 == ("baseline" if (order.index(text1) + repeat) % 2 == 0 else "candidate")
    assert seen == {text: 3 for text in order}


def test_a_majority_of_repeats_decides_a_hit(world, capsys):
    counts: dict = {}
    lock = threading.Lock()

    def decide(arm, user):
        with lock:
            n = counts[(arm, user)] = counts.get((arm, user), 0) + 1
        if not user.startswith("Deploy"):
            return []
        # The candidate hits 2 of 3 repeats, the baseline 1 of 3.
        return ["deploy"] if (n > 1 if arm == "candidate" else n == 1) else []

    with router(decide) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json", repeats="3"))
    assert code == 0, err
    [r] = json.loads(out)["routers"]
    assert r["paired"]["wins"] == 5
    assert all(q["candidate"] and not q["baseline"] for q in r["requests"])


def test_calls_are_stored_one_file_each_named_by_their_identity(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 0, err
    names = set()
    for item in SHOULD + NONE:
        for arm in ("baseline", "candidate"):
            identity = {"router": "local:m", "arm": arm, "request": item["id"], "repeat": 0}
            canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            names.add(hashlib.sha256(canonical.encode("utf-8")).hexdigest() + ".json")
    stored = world.out / "calls"
    assert {p.name for p in stored.iterdir()} == names
    for p in stored.iterdir():
        call = json.loads(p.read_text(encoding="utf-8"))
        assert call["outcome"] == "answer" and call["model"] == "m-1"
        text = p.read_text(encoding="utf-8")
        assert "Deploy build" not in text and "available_skills" not in text  # no prompt


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_run_files_are_private(world, capsys, tmp_path):
    log = tmp_path / "trigger.log"
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url, "--log", str(log)))
    assert code == 0, err
    assert stat.S_IMODE(world.out.stat().st_mode) == 0o700
    files = [p for p in world.out.rglob("*") if p.is_file()] + [log]
    assert {"manifest.json", "trigger.json", "attempts.jsonl"} <= {p.name for p in files}
    for p in files:
        assert stat.S_IMODE(p.stat().st_mode) == 0o600, p
    assert stat.S_IMODE((world.out / "calls").stat().st_mode) == 0o700


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_an_existing_log_is_made_private(world, capsys, tmp_path):
    log = tmp_path / "trigger.log"
    log.write_text("")
    log.chmod(0o644)
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url, "--log", str(log)))
    assert code == 0, err
    assert stat.S_IMODE(log.stat().st_mode) == 0o600


def test_the_log_holds_the_request_bodies(world, capsys, tmp_path):
    log = tmp_path / "trigger.log"
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url, "--log", str(log)))
    assert code == 0, err
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 12
    assert {line["body"]["messages"][1]["content"] for line in lines} == {i["text"] for i in SHOULD + NONE}


# -- manifest and resume ----------------------------------------------------------------------


def test_the_manifest_binds_the_run(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 0, err
    manifest = json.loads((world.out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["requests_sha256"] == hashlib.sha256(world.requests.read_bytes()).hexdigest()
    assert manifest["repeats"] == 1 and manifest["max_output_tokens"] == 8192
    assert manifest["scanner_version"] == "skills-guard-v16"
    [r] = manifest["routers"]
    assert r["router"] == "local:m" and r["wire"] == "openai-chat" and r["cap_field"] == "max_tokens"
    assert r["base_url"] == server.url and "Authorization" in r["headers"]
    assert set(manifest["index_sha256"]) == {"baseline", "candidate"}
    assert manifest["gate"] == {"alpha": "1/20", "max_unexpected_load_increase": "1/20", "max_no_answer": "0",
                                "fail_on_inconclusive": False}


@pytest.mark.parametrize("change", ["candidate", "label", "router", "gate"])
def test_resume_after_a_change_exits_2_with_zero_calls(world, capsys, change):
    with router(wins) as server:  # one server for both runs: its URL is in the manifest
        code, _, err = run(capsys, world.argv(server.url))
        assert code == 0, err
        extra, route = ["--resume"], "local:m"
        if change == "candidate":
            write_tree(world.cand, {"deploy/SKILL.md": skill("deploy", "Deploy the service to staging now")})
        elif change == "label":
            world.requests.write_text(rows(SHOULD[:-1] + [{**SHOULD[-1], "expected": ["csv-clean"]}] + NONE),
                                      encoding="utf-8")
        elif change == "router":
            route = "local:other"
        else:
            extra.append("--fail-on-inconclusive")
        before = len(server.requests)
        code, _, err = run(capsys, world.argv(server.url, *extra, router=route))
        assert code == 2 and "manifest" in err
        assert len(server.requests) == before


def test_resume_after_the_candidate_became_the_baseline_exits_2(world, capsys):
    # The arms now render byte-identical indexes: a fresh run would stop at "no visible change".
    with router(lambda arm, user: wins("candidate" if arm == "baseline" else "baseline", user)) as server:
        code, _, err = run(capsys, world.argv(server.url))
        assert code == 1, err
        first = report(world)
        write_tree(world.cand, BASE)
        code, _, err = run(capsys, world.argv(server.url, "--resume"))
    assert code == 2 and "manifest" in err, err
    assert len(server.requests) == 12
    assert report(world) == first


def test_resume_after_a_category_change_the_index_does_not_show_exits_2(world, capsys):
    # A one-skill category is not printed, so only the bound skill rows tell the runs apart.
    write_tree(world.base, {"aa/solo/SKILL.md": skill("solo", "Solo skill")})
    write_tree(world.cand, {"ab/solo/SKILL.md": skill("solo", "Solo skill")})
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url, "--fail-on-inconclusive"))
        assert code == 1, err
        first = report(world)
        assert first["verdict"] == "inconclusive"
        shutil.move(world.cand / "ab", world.cand / "aa")
        code, _, err = run(capsys, world.argv(server.url, "--resume", "--fail-on-inconclusive"))
    assert code == 2 and "manifest" in err, err
    assert len(server.requests) == 12
    assert report(world) == first


def test_resume_with_the_same_inputs_sends_nothing_more(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
        assert code == 0, err
        code, _, err = run(capsys, world.argv(server.url, "--resume"))
    assert code == 0, err
    assert len(server.requests) == 12


def test_resume_sends_only_the_calls_not_stored(world, capsys):
    broken = [True]

    def broken_on_d3(arm, user):
        if broken[0] and user == "Deploy build 3":
            return Reply(body=b"OK\r\n", headers={"Content-Type": "text/plain"})
        return wins(arm, user)

    with router(broken_on_d3) as server:
        code, _, err = run(capsys, world.argv(server.url))
        assert code == 2 and "--resume" in err
        first = report(world)
        assert first["complete"] is False
        stored = len(list((world.out / "calls").iterdir()))
        assert 0 < stored < 12
        [acct] = first["accounting"]
        assert acct["unanswered"] == 1
        broken[0], before = False, len(server.requests)
        code, out, err = run(capsys, world.argv(server.url, "--resume", "--format", "json"))
    assert code == 0, err
    assert len(server.requests) - before == 12 - stored
    doc = json.loads(out)
    assert doc["complete"] is True and doc["verdict"] == "pass"
    [acct] = doc["accounting"]
    assert acct["planned"] == 12 and acct["stored"] == 12
    assert acct["attempts"] == {"this_run": 12 - stored, "total": 12 + 1}


def test_resume_after_a_failed_store_sends_that_call_again_and_no_stored_one(world, capsys, monkeypatch):
    real, stores = llm_run.write, []

    def write(path: Path, text: str) -> None:
        if path.parent.name == "calls":
            stores.append(path.name)
            if len(stores) == 2:  # the second answer is lost, as on a full disk
                raise OSError(errno.ENOSPC, "No space left on device")
        real(path, text)

    with router(wins) as server:
        with monkeypatch.context() as m:
            m.setattr(llm_run, "write", write)
            code, _, err = run(capsys, world.argv(server.url))
        assert code == 2 and "No space left on device" in err and "--resume" in err
        assert len(server.requests) == 2
        assert [p.name for p in (world.out / "calls").glob("*.json")] == stores[:1]
        code, out, err = run(capsys, world.argv(server.url, "--resume", "--format", "json"))
    assert code == 0, err
    bodies = [json.dumps(r.json(), sort_keys=True) for r in server.requests]
    assert len(bodies) == 13 and len(set(bodies)) == 12
    assert (bodies.count(bodies[0]), bodies.count(bodies[1])) == (1, 2)
    [acct] = json.loads(out)["accounting"]
    assert (acct["planned"], acct["stored"]) == (12, 12)
    assert acct["attempts"] == {"this_run": 11, "total": 13}


def test_a_failed_store_stops_the_run_so_at_most_jobs_calls_are_sent_unstored(world, capsys, monkeypatch):
    # The stores fail only once each of the three workers holds an answered call.
    real, together = llm_run.write, threading.Barrier(3, timeout=30)

    def write(path: Path, text: str) -> None:
        if path.parent.name == "calls":
            together.wait()
            raise OSError(errno.ENOSPC, "No space left on device")
        real(path, text)

    with router(wins) as server:
        with monkeypatch.context() as m:
            m.setattr(llm_run, "write", write)
            code, _, err = run(capsys, world.argv(server.url, "--jobs", "3"))
        assert code == 2, err
        assert len(server.requests) == 3 and not list((world.out / "calls").glob("*.json"))
        code, out, err = run(capsys, world.argv(server.url, "--resume", "--format", "json"))
    assert code == 0, err
    assert len(server.requests) == 15
    [acct] = json.loads(out)["accounting"]
    assert acct["attempts"] == {"this_run": 12, "total": 15}


def test_a_second_invocation_on_a_run_in_use_exits_2_and_no_call_is_sent_twice(world, capsys):
    arrived, release = threading.Event(), threading.Event()

    def decide(arm, user):
        if not arrived.is_set():  # hold the first call until the second invocation is done
            arrived.set()
            release.wait(30)
        return wins(arm, user)

    with router(decide) as server:
        first: list = []
        thread = threading.Thread(target=lambda: first.append(main(world.argv(server.url))))
        thread.start()
        try:
            assert arrived.wait(30)
            code = main(world.argv(server.url, "--resume"))
        finally:
            release.set()
            thread.join(60)
    err = capsys.readouterr().err
    assert code == 2 and str(world.out / "lock") in err, err
    assert first == [0], err
    sent = [(r.json()["messages"][0]["content"], r.json()["messages"][1]["content"]) for r in server.requests]
    assert len(sent) == 12 and len(set(sent)) == 12
    assert not (world.out / "lock").exists()


def test_a_left_over_lock_exits_2_naming_the_file_to_delete(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
        assert code == 0, err
        (world.out / "lock").write_text("")
        code, _, err = run(capsys, world.argv(server.url, "--resume"))
    assert code == 2 and str(world.out / "lock") in err and "delete" in err, err
    assert len(server.requests) == 12


# -- budget and deadline ----------------------------------------------------------------------


def test_more_calls_than_the_ceiling_exit_2_before_any_call(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url, "--max-requests", "11"))
    assert code == 2 and "11" in err
    assert server.requests == []


def test_the_ceiling_stops_the_run_and_marks_the_report_incomplete(world, capsys):
    failed = []

    def once_500(arm, user):
        if not failed:
            failed.append(1)
            return Reply(status=500, body=b"")
        return wins(arm, user)

    with router(once_500) as server:
        code, _, err = run(capsys, world.argv(server.url, "--max-requests", "12", "--max-wait", "0"))
    assert code == 2 and "ceiling" in err
    assert len(server.requests) == 12
    assert report(world)["complete"] is False


def test_the_run_deadline_stops_the_run(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url, "--deadline", "0.000001"))
    assert code == 2 and "deadline" in err
    assert server.requests == []
    assert report(world)["complete"] is False


def test_a_protocol_error_exits_2(world, capsys):
    with router(lambda arm, user: Reply(body=b"OK\r\n", headers={"Content-Type": "text/plain"})) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2 and "Content-Type" in err
    assert len(server.requests) == 1  # the first unanswered call stops the run


# -- endpoints and keys -----------------------------------------------------------------------


def test_an_unknown_endpoint_exits_2(world, capsys):
    code, _, err = run(capsys, world.argv("http://127.0.0.1:9", router="nowhere:m"))
    assert code == 2 and "router 1" in err


def test_a_missing_key_exits_2_without_naming_the_variable(world, capsys, monkeypatch):
    monkeypatch.delenv("TRIGGER_KEY")
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url))
    assert code == 2 and "router 1" in err and "TRIGGER_KEY" not in err
    assert server.requests == []


def test_a_key_without_a_letter_exits_2_before_any_call(world, capsys, monkeypatch):
    # A key of digits only could come back as a token count, which no check of strings sees.
    digits = "1234567890" * 4
    monkeypatch.setenv("TRIGGER_KEY", digits)

    def decide(arm, user):
        reply = chat(json.dumps({"skills": wins(arm, user)}))
        reply.body["usage"]["prompt_tokens"] = int(digits)
        return reply

    with router(decide) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    texts = [out, err] + [p.read_text(encoding="utf-8") for p in world.out.rglob("*") if p.is_file()]
    assert not [t for t in texts if digits in t]
    assert code == 2 and "router 1" in err and "letter" in err, err
    assert server.requests == []


def test_an_always_on_name_that_holds_a_key_exits_2_before_the_run_is_created(world, capsys):
    # The candidate also loads a skill named like the redaction. Were the setting scrubbed into
    # the manifest, a resume with --always-on '***' would match it and turn the regression
    # into a pass.
    def decide(arm, user):
        return wins(arm, user) + (["***"] if arm == "candidate" else [])

    with router(decide) as server:
        first = run(capsys, world.argv(server.url, "--always-on", KEY))
        second = run(capsys, world.argv(server.url, "--always-on", "***", "--resume"))
    assert (first[0], second[0]) == (2, 2), (first, second)
    assert "--always-on holds a loaded key" in first[2] and KEY not in first[2]
    assert server.requests == []
    assert not world.out.exists()


@pytest.mark.parametrize("where, problem", [("request id", "the request file"),
                                            ("skill description", "the baseline skills")])
def test_an_input_that_holds_a_key_exits_2_before_the_run_is_created(world, capsys, where, problem):
    if where == "request id":
        world.requests.write_text(rows(SHOULD + NONE + [{"id": f"x-{KEY}", "text": "t", "expected": []}]),
                                  encoding="utf-8")
    else:
        write_tree(world.base, {"notes/SKILL.md": skill("notes", f"Notes {KEY}")})
        write_tree(world.cand, {"notes/SKILL.md": skill("notes", f"Notes {KEY}")})
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url))
    assert code == 2 and f"{problem} holds a loaded key" in err, err
    assert KEY not in out + err
    assert server.requests == []
    assert not world.out.exists()


def test_a_bad_endpoint_option_names_its_position(world, capsys):
    code, _, err = run(capsys, world.argv("http://127.0.0.1:9", "--endpoint", "x=unknown-wire,http://127.0.0.1:1"))
    assert code == 2 and "endpoint 2" in err


@pytest.mark.parametrize("option, value", [
    ("--repeats", "2"), ("--repeats", "0"), ("--alpha", "0"), ("--alpha", "nan"), ("--alpha", "1"),
    ("--max-no-answer", "-0.1"), ("--max-unexpected-load-increase", "1.5"), ("--jobs", "0"),
    ("--deadline", "0"), ("--deadline", "inf"), ("--max-requests", "-1"), ("--max-output-tokens", "0"),
    ("--timeout", "0"), ("--retries", "-1"),
])
def test_a_bad_setting_exits_2(world, capsys, option, value):
    with router(wins) as server:
        argv = world.argv(server.url)
        if option in argv:
            argv[argv.index(option) + 1] = value
        else:
            argv += [option, value]
        code, err = exit_code(capsys, argv)
    assert code == 2 and option in err, err
    assert server.requests == []


def test_the_key_never_reaches_a_file_or_the_output(world, capsys, tmp_path):
    log = tmp_path / "trigger.log"
    with router(lambda arm, user: chat(json.dumps({"skills": ["deploy", KEY]}), model=KEY)) as server:
        code, out, err = run(capsys, world.argv(server.url, "--log", str(log)))
    assert server.requests[0].headers["authorization"] == f"Bearer {KEY}"
    texts = [out, err, log.read_text(encoding="utf-8")]
    texts += [p.read_text(encoding="utf-8") for p in world.out.rglob("*") if p.is_file()]
    assert not [t for t in texts if KEY in t]
    for p in (world.out / "calls").iterdir():
        assert json.loads(p.read_text(encoding="utf-8")) == KEY_RECORD


# A reply that holds a key is stored as this, and nothing more.
KEY_RECORD = {"outcome": "no answer: key", "reason": "reply holds a key"}
# A key whose JSON form differs from its raw form: a reply that quotes it escapes both.
ODD_KEY = 'trigger"key\\0123456789abcdef'


@pytest.mark.parametrize("form", ["skill name", "reply text", "JSON in a reply that is no answer", "model",
                                  "JSON in a JSON string in a reply", "JSON after a stray quote"])
def test_a_reply_that_holds_a_key_is_a_no_answer_stored_without_its_text(world, capsys, monkeypatch, tmp_path, form):
    monkeypatch.setenv("TRIGGER_KEY", ODD_KEY)

    def decide(arm, user):
        if arm == "candidate" and user == "Deploy build 0":
            return {"skill name": chat(json.dumps({"skills": ["deploy", ODD_KEY]})),
                    "reply text": chat(f"I was sent {ODD_KEY}"),
                    "JSON in a reply that is no answer": chat(json.dumps({"note": ODD_KEY})),
                    "model": chat(json.dumps({"skills": ["deploy"]}), model=ODD_KEY),
                    "JSON in a JSON string in a reply": chat(json.dumps({"detail": json.dumps({"k": ODD_KEY})})),
                    # A scanner that pairs quotes left to right would pair this one with the
                    # next and read the key's own escaped quote as an opening one.
                    "JSON after a stray quote": chat('"' + json.dumps({"k": ODD_KEY}))}[form]
        return wins(arm, user)

    log = tmp_path / "trigger.log"
    with router(decide) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json", "--log", str(log),
                                                "--max-no-answer", "1"))
    assert code == 0, err
    assert server.requests[0].headers["authorization"] == f"Bearer {ODD_KEY}"
    [r] = json.loads(out)["routers"]
    assert r["arms"]["candidate"]["no_answer"]["key"] == pytest.approx(1 / 6)
    assert r["requests"][0] == {"id": "d0", "baseline": False, "candidate": False}
    records = [json.loads(p.read_text(encoding="utf-8")) for p in (world.out / "calls").iterdir()]
    assert records.count(KEY_RECORD) == 1
    texts = [out, err, log.read_text(encoding="utf-8")]
    texts += [p.read_text(encoding="utf-8") for p in world.out.rglob("*") if p.is_file()]
    assert not [t for t in texts if any(ODD_KEY in s for s in decoded(t))]


def decoded(text: str) -> list[str]:
    """`text`, and each string that a JSON document in it, or in one of its lines, holds, with
    the strings those hold in turn."""
    found = [text]
    for doc in [text, *text.splitlines()]:
        try:
            value = json.loads(doc)
        except ValueError:
            continue
        stack = [value]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                stack += [*item, *item.values()]
            elif isinstance(item, list):
                stack += item
            elif isinstance(item, str) and item != text:
                found += decoded(item)
    return found


def test_a_key_in_a_reply_never_counts_as_a_skill_named_like_the_redaction(world, capsys):
    stars = skill("'***'", "Star skill")
    write_tree(world.base, {"stars/SKILL.md": stars})
    write_tree(world.cand, {"stars/SKILL.md": stars})
    world.requests.write_text(rows([{"id": f"s{i}", "text": f"Star {i}", "expected": ["***"]}
                                    for i in range(5)] + NONE), encoding="utf-8")

    def decide(arm, user):
        return [KEY] if arm == "candidate" and user.startswith("Star") else []

    code, doc = verdict(world, capsys, decide)
    assert code == 1 and doc["verdict"] == "regression"
    [r] = doc["routers"]
    assert r["paired"]["wins"] == 0
    table = {row["skill"]: row for row in r["skills"]}
    assert table["***"]["hits"] == {"baseline": 0, "candidate": 0}
    assert r["arms"]["candidate"]["no_answer"]["key"] == pytest.approx(5 / 6)


def test_a_returned_model_spelled_like_an_escape_of_the_key_is_stored_as_given(world, capsys):
    # The label holds a backslash, not the key: only a decoder run over ordinary text finds it.
    model = "\\u0074" + KEY[1:]
    with router(lambda arm, user: chat(json.dumps({"skills": wins(arm, user)}), model=model)) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert code == 0, err
    doc = json.loads(out)
    assert doc["verdict"] == "pass" and doc["accounting"][0]["returned_model"]["changed"] == 12
    stored = [json.loads(p.read_text(encoding="utf-8")) for p in (world.out / "calls").iterdir()]
    assert {r["model"] for r in stored} == {model}


def test_output_that_holds_a_key_raises_before_anything_is_written(monkeypatch, capsys):
    monkeypatch.setenv("TRIGGER_KEY", ODD_KEY)
    keyring = Keyring()
    keyring.load("TRIGGER_KEY")
    nested = json.dumps({"detail": json.dumps({"k": ODD_KEY})})
    with pytest.raises(KeyInOutput):
        say(["a line before it", nested], keyring, sys.stderr)
    with pytest.raises(KeyInOutput):
        trigger._emit({"verdict": "pass", "note": nested}, "json", keyring)
    assert capsys.readouterr() == ("", "")


# -- the gate ---------------------------------------------------------------------------------


def verdict(world, capsys, decide, *extra) -> tuple[int, dict]:
    with router(decide) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json", *extra))
    assert code in (0, 1), err
    return code, json.loads(out)


def test_five_losses_are_a_regression(world, capsys):
    code, doc = verdict(world, capsys, lambda arm, user: wins("candidate" if arm == "baseline" else "baseline", user))
    assert code == 1 and doc["verdict"] == "regression"
    [r] = doc["routers"]
    assert r["paired"] == {"wins": 0, "losses": 5, "ties": 0, "d": 5, "p_value": 0.03125}
    assert r["lost"] == [i["id"] for i in SHOULD]


@pytest.mark.parametrize("order", [("m", "bad"), ("bad", "m")], ids=["regression last", "regression first"])
def test_the_run_verdict_is_the_worst_router_verdict(world, capsys, order):
    def answer(request):
        body = request.json()
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        arm = "candidate" if "to staging" in system else "baseline"
        if body["model"] == "bad":  # the second router loses every deploy request
            arm = "baseline" if arm == "candidate" else "candidate"
        return chat(json.dumps({"skills": wins(arm, user)}))

    with Server(answer=answer) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json", "--router", f"local:{order[1]}",
                                                router=f"local:{order[0]}"))
    assert code == 1, err
    doc = json.loads(out)
    assert [(r["router"], r["verdict"]) for r in doc["routers"]] == [
        (f"local:{m}", "regression" if m == "bad" else "pass") for m in order]
    assert doc["verdict"] == "regression"
    assert report(world) == doc


def test_the_p_value_is_the_exact_one_sided_sign_test(world, capsys):
    def decide(arm, user):
        if not user.startswith("Deploy"):
            return []
        # The baseline hits d0-d2, the candidate d3: 3 losses and 1 win; d4 ties (both miss).
        hit = {"baseline": {"Deploy build 0", "Deploy build 1", "Deploy build 2"},
               "candidate": {"Deploy build 3"}}[arm]
        return ["deploy"] if user in hit else []

    code, doc = verdict(world, capsys, decide)
    [r] = doc["routers"]
    assert r["paired"] == {"wins": 1, "losses": 3, "ties": 1, "d": 4, "p_value": 0.3125}
    assert r["verdict"] == "inconclusive" and code == 0  # 0.5^4 >= 0.05


def test_inconclusive_fails_only_when_asked(world, capsys):
    def ties(arm, user):
        return ["deploy"] if user.startswith("Deploy") else []

    code, doc = verdict(world, capsys, ties)
    assert code == 0 and doc["verdict"] == "inconclusive"
    assert doc["routers"][0]["paired"]["d"] == 0
    world.out = world.out.with_name("run2")
    code, doc = verdict(world, capsys, ties, "--fail-on-inconclusive")
    assert code == 1 and doc["verdict"] == "inconclusive"


def test_a_group_counts_once(world, capsys):
    world.requests.write_text(rows([{**item, "group": "deploy"} for item in SHOULD] + NONE), encoding="utf-8")
    code, doc = verdict(world, capsys, lambda arm, user: wins("candidate" if arm == "baseline" else "baseline", user))
    [r] = doc["routers"]
    assert r["paired"]["losses"] == 1 and r["paired"]["d"] == 1
    assert doc["verdict"] == "inconclusive" and code == 0


def test_a_changed_skill_without_a_should_load_request_is_inconclusive(world, capsys):
    write_tree(world.cand, {"data/csv/SKILL.md": skill("csv-clean", "Clean and dedupe a CSV file")})
    code, doc = verdict(world, capsys, wins)
    assert doc["routers"][0]["paired"]["wins"] == 5
    assert doc["verdict"] == "inconclusive"
    table = {row["skill"]: row for row in doc["routers"][0]["skills"]}
    assert table["csv-clean"]["changed"] is True and table["csv-clean"]["should_load"] == 0
    assert table["sql-lint"]["changed"] is False


@pytest.mark.parametrize("load", [
    lambda arm, user: wins(arm, user) + (["sql-lint"] if arm == "candidate" and user.startswith("What") else []),
    lambda arm, user: wins(arm, user) + (["csv-clean"] if arm == "candidate" and user.startswith("Deploy") else []),
    lambda arm, user: wins(arm, user) + (["made-up"] if arm == "candidate" and user.startswith("What") else []),
], ids=["no-skill", "should-load", "not-in-index"])
def test_more_unexpected_loads_are_a_regression_even_with_wins(world, capsys, load):
    code, doc = verdict(world, capsys, load)
    assert code == 1 and doc["verdict"] == "regression"


@pytest.mark.parametrize("candidate_extra, expected", [(4, "pass"), (5, "regression")])
def test_the_unexpected_load_rise_is_compared_exactly(world, capsys, candidate_extra, expected):
    # Unexpected loads on 3 of 5 baseline should-load calls; a rise of exactly 1/5 is allowed.
    extra = {"baseline": 3, "candidate": candidate_extra}

    def decide(arm, user):
        n = int(user.rpartition(" ")[2]) if user.startswith("Deploy") else 99
        return wins(arm, user) + (["csv-clean"] if n < extra[arm] else [])

    code, doc = verdict(world, capsys, decide, "--max-unexpected-load-increase", "0.2")
    assert doc["verdict"] == expected and code == (0 if expected == "pass" else 1)


def test_an_always_on_skill_is_not_an_unexpected_load(world, capsys):
    def load(arm, user):
        return wins(arm, user) + (["sql-lint"] if arm == "candidate" else [])

    code, doc = verdict(world, capsys, load, "--always-on", "sql-lint")
    assert code == 0 and doc["verdict"] == "pass"


def test_a_no_answer_is_a_regression_by_default(world, capsys):
    def decide(arm, user):
        return "I would load nothing" if arm == "candidate" and user == NONE[0]["text"] else wins(arm, user)

    code, doc = verdict(world, capsys, decide)
    assert code == 1 and doc["verdict"] == "regression"
    arms = doc["routers"][0]["arms"]
    assert arms["candidate"]["no_answer"]["parse"] == pytest.approx(1 / 6)
    world.out = world.out.with_name("run2")
    code, doc = verdict(world, capsys, decide, "--max-no-answer", "0.2")
    assert code == 0 and doc["verdict"] == "pass"


def test_a_reply_with_zero_choices_is_a_refusal_and_the_run_finishes(world, capsys):
    empty = Reply(body={"choices": [], "model": "m-1",
                        "usage": {"prompt_tokens": 10, "completion_tokens": 0}})

    def decide(arm, user):
        return empty if arm == "candidate" and user == NONE[0]["text"] else wins(arm, user)

    code, doc = verdict(world, capsys, decide, "--max-no-answer", "0.2")
    assert code == 0 and doc["complete"] is True and doc["verdict"] == "pass"
    assert doc["routers"][0]["arms"]["candidate"]["no_answer"]["refusal"] == pytest.approx(1 / 6)
    [acct] = doc["accounting"]
    assert (acct["planned"], acct["stored"], acct["unanswered"]) == (12, 12, 0)


def test_the_arm_metrics(world, capsys):
    def decide(arm, user):
        if arm == "baseline":
            return ["deploy", "csv-clean"] if user == "Deploy build 0" else []
        return wins(arm, user)

    code, doc = verdict(world, capsys, decide, "--max-unexpected-load-increase", "1")
    arms = doc["routers"][0]["arms"]
    assert arms["baseline"]["hit_rate"] == pytest.approx(1 / 5)
    assert arms["candidate"]["hit_rate"] == 1.0
    assert arms["baseline"]["unexpected_load"] == {"should_load": pytest.approx(1 / 5), "no_skill": 0.0}
    assert arms["baseline"]["mean_skills"] == pytest.approx(2 / 6)
    assert arms["candidate"]["mean_skills"] == pytest.approx(5 / 6)
    acct = doc["accounting"][0]
    assert (acct["prompt_tokens"], acct["completion_tokens"], acct["usage_unknown"]) == (120, 24, 0)
    assert acct["returned_model"] == {"matched": 0, "changed": 12, "missing": 0}


# -- output -----------------------------------------------------------------------------------


HOSTILE_IDS = ["##[error]boom", "x ##vso[task.setvariable variable=a]1", "::error::boom", "a\nb", "\x1b[31mred"]


@pytest.mark.parametrize("fmt", ["text", "json"])
def test_hostile_names_ids_and_replies_reach_no_ci_command(world, capsys, fmt):
    hostile = "'x##[error]y::warning::z'"
    write_tree(world.base, {"evil/SKILL.md": skill(hostile, "Hostile name")})
    write_tree(world.cand, {"evil/SKILL.md": skill(hostile, "Hostile name")})
    items = [{"id": i, "text": f"Deploy {n}", "expected": ["deploy"]} for n, i in enumerate(HOSTILE_IDS)]
    world.requests.write_text(rows(items + NONE), encoding="utf-8")

    def decide(arm, user):
        if arm == "baseline" and user.startswith("Deploy"):
            return ["deploy", "##[error]reply", "::error::reply", "x##[error]y::warning::z"]
        return ["::warning::x"] if arm == "candidate" else []

    with router(decide) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", fmt, "--max-unexpected-load-increase", "1"))
    assert code == 1, err  # the candidate lost every deploy request
    written = (world.out / "trigger.json").read_text(encoding="utf-8")
    for text in (out, err, written):
        assert "##[" not in text and "##vso[" not in text
        assert not [line for line in text.splitlines() if line.lstrip().startswith("::")]
    doc = json.loads(written)
    assert doc["routers"][0]["lost"] == HOSTILE_IDS
    assert "x##[error]y::warning::z" in {row["skill"] for row in doc["routers"][0]["skills"]}
    [row] = doc["routers"][0]["confusion"]["expected"]
    assert [o["skill"] for o in row["others"]] == [None, "x##[error]y::warning::z"]
    if fmt == "json":
        assert json.loads(out) == doc
    else:
        assert "lost" in out


def test_json_output_holds_only_the_report(world, capsys):
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json"))
    assert json.loads(out)["verdict"] == "pass"
    assert "127.0.0.1" in err  # the preflight goes to stderr


def test_the_preflight_names_hosts_planned_calls_and_the_ceiling(world, capsys):
    with router(wins) as server:
        code, _, err = run(capsys, world.argv(server.url, "--max-requests", "40"))
    assert code == 0
    assert "127.0.0.1: 12 calls planned" in err
    assert "request ceiling: 40" in err


def test_a_dry_run_sends_and_writes_nothing(world, capsys):
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url, "--dry-run"))
    assert code == 0, err
    assert server.requests == []
    assert not world.out.exists()
    assert "127.0.0.1: 12 calls planned" in err
    assert "<available_skills>" in err and "Deploy build 0" in err


def test_the_text_report_shows_the_verdict_the_pairs_and_the_skills(world, capsys):
    with router(wins) as server:
        code, out, err = run(capsys, world.argv(server.url))
    assert code == 0
    assert "verdict: pass" in out
    assert "D=5" in out
    assert "deploy" in out


def test_how_each_returned_model_compares_with_the_configured_one_is_reported(world, capsys):
    # The router is local:m. The model strings are the server's, so only their counts are shown.
    models = iter(["m", "m-2", None] * 4)
    with router(lambda arm, user: chat(json.dumps({"skills": wins(arm, user)}), model=next(models))) as server:
        code, out, err = run(capsys, world.argv(server.url))
    assert code == 0
    # Accounting goes to stderr.
    assert "router local:m: returned model: 4 matched, 4 changed, 4 missing" in err
    assert "m-2" not in out + err


# -- the per-pair confusion table -------------------------------------------------------------


def confused(arm: str, user: str):
    """Replies that give each count of the table. csv-clean is always-on; ghost, nope and other
    are no skill's names."""
    return {
        ("baseline", "Deploy build 0"): ["deploy", "sql-lint"],  # a hit with a co-load
        ("baseline", "Deploy build 1"): [],  # a zero-load
        ("baseline", "Deploy build 2"): ["csv-clean"],  # always-on only: a zero-load
        ("baseline", "Deploy build 3"): ["nope", "other", "nope"],  # one call in the bucket
        ("baseline", "Deploy build 4"): ["deploy"],
        ("candidate", "Deploy build 0"): ["sql-lint"],
        ("candidate", "Deploy build 1"): ["sql-lint", "ghost"],
        ("candidate", "Deploy build 2"): ["audit"],
        ("candidate", "Deploy build 3"): ["deploy", "audit", "csv-clean"],
        ("candidate", "Deploy build 4"): "not json",  # a no answer: not one of the calls
        ("baseline", "What does git rebase do?"): ["sql-lint", "csv-clean"],
        ("candidate", "What does git rebase do?"): ["ghost", "deploy", "sql-lint"],
        ("baseline", "Explain a merge"): [],
        ("candidate", "Explain a merge"): ["sql-lint", "audit"],
    }[arm, user]


def confusion_world(world) -> None:
    for arm in (world.base, world.cand):
        write_tree(arm, {"ops/audit/SKILL.md": skill("audit", "Audit a release")})
    more = [{"id": "n2", "text": "Explain a merge", "expected": []}]
    world.requests.write_text(rows(SHOULD + NONE + more), encoding="utf-8")


def both(baseline: int, candidate: int) -> dict:
    return {"baseline": baseline, "candidate": candidate}


def test_the_confusion_table_counts_substitutes_co_loads_and_zero_loads(world, capsys):
    confusion_world(world)
    code, doc = verdict(world, capsys, confused, "--always-on", "csv-clean", "--max-no-answer", "1")
    [r] = doc["routers"]
    # By candidate count, then by name; the bucket of unlisted names after the names. In the
    # no-skill rows, sql-lint leads by its count; audit is counted after deploy, so only the name
    # puts it first.
    assert r["confusion"] == {
        "expected": [
            {"skill": "deploy", "calls": both(5, 4), "hits": both(2, 1), "zero_load": both(2, 0),
             "others": [
                 {"skill": "sql-lint", "substitute": both(0, 2), "co_load": both(1, 0)},
                 {"skill": "audit", "substitute": both(0, 1), "co_load": both(0, 1)},
                 {"skill": None, "substitute": both(1, 1), "co_load": both(0, 0)},
             ]},
        ],
        "no_skill": {"calls": both(2, 2), "loaded": [
            {"skill": "sql-lint", "loads": both(1, 2)},
            {"skill": "audit", "loads": both(0, 1)},
            {"skill": "deploy", "loads": both(0, 1)},
            {"skill": None, "loads": both(0, 1)},
        ]},
    }
    assert report(world) == doc


def test_the_text_report_shows_the_confusion_rows(world, capsys):
    confusion_world(world)
    with router(confused) as server:
        code, out, err = run(capsys, world.argv(server.url, "--always-on", "csv-clean",
                                                "--max-no-answer", "1"))
    assert code in (0, 1), err
    lines = out.splitlines()
    start = lines.index("  expected deploy: calls 5 -> 4, hits 2 -> 1, zero-load 2 -> 0")
    assert lines[start:start + 9] == [
        "  expected deploy: calls 5 -> 4, hits 2 -> 1, zero-load 2 -> 0",
        "    -> skill sql-lint: substitute 0 -> 2, co-load 1 -> 0",
        "    -> skill audit: substitute 0 -> 1, co-load 0 -> 1",
        "    -> names not in the list: substitute 1 -> 1, co-load 0 -> 0",
        "  no-skill requests: calls 2 -> 2",
        "    -> skill sql-lint: loaded 1 -> 2",
        "    -> skill audit: loaded 0 -> 1",
        "    -> skill deploy: loaded 0 -> 1",
        "    -> names not in the list: loaded 0 -> 1",
    ]


def test_the_text_report_leaves_out_an_expected_skill_with_only_hits(world, capsys):
    # Every deploy call hits alone and no no-skill call loads: the JSON has the row, the text not.
    with router(lambda arm, user: ["deploy"] if user.startswith("Deploy") else []) as server:
        code, out, err = run(capsys, world.argv(server.url))
    assert code == 0, err
    assert "expected deploy" not in out and "no-skill requests" not in out
    assert report(world)["routers"][0]["confusion"] == {
        "expected": [{"skill": "deploy", "calls": both(5, 5), "hits": both(5, 5),
                      "zero_load": both(0, 0), "others": []}],
        "no_skill": {"calls": both(1, 1), "loaded": []},
    }


def test_a_name_counts_as_itself_only_in_the_arm_that_lists_it(world, capsys):
    # ship is quarantined in the baseline: there a reply that names it falls in the bucket.
    write_tree(world.base, {"ops/ship/SKILL.md": skill("ship", "Ship it", body=f"{QUARANTINE}\n")})
    write_tree(world.cand, {"ops/ship/SKILL.md": skill("ship", "Ship it")})
    code, doc = verdict(world, capsys, lambda arm, user: ["ship"] if user.startswith("Deploy") else [])
    [row] = doc["routers"][0]["confusion"]["expected"]
    assert row["others"] == [
        {"skill": "ship", "substitute": both(0, 5), "co_load": both(0, 0)},
        {"skill": None, "substitute": both(5, 0), "co_load": both(0, 0)},
    ]


def test_a_listed_name_that_looks_like_the_bucket_stays_a_name(world, capsys):
    for arm in (world.base, world.cand):
        write_tree(arm, {"ops/null/SKILL.md": skill("names not in the list", "Looks like the bucket")})
    with router(lambda arm, user: ["names not in the list", "ghost"] if user.startswith("Deploy")
                else []) as server:
        code, out, err = run(capsys, world.argv(server.url, "--max-unexpected-load-increase", "1"))
    assert code == 0, err  # both arms miss every deploy request: inconclusive
    [row] = report(world)["routers"][0]["confusion"]["expected"]
    assert [o["skill"] for o in row["others"]] == ["names not in the list", None]
    assert "    -> skill names not in the list: substitute 5 -> 5, co-load 0 -> 0" in out
    assert "    -> names not in the list: substitute 5 -> 5, co-load 0 -> 0" in out


def test_each_router_and_expected_skill_has_its_own_rows(world, capsys):
    # The sql-lint request comes first, so only the sort puts deploy's row first.
    lint = {"id": "s1", "text": "Lint the SQL", "expected": ["sql-lint"]}
    world.requests.write_text(rows([lint] + SHOULD + NONE), encoding="utf-8")

    def answer(request):
        body = request.json()
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        arm = "candidate" if "to staging" in system else "baseline"
        if user == lint["text"]:  # router m loads another skill, router n the right one and deploy
            return chat(json.dumps({"skills": ["csv-clean"] if body["model"] == "m"
                                    else ["sql-lint", "deploy"]}))
        return chat(json.dumps({"skills": wins(arm, user)}))

    with Server(answer=answer) as server:
        code, out, err = run(capsys, world.argv(server.url, "--format", "json", "--router", "local:n"))
    assert code == 0, err
    deploy = {"skill": "deploy", "calls": both(5, 5), "hits": both(0, 5), "zero_load": both(5, 0),
              "others": []}
    lints = {
        "local:m": {"skill": "sql-lint", "calls": both(1, 1), "hits": both(0, 0),
                    "zero_load": both(0, 0),
                    "others": [{"skill": "csv-clean", "substitute": both(1, 1), "co_load": both(0, 0)}]},
        "local:n": {"skill": "sql-lint", "calls": both(1, 1), "hits": both(1, 1),
                    "zero_load": both(0, 0),
                    "others": [{"skill": "deploy", "substitute": both(0, 0), "co_load": both(1, 1)}]},
    }
    assert {r["router"]: r["confusion"]["expected"] for r in json.loads(out)["routers"]} == {
        ref: [deploy, row] for ref, row in lints.items()}
