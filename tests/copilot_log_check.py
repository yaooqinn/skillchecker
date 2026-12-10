"""Check that a CI job's log holds no run of the texts GitHub Copilot CLI writes, for CI's
eval-trigger-copilot-log job.

    python tests/copilot_log_check.py --copilot PATH LOG

Reads the CLI's texts as `eval trigger --host copilot` does, from the pinned executable PATH (a
capture in a network namespace that holds only loopback, or the cache), and exits 1 when LOG is
empty or holds a run of WINDOW characters of a text, as written or as a JSON string. GitHub puts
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
    """The ids of the texts a run of WINDOW characters of which is in `log`."""
    log = COLOUR.sub("", TIMESTAMP.sub("", log))
    return sorted(cli_id for cli_id, text in texts.items()
                  if any(w in log for form in (text, json.dumps(text)[1:-1]) for w in windows(form)))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Check a CI job's log for the CLI's texts.")
    parser.add_argument("--copilot", required=True, type=Path)
    parser.add_argument("log", type=Path)
    args = parser.parse_args(argv)
    log = args.log.read_text(encoding="utf-8", errors="replace")
    if not log.strip():
        print(f"{args.log} is empty: there is no log to check", file=sys.stderr)
        return 1
    texts = read_texts(args.copilot, write_cache=False)
    found = leaked(texts, log)
    if found:
        print(f"{args.log} holds a run of {WINDOW} characters of the CLI's {', '.join(found)}",
              file=sys.stderr)
        return 1
    print(f"{args.log}: {len(log)} characters, no run of {WINDOW} characters of the "
          f"{len(texts)} CLI texts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
