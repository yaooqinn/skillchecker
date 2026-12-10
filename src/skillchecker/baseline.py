"""Baseline: suppress reviewed findings by fingerprint; every entry must say why."""
import os
from dataclasses import dataclass, replace
from pathlib import Path

import yaml

from .config import parse_yaml, read_text, validate
from .frontmatter import PARSERS, line_numbers, split_lines
from .model import Finding, Rule, Severity, hashing_lines_once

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
NO_SIZE = Rule(
    id="repo.baseline-size", host="repo", severity=Severity.INFO,
    source="https://github.com/yaooqinn/skillchecker#baseline (an entry without a size accepts "
           "every future size of the file)",
    message="baseline entry accepts its size-limit finding at any size", check=None)


@dataclass(frozen=True)
class Entry:
    fingerprint: str
    reviewed: bool  # it has a reason, so it hides its finding
    line: int
    size: int | None  # the largest size of a size-limit finding it hides; None: any


@dataclass(frozen=True)
class Baseline:
    path: Path
    lines: list[str]
    entries: tuple[Entry, ...]

    def hide(self, findings: list[Finding]) -> list[Finding]:
        """The findings no reviewed entry hides. Of the entries for one finding, one without a
        size hides it at any size; else the largest size counts, and hides only a size limit."""
        any_size, largest = set(), {}
        for e in self.entries:
            if e.reviewed and e.size is None:
                any_size.add(e.fingerprint)
            elif e.reviewed:
                largest[e.fingerprint] = max(e.size, largest.get(e.fingerprint, e.size))
        kept = []
        for f in findings:
            size = largest.get(f.fingerprint)
            if f.fingerprint in any_size or (size is not None and f.size is not None
                                             and f.size <= size):
                continue
            if size is not None and f.size is not None:  # the file outgrew its entry
                f = replace(f, message=f"{f.message} (baseline size {size})")
            kept.append(f)
        return kept

    def reports(self, root: Path, home: Path, found: dict[str, int | None]) -> list[Finding]:
        """Entries without a reason; reviewed entries whose fingerprint is not in `found`, the
        findings the baseline was applied to (see measure); and those without a size whose
        finding has one. Like the findings, the reports have a path relative to `root`, but
        they hash the path from `home`, the directory of the config that names the baseline:
        a baseline several roots share gives each report one fingerprint whatever the roots."""
        rel, key = _relative(self.path, root), _relative(self.path, home)

        def report(rule: Rule, e: Entry, detail: str, anchor: str | None = None) -> Finding:
            return replace(Finding.make(rule, key, e.line, self.lines, detail, anchor), path=rel)

        reports = []
        for e in self.entries:
            if not e.reviewed:
                reports.append(report(MISSING_REASON, e, e.fingerprint))
            # These reports hash the entry, not its line: a line may hold every entry. Nor the
            # size, which moves as the file grows.
            elif e.fingerprint not in found:
                reports.append(report(UNUSED, e, e.fingerprint, e.fingerprint))
            elif e.size is None and found[e.fingerprint] is not None:
                reports.append(report(NO_SIZE, e, f"{e.fingerprint}; add 'size: "
                                                  f"{found[e.fingerprint]}'", e.fingerprint))
        return reports


def measure(findings: list[Finding], found: dict[str, int | None]) -> None:
    """Add each finding's fingerprint to `found`, with the largest size of the findings that
    have it, or None if none has a size."""
    for f in findings:
        sizes = [s for s in (found.get(f.fingerprint), f.size) if s is not None]
        found[f.fingerprint] = max(sizes, default=None)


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
    loader = _ItemMarks(text)
    try:
        node = loader.get_single_node()
        # As building `raw` does: expand '<<' merge keys, then the last 'entries' key wins.
        loader.flatten_mapping(node)
    finally:
        loader.dispose()
    entries = [v for k, v in node.value if k.value == "entries"][-1]
    line_of = line_numbers(text)
    return Baseline(path, split_lines(text), tuple(
        Entry(entry["fingerprint"], bool((entry.get("reason") or "").strip()),
              line_of(loader.item_marks[id(entries), i].index), entry.get("size"))
        for i, entry in enumerate(raw["entries"])))


class _ItemMarks(PARSERS["pyyaml"]):
    """Records where each sequence item is written. An alias's node is its anchor's, which
    starts at the anchor: the alias's own mark is that of its event."""

    def __init__(self, text: str):
        super().__init__(text)
        self.item_marks: dict[tuple[int, int], yaml.Mark] = {}

    def compose_node(self, parent, index):
        mark = self.peek_event().start_mark
        node = super().compose_node(parent, index)
        if isinstance(parent, yaml.SequenceNode):
            self.item_marks[id(parent), index] = mark
        return node


def apply(findings: list[Finding], root: Path, home: Path, path: Path,
          within: Path | None) -> list[Finding]:
    """The findings of one root after the baseline at `path`, with its reports. `home` as for
    Baseline.reports; `within` as for config.read_text."""
    base = read(root, path, within)
    found: dict[str, int | None] = {}
    measure(findings, found)
    with hashing_lines_once():  # entries on one long line hash it once
        reports = base.reports(root, home, found)
    return sorted(base.hide(findings) + reports, key=Finding.sort_key)
