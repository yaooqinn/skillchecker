"""skillchecker baseline migrate: rewrite each baseline entry that holds a v1 fingerprint to the
v2 fingerprints of the findings it hides, when those hide exactly the same findings, and list
the rest (#132). It goes with v1 matching in the next minor release."""
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import yaml

from . import baseline
from .config import ConfigError, read_text
from .files import MAX_BYTES
from .frontmatter import PARSERS
from .model import Finding


@dataclass(frozen=True)
class Place:
    """Where an entry and its fingerprint are written, for an entry migrate may rewrite."""
    start: int  # the entry's first character: the start of the line of its '-'
    end: int  # after the line break of its last line, or the end of the text
    value: tuple[int, int]  # the fingerprint scalar, quotes included


@dataclass(frozen=True)
class Outcome:
    entry: baseline.Entry
    text: str  # what the report line says after "entry N: "
    left: bool  # the entry still holds a v1 fingerprint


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


def _places(text: str) -> list[Place | str]:
    """For each entry, as the baseline reader numbers them, where it is written, or why
    migrate leaves it to a person: only a plain or quoted fingerprint, written in the entry's
    own block mapping in a block sequence, with no anchor, tag, alias or merge key, is safe to
    replace without changing another entry."""
    loader = _Events(text)
    try:
        root = loader.get_single_node()
        own = {id(key) for key, _ in root.value}
        loader.flatten_mapping(root)  # as the reader does: '<<' merges, the last key wins
    finally:
        loader.dispose()
    key, items = [(k, v) for k, v in root.value if k.value == "entries"][-1]
    if id(key) not in own:
        return ["its list comes through a merge key"] * len(items.value)
    if isinstance(loader.events[id(root), id(key)], yaml.AliasEvent):
        return ["its list is an alias"] * len(items.value)
    if items.flow_style:
        return ["in a flow sequence"] * len(items.value)
    return [_place(text, loader.events, items, i) for i in range(len(items.value))]


def _place(text: str, events: dict, items: yaml.SequenceNode, i: int) -> Place | str:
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
    key, value = [(k, v) for k, v in item.value if k.value == "fingerprint"][-1]
    value_event = events[id(item), id(key)]
    if isinstance(value_event, yaml.AliasEvent):
        return "its fingerprint is an alias"
    if value_event.anchor is not None:
        return "its fingerprint has an anchor"
    if value_event.tag is not None:
        return "its fingerprint has a tag"
    if value_event.style not in (None, "'", '"'):
        return "its fingerprint is not a plain or quoted scalar"
    # The '-' before the mapping, with only spaces before it on its line.
    dash = item.start_mark.index - 1
    while dash >= 0 and text[dash] in " \t\r\n":
        dash -= 1
    start = text.rfind("\n", 0, dash) + 1
    if dash < 0 or text[dash] != "-" or text[start:dash].strip(" "):
        return "it is not written as '- key: value' lines"
    last = max(n.end_mark.index for pair in item.value for n in pair)
    end = last if text[last - 1] == "\n" else text.find("\n", last) + 1 or len(text)
    return Place(start, end, (value.start_mark.index, value.end_mark.index))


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


def _plan(base: baseline.Baseline, places: list[Place | str],
          runs: list[list[Finding]]) -> tuple[list[Outcome], list[tuple[Place, list[str]]]]:
    by_v1: dict[str, list[tuple[int, Finding]]] = {}
    by_v2: dict[str, list[tuple[int, Finding]]] = {}
    for i, findings in enumerate(runs):
        for f in findings:
            by_v1.setdefault(f.v1, []).append((i, f))
            by_v2.setdefault(f.fingerprint, []).append((i, f))
    outcomes, edits = [], []
    for e, place in zip(base.entries, places):
        if not e.v1:
            continue
        hidden = by_v1.get(e.fingerprint, [])
        values = list(dict.fromkeys(f.fingerprint for _, f in hidden))
        more = [hit for v in values for hit in by_v2[v] if hit not in hidden]
        shown = ", ".join(values)
        if not hidden:
            outcomes.append(Outcome(e, "not rewritten: it matches no finding; delete it", True))
        elif more:
            where = ", ".join(f"{f.path}:{f.line} {f.id}" if f.line is not None
                              else f"{f.path} {f.id}" for _, f in more)
            outcomes.append(Outcome(e, f"not rewritten: {shown} would also hide {len(more)} "
                                       f"finding{'s' * (len(more) > 1)} it does not hide now: "
                                       f"{where}; review it", True))
        elif isinstance(place, str):
            outcomes.append(Outcome(e, f"not rewritten: {place}; write {shown} by hand", True))
        else:
            edits.append((place, values))
            each = ", one entry each" if len(values) > 1 else ""
            outcomes.append(Outcome(e, f"rewritten as {shown}{each}", False))
    return outcomes, edits


def migrate(root: Path, path: Path, within: Path | None,
            runs: list[list[Finding]]) -> tuple[list[Outcome], str | None]:
    """The outcome for each v1 entry of the baseline at `path`, and its new text, or None when
    nothing changes. `runs` holds the findings, before the baseline, of each root that reads
    it, with the paths a report shows. `root` names the baseline in errors; `within` as for
    config.read_text. Raises ConfigError when the new text would not be read as a baseline, or
    would not hide the same findings."""
    rel = baseline._relative(path, root)
    text = read_text(path, within)
    base = baseline.parse(path, rel, text)
    outcomes, edits = _plan(base, _places(text), runs)
    if not edits:
        return outcomes, None
    new = _rewrite(text, edits)
    if within is not None and len(new.encode("utf-8")) > MAX_BYTES:
        raise ConfigError(f"{rel}: the rewritten baseline would be over 1 MiB; left as it was")
    migrated = baseline.parse(path, rel, new)
    for findings in runs:
        if migrated.hide(findings) != base.hide(findings):
            raise ConfigError(f"{rel}: the rewritten baseline would hide other findings; left "
                              "as it was")
    return outcomes, new


def write(path: Path, text: str) -> None:
    """Replace the file at `path` with `text`, keeping its mode, through a file next to it, so
    a failure leaves the file as it was."""
    real = Path(os.path.realpath(path))
    handle, tmp = tempfile.mkstemp(dir=real.parent, prefix=f".{real.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(text.encode("utf-8"))
        shutil.copymode(real, tmp)
        os.replace(tmp, real)
    except BaseException:
        os.unlink(tmp)
        raise
