"""Check that a CI job's log holds no run of the texts GitHub Copilot CLI writes, for CI's
eval-trigger-copilot-log job.

    python tests/copilot_log_check.py --copilot PATH --expect TEXT LOG

Reads the CLI's texts as `eval trigger --host copilot` does, from the pinned executable PATH (a
capture in a network namespace that holds only loopback, or the cache), and exits 1 when LOG is
empty, does not show TEXT (so it is not the job's log), or holds a run of WINDOW characters of a
text, as written or as a JSON string. GitHub puts
a timestamp before each line of a job log, and keeps the escape sequences that colour lines;
both are dropped first, so a text split over lines or by a colour is found too. Messages name
ids and counts, never a text or a line of the log.
"""
import argparse
import json
import re
import sys
from pathlib import Path
from typing import Mapping

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "src")]  # the pins are the checkout's package's
from skillchecker.llm.copilot_cli import read_texts  # noqa: E402

WINDOW = 24
TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z ", re.M)
# The job log keeps the terminal escape sequences that colour its lines (CSI sequences).
COLOUR = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def windows(text: str, size: int = WINDOW) -> set:
    return {text[i:i + size] for i in range(max(1, len(text) - size + 1))}


def leaked(texts: Mapping[str, str], log: str) -> list:
    """The ids of the texts a run of WINDOW characters of which is in `log`: as written, or as a
    JSON string, from json.dumps with and without ensure_ascii, and from skillchecker's own JSON
    writer, which also escapes `#`. A run is counted in characters of the text, not of an
    encoding of it."""
    log = COLOUR.sub("", TIMESTAMP.sub("", log))
    return sorted(cli_id for cli_id, text in texts.items()
                  if any(form in log for w in windows(text) for form in forms(w)))


def forms(text: str) -> set:
    escaped = json.dumps(text)[1:-1]
    return {text, escaped, json.dumps(text, ensure_ascii=False)[1:-1], escaped.replace("#", "\\u0023")}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Check a CI job's log for the CLI's texts.")
    parser.add_argument("--copilot", required=True, type=Path)
    parser.add_argument("--expect", required=True,
                        help="text the job's log shows, so a log of another job, or an error "
                             "body in its place, fails")
    parser.add_argument("log", type=Path)
    args = parser.parse_args(argv)
    log = args.log.read_text(encoding="utf-8", errors="replace")
    if not log.strip():
        print(f"{args.log} is empty: there is no log to check", file=sys.stderr)
        return 1
    # Leaks first: a log that is not the one expected is still checked.
    texts = read_texts(args.copilot, write_cache=False)
    found = leaked(texts, log)
    if found:
        print(f"{args.log} holds a run of {WINDOW} characters of the CLI's {', '.join(found)}",
              file=sys.stderr)
        return 1
    if args.expect not in COLOUR.sub("", log):
        print(f"{args.log} does not show {args.expect!r}: it is not the log to check",
              file=sys.stderr)
        return 1
    print(f"{args.log}: {len(log)} characters, no run of {WINDOW} characters of the "
          f"{len(texts)} CLI texts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
