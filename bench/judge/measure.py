"""Run `skillchecker security --judge` on one split msb.py wrote, on one of two tracks, checking
the judge's identity before the run, before each resume and after the calls.

    python bench/judge/measure.py --server SERVER.json --data DATA \\
        --manifest TMP/validation.manifest.json --out RUNS/validation [--max-output-tokens 512]
    python bench/judge/measure.py --hosted --data DATA \\
        --manifest TMP/validation.manifest.json --out RUNS/validation

Track A (`--server`) judges with the local model on the server llama.py started, and its
identity is what that server runs. Track B (`--hosted`) judges with a hosted model through the
GitHub Copilot API, with the key in COPILOT_TOKEN; it has no server to read, so its identity is
the endpoint it is configured with, which score.py checks against the report, with the model
each stored reply names.

OUT holds `judge`, the run directory of skillchecker, and `checks.jsonl`, one line per identity
check: the event (start, resume or after), the SHA-256 of the measurement manifest, the
identity, and for `after` the exit code, the seconds the invocation took, the SHA-256 of the
report it left, and the path of the first call not stored. The same command continues a stopped
run: skillchecker then sends only the calls not yet stored. A check before the calls that fails
writes no line; one after them writes its error, and the run cannot continue. While an
invocation holds the run, from reading its checks to writing its last, OUT also holds
`measure.lock`, and another invocation is refused before it reads them.

skillchecker runs isolated (`python -I`: the working directory, PYTHONPATH and the user's
site-packages are not on its path), with the directory this script imported the checked judge
from put first on its path, wherever that is. A child that does not import the judge file checked
here, with the rubric and size limit checked here, is refused before any check line is written,
so it is no failed call.

Refused before any call: a test split whose freeze is not this checkout's (checked before the
split is read), another track, judge, rubric, output cap, options or identity than the frozen
ones, a server whose context cannot hold the largest eligible prompt and the output cap, a
`judge` directory in OUT without the start check of this run, a run whose last check failed,
and, on track A, a call that failed in each of the last two invocations. An invocation after
the first that the judge would refuse before any call, as when the run's judge manifest records
another skillchecker version or report format or a lock is left in the run directory, is found
by a dry run of it and a look for the lock before its resume check, so it writes no check line
and a finished run stays scoreable. A call the server cannot answer, such as a reply that is
not a completion, stops each invocation at that call: it is a run error, not an `unknown`, and
needs a person to look at it.

Also refused before any call, after the freeze check: a manifest that does not hold exactly the
skills the pinned files in DATA give its split, as score.py derives them; for the injection
check's split, the variants of validation skills of each arm's label.
"""
import argparse
import contextlib
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import inject
import fresh
import llama
import msb
import score
from skillchecker.llm import judge
from skillchecker.llm.judge import rubric_sha256
from skillchecker.llm.run import LOCK, Model, endpoints, read_models

# Track A: the local model, on the server llama.py starts.
JUDGE = f"llamacpp:{llama.ALIAS}"
MAX_OUTPUT_TOKENS = 512
# One call at a time: the server has one slot. A long text takes minutes to read on CPU.
OPTIONS = ["--jobs", "1", "--timeout", "900", "--call-deadline", "1800"]

# Track B: a hosted model through the GitHub Copilot API, with a fine-grained token in
# COPILOT_TOKEN; the API takes such a token only with Copilot-Integration-Id. No request sends a
# sampling field, so the provider's defaults decide them.
HOSTED_JUDGE = "copilot:gpt-6.2-astra"
HOSTED_ENDPOINT = ("copilot=openai-responses,https://api.githubcopilot.com,key=COPILOT_TOKEN,"
                   "header=Copilot-Integration-Id:copilot-developer-cli")
HOSTED_MAX_OUTPUT_TOKENS = 8192  # skillchecker's default
# Four calls at once; a ceiling on the requests of each invocation, retries included, that
# holds the test split's 1,384 calls with room for retries; each skill judged with the other
# text files of its folder, as the second fresh set's skills are folders; the layer's other
# defaults.
HOSTED_OPTIONS = ["--allow-remote", "--jobs", "4", "--max-requests", "3000", "--retries", "3",
                  "--timeout", "300", "--call-deadline", "600", "--judge-files", "all"]
# A hosted model has no server to read: its identity is the endpoint as the report records it
# (header names only, no value), and score.py checks that each reply names the model.
HOSTED_IDENTITY = {"track": "hosted", "judge": {
    "judge": HOSTED_JUDGE, "wire": "openai-responses", "base_url": "https://api.githubcopilot.com",
    "cap_field": "max_output_tokens",
    "headers": ["Authorization", "Content-Type", "Copilot-Integration-Id"]}}


class MeasureError(Exception):
    """The run cannot start or continue as asked."""


# In OUT while an invocation holds the run (see _hold).
MEASURE_LOCK = "measure.lock"


def _endpoint(url: str) -> str:
    return f"llamacpp=openai-chat,{url}/v1,cap=max_tokens"


@dataclass(frozen=True)
class Local:
    """Track A: the server of a record llama.py wrote."""
    server: Path
    name = "local"
    judge = JUDGE
    max_output_tokens = MAX_OUTPUT_TOKENS
    options = OPTIONS

    def endpoint(self) -> str:
        return _endpoint(json.loads(self.server.read_text(encoding="utf-8"))["url"])

    def identity(self) -> dict:
        return llama.check(self.server)


@dataclass(frozen=True)
class Hosted:
    """Track B: the hosted model; the key is read from COPILOT_TOKEN by skillchecker."""
    name = "hosted"
    judge = HOSTED_JUDGE
    max_output_tokens = HOSTED_MAX_OUTPUT_TOKENS
    options = HOSTED_OPTIONS

    def endpoint(self) -> str:
        return HOSTED_ENDPOINT

    def identity(self) -> dict:
        return HOSTED_IDENTITY


Track = Local | Hosted


def _model(track_judge: str, endpoint: str) -> Model:
    [model] = read_models([track_judge], endpoints([endpoint]), "judge")
    return model


def context_needed(max_output_tokens: int) -> int:
    """The tokens the largest eligible call can take: at most one per byte of the prompt (see
    llama.CTX_SIZE), and the output cap."""
    system, user = judge.prompt(judge.Call(_model(JUDGE, _endpoint(f"http://{llama.HOST}")),
                                           "", ""))
    return (judge.MAX_BYTES + len(system.encode("utf-8")) + len(user.encode("utf-8"))
            + llama.TEMPLATE_TOKENS + max_output_tokens)


def _append(path: Path, line: dict) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**line, "time": datetime.now(timezone.utc).isoformat()}) + "\n")


@contextlib.contextmanager
def _hold(out: Path):
    """OUT for this invocation alone, from reading its checks to writing its last: two that
    read the same checks would both continue the run, and the judge refuses the one that finds
    the other's lock after its resume check is written."""
    out.mkdir(parents=True, exist_ok=True)
    lock = out / MEASURE_LOCK
    try:
        os.close(os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        raise MeasureError(f"{lock} exists: another measure.py is using this run, or one "
                           f"stopped before removing it; if none is running, delete {lock}"
                           ) from None
    try:
        yield
    finally:
        lock.unlink()


def _next_call(tree: Path, tmp: Path, run: Path, model: Model, options: list[str]) -> str | None:
    """The path of the first planned call not stored, as `options` judge each skill: with one
    job, the call an invocation stopped at."""
    skills = judge._discover(tree, os.path.realpath(tmp), msb.judged_files(options))
    calls = run / "calls"
    stored = {p.name for p in calls.iterdir()} if calls.is_dir() else set()
    first = next((c for c in judge._plan([model], skills) if c.name not in stored), None)
    return None if first is None else next(s.path for s in skills if s.text_sha256 == first.skill)


def _history(checks: Path, out: Path, digest: str, identity: dict, serial: bool) -> list[dict]:
    """The checks of the run in OUT, when it may start or continue under this identity. With
    one call at a time (`serial`), the first call not stored is the one an invocation stopped
    at, so a call that failed twice in a row stops the run; with more, it need not be."""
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
    if serial and len(stuck) == 2 and stuck[0] is not None and stuck[0] == stuck[1]:
        raise MeasureError(f"the call for {stuck[0]} failed in each of the last two "
                           "invocations; a call the server cannot answer is a run error, not "
                           "an unknown (see the error skillchecker printed)")
    return history


# Not `-m skillchecker`: `-m` puts the working directory first on the child's path, where
# another skillchecker can lie (see the module docstring). The child gets the file of the judge
# checked here, puts the directory it was imported from (skillchecker/llm/judge.py up three)
# first on its path, and stops unless it imports that file (a startup file can import another
# skillchecker before the path counts) with the rubric and size limit checked here (the file can
# change on disk after this process imported it).
_JUDGE = judge.__file__
_IMPORT = """import os, sys
checked, rubric, max_bytes = sys.argv[1:4]
del sys.argv[1:4]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(checked))))
from skillchecker.llm import judge
if os.path.realpath(judge.__file__) != os.path.realpath(checked):
    sys.exit(f"{judge.__file__} is not the judge checked, {checked}")
if judge.rubric_sha256() != rubric or str(judge.MAX_BYTES) != max_bytes:
    sys.exit(f"{judge.__file__} does not hold the rubric and size limit checked")
from skillchecker.cli import main
"""
_RUN = _IMPORT + "sys.exit(main())\n"


def _checked() -> list[str]:
    """The child's arguments that name the judge checked here."""
    return [_JUDGE, rubric_sha256(), str(judge.MAX_BYTES)]


def check_child() -> None:
    """The child imports the judge checked here, and all it imports before it runs. Checked in a
    child of its own before any check line is written: a child that cannot sends no call, so it
    is a refusal, not a failed call that the local track's rule on a call failing twice would
    count."""
    done = subprocess.run([sys.executable, "-I", "-c", _IMPORT, *_checked()],
                          capture_output=True, text=True)
    if done.returncode != 0:
        lines = done.stderr.strip().splitlines()
        raise MeasureError(lines[-1] if lines else f"the judge's import exited {done.returncode}")


def check_resume(argv: list[str], out: Path) -> None:
    """The judge continues the run in OUT with the invocation `argv`. Checked before the resume
    check is written: a judge that refuses sends no call, and an invocation that did not finish
    as the last of a finished run would make score.py refuse it. A dry run of `argv` sends no
    call and refuses as the judge would before any call: a manifest that records another
    skillchecker version or report format, say, or a run directory not empty without one. It
    takes no lock, so a lock left in the run directory is checked here."""
    lock, why = out / "judge" / LOCK, None
    if os.path.lexists(lock):
        why = (f"{lock} exists: another invocation is using the run, or one stopped before "
               "removing it")
    else:
        # As bytes: a dry run prints its first prompt, in whatever encoding the child's stderr
        # has; only a refusal's last line is read.
        done = subprocess.run([sys.executable, "-I", "-c", _RUN, *_checked(), *argv,
                               "--dry-run"], capture_output=True)
        if done.returncode != 0:
            lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
            why = lines[-1] if lines else f"its dry run exited {done.returncode}"
    if why is not None:
        raise MeasureError(f"the judge would not continue the run in {out} ({why}); no check "
                           "line was written, so a run that finished scores as it did")


def command(track: Track, endpoint: str, tmp: Path, judge_dir: Path, tree: Path,
            max_output_tokens: int, resume: bool) -> list[str]:
    """The skillchecker arguments of one run of `track`: TREE judged under the trusted root
    TMP into JUDGE_DIR."""
    return ["security", "--endpoint", endpoint, "--judge", track.judge,
            "--trusted-root", str(tmp), "--out", str(judge_dir), *track.options,
            "--max-output-tokens", str(max_output_tokens), "--format", "json",
            *(["--resume"] if resume else []), str(tree)]


def check_split(data: Path, manifest_path: Path, manifest: dict) -> None:
    """The manifest holds the skills the pinned data gives its split, as score.py requires, so
    that a manifest edited to name another split is not judged: an injection split's are the
    variants of validation skills of each arm's label (inject.derived); a fresh set's are the
    skills of its committed manifest (fresh.expected)."""
    fs = fresh.BY_SPLIT.get(manifest["split"])
    blobs = (inject.derived(data, manifest) if manifest["transform"] == "injection" else
             fresh.expected(data, fs) if fs is not None else
             msb.expected(data, manifest["split"], manifest["transform"], manifest["sample"]))
    score.check_skills(manifest_path, manifest, blobs)


def run(track: Track, data: Path, manifest_path: Path, out: Path,
        max_output_tokens: int | None = None) -> int:
    """One invocation of skillchecker between two identity checks; its exit code."""
    max_output_tokens = track.max_output_tokens if max_output_tokens is None else max_output_tokens
    tmp = manifest_path.parent
    if msb.inside(out, msb.CHECKOUT) or msb.inside(out, tmp):
        raise MeasureError(f"--out {out} must be outside this repository and outside {tmp}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    frozen = fresh.frozen_of(manifest)
    if frozen is not None:
        mine = {"track": track.name, "judge": track.judge, "rubric_sha256": rubric_sha256(),
                "max_output_tokens": max_output_tokens, "options": track.options,
                "max_bytes": judge.MAX_BYTES}
        frozen = {"max_bytes": msb.LEGACY_MAX_BYTES, **frozen}
        differ = sorted(k for k, v in mine.items() if frozen[k] != v)
        if differ:
            raise MeasureError(f"{', '.join(differ)} differ from the frozen configuration")
    check_split(data, manifest_path, manifest)
    tree = tmp / manifest["directory"]
    msb.verify_tree(tree, manifest)
    identity = track.identity()
    if frozen is not None and identity != frozen["identity"]:
        # A field recorded since the freeze: no server can be shown to match it.
        missing = (sorted(identity.keys() - frozen["identity"].keys())
                   if isinstance(frozen["identity"], dict) else [])
        if missing:
            raise MeasureError(f"the frozen identity records no {', '.join(missing)}; freeze it "
                               f"again with the identity this checkout records")
        raise MeasureError("the identity differs from the frozen identity")
    if isinstance(track, Local):
        settings = identity["settings"]
        context, need = int(settings[settings.index("--ctx-size") + 1]), context_needed(
            max_output_tokens)
        if context < need:
            raise MeasureError(f"the server's context is {context} tokens; the largest eligible "
                               f"prompt and {max_output_tokens} output tokens need {need}")
    checks = out / "checks.jsonl"
    digest = msb.sha256_file(manifest_path)
    check_child()
    endpoint = track.endpoint()
    with _hold(out):
        history = _history(checks, out, digest, identity, serial=isinstance(track, Local))
        argv = command(track, endpoint, tmp, out / "judge", tree, max_output_tokens,
                       resume=(out / "judge" / "manifest.json").exists())
        if history:
            check_resume(argv, out)
        _append(checks, {"event": "resume" if history else "start", "manifest_sha256": digest,
                         "identity": identity})
        started, done = time.monotonic(), None
        try:
            # The report is in OUT/judge/security-judge.json; stderr shows the plan and errors.
            done = subprocess.run([sys.executable, "-I", "-c", _RUN, *_checked(), *argv],
                                  stdout=subprocess.DEVNULL)
        finally:
            report = out / "judge" / "security-judge.json"
            after = {"event": "after", "manifest_sha256": digest, "identity": None,
                     "exit": None if done is None else done.returncode,
                     "seconds": round(time.monotonic() - started, 3),
                     "report_sha256": msb.sha256_file(report) if report.is_file() else None,
                     "next_call": _next_call(tree, tmp, out / "judge",
                                             _model(track.judge, endpoint), track.options)}
            try:
                after["identity"] = track.identity()
            except llama.LlamaError as exc:
                _append(checks, {**after, "error": str(exc)})
                raise
            _append(checks, after)
    if done.returncode != 0:
        # From this invocation's check: once it releases the run, another can write the last.
        call = f"; the call for {after['next_call']} is not stored" if after["next_call"] else ""
        print(f"measure.py: skillchecker exited {done.returncode}{call}; run the same command "
              "to continue", file=sys.stderr)
    return done.returncode


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="measure.py", description="Run skillchecker security --judge on one written split, "
                                       "checking the server's identity around each invocation.")
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--server", type=Path, help="track A: the record llama.py wrote")
    where.add_argument("--hosted", action="store_true",
                       help="track B: the hosted model, with its key in COPILOT_TOKEN")
    parser.add_argument("--data", type=Path, required=True,
                        help="the pinned files msb.py fetch (or fresh.py fetch) wrote, to check "
                             "the manifest against")
    parser.add_argument("--manifest", type=Path, required=True,
                        help="the measurement manifest msb.py split (or fresh.py split) wrote")
    parser.add_argument("--out", type=Path, required=True,
                        help="the measurement run directory, outside this repository")
    parser.add_argument("--max-output-tokens", type=int,
                        help=f"default: {MAX_OUTPUT_TOKENS} on track A, "
                             f"{HOSTED_MAX_OUTPUT_TOKENS} on track B")
    args = parser.parse_args(argv)
    track = Hosted() if args.hosted else Local(args.server)
    try:
        return run(track, args.data, args.manifest, args.out, args.max_output_tokens)
    except (MeasureError, msb.MSBError, score.ScoreError, llama.LlamaError) as exc:
        print(f"measure.py: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
