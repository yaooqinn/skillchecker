"""Run `skillchecker security --judge` on one split msb.py wrote, against the server llama.py
started, checking the server's identity before the run, before each resume and after the calls.

    python bench/judge/measure.py --server SERVER.json --manifest TMP/validation.manifest.json \\
        --out RUNS/validation [--max-output-tokens 512]

OUT holds `judge`, the run directory of skillchecker, and `checks.jsonl`, one line per identity
check: the event (start, resume or after), the SHA-256 of the measurement manifest, the
identity, and for `after` the exit code and the seconds the invocation took. The same command
continues a stopped run: skillchecker then sends only the calls not yet stored. A check that
fails writes no line, so score.py refuses the run.

Before each invocation, the split is checked file by file against its manifest. A test split
(written with --frozen) runs only with the frozen judge, rubric, output cap and identity.
"""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import llama
import msb
from skillchecker.llm.judge import rubric_sha256

JUDGE = f"llamacpp:{llama.ALIAS}"
MAX_OUTPUT_TOKENS = 512
# One call at a time: the server has one slot. A long text takes minutes to read on CPU.
OPTIONS = ["--jobs", "1", "--timeout", "900", "--call-deadline", "1800"]


class MeasureError(Exception):
    """The run cannot start or continue as asked."""


def _append(path: Path, line: dict) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**line, "time": datetime.now(timezone.utc).isoformat()}) + "\n")


def run(server: Path, manifest_path: Path, out: Path,
        max_output_tokens: int = MAX_OUTPUT_TOKENS) -> int:
    """One invocation of skillchecker between two identity checks; its exit code."""
    tmp = manifest_path.parent
    if msb.inside(out, msb.CHECKOUT) or msb.inside(out, tmp):
        raise MeasureError(f"--out {out} must be outside this repository and outside {tmp}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tree = tmp / manifest["directory"]
    msb.verify_tree(tree, manifest)
    frozen = manifest["frozen"]
    if frozen is not None:
        mine = {"judge": JUDGE, "rubric_sha256": rubric_sha256(),
                "max_output_tokens": max_output_tokens}
        differ = sorted(k for k, v in mine.items() if frozen[k] != v)
        if differ:
            raise MeasureError(f"{', '.join(differ)} differ from the frozen configuration")
    identity = llama.check(server)
    if frozen is not None and identity != frozen["identity"]:
        raise MeasureError("the server's identity differs from the frozen identity")
    checks = out / "checks.jsonl"
    first = None
    if checks.exists():
        first = json.loads(checks.read_text(encoding="utf-8").splitlines()[0])
        if first["identity"] != identity:
            raise MeasureError(f"the server's identity differs from the first check in {checks}")

    out.mkdir(parents=True, exist_ok=True)
    digest = msb.sha256_file(manifest_path)
    _append(checks, {"event": "start" if first is None else "resume",
                     "manifest_sha256": digest, "identity": identity})
    url = json.loads(server.read_text(encoding="utf-8"))["url"]
    resume = (out / "judge" / "manifest.json").exists()
    argv = [sys.executable, "-m", "skillchecker", "security",
            "--endpoint", f"llamacpp=openai-chat,{url}/v1,cap=max_tokens", "--judge", JUDGE,
            "--trusted-root", str(tmp), "--out", str(out / "judge"), *OPTIONS,
            "--max-output-tokens", str(max_output_tokens), "--format", "json",
            *(["--resume"] if resume else []), str(tree)]
    started, done = time.monotonic(), None
    try:
        # The report is in OUT/judge/security-judge.json; stderr shows the plan and errors.
        done = subprocess.run(argv, stdout=subprocess.DEVNULL)
    finally:
        seconds = round(time.monotonic() - started, 3)
        _append(checks, {"event": "after", "manifest_sha256": digest,
                         "identity": llama.check(server),
                         "exit": None if done is None else done.returncode, "seconds": seconds})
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
        print(f"measure.py: skillchecker exited {code}; run the same command to continue",
              file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
