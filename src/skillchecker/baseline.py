"""Baseline: suppress reviewed findings by fingerprint; every entry must say why."""
import os
import re
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

import yaml

from .config import ConfigError, read_text, validate
from .frontmatter import PARSERS, line_numbers, position
from .model import Finding, Rule, Severity, number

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

# A fingerprint. The schema has the same pattern, but Python's `re` lets its `$` match before
# a final newline.
FINGERPRINT = re.compile(r"[0-9a-f]{16}-[1-9][0-9]*")
# A fingerprint of 0.8.0 and before, which hashes file text a report may not show (#132).
# 0.9.0 to 0.9.2 match and rewrite it; this release reads it as an error.
_OLD_FINGERPRINT = re.compile(r"[0-9a-f]{16}")
_LAST_TO_MIGRATE = "0.9.2"


@dataclass(frozen=True)
class Entry:
    fingerprint: str
    reviewed: bool  # it has a reason, so it hides its finding
    line: int
    size: int | None  # the largest size of a size-limit finding it hides; None: any
    position: int  # 1 for the first entry


@dataclass(frozen=True)
class Baseline:
    path: Path
    entries: tuple[Entry, ...]

    def hide(self, findings: list[Finding]) -> list[Finding]:
        """The findings no reviewed entry hides. Of a finding's entries, one without a size
        hides it at any size; else the largest size counts, and hides only a size limit."""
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
        """Entries without a reason; reviewed entries whose value is not in `found`, the
        findings the baseline was applied to (see measure); and those without a size whose
        finding has one. Like the findings, the reports have a path relative to `root`, but
        they hash the path from `home`, the directory of the config that names the baseline: a
        baseline several roots share gives each report one fingerprint whatever the roots.
        They are numbered once per baseline."""
        rel, key = _relative(self.path, root), _relative(self.path, home)
        # Entries with one value on one line, such as an anchor and its alias in a flow
        # sequence, are told apart by their position in the message, which is not hashed.
        alike = Counter((e.line, e.fingerprint) for e in self.entries)

        def report(rule: Rule, e: Entry, detail: str = "") -> Finding:
            # They hash the entry's value, not its line, which may hold every entry, nor the
            # size, which moves as the file grows.
            shown = e.fingerprint if alike[e.line, e.fingerprint] == 1 \
                else f"{e.fingerprint} (entry {e.position})"
            return replace(Finding.make(rule, key, e.line, shown + detail, e.fingerprint),
                           path=rel)

        reports = []
        for e in self.entries:
            if not e.reviewed:
                reports.append(report(MISSING_REASON, e))
            elif e.fingerprint not in found:
                reports.append(report(UNUSED, e))
            elif e.size is None and found[e.fingerprint] is not None:
                reports.append(report(NO_SIZE, e, f"; add 'size: {found[e.fingerprint]}'"))
        return number(sorted(reports, key=lambda f: f.line))  # stable: in entry order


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
    # One read: the values and their lines come from the same text.
    return parse(path, _relative(path, root), read_text(path, within))


def parse(path: Path, rel: str, text: str) -> Baseline:
    """The baseline at `path` with the text `text`; errors name it `rel`. An error never
    quotes the text: a 0.8.0 value tests guesses of the text it hashes, and the error goes where
    reports go."""
    try:
        raw = yaml.load(text, Loader=PARSERS["pyyaml"])
    except yaml.YAMLError as exc:
        # Both from the index: PyYAML's own line and column also break at U+2028 and NEL.
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        index = mark.index if mark is not None else getattr(exc, "position", None)
        at = "" if index is None else " at line {}, column {}".format(*position(text, index))
        raise ConfigError(f"{rel}: YAML error{at} (the text is not shown)") from None
    line_of = line_numbers(text)
    _no_old_fingerprint(raw, rel)
    validate(raw, "baseline", rel, quote=False)
    for i, entry in enumerate(raw["entries"]):
        if not FINGERPRINT.fullmatch(entry["fingerprint"]):  # a final newline, which `$` lets by
            raise ConfigError(f"{rel}: $.entries[{i}].fingerprint: does not meet pattern: "
                              f"\"^{FINGERPRINT.pattern}$\" (the value is not shown)")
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
    return Baseline(path, tuple(
        Entry(entry["fingerprint"], bool((entry.get("reason") or "").strip()),
              line_of(loader.item_marks[id(entries), i].index), entry.get("size"), i + 1)
        for i, entry in enumerate(raw["entries"])))


def _no_old_fingerprint(raw: object, rel: str) -> None:
    """Raise ConfigError for the first entry whose value has the shape of 0.8.0, before the
    schema rejects it, so that the error names the last release that rewrites it."""
    entries = raw.get("entries") if isinstance(raw, dict) else None
    for i, entry in enumerate(entries if isinstance(entries, list) else ()):
        value = entry.get("fingerprint") if isinstance(entry, dict) else None
        if isinstance(value, str) and _OLD_FINGERPRINT.fullmatch(value):
            raise ConfigError(f"{rel}: $.entries[{i}].fingerprint: a fingerprint of 0.8.0 or "
                              "before, which this release no longer reads; rewrite it with "
                              f"`skillchecker baseline migrate` of skillchecker "
                              f"{_LAST_TO_MIGRATE} (the value is not shown)")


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
    return sorted(base.hide(findings) + base.reports(root, home, found), key=Finding.sort_key)
