"""The run machinery shared by the commands that call models: sending a run's calls, and the
link check of a path."""
import errno
import itertools
import json
import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import pytest

from helpers import needs_fifo, needs_symlinks
from llm_server import Server
from skillchecker.llm.client import Client, Endpoint
from skillchecker.llm.run import (LOCK, Exchange, Model, RunError, RunFiles, accounting, inside,
                                  link_below, send)
from skillchecker.llm.transport import Attempts, BaseURL, Keyring
from skillchecker.llm.wire import Wire
from test_eval_trigger import chat


@dataclass(frozen=True)
class Probe:
    n: int
    ref: str = "local:m"

    @property
    def name(self) -> str:
        return f"{self.n}.json"

    def log_fields(self) -> dict:
        return {"n": self.n}


def test_a_prompt_that_raises_stops_the_run_like_a_failed_call(tmp_path):
    def prompt(call: Probe) -> tuple[str, str]:
        if call.n == 0:  # such as a prompt read from a file that is gone
            raise OSError(errno.ENOENT, "No such file or directory")
        return "system", f"user {call.n}"

    keyring = Keyring()
    (tmp_path / "run").mkdir()
    files = RunFiles(tmp_path / "run", keyring, None, None)
    files.create({})
    with Server(answer=lambda request: chat("ok")) as server:
        endpoint = Endpoint("local", Wire.OPENAI_CHAT, BaseURL.parse(server.url + "/v1"), None,
                            "max_tokens")
        client = Client(endpoint, "m", keyring, Attempts())
        errors = send([Probe(0), Probe(1)], {"local:m": client}, Exchange(prompt, str, "value"),
                      files, jobs=1)
    assert [(call.n, getattr(exc, "errno", None)) for call, exc in errors] == [(0, errno.ENOENT)]
    assert server.requests == []  # no call starts after the first error
    assert files.stored() == set()


def test_the_records_a_report_reads_hold_no_reply_text_or_model_string(tmp_path):
    files = RunFiles(tmp_path / "run", Keyring(), None, None)
    (tmp_path / "run").mkdir()
    files.create({})
    endpoint = Endpoint("local", Wire.OPENAI_CHAT, BaseURL.parse("http://127.0.0.1:9/v1"), None,
                        "max_tokens")
    usage = {"input_tokens": 1, "output_tokens": 2}
    for n, model in enumerate(["m", "x" * 4096, None]):
        files.store(Probe(n), {"outcome": "answer", "text": "x" * 4096, "value": "v",
                               "usage": usage, "model": model})
    files.store(Probe(3), {"outcome": "no answer: key", "reason": "reply holds a key"})
    got = files.records([Probe(n) for n in range(5)], "value", [Model("local:m", endpoint, "m")])
    assert "x" * 4096 not in json.dumps(got)
    assert got == {
        "0.json": {"outcome": "answer", "value": "v", "usage": usage, "model": "matched"},
        "1.json": {"outcome": "answer", "value": "v", "usage": usage, "model": "changed"},
        "2.json": {"outcome": "answer", "value": "v", "usage": usage, "model": "missing"},
        "3.json": {"outcome": "no answer: key", "value": None, "usage": None, "model": "missing"}}


def test_the_accounting_counts_each_models_own_calls(tmp_path):
    endpoint = Endpoint("local", Wire.OPENAI_CHAT, BaseURL.parse("http://127.0.0.1:9/v1"), None,
                        "max_tokens")
    models = [Model("local:a", endpoint, "a"), Model("local:b", endpoint, "b")]
    plan = [Probe(0, "local:a"), Probe(1, "local:a"), Probe(2, "local:b")]
    records = {"0.json": {"outcome": "answer", "usage": {"input_tokens": 10, "output_tokens": 2},
                          "model": "changed"},
               "2.json": {"outcome": "no answer: key", "usage": None, "model": "missing"}}
    rows = accounting(models, "judge", plan, records, [Probe(1, "local:a")],
                      RunFiles(tmp_path, Keyring(), None, None))
    assert [(r["judge"], r["planned"], r["stored"], r["unanswered"], r["prompt_tokens"],
             r["usage_unknown"], r["returned_model"]) for r in rows] == [
        ("local:a", 2, 1, 1, 10, 0, {"matched": 0, "changed": 1, "missing": 0}),
        ("local:b", 1, 1, 0, 0, 1, {"matched": 0, "changed": 0, "missing": 1})]


def test_a_run_held_by_another_invocation_is_reported_before_the_log_is_opened(tmp_path):
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / LOCK).touch()
    log = tmp_path / "absent" / "calls.jsonl"
    with pytest.raises(RunError, match="another invocation is using this run"):
        with RunFiles(tmp_path / "run", Keyring(), None, log).lock(fresh=False):
            pass


@needs_fifo
def test_a_fifo_log_is_not_opened_before_its_first_call(tmp_path):
    # An open and a close would end the stream for its reader; without one, the open waits.
    os.mkfifo(tmp_path / "log")
    taken = threading.Event()

    def take():
        with RunFiles(tmp_path / "run", Keyring(), None, tmp_path / "log").lock(fresh=True):
            taken.set()

    threading.Thread(target=take, daemon=True).start()
    assert taken.wait(10)


def _link_by_prefix(path: Path, root: str) -> str | None:
    """What link_below finds, by its definition: the real path of each component as written,
    each found on its own."""
    walked, below = Path(), False
    for part in (Path.cwd() / path).parts:
        walked /= part
        real = os.path.realpath(walked)
        below = below or real == root
        if os.path.islink(walked) if below else inside(real, root):
            return str(walked)
    return None


@needs_symlinks
def test_the_link_check_finds_what_the_real_path_of_each_component_shows(tmp_path):
    # A root with links in it, around it and to it; every path of up to four of these names
    # below tmp_path, '..' and names that do not exist included.
    for folder in ("ws/pr/a", "ws/other", "away/deep/er"):
        (tmp_path / folder).mkdir(parents=True)
    links = {"alias": "ws", "into": "ws/pr", "out": "away/deep", "ws/pr/ln": "../other",
             "ws/up": ".", "away/deep/back": "../../ws", "broken": "absent", "loop": "loop"}
    for link, target in links.items():
        # normpath: Windows follows a relative link only with its own separators.
        os.symlink(os.path.normpath(target), tmp_path / link,
                   target_is_directory=target not in ("absent", "loop"))
    root = os.path.realpath(tmp_path / "ws")
    names = ["ws", "pr", "a", "absent", "..", "alias", "into", "out", "deep", "back", "ln",
             "up", "broken", "loop"]
    checked, differ = 0, []
    for size in range(1, 5):
        for parts in itertools.product(names, repeat=size):
            path = Path(tmp_path, *parts)
            # As the commands call it: for a path that resolves inside the root. Python's
            # realpath can leave the rest of a path after a link loop as written, '..' folded.
            if inside(os.path.realpath(path), root):
                checked += 1
                if link_below(path, root) != _link_by_prefix(path, root):
                    differ.append(parts)
    assert differ == [] and checked > 1000, checked


@needs_symlinks
def test_the_link_check_finds_a_link_after_a_loop_and_a_parent(tmp_path):
    # Python 3.10's os.path.realpath leaves the rest of a path after a link loop as written,
    # so the per-component check missed the link `into`, which leads below the root.
    (tmp_path / "ws" / "dir").mkdir(parents=True)
    os.symlink("loop", tmp_path / "loop")
    os.symlink(tmp_path / "ws" / "dir", tmp_path / "into", target_is_directory=True)
    root = os.path.realpath(tmp_path / "ws")
    path = Path(tmp_path, "loop", "..", "into", "..", "ws")
    assert link_below(path, root) == str(Path(tmp_path, "loop", "..", "into"))


@needs_symlinks
@pytest.mark.skipif(os.name != "nt", reason="Windows trims a space from the end of a path")
def test_the_link_check_looks_below_a_name_windows_trims(tmp_path):
    # Windows trims a space from the end of the last name it looks up, not from a folder's
    # name before it: "sp " cannot be looked up, and the link below it can. \\?\ keeps it.
    (tmp_path / "ws" / "pr").mkdir(parents=True)
    for folder in (tmp_path / "sp ", tmp_path / "ws" / "sp "):
        os.mkdir("\\\\?\\" + str(folder))
        os.symlink(tmp_path / "ws" / "pr", "\\\\?\\" + str(folder / "ln"),
                   target_is_directory=True)
    root = os.path.realpath(tmp_path / "ws")
    for parts in [("sp ", "ln"), ("sp ", "ln", "a"), ("ws", "sp ", "ln"),
                  ("ws", "sp ", "ln", "a")]:
        path = Path(tmp_path, *parts)
        assert link_below(path, root) == _link_by_prefix(path, root) is not None, parts


@needs_symlinks
@pytest.mark.skipif(os.name != "nt", reason="the \\\\?\\ prefix is Windows'")
def test_the_link_check_through_an_alias_of_a_name_windows_trims(tmp_path):
    # os.path.realpath of "alias" is \\?\...\sp , which keeps the prefix for the trailing
    # space, and keeps it for a link resolved below it too, which the real path of a longer
    # path through "alias" would not.
    (tmp_path / "ws" / "pr" / "a").mkdir(parents=True)
    folder = "\\\\?\\" + str(tmp_path / "sp ")
    os.mkdir(folder)
    os.symlink(folder, tmp_path / "alias", target_is_directory=True)
    os.symlink(tmp_path / "ws" / "pr", folder + "\\ln", target_is_directory=True)
    root = os.path.realpath(tmp_path / "ws")
    for parts in [("alias", "ln"), ("alias", "ln", "a")]:
        path = Path(tmp_path, *parts)
        assert link_below(path, root) == str(tmp_path / "alias" / "ln"), parts
        assert _link_by_prefix(path, root) == str(tmp_path / "alias" / "ln"), parts


@needs_symlinks
@pytest.mark.skipif(os.name != "nt", reason="only Windows has a working folder per drive")
def test_the_link_check_of_a_path_relative_to_a_drive(tmp_path, monkeypatch):
    # "C:x" is x in the working folder of C:, when the working folder is on another drive.
    elsewhere = Path.cwd()
    if elsewhere.drive.lower() == tmp_path.drive.lower():
        pytest.skip("needs the working folder on another drive than the temporary folder")
    (tmp_path / "ws" / "pr" / "a").mkdir(parents=True)
    os.symlink(tmp_path / "ws", tmp_path / "alias", target_is_directory=True)
    os.symlink(tmp_path / "ws" / "pr", tmp_path / "into", target_is_directory=True)
    monkeypatch.chdir(tmp_path / "ws" / "pr")
    monkeypatch.chdir(elsewhere)
    root = os.path.realpath(tmp_path / "ws")
    drive = tmp_path.drive
    for rest in ["", "a", "..", "..\\..\\alias\\pr", "..\\..\\into", "a\\..\\..\\..\\into",
                 "..\\..\\ws\\pr\\a"]:
        path = Path(drive + rest)
        assert link_below(path, root) == _link_by_prefix(path, root), rest


TIMED_LINK_CHECK = """
import json, os, sys, tempfile, time
from pathlib import Path
from skillchecker.llm.run import link_below
# The step time.process_time() moves in: on Windows it is 15.6 ms.
steps = []
for _ in range(5):
    start = time.process_time()
    while (now := time.process_time()) == start:
        pass
    steps.append(now - start)
tick = max(steps)


def cpu_seconds(top, root, names, calls):
    # Out of the root through folders that do not exist, back to it, and down through more:
    # the walk to the root and the walk below it.
    path = Path(top, "absent", *["a"] * names, *[".."] * (names + 1), "root", *["a"] * names, "b")
    best = float("inf")
    for _ in range(3):
        runs, start = 0, time.process_time()
        while (seconds := time.process_time() - start) < 50 * tick or not runs:
            for _ in range(calls):
                if link_below(path, root) is not None:  # not an assert: python -O drops it
                    sys.exit("a link was found")
            runs += 1
        best = min(best, seconds / runs)
    return best
with tempfile.TemporaryDirectory() as tmp:
    top = os.path.realpath(tmp)
    root = os.path.join(top, "root")
    os.mkdir(root)
    ratio = cpu_seconds(top, root, 1000, 1) / cpu_seconds(top, root, 125, 8)
print(json.dumps([ratio, tick]))
"""


def test_the_link_check_takes_time_linear_in_the_names_of_the_path():
    # In CPU seconds in one process: the same work when the time grows with the number of
    # names. A subprocess with a timeout turns a check that would take minutes into a failure.
    proc = subprocess.run([sys.executable, "-c", TIMED_LINK_CHECK], capture_output=True,
                          text=True, timeout=600)
    assert proc.returncode == 0, proc.stderr
    ratio, tick = json.loads(proc.stdout)
    assert ratio < 2, (ratio, tick)
