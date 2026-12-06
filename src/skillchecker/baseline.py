"""Baseline: suppress reviewed findings by fingerprint; every entry must say why."""
from pathlib import Path

import yaml

from .config import ConfigError, parse_yaml, read_text, validate
from .frontmatter import key_lines, line_number, split_lines
from .model import Finding, Rule, Severity

MISSING_REASON = Rule(
    id="repo.baseline-reason", host="repo", severity=Severity.ERROR,
    source="https://github.com/yaooqinn/skillchecker#baseline (a baseline must not hide a "
           "finding nobody reviewed)",
    message="baseline entry has no reason, so it suppresses nothing", check=None)


def apply(findings: list[Finding], root: Path, rel: str) -> list[Finding]:
    """Drop findings whose fingerprint has a reasoned entry; report entries without a reason."""
    path = root / rel
    if not path.is_file():
        raise ConfigError(f"baseline {rel}: file not found")
    text = read_text(path)  # one read: the values and their lines come from the same text
    raw = parse_yaml(text, rel)
    validate(raw, "baseline", rel)
    entry_lines = key_lines(yaml.compose(text, Loader=yaml.SafeLoader),
                            lambda mark: line_number(text, mark.index))
    lines = split_lines(text)
    reviewed, errors = set(), []
    for i, entry in enumerate(raw["entries"]):
        if (entry.get("reason") or "").strip():
            reviewed.add(entry["fingerprint"])
        else:
            errors.append(Finding.make(MISSING_REASON, rel, entry_lines[("entries", str(i))],
                                       lines, entry["fingerprint"]))
    kept = [f for f in findings if f.fingerprint not in reviewed]
    return sorted(kept + errors, key=Finding.sort_key)
