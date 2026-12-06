"""Baseline: suppress reviewed findings by fingerprint; every entry must say why."""
import os
from pathlib import Path

import yaml

from .config import parse_yaml, read_text, validate
from .frontmatter import PARSERS, line_number, split_lines
from .model import Finding, Rule, Severity

MISSING_REASON = Rule(
    id="repo.baseline-reason", host="repo", severity=Severity.ERROR,
    source="https://github.com/yaooqinn/skillchecker#baseline (a baseline must not hide a "
           "finding nobody reviewed)",
    message="baseline entry has no reason, so it suppresses nothing", check=None)


def apply(findings: list[Finding], root: Path, path: Path, within: Path | None) -> list[Finding]:
    """Drop findings whose fingerprint has a reasoned entry; report entries without a reason.
    Like the findings, those reports have a path relative to `root`. `within` as for
    config.read_text."""
    try:
        rel = Path(os.path.relpath(path, root)).as_posix()
    except ValueError:  # on Windows, a drive other than the root's: no relative path
        rel = Path(os.path.abspath(path)).as_posix()
    text = read_text(path, within)  # one read: the values and their lines come from the same text
    raw = parse_yaml(text, rel)
    validate(raw, "baseline", rel)
    # Each entry's line, read from the nodes. No node budget applies: a baseline may hold any
    # number of entries, and its schema accepts only flat entries, so validation never walks
    # into what an alias expands to.
    node = yaml.compose(text, Loader=PARSERS["pyyaml"])
    # As building `raw` does: expand '<<' merge keys, then the last 'entries' key wins.
    PARSERS["pyyaml"]("").flatten_mapping(node)
    entries = [v for k, v in node.value if k.value == "entries"][-1]
    entry_lines = [line_number(text, item.start_mark.index) for item in entries.value]
    lines = split_lines(text)
    reviewed, errors = set(), []
    for i, entry in enumerate(raw["entries"]):
        if (entry.get("reason") or "").strip():
            reviewed.add(entry["fingerprint"])
        else:
            errors.append(Finding.make(MISSING_REASON, rel, entry_lines[i],
                                       lines, entry["fingerprint"]))
    kept = [f for f in findings if f.fingerprint not in reviewed]
    return sorted(kept + errors, key=Finding.sort_key)
