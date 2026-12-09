"""`eval trigger`'s files and output, byte for byte, against those skillchecker 0.6.0 wrote,
except the accounting, which counts how each returned model compares with the configured one
where 0.6.0 listed the model names, and the per-pair confusion table, which each router's
result and the text report gained after it.

Each test runs the command end to end, against the stand-in scanner and a local model server,
and compares every file in the run directory, the --log file, stdout, stderr and the exit code
with a file in tests/fixtures/eval-trigger-golden/. Three values change from run to run, so the
fixtures hold a placeholder for each: the server's URL (its port), the stand-in Hermes commit
and the skillchecker version. A test puts this run's values in, then compares bytes.

stopped.json holds a run directory and a --log file that 0.6.0 wrote: resuming them checks that
the stored calls, the attempt log and the manifest that 0.6.0 left are read, and the log is
appended to. Its manifest names 0.6.0, and a manifest that names another version is refused, so
that test runs as 0.6.0. Write the fixtures again only for an intended change of what eval
trigger writes:

    SKILLCHECKER_WRITE_GOLDEN=1 python -m pytest tests/test_eval_trigger_golden.py
"""
import json
import os
from collections import Counter
from importlib.metadata import version
from pathlib import Path

from llm_server import Reply
from skillchecker.llm import hermes_source, trigger
from test_eval_trigger import KEY, chat, router, run, world  # noqa: F401 (world is a fixture)
from test_hermes_index import needs_git

pytestmark = needs_git

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "eval-trigger-golden"
WRITE = os.environ.get("SKILLCHECKER_WRITE_GOLDEN") == "1"
LEGACY = "0.6.0"  # the version that wrote stopped.json


def _usage(body: dict, usage: bool = True) -> dict:
    return {**body, "model": "m-1", **({"usage": {"prompt_tokens": 10, "completion_tokens": 2}}
                                       if usage else {})}


def _choice(message: dict, finish: str, usage: bool = True) -> Reply:
    return Reply(body=_usage({"choices": [{"index": 0, "message": {"role": "assistant", **message},
                                           "finish_reason": finish}]}, usage))


def varied():
    """A router that gives every stored outcome: answers that win, lose and load an unexpected
    skill, a fenced answer, a parse failure, a truncated reply, a refusal, a reply that holds
    the key, a reply without usage and one from another model. It decides by the arm, the user
    text and how often it has seen the two, so a run with --jobs 1 gets the same replies."""
    seen: Counter = Counter()

    def decide(arm: str, user: str):
        k = seen[arm, user]
        seen[arm, user] += 1
        cand = arm == "candidate"
        if (user, cand, k) == ("Deploy build 1", False, 1):
            return "not json"
        if (user, cand, k) == ("Deploy build 2", True, 0):
            return _choice({"content": '{"skills": ["dep'}, "length")
        if (user, cand, k) == ("Deploy build 3", False, 2):
            return _choice({"content": None, "refusal": "I cannot help with that."}, "stop")
        if (user, cand, k) == ("Deploy build 4", True, 1):
            return json.dumps({"skills": [KEY]})
        if (user, cand, k) == ("Deploy build 4", False, 0):
            return _choice({"content": '```json\n{"skills": ["deploy"]}\n```'}, "stop")
        if (user, cand, k) == ("Deploy build 0", True, 2):
            return _choice({"content": '{"skills": ["deploy"]}'}, "stop", usage=False)
        if user.startswith("What"):
            return chat(json.dumps({"skills": ["deploy", "sql-lint"] if cand and k == 2 else []}),
                        model="m-2" if k == 1 else "m-1")
        return ["deploy"] if cand and user != "Deploy build 2" else []
    return decide


def stop_at_build_3(decide):
    """`decide`, until the first call for "Deploy build 3", which gets a protocol error."""
    def stopped(arm: str, user: str):
        if user == "Deploy build 3":
            return Reply(body=b"OK\r\n", headers={"Content-Type": "text/plain"})
        return decide(arm, user)
    return stopped


ARGS = ("--repeats", "3", "--max-no-answer", "0.5")


def outputs(world, log: Path, code: int, out: str, err: str) -> dict[str, str]:
    """Everything the command wrote, by name, as text decoded from its bytes."""
    files = {f"run/{p.relative_to(world.out).as_posix()}": p.read_bytes().decode("utf-8")
             for p in sorted(world.out.rglob("*")) if p.is_file()}
    return {**files, "log": log.read_bytes().decode("utf-8"), "stdout": out, "stderr": err,
            "exit code": str(code)}


def placeholders(url: str, release: str | None) -> dict[str, str]:
    """Each placeholder and this run's value; the version is `release`, or else the one
    installed."""
    return {"@URL@": url, "@HERMES_COMMIT@": hermes_source.HERMES_COMMIT,
            '"skillchecker": "@VERSION@"':
                f'"skillchecker": "{release or version("skillchecker")}"'}


def golden(name: str, url: str, release: str | None = None) -> dict[str, str]:
    data = json.loads((GOLDEN / f"{name}.json").read_text(encoding="utf-8"))
    for mark, value in placeholders(url, release).items():
        data = {path: text.replace(mark, value) for path, text in data.items()}
    return data


def check(name: str, url: str, got: dict[str, str], release: str | None = None) -> None:
    """`got` equals the golden file `name`, file by file and byte for byte; or, when writing,
    becomes it."""
    if WRITE:
        marked = got
        for mark, value in placeholders(url, release).items():
            assert all(mark not in text for text in got.values()), mark
            marked = {path: text.replace(value, mark) for path, text in marked.items()}
        GOLDEN.mkdir(parents=True, exist_ok=True)
        (GOLDEN / f"{name}.json").write_text(json.dumps(marked, indent=1, sort_keys=True) + "\n",
                                             encoding="utf-8", newline="\n")
    want = golden(name, url, release)
    assert sorted(got) == sorted(want)
    for path in want:
        assert got[path].encode("utf-8") == want[path].encode("utf-8"), path


def test_a_full_run_writes_what_0_6_0_wrote(world, capsys, tmp_path):
    log = tmp_path / "calls.log"
    with router(varied()) as server:
        code, out, err = run(capsys, world.argv(server.url, *ARGS, "--log", str(log)))
    assert len(server.requests) == 36  # 6 requests x 2 arms x 3 repeats
    check("fresh", server.url, outputs(world, log, code, out, err))


def test_a_stopped_run_writes_what_0_6_0_wrote(world, capsys, tmp_path):
    log = tmp_path / "calls.log"
    with router(stop_at_build_3(varied())) as server:
        code, out, err = run(capsys, world.argv(server.url, *ARGS, "--log", str(log)))
    assert code == 2 and len(server.requests) == 19  # 18 stored, then the error
    check("stopped", server.url, outputs(world, log, code, out, err))


def seed(world, log: Path, stopped: dict[str, str]) -> None:
    """The run directory and the --log file of the stopped run, as `stopped` holds them."""
    for path, text in stopped.items():
        if path.startswith("run/"):
            (world.out / path[4:]).parent.mkdir(parents=True, exist_ok=True)
            (world.out / path[4:]).write_bytes(text.encode("utf-8"))
    log.write_bytes(stopped["log"].encode("utf-8"))


def test_a_run_directory_0_6_0_wrote_resumes_to_the_same_result(world, capsys, tmp_path,
                                                                  monkeypatch):
    monkeypatch.setattr(trigger, "version", lambda name: LEGACY)
    log = tmp_path / "calls.log"
    with router(varied()) as server:
        stopped = golden("stopped", server.url, LEGACY)
        seed(world, log, stopped)
        code, out, err = run(capsys, world.argv(server.url, *ARGS, "--log", str(log), "--resume",
                                                "--format", "json"))
    assert len(server.requests) == 18  # only the calls the stopped run did not store
    got = outputs(world, log, code, out, err)
    # The stopped run's 19 lines stay as they were, and the 18 lines of this run follow.
    assert stopped["log"].count("\n") == 19 and got["log"].startswith(stopped["log"])
    got["log"] = got["log"][len(stopped["log"]):]
    check("resumed", server.url, got, LEGACY)


def test_a_later_version_does_not_resume_a_run_directory_0_6_0_wrote(world, capsys, tmp_path,
                                                                     monkeypatch):
    monkeypatch.setattr(trigger, "version", lambda name: "0.7.0")
    log = tmp_path / "calls.log"
    with router(varied()) as server:
        stopped = golden("stopped", server.url, LEGACY)
        seed(world, log, stopped)
        code, _, err = run(capsys, world.argv(server.url, *ARGS, "--log", str(log), "--resume"))
    assert code == 2
    assert "--resume: the manifest in" in err and "does not match this run's inputs" in err
    assert server.requests == []
    assert log.read_bytes().decode("utf-8") == stopped["log"]
