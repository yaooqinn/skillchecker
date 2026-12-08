"""Run `skillchecker security --judge` on one split msb.py wrote, against the server llama.py
started, checking the server's identity before the run, before each resume and after the calls.

    python bench/judge/measure.py --server SERVER.json --manifest TMP/validation.manifest.json \\
        --out RUNS/validation [--max-output-tokens 512]

OUT holds `judge`, the run directory of skillchecker, and `checks.jsonl`, one line per identity
check: the event (start, resume or after), the SHA-256 of the measurement manifest, the
identity, and for `after` the exit code, the seconds the invocation took, the SHA-256 of the
report it left, and the path of the first call not stored. The same command continues a stopped
run: skillchecker then sends only the calls not yet stored. A check before the calls that fails
writes no line; one after them writes its error, and the run cannot continue.

Refused before any call: a test split whose freeze is not this checkout's (checked before the
split is read), another judge, rubric, output cap or identity than the frozen ones, a server
whose context cannot hold the largest eligible prompt and the output cap, a `judge` directory
in OUT without the start check of this run, a run whose last check failed, and a call that
failed in each of the last two invocations. A call the server cannot answer, such as a reply
that is not a completion, stops each invocation at that call: it is a run error, not an
`unknown`, and needs a person to look at it.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import llama
import msb
from skillchecker.llm import judge
from skillchecker.llm.judge import rubric_sha256
from skillchecker.llm.run import Model, endpoints, read_models

JUDGE = f"llamacpp:{llama.ALIAS}"
MAX_OUTPUT_TOKENS = 512
# One call at a time: the server has one slot. A long text takes minutes to read on CPU.
OPTIONS = ["--jobs", "1", "--timeout", "900", "--call-deadline", "1800"]


class MeasureError(Exception):
    """The run cannot start or continue as asked."""


def _endpoint(url: str) -> str:
    return f"llamacpp=openai-chat,{url}/v1,cap=max_tokens"


def _model(url: str) -> Model:
    [model] = read_models([JUDGE], endpoints([_endpoint(url)]), "judge")
    return model


def context_needed(max_output_tokens: int) -> int:
    """The tokens the largest eligible call can take: at most one per byte of the prompt (see
    llama.CTX_SIZE), and the output cap."""
    system, user = judge.prompt(judge.Call(_model(f"http://{llama.HOST}"), "", ""))
    return (judge.MAX_BYTES + len(system.encode("utf-8")) + len(user.encode("utf-8"))
            + llama.TEMPLATE_TOKENS + max_output_tokens)


def _append(path: Path, line: dict) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**line, "time": datetime.now(timezone.utc).isoformat()}) + "\n")


def _next_call(tree: Path, tmp: Path, run: Path, model: Model) -> str | None:
    """The path of the first planned call not stored: with one job, the call an invocation
    stopped at."""
    skills = judge._discover(tree, os.path.realpath(tmp))
    calls = run / "calls"
    stored = {p.name for p in calls.iterdir()} if calls.is_dir() else set()
    first = next((c for c in judge._plan(model, skills) if c.name not in stored), None)
    return None if first is None else next(s.path for s in skills if s.sha256 == first.skill)


def _history(checks: Path, out: Path, digest: str, identity: dict) -> list[dict]:
    """The checks of the run in OUT, when it may start or continue under this identity."""
    if not checks.exists():
        if os.path.lexists(out / "judge"):
            raise MeasureError(f"{out / 'judge'} exists, but {checks} holds no start check: "
                               "its calls were not made under this run's identity checks; use "
                               "an empty --out")
        return []
    history = [json.loads(line) for line in checks.read_text(encoding="utf-8").splitlines()]
    first, last = history[0], history[-1]
    if first["event"] != "start" or first["manifest_sha256"] != digest:
        raise MeasureError(f"{checks} does not start with a check of this manifest")
    if first["identity"] != identity:
        raise MeasureError(f"the server's identity differs from the first check in {checks}")
    if last["event"] != "after" or last.get("identity") is None:
        raise MeasureError(f"{checks}: no passing check after the last invocation's calls, so "
                           "they cannot be bound to an identity; start a new run in an empty "
                           "--out")
    afters = [c for c in history if c["event"] == "after"][-2:]
    stuck = [c.get("next_call") for c in afters if c["exit"] != 0]
    if len(stuck) == 2 and stuck[0] is not None and stuck[0] == stuck[1]:
        raise MeasureError(f"the call for {stuck[0]} failed in each of the last two "
                           "invocations; a call the server cannot answer is a run error, not "
                           "an unknown (see the error skillchecker printed)")
    return history


def command(url: str, tmp: Path, judge_dir: Path, tree: Path, max_output_tokens: int,
            resume: bool) -> list[str]:
    """The skillchecker invocation of one run: TREE judged under the trusted root TMP into
    JUDGE_DIR."""
    return [sys.executable, "-m", "skillchecker", "security",
            "--endpoint", _endpoint(url), "--judge", JUDGE,
            "--trusted-root", str(tmp), "--out", str(judge_dir), *OPTIONS,
            "--max-output-tokens", str(max_output_tokens), "--format", "json",
            *(["--resume"] if resume else []), str(tree)]


def run(server: Path, manifest_path: Path, out: Path,
        max_output_tokens: int = MAX_OUTPUT_TOKENS) -> int:
    """One invocation of skillchecker between two identity checks; its exit code."""
    tmp = manifest_path.parent
    if msb.inside(out, msb.CHECKOUT) or msb.inside(out, tmp):
        raise MeasureError(f"--out {out} must be outside this repository and outside {tmp}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    frozen = msb.frozen_of(manifest)
    if frozen is not None:
        mine = {"judge": JUDGE, "rubric_sha256": rubric_sha256(),
                "max_output_tokens": max_output_tokens}
        differ = sorted(k for k, v in mine.items() if frozen[k] != v)
        if differ:
            raise MeasureError(f"{', '.join(differ)} differ from the frozen configuration")
    tree = tmp / manifest["directory"]
    msb.verify_tree(tree, manifest)
    identity = llama.check(server)
    if frozen is not None and identity != frozen["identity"]:
        raise MeasureError("the server's identity differs from the frozen identity")
    settings = identity["settings"]
    context, need = int(settings[settings.index("--ctx-size") + 1]), context_needed(
        max_output_tokens)
    if context < need:
        raise MeasureError(f"the server's context is {context} tokens; the largest eligible "
                           f"prompt and {max_output_tokens} output tokens need {need}")
    checks = out / "checks.jsonl"
    digest = msb.sha256_file(manifest_path)
    history = _history(checks, out, digest, identity)

    out.mkdir(parents=True, exist_ok=True)
    _append(checks, {"event": "resume" if history else "start", "manifest_sha256": digest,
                     "identity": identity})
    url = json.loads(server.read_text(encoding="utf-8"))["url"]
    argv = command(url, tmp, out / "judge", tree, max_output_tokens,
                   resume=(out / "judge" / "manifest.json").exists())
    started, done = time.monotonic(), None
    try:
        # The report is in OUT/judge/security-judge.json; stderr shows the plan and errors.
        done = subprocess.run(argv, stdout=subprocess.DEVNULL)
    finally:
        report = out / "judge" / "security-judge.json"
        after = {"event": "after", "manifest_sha256": digest, "identity": None,
                 "exit": None if done is None else done.returncode,
                 "seconds": round(time.monotonic() - started, 3),
                 "report_sha256": msb.sha256_file(report) if report.is_file() else None,
                 "next_call": _next_call(tree, tmp, out / "judge", _model(url))}
        try:
            after["identity"] = llama.check(server)
        except llama.LlamaError as exc:
            _append(checks, {**after, "error": str(exc)})
            raise
        _append(checks, after)
    return done.returncode


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="measure.py", description="Run skillchecker security --judge on one written split, "
                                       "checking the server's identity around each invocation.")
    parser.add_argument("--server", type=Path, required=True, help="the record llama.py wrote")
    parser.add_argument("--manifest", type=Path, required=True,
                        help="the measurement manifest msb.py wrote")
    parser.add_argument("--out", type=Path, required=True,
                        help="the measurement run directory, outside this repository")
    parser.add_argument("--max-output-tokens", type=int, default=MAX_OUTPUT_TOKENS)
    args = parser.parse_args(argv)
    try:
        code = run(args.server, args.manifest, args.out, args.max_output_tokens)
    except (MeasureError, msb.MSBError, llama.LlamaError) as exc:
        print(f"measure.py: {exc}", file=sys.stderr)
        return 2
    if code != 0:
        last = json.loads((args.out / "checks.jsonl").read_text(encoding="utf-8")
                          .splitlines()[-1])
        call = f"; the call for {last['next_call']} is not stored" if last["next_call"] else ""
        print(f"measure.py: skillchecker exited {code}{call}; run the same command to continue",
              file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
