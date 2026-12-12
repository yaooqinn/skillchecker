"""The skill list GitHub Copilot CLI shows its model, for a session started at the root of a
repository, written from captures of the pinned CLI (CLI_VERSION, Linux x64, `copilot -p`,
offline, no personal, plugin or added skills). No CLI code is copied; tests/copilot_golden.py
records the captures and tests/test_copilot_index.py compares this module with them.

An arm is a repository root. The list is the `<skill>` section of the CLI's system prompt: the
project skills of three roots, sorted by name, then the CLI's built-in skills, cut to a budget
after which the rest are named on one line. The texts the CLI writes into the section (each
built-in skill's description and the names line's prefix) are not part of skillchecker: they are
an input, by id (`builtin/<name>/description`, `names-line/prefix`), inserted as given.

Input the renderer cannot render exactly raises CopilotIndexError, with the path below the arm
('.' for the arm as a whole) and a Refusal; the command exits 2. A skill the CLI would fail to
load is NotLoaded: it is left out, and takes no name.

The arm is read where it is. The command's trust checks and the private copy it reads are not
here (docs/llm-layer.md, Inputs and trust); a link the walk meets that leads out of the arm,
into its own path or to nothing, and a SKILL.md that is not a regular file, are refused.
"""
import os
import re
from decimal import Decimal
import stat
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import yaml

from ..frontmatter import _built_key, _load, _PyYAMLLoader
from .copilot_cli import CLI_VERSION
from .hermes_index import HermesIndexError, _check_flow_colons

# The project roots, below the arm, in the order in which a name is taken.
ROOTS = (".github/skills", ".agents/skills", ".claude/skills")
# The built-in skills of CLI_VERSION, in the order the list shows them.
BUILTINS = ("customize-cloud-agent", "github-pr-media", "pr-stack")
NAMES_LINE_PREFIX = "names-line/prefix"
DESCRIPTION_LIMIT = 1024  # UTF-16 code units; a longer description is not loaded
NAME_LIMIT = 64
BUDGET = 15_000  # UTF-16 code units of entries; the CLI's SKILL_CHAR_BUDGET default
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._: -]*")
_FENCE = re.compile(r"---[ \t]*")
_HEAD, _TAIL = "<skill>\n<available_skills>\n", "</available_skills>\n</skill>"
_FLAGS = ("disable-model-invocation", "user-invocable")
# The frontmatter keys whose values the CLI checks: a value YAML 1.1 and 1.2 read as different
# types would be loaded by one and not the other.
_CHECKED = ("name", "description", *_FLAGS, "allowed-tools", "argument-hint")
_TAG = "tag:yaml.org,2002:"
_STR, _MERGE = _TAG + "str", _TAG + "merge"
_SURROGATE = re.compile("[\ud800-\udfff]")
# Line breaks to YAML 1.1 (PyYAML), text to YAML 1.2.
_UNICODE_LINE_BREAKS = ("\x85", "\u2028", "\u2029")


class Refusal(Enum):
    """Why an arm cannot be rendered exactly."""
    NOT_A_MAPPING = "frontmatter that is not a mapping"  # the CLI takes the body
    NO_DESCRIPTION = "no description key"  # the CLI takes the body
    MERGE_KEY = "a merge key"  # the CLI does not apply it
    SPACE_IN_NAME = "a space inside the name"  # the CLI lists `a b` as `a-b`
    UNREADABLE_YAML = "YAML that PyYAML cannot read"
    SURROGATE = "a lone surrogate escape"  # the CLI's parser rejects it, PyYAML reads it
    UNICODE_LINE_BREAK = "a line break YAML 1.2 reads as text (U+0085, U+2028 or U+2029)"
    YAML11_BOOLEAN = "a YAML 1.1 boolean"
    YAML11_TYPE = "a plain scalar that YAML 1.1 and YAML 1.2 type differently"
    EXPLICIT_TAG = "an explicit tag other than !!str"
    DIRECTIVE = "a %YAML or %TAG directive"
    # `{tags:[release]}`: PyYAML reads a key and a list, libyaml and ruamel do not.
    FLOW_COLON = "a ':' that a flow indicator follows, which YAML parsers read differently"
    # PyYAML reads 1 and true, or yes and true, as one key; YAML 1.2 tells them apart.
    KEYS_COMPARED_DIFFERENTLY = "keys that only one of PyYAML and YAML 1.2 reads as repeated"
    CONTROL_IN_NAME = "a control character in the name"  # trimming may differ
    NOT_UTF8 = "a file that is not UTF-8"
    SHARED_NAME = "two skills with one name in one root"
    NOTHING_TO_LIST = "no skill to list"  # the CLI then sends no section and no skill tool
    LINK_OUTSIDE = "a link that leads outside the arm"
    LINK_CYCLE = "a link into its own path"
    LINK_BROKEN = "a link that leads to nothing"
    UNREACHABLE = "a path that cannot be looked up"
    UNLISTABLE = "a directory that cannot be listed"
    UNREADABLE = "a file that cannot be read"


class CopilotIndexError(Exception):
    """Input the list cannot be rendered from exactly: `path` below the arm ('.' for the arm),
    and the reason. The command exits 2."""

    def __init__(self, path: str, reason: Refusal, detail: str = ""):
        super().__init__(f"{path}: {reason.value}" + (f" ({detail})" if detail else ""))
        self.path, self.reason, self.detail = path, reason, detail


class _Refused(Exception):
    """A refusal found in a frontmatter block, before its path is known."""

    def __init__(self, reason: Refusal, detail: str):
        super().__init__(detail)
        self.reason, self.detail = reason, detail


class LoadError(Enum):
    """Why the CLI does not load a skill, as the captures show."""
    NO_FRONTMATTER = "no frontmatter"
    KEY_TWICE = "a key given twice"
    NAME_NOT_STRING = "a name that is not a string"
    BAD_NAME = f"a name that is empty, over {NAME_LIMIT} characters or not {_NAME.pattern}"
    DESCRIPTION_NOT_STRING = "a description that is not a string"
    DESCRIPTION_TOO_LONG = f"a description over {DESCRIPTION_LIMIT} UTF-16 code units"
    FLAG_NOT_BOOLEAN = "disable-model-invocation or user-invocable that is not a boolean"
    ALLOWED_TOOLS = "allowed-tools that is not a string or a list of strings"
    ARGUMENT_HINT = "argument-hint that is neither a string nor null"


@dataclass(frozen=True)
class Loaded:
    """A skill the CLI loads: listed, or hidden by `disable-model-invocation: true`."""
    path: str  # the SKILL.md below the arm, '/'-separated
    root: str  # one of ROOTS
    name: str
    description: str  # the YAML value, not escaped
    hidden: bool


@dataclass(frozen=True)
class NotLoaded:
    """A skill the CLI fails to load: not listed, and its name stays free."""
    path: str
    root: str
    error: LoadError


@dataclass(frozen=True)
class Arm:
    skills: tuple[Loaded | NotLoaded, ...]  # by root in ROOTS order, then by path

    def winners(self) -> dict[str, Loaded]:
        """Each name a loaded skill takes, by the first such skill: a copy in a later root is
        shadowed, even when the winner is hidden."""
        out: dict[str, Loaded] = {}
        for skill in self.skills:
            if isinstance(skill, Loaded):
                out.setdefault(skill.name, skill)
        return out


@dataclass(frozen=True)
class Row:
    """A name the list shows: a project skill's, or a built-in skill's (`skill` None), in an
    entry or, past the budget, on the names line."""
    name: str
    skill: Loaded | None
    entry: bool


def render(arm: Path, texts: Mapping[str, str]) -> str:
    """The `<skill>` section the CLI sends for a session at `arm`, with `texts` by id."""
    return render_section(read_arm(arm), texts)


def render_section(arm: Arm, texts: Mapping[str, str]) -> str:
    """The section for the skills `read_arm` gave, with the CLI's `texts` by id."""
    return section(listing(arm, texts), texts)


def listing(arm: Arm, texts: Mapping[str, str]) -> tuple[Row, ...]:
    """The names the section shows, in its order, each in an entry or on the names line. The
    budget counts the entries with `texts`, the CLI's."""
    taken = arm.winners()
    shown: list[Row] = [Row(s.name, s, True)
                        for s in sorted(taken.values(), key=lambda s: s.name) if not s.hidden]
    shown += [Row(name, None, True) for name in BUILTINS if name not in taken]
    rows, total, cut = [], 0, False
    for row in shown:
        size = _utf16_len(_row_entry(row, texts))
        cut = cut or total + size > BUDGET  # from the first that does not fit, every later one
        if not cut:
            total += size
        rows.append(Row(row.name, row.skill, not cut))
    return tuple(rows)


def section(rows: Iterable[Row], texts: Mapping[str, str]) -> str:
    """The section of `rows` from `listing`, with `texts` by id: the CLI's, or placeholders to
    show it without them (the rows keep the budget the CLI's texts gave)."""
    rows = tuple(rows)
    if not rows:
        raise CopilotIndexError(".", Refusal.NOTHING_TO_LIST)
    rest = [row.name for row in rows if not row.entry]
    names_line = texts[NAMES_LINE_PREFIX] + ", ".join(rest) + "\n" if rest else ""
    return (_HEAD + "".join(_row_entry(row, texts) for row in rows if row.entry) + names_line
            + _TAIL)


def _row_entry(row: Row, texts: Mapping[str, str]) -> str:
    if row.skill is not None:
        return _entry(row.name, _escape(row.skill.description), "project")
    # The CLI's texts are inserted as given: it writes them already escaped.
    return _entry(row.name, texts[f"builtin/{row.name}/description"], "builtin")


def _entry(name: str, description: str, location: str) -> str:
    return (f"<skill>\n  <name>{name}</name>\n  <description>{description}</description>\n"
            f"  <location>{location}</location>\n</skill>\n")


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def read_arm(arm: Path) -> Arm:
    """Every SKILL.md of the arm's roots, loaded or not. Raises CopilotIndexError on input
    the list cannot be rendered from exactly."""
    # Asked of the path as given: realpath reads absent/../arm as arm.
    if not os.path.isdir(arm):
        raise CopilotIndexError(".", Refusal.UNLISTABLE)
    real_arm = os.path.realpath(arm)
    skills = [_read_skill(real_arm, root, path) for root in ROOTS
              for path in sorted(_skill_files(real_arm, root))]
    first: dict[tuple[str, str], str] = {}
    for skill in skills:
        if isinstance(skill, Loaded):
            other = first.setdefault((skill.root, skill.name), skill.path)
            if other != skill.path:
                raise CopilotIndexError(skill.path, Refusal.SHARED_NAME,
                                        f"{skill.name} is also the name of {other}")
    return Arm(tuple(skills))


def _skill_files(real_arm: str, root: str) -> Iterator[str]:
    """The SKILL.md files the CLI loads from one root, below the arm: a folder that holds a
    SKILL.md is a skill and is not walked further, a folder whose name starts with '.' is not
    walked, and directory links are followed. A SKILL.md at the top makes the root one skill."""
    top, chain = real_arm, {real_arm}  # the real folders on the path down to the root
    is_dir = True
    for part in root.split("/"):
        try:
            # By its exact spelling: a case-insensitive volume would find `.GITHUB` too.
            found = part in os.listdir(top)
        except (FileNotFoundError, NotADirectoryError):
            found = False
        except OSError as exc:
            raise CopilotIndexError(_rel(real_arm, top), Refusal.UNLISTABLE, exc.strerror or "") from None
        if not found:
            return  # a missing root is empty
        top = os.path.join(top, part)
        is_dir = _check_entry(real_arm, top)
        real = os.path.realpath(top)
        if _above(real, chain):
            raise CopilotIndexError(_rel(real_arm, top), Refusal.LINK_CYCLE)
        chain.add(real)
    if not is_dir:
        return
    # Walked with a stack, not os.walk, which recurses once per level before Python 3.12.
    pending = [(top, frozenset(chain))]
    while pending:
        current, on_path = pending.pop()
        try:
            names = sorted(os.listdir(current))
        except OSError as exc:
            raise CopilotIndexError(_rel(real_arm, current), Refusal.UNLISTABLE, exc.strerror or "") from None
        if "SKILL.md" in names:
            path = os.path.join(current, "SKILL.md")
            _check_entry(real_arm, path)
            yield _rel(real_arm, path)
            continue
        for name in names:
            path = os.path.join(current, name)
            if _check_entry(real_arm, path):
                real = os.path.realpath(path)
                if _above(real, on_path):
                    raise CopilotIndexError(_rel(real_arm, path), Refusal.LINK_CYCLE)
                # Checked above even so: such a link is refused, though the walk does not enter it.
                if not name.startswith("."):
                    pending.append((path, on_path | {real}))


def _above(real: str, on_path: Iterable[str]) -> bool:
    """Whether the folder `real` holds, or is, a folder on the path walked down to it: walking
    it would come back."""
    return any(_inside(folder, real) for folder in on_path)


def _check_entry(real_arm: str, path: str) -> bool:
    """Refuse an entry the walk meets that leads to nothing or out of the arm, by its real
    path: a Windows junction is not a link to os.path.islink, but the walk enters it. An entry
    the OS cannot look up for another reason, such as a path too long, is refused with it.
    Whether the entry is a folder, links followed."""
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        raise CopilotIndexError(_rel(real_arm, path), Refusal.LINK_BROKEN) from None
    except OSError as exc:
        raise CopilotIndexError(_rel(real_arm, path), Refusal.UNREACHABLE, exc.strerror or "") from None
    except ValueError as exc:  # on Windows, a path over 32,767 characters
        raise CopilotIndexError(_rel(real_arm, path), Refusal.UNREACHABLE, str(exc)) from None
    if not _inside(os.path.realpath(path), real_arm):
        raise CopilotIndexError(_rel(real_arm, path), Refusal.LINK_OUTSIDE)
    return stat.S_ISDIR(st.st_mode)


def _rel(real_arm: str, path: str) -> str:
    return Path(os.path.relpath(path, real_arm)).as_posix()


def _inside(path: str, directory: str) -> bool:
    # Real paths as the OS spells them, not case-folded: a case-sensitive folder on Windows
    # can hold `ARM` beside `arm`.
    try:
        return os.path.commonpath([path, directory]) == directory
    except ValueError:  # on Windows, another drive
        return False


def _read_skill(real_arm: str, root: str, path: str) -> Loaded | NotLoaded:
    full = os.path.join(real_arm, path)
    try:
        # A FIFO would block the read: only a regular file is read.
        if not stat.S_ISREG(os.stat(full).st_mode):
            raise CopilotIndexError(path, Refusal.UNREADABLE, "not a regular file")
        data = Path(full).read_bytes()
    except OSError as exc:
        raise CopilotIndexError(path, Refusal.UNREADABLE, exc.strerror or "") from None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise CopilotIndexError(path, Refusal.NOT_UTF8) from None
    block = _yaml_text(text)
    if block is None:
        return NotLoaded(path, root, LoadError.NO_FRONTMATTER)
    try:
        fields, twice, names = _parse(block)
    except _Refused as exc:
        raise CopilotIndexError(path, exc.reason, exc.detail) from None
    if not isinstance(fields, dict):
        raise CopilotIndexError(path, Refusal.NOT_A_MAPPING)
    if "description" not in fields:
        raise CopilotIndexError(path, Refusal.NO_DESCRIPTION)
    # A root skill without a name is named after the root's folder, `skills`.
    folder = path.split("/")[-2]
    raw = fields.get("name", folder)
    # Every name given, not only the one PyYAML keeps when the key is repeated.
    for given in names if "name" in fields else [folder]:
        if any(unicodedata.category(c) == "Cc" and c not in "\t\n\r" for c in given):
            raise CopilotIndexError(path, Refusal.CONTROL_IN_NAME)
        if " " in given.strip():
            raise CopilotIndexError(path, Refusal.SPACE_IN_NAME)
    error = _load_error(fields, raw, twice)
    if error is not None:
        return NotLoaded(path, root, error)
    return Loaded(path, root, raw.strip(), fields["description"],
                  fields.get("disable-model-invocation") is True)


def _load_error(fields: dict, raw: object, twice: bool) -> LoadError | None:
    if twice:
        return LoadError.KEY_TWICE
    if not isinstance(raw, str):
        return LoadError.NAME_NOT_STRING
    name = raw.strip()
    if len(name) > NAME_LIMIT or not _NAME.fullmatch(name):
        return LoadError.BAD_NAME
    description = fields["description"]
    if not isinstance(description, str):
        return LoadError.DESCRIPTION_NOT_STRING
    if _utf16_len(description) > DESCRIPTION_LIMIT:
        return LoadError.DESCRIPTION_TOO_LONG
    if any(key in fields and not isinstance(fields[key], bool) for key in _FLAGS):
        return LoadError.FLAG_NOT_BOOLEAN
    tools = fields.get("allowed-tools", "")
    if not (isinstance(tools, str) or isinstance(tools, list) and all(isinstance(t, str) for t in tools)):
        return LoadError.ALLOWED_TOOLS
    if not isinstance(fields.get("argument-hint"), (str, type(None))):
        return LoadError.ARGUMENT_HINT
    return None


def _yaml_text(text: str) -> str | None:
    """The YAML between the fences, or None when the file has no frontmatter: a first line,
    after an optional byte order mark, that is `---`, and a later line that is `---`, each
    allowed to end in spaces or tabs. The text is the lines between, without the line break
    (LF or CRLF) that ends the last of them."""
    lines = text.removeprefix("\ufeff").split("\n")
    # Each line but the last ended with LF; a CR before it made the end a CRLF.
    bare = [line[:-1] if i < len(lines) - 1 and line.endswith("\r") else line
            for i, line in enumerate(lines)]
    if not _FENCE.fullmatch(bare[0]):
        return None
    for end in range(1, len(lines)):
        if _FENCE.fullmatch(bare[end]):
            return "\n".join(lines[1:end - 1] + bare[end - 1:end]) if end > 1 else ""
    return None


# What PyYAML raises on input it cannot read or build, besides YAMLError: ValueError for an
# escape past U+10FFFF and for frontmatter.Unwalkable, TypeError for `!!timestamp {...}`.
_PYYAML_FAILURES = (yaml.YAMLError, ArithmeticError, AttributeError, LookupError, TypeError, ValueError)


def _parse(block: str) -> tuple[object, bool, list[str]]:
    """(the value PyYAML builds, whether a key is given twice, each string given as `name`).
    Raises _Refused on YAML the CLI may read otherwise."""
    if any(line_break in block for line_break in _UNICODE_LINE_BREAKS):
        raise _Refused(Refusal.UNICODE_LINE_BREAK, "")
    try:
        _check_flow_colons(block)
        directive = any(isinstance(token, yaml.DirectiveToken)
                        for token in yaml.scan(block, Loader=yaml.SafeLoader))
        loader = _Composer(block)
        try:
            node = loader.get_single_node()
        finally:
            loader.dispose()
    except HermesIndexError:
        raise _Refused(Refusal.FLOW_COLON, "") from None
    except _PYYAML_FAILURES as exc:
        raise _Refused(Refusal.UNREADABLE_YAML, _problem(exc)) from None
    if directive:
        raise _Refused(Refusal.DIRECTIVE, "")
    _check_nodes(node, loader.explicit_tags)
    try:
        repeated = _repeats(node, loader)
        value, _, _ = _load(block, "pyyaml")
    except _PYYAML_FAILURES as exc:
        raise _Refused(Refusal.UNREADABLE_YAML, _problem(exc)) from None
    names = [v.value for k, v in (node.value if isinstance(node, yaml.MappingNode) else [])
             if k.tag == _STR and k.value == "name" and isinstance(v, yaml.ScalarNode) and v.tag == _STR]
    return value, repeated, names


def _problem(exc: Exception) -> str:
    """A parse error by its kind and line: PyYAML's message may quote the file."""
    mark = getattr(exc, "problem_mark", None)
    return type(exc).__name__ + (f" on line {mark.line + 2} of the file" if mark is not None else "")


class _Composer(_PyYAMLLoader):
    """Composes the node graph and keeps the tag each node was given explicitly, which the
    node does not record."""

    def __init__(self, stream: str):
        super().__init__(stream)
        self.explicit_tags: dict[int, str] = {}

    def compose_node(self, parent, index):
        event = self.peek_event()
        node = super().compose_node(parent, index)
        tag = getattr(event, "tag", None)  # an alias has none, and is its anchor's node
        if tag is not None:
            self.explicit_tags[id(node)] = tag
        return node


def _check_nodes(node: yaml.Node | None, explicit: Mapping[int, str]) -> None:
    """Refuse, anywhere in the document, a surrogate escape and a merge key; and in the value
    of a key the CLI checks, at any depth, an explicit tag other than !!str and a plain scalar
    PyYAML (YAML 1.1) types differently from the YAML 1.2 core schema."""
    for n in _nodes(node):
        if isinstance(n, yaml.ScalarNode) and _SURROGATE.search(n.value):
            raise _Refused(Refusal.SURROGATE, _line(n))
        tag = explicit.get(id(n))
        # `!!bool yes`, or `!!bool {=: yes}`: true to PyYAML, no boolean to YAML 1.2.
        if tag in _CORE and not (isinstance(n, yaml.ScalarNode) and _CORE[tag].fullmatch(n.value)):
            raise _Refused(Refusal.EXPLICIT_TAG, _line(n))
        merges = [k for k, _ in n.value if k.tag == _MERGE] if isinstance(n, yaml.MappingNode) else []
        if merges:
            raise _Refused(Refusal.MERGE_KEY, _line(merges[0]))
    if not isinstance(node, yaml.MappingNode):
        return
    for key, value in node.value:
        # By its text, whatever its tag: PyYAML builds `!!value name` as the key `name`.
        if not (isinstance(key, yaml.ScalarNode) and key.value in _CHECKED):
            continue
        if explicit.get(id(key), _STR) != _STR:
            raise _Refused(Refusal.EXPLICIT_TAG, _line(key))
        for n in _nodes(value):
            tag, line = explicit.get(id(n)), _line(n)
            if tag is not None and tag != _STR:
                raise _Refused(Refusal.EXPLICIT_TAG, line)
            if isinstance(n, yaml.ScalarNode) and tag is None and n.style is None:
                pyyaml = _PYYAML.resolve(yaml.ScalarNode, n.value, (True, False))
                if pyyaml != _core_tag(n.value):
                    reason = Refusal.YAML11_BOOLEAN if pyyaml == _TAG + "bool" else Refusal.YAML11_TYPE
                    raise _Refused(reason, line)


def _line(node: yaml.Node) -> str:
    return f"line {node.start_mark.line + 2} of the file"  # the block starts on file line 2


def _repeats(node: yaml.Node | None, loader: "_Composer") -> bool:
    """Whether a mapping of the document repeats a key. PyYAML compares keys as the Python
    values it builds; YAML 1.2 by type and value, a plain key typed by the core schema. When
    the two group any mapping's keys differently, _Refused."""
    repeated = False
    for n in _nodes(node):
        if isinstance(n, yaml.MappingNode):
            # PyYAML builds every key or fails: a key that is not a scalar is unhashable.
            pyyaml = _groups(_built_key(loader, k) for k, _ in n.value)
            yaml12 = _groups(_yaml12_key(k, loader.explicit_tags) for k, _ in n.value)
            if pyyaml != yaml12:
                first = min(i for i in range(len(n.value)) if pyyaml[i] != yaml12[i])
                raise _Refused(Refusal.KEYS_COMPARED_DIFFERENTLY, _line(n.value[first][0]))
            repeated |= any(first != i for i, first in enumerate(pyyaml))
    return repeated


def _groups(keys: Iterable[object]) -> list[int]:
    """For each key, by position, the position of the first key equal to it."""
    first: dict[object, int] = {}
    return [first.setdefault(key, i) for i, key in enumerate(keys)]


def _yaml12_key(node: yaml.Node, explicit: Mapping[int, str]) -> tuple[str, object]:
    """A key as YAML 1.2 compares it: its tag, and its value in that tag's canonical form."""
    tag, text = explicit.get(id(node)), node.value
    if tag == "!" or (tag is None and node.style is not None):
        return _STR, text  # quoted, or the non-specific tag: a string
    if tag is None:
        tag = _core_tag(text)
    elif tag not in _CORE:
        return tag, text  # a tag the core schema does not build: compared as written
    if tag == _TAG + "int":
        base = 8 if text.startswith("0o") else 16 if text.startswith("0x") else 10
        return tag, int(text[2:] if base != 10 else text, base)
    if tag == _TAG + "float":
        bare = text.lower().lstrip("+")
        if "inf" in bare or "nan" in bare:
            return tag, bare
        try:
            # By its decimal value: two spellings a binary float rounds to one stay apart.
            return tag, Decimal(text)
        except ArithmeticError:  # an exponent beyond Decimal's range: compared as written
            return tag, text
    if tag == _TAG + "bool":
        return tag, text.lower() == "true"
    return tag, None if tag == _TAG + "null" else text


def _nodes(node: yaml.Node | None) -> Iterator[yaml.Node]:
    """Each node of the graph once, keys included; an alias is its anchor's node."""
    seen: set[int] = set()
    pending = [node] if node is not None else []
    while pending:
        n = pending.pop()
        if id(n) in seen:
            continue
        seen.add(id(n))
        yield n
        if isinstance(n, yaml.MappingNode):
            pending += [x for pair in n.value for x in pair]
        elif isinstance(n, yaml.SequenceNode):
            pending += n.value


_PYYAML = yaml.resolver.Resolver()
# The YAML 1.2 core schema's tag resolution (YAML 1.2.2, section 10.3.2), in its order.
_CORE = {_TAG + tag: re.compile(pattern) for tag, pattern in (
    ("null", r"null|Null|NULL|~|"),
    ("bool", r"true|True|TRUE|false|False|FALSE"),
    ("int", r"[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+"),
    ("float", r"[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?"
              r"|[-+]?(?:\.inf|\.Inf|\.INF)|\.nan|\.NaN|\.NAN"),
)}


def _core_tag(value: str) -> str:
    return next((tag for tag, pattern in _CORE.items() if pattern.fullmatch(value)), _STR)
