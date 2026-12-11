"""skillchecker baseline migrate: rewrite each baseline entry that holds a v1 fingerprint to the
v2 fingerprints of the findings it hides, when those hide exactly the same findings, and list
the rest (#132). It goes with v1 matching in the next minor release."""
import bisect
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

import yaml

from . import baseline
from .config import ConfigError, read_text
from .files import MAX_BYTES, unresolvable
from .frontmatter import PARSERS
from .model import Finding
from .writer import replace_file

# YAML also breaks a line at a lone CR, NEL, U+2028 and U+2029.
_OTHER_BREAK = re.compile("\r(?!\n)|[\x85\u2028\u2029]")


@dataclass(frozen=True)
class Place:
    """Where an entry and its fingerprint are written, for an entry migrate may rewrite."""
    start: int  # the entry's first character: the start of the line of its '-'
    end: int  # after the line break of its last line, or the end of the text
    value: tuple[int, int]  # the fingerprint scalar, quotes included
    uncopied: str | None  # why the entry's lines cannot be copied, or None


@dataclass(frozen=True)
class Outcome:
    entry: baseline.Entry  # as the file has it once the plan is written
    text: str  # what the report line says after "entry N: "
    left: bool  # the entry still holds a v1 fingerprint


@dataclass(frozen=True)
class Plan:
    """The new text of a baseline and what it was made from, for `write`."""
    real: Path  # the file the text was read from, its links resolved once
    old: str
    new: str


class _Events(PARSERS["pyyaml"]):
    """Records the event that starts each node where it is written: an alias's own event, not
    its anchor's node."""

    def __init__(self, text: str):
        super().__init__(text)
        self.events: dict[tuple[int, int], yaml.Event] = {}

    def compose_node(self, parent, index):
        event = self.peek_event()
        node = super().compose_node(parent, index)
        self.events[id(parent), index if isinstance(index, int) else id(index)] = event
        return node


def _places(text: str, count: int) -> list[Place | str]:
    """For each of the `count` entries, as the baseline reader numbers them, where it is
    written, or why migrate leaves it to a person: only a plain or quoted fingerprint, written
    in the entry's own block mapping in a block sequence, with no anchor, tag, alias or merge
    key, is safe to replace without changing another entry."""
    if _OTHER_BREAK.search(text):  # the reader breaks lines there; the rewrite finds only '\n'
        return ["the file has a line break other than LF or CRLF"] * count
    loader = _Events(text)
    try:
        root = loader.get_single_node()
        own = {id(key) for key, _ in root.value}
        loader.flatten_mapping(root)  # as the reader does: '<<' merges, the last key wins
    finally:
        loader.dispose()
    found = [(k, v) for k, v in root.value
             if isinstance(k, yaml.ScalarNode) and k.value == "entries"]
    if not found:
        return ["its list is not under a plain 'entries' key"] * count
    key, items = found[-1]
    if id(key) not in own:
        return ["its list comes through a merge key"] * count
    if isinstance(loader.events[id(root), id(key)], yaml.AliasEvent):
        return ["its list is an alias"] * count
    if items.flow_style:
        return ["in a flow sequence"] * count
    # Where an anchor, an alias or an explicit tag is written: an entry holding one is not
    # copied, since a second anchor of one name, or a copied alias, changes what YAML reads.
    marked = [event.start_mark.index for event in yaml.parse(text, Loader=PARSERS["pyyaml"])
              if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None)
              or isinstance(getattr(event, "tag", None), str)]
    # Where each '-' of a block sequence is written. Comments are not tokens, so the last one
    # before an entry is its own, also with a comment after it.
    dashes = [token.start_mark.index for token in yaml.scan(text, Loader=PARSERS["pyyaml"])
              if isinstance(token, yaml.BlockEntryToken)]
    return [_place(text, loader.events, items, i, marked, dashes)
            for i in range(len(items.value))]


def _place(text: str, events: dict, items: yaml.SequenceNode, i: int,
           marked: list[int], dashes: list[int]) -> Place | str:
    item, event = items.value[i], events[id(items), i]
    if isinstance(event, yaml.AliasEvent):
        return "an alias"
    if event.anchor is not None:
        return "it has an anchor"
    if event.tag is not None:
        return "it has a tag"
    if item.flow_style:
        return "a flow mapping"
    if any(k.tag == "tag:yaml.org,2002:merge" for k, _ in item.value):
        return "it has a merge key"
    plain = [(k, v) for k, v in item.value if isinstance(k, yaml.ScalarNode)
             and k.value == "fingerprint" and isinstance(v, yaml.ScalarNode)]
    if not plain:
        return "its fingerprint is not written as 'fingerprint: value'"
    key, value = plain[-1]
    value_event = events[id(item), id(key)]
    if isinstance(value_event, yaml.AliasEvent):
        return "its fingerprint is an alias"
    if value_event.anchor is not None:
        return "its fingerprint has an anchor"
    if value_event.tag is not None:
        return "its fingerprint has a tag"
    if value_event.style not in (None, "'", '"'):
        return "its fingerprint is not a plain or quoted scalar"
    # The entry's '-', with only spaces before it on its line.
    before = bisect.bisect_left(dashes, item.start_mark.index)
    dash = dashes[before - 1] if before else -1
    start = text.rfind("\n", 0, dash) + 1
    if dash < 0 or text[start:dash].strip(" "):
        return "it is not written as '- key: value' lines"
    # An alias's node is its anchor's, which ends where the anchor is: take the alias's event.
    last = max(max(k.end_mark.index, v.end_mark.index, events[id(item), id(k)].end_mark.index)
               for k, v in item.value)
    end = last if text[last - 1] == "\n" else text.find("\n", last) + 1 or len(text)
    # Comment lines indented past the '-', and blank lines between them, belong to the entry;
    # a comment at its column or less may head the next entry, so it stays where it is.
    scan = end
    while scan < len(text):
        after = text.find("\n", scan) + 1 or len(text)
        line = text[scan:after].lstrip(" ")
        if line.startswith("#") and after - scan - len(line) > dash - start:
            end = after
        elif line.strip():
            break
        scan = after
    uncopied = "it holds an anchor, an alias or a tag" \
        if any(start <= index < end for index in marked) else None
    return Place(start, end, (value.start_mark.index, value.end_mark.index), uncopied)


def _rewrite(text: str, edits: list[tuple[Place, list[str]]]) -> str:
    """`text` with each place's fingerprint replaced by the first value, and a copy of the
    entry's lines after it for each other value."""
    newline = "\r\n" if "\r\n" in text else "\n"
    for place, values in sorted(edits, key=lambda edit: edit[0].start, reverse=True):
        a, b = place.value
        quote = text[a] if text[a] in "'\"" else ""  # the value as it was written: in quotes
        pieces = [text[place.start:a] + quote + v + quote + text[b:place.end] for v in values]
        if not pieces[0].endswith("\n"):  # the last line of the file, without a line break
            pieces = [p + newline for p in pieces[:-1]] + pieces[-1:]
        text = text[:place.start] + "".join(pieces) + text[place.end:]
    return text


def _hides(e: baseline.Entry, f: Finding) -> bool:
    """Whether `e` alone would hide `f`, by the rules of baseline.Baseline.hide."""
    return e.reviewed and (e.size is None or (f.size is not None and f.size <= e.size))


def _plan(base: baseline.Baseline, places: list[Place | str], runs: list[list[Finding]]
          ) -> tuple[list[tuple[int, Outcome]], list[tuple[int, Place, list[str]]]]:
    """Each v1 entry's outcome, and each edit, with the entry's index."""
    by_v1: dict[str, list[tuple[int, Finding]]] = {}
    by_v2: dict[str, list[tuple[int, Finding]]] = {}
    for i, findings in enumerate(runs):
        for f in findings:
            by_v1.setdefault(f.v1, []).append((i, f))
            by_v2.setdefault(f.fingerprint, []).append((i, f))
    outcomes, edits = [], []
    for n, (e, place) in enumerate(zip(base.entries, places)):
        if not e.v1:
            continue
        matched = by_v1.get(e.fingerprint, [])
        values = list(dict.fromkeys(f.fingerprint for _, f in matched))
        hidden = {(i, id(f)) for i, f in matched if _hides(e, f)}
        more = [(i, f) for v in values for i, f in by_v2[v]
                if _hides(e, f) and (i, id(f)) not in hidden]
        shown = ", ".join(values)
        if not matched:
            outcome = Outcome(e, "not rewritten: it matches no finding; delete it", True)
        elif more:
            where = ", ".join(f"{f.path}:{f.line} {f.id}" if f.line is not None
                              else f"{f.path} {f.id}" for _, f in more)
            outcome = Outcome(e, f"not rewritten: {shown} would also hide {len(more)} "
                                 f"finding{'s' * (len(more) > 1)} it does not hide now: "
                                 f"{where}; review it", True)
        elif isinstance(place, str) or (len(values) > 1 and place.uncopied):
            why = place if isinstance(place, str) else place.uncopied
            outcome = Outcome(e, f"not rewritten: {why}; write {shown} by hand", True)
        else:
            edits.append((n, place, values))
            each = ", one entry each" if len(values) > 1 else ""
            outcome = Outcome(e, f"rewritten as {shown}{each}", False)
        outcomes.append((n, outcome))
    return outcomes, edits


def _resolves_to(path: str, real: Path) -> bool:
    """Whether `path` resolves to `real`. One that cannot be resolved, such as a sibling name
    a finding reports as longer than Windows allows, is not it."""
    try:
        return os.path.realpath(path) == str(real)
    except (OSError, ValueError):
        return False


def migrate(root: Path, path: Path, within: Path | None,
            runs: list[list[Finding]]) -> tuple[list[Outcome], Plan | None]:
    """The outcome for each v1 entry of the baseline at `path`, and the plan that rewrites it,
    or None when nothing changes. `runs` holds the findings, before the baseline, of each root
    that reads it, with the paths a report shows. `root` names the baseline in errors;
    `within` as for config.read_text. Raises ConfigError when the baseline is itself linted,
    or when the new text would be over 1 MiB, would not be read as a baseline, or would not
    hide the same findings."""
    rel = baseline._relative(path, root)
    try:
        real = Path(os.path.realpath(path))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"{rel}: {unresolvable(exc)}") from None
    if any(_resolves_to(f.path, real) for findings in runs for f in findings):
        raise ConfigError(f"{rel}: the baseline is itself linted, so a rewrite could change "
                          "its own findings; migrate it by hand")
    text = read_text(path, within)
    base = baseline.parse(path, rel, text)
    planned, edits = _plan(base, _places(text, len(base.entries)), runs)
    if not edits:
        return [o for _, o in planned], None
    # A bound below the new size, known before the copies are built: each copy adds its
    # entry's text but the value.
    least = len(text) + sum((len(values) - 1) * (p.end - p.start - (p.value[1] - p.value[0]))
                            for _, p, values in edits)
    new = None if least > MAX_BYTES else _rewrite(text, [(p, v) for _, p, v in edits])
    if new is None or len(new.encode("utf-8")) > MAX_BYTES:
        raise ConfigError(f"{rel}: the rewritten baseline would be over 1 MiB; left as it was")
    migrated = baseline.parse(path, rel, new)
    for findings in runs:
        if migrated.hide(findings) != base.hide(findings):
            raise ConfigError(f"{rel}: the rewritten baseline would hide other findings; left "
                              "as it was")
    # Every other field reads as before, in each copy too: a block scalar that ends the file
    # without a line break, for one, gains one when a copy follows it.
    values = {n: v for n, _, v in edits}
    expected = []
    for n, entry in enumerate(yaml.load(text, Loader=PARSERS["pyyaml"])["entries"]):
        expected += [{**entry, "fingerprint": v} for v in values[n]] if n in values else [entry]
    if yaml.load(new, Loader=PARSERS["pyyaml"])["entries"] != expected:
        raise ConfigError(f"{rel}: the rewritten baseline would change a field other than a "
                          "fingerprint; left as it was")
    # Name each entry as the new file has it: the copies before it move it down.
    copies = {n: len(values) - 1 for n, _, values in edits}
    outcomes = [replace(o, entry=migrated.entries[n + sum(k for m, k in copies.items() if m < n)])
                for n, o in planned]
    return outcomes, Plan(real, text, new)


def write(plan: Plan) -> None:
    """Replace the file the plan was read from with its new text, as writer.replace_file does.
    Raises ConfigError when the file changed since it was read, and OSError when it cannot be
    written."""
    if plan.real.read_bytes() != plan.old.encode("utf-8"):
        raise ConfigError(f"{plan.real.name}: changed while migrate ran; run it again")
    replace_file(plan.real, plan.new.encode("utf-8"))


def undo(plan: Plan) -> None:
    """Put back the text `write` replaced. Raises ConfigError when the file no longer holds the
    text `write` wrote, which is then kept, and OSError when it cannot be written."""
    if plan.real.read_bytes() != plan.new.encode("utf-8"):
        raise ConfigError("changed since migrate wrote it")
    replace_file(plan.real, plan.old.encode("utf-8"))
