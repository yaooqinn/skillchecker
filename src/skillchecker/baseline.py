"""Baseline: suppress reviewed findings by fingerprint; every entry must say why."""
import os
from dataclasses import dataclass
from pathlib import Path

import yaml

from .config import parse_yaml, read_text, validate
from .frontmatter import PARSERS, line_numbers, split_lines
from .model import Finding, Rule, Severity

MISSING_REASON = Rule(
    id="repo.baseline-reason", host="repo", severity=Severity.ERROR,
    source="https://github.com/yaooqinn/skillchecker#baseline (a baseline must not hide a "
           "finding nobody reviewed)",
    message="baseline entry has no reason, so it suppresses nothing", check=None)
UNUSED = Rule(
    id="repo.baseline-unused", host="repo", severity=Severity.INFO,
    source="https://github.com/yaooqinn/skillchecker#baseline (an entry whose finding is gone "
           "accepts nothing a reviewer can still see)",
    message="baseline entry matches no finding", check=None)


@dataclass(frozen=True)
class Entry:
    fingerprint: str
    reviewed: bool  # it has a reason, so it hides its finding
    line: int


@dataclass(frozen=True)
class Baseline:
    path: Path
    lines: list[str]
    entries: tuple[Entry, ...]

    def hide(self, findings: list[Finding]) -> list[Finding]:
        """The findings no reviewed entry hides."""
        reviewed = {e.fingerprint for e in self.entries if e.reviewed}
        return [f for f in findings if f.fingerprint not in reviewed]

    def reports(self, root: Path, found: set[str]) -> list[Finding]:
        """Entries without a reason, and reviewed entries whose fingerprint is not in `found`,
        the fingerprints of every finding the baseline was applied to. Like the findings, the
        reports have a path relative to `root`."""
        rel = _relative(self.path, root)
        # An unused entry's report hashes the entry, not its line: a line may hold every entry.
        return [Finding.make(MISSING_REASON, rel, e.line, self.lines, e.fingerprint)
                if not e.reviewed else
                Finding.make(UNUSED, rel, e.line, self.lines, e.fingerprint, e.fingerprint)
                for e in self.entries if not e.reviewed or e.fingerprint not in found]


def _relative(path: Path, root: Path) -> str:
    try:
        return Path(os.path.relpath(path, root)).as_posix()
    except ValueError:  # on Windows, a drive other than the root's: no relative path
        return Path(os.path.abspath(path)).as_posix()


def read(root: Path, path: Path, within: Path | None) -> Baseline:
    """The baseline at `path`; errors name it relative to `root`. `within` as for
    config.read_text."""
    rel = _relative(path, root)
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
    line_of = line_numbers(text)
    return Baseline(path, split_lines(text), tuple(
        Entry(entry["fingerprint"], bool((entry.get("reason") or "").strip()),
              line_of(entries.value[i].start_mark.index))
        for i, entry in enumerate(raw["entries"])))


def apply(findings: list[Finding], root: Path, path: Path, within: Path | None) -> list[Finding]:
    """The findings of one root after the baseline at `path`, with its reports. Like the
    findings, those reports have a path relative to `root`. `within` as for config.read_text."""
    base = read(root, path, within)
    found = {f.fingerprint for f in findings}
    return sorted(base.hide(findings) + base.reports(root, found), key=Finding.sort_key)
