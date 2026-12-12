"""The skill index Hermes Agent shows its model, for one trusted project skills directory.

Ported from NousResearch/hermes-agent at HERMES_COMMIT, the commit the hermes host profile
pins:

- the walk: `iter_skill_index_files` in agent/skill_utils.py;
- reading a SKILL.md: `_parse_skill_file` and `_build_snapshot_entry` in agent/prompt_builder.py,
  `parse_frontmatter`, `extract_skill_description` and `clip_skill_description` in
  agent/skill_utils.py;
- the index: `_label_visible_entries` and `_render_skills_index` in agent/prompt_builder.py.

The quarantine is not ported: `quarantined` runs Hermes's own scanner, exported from the pinned
commit. The index is the one a session shows that is not one-shot, with no tool filter, no
compact categories, no disabled skills and no other skills installed.

The scan and the index read one private copy of the skills directory, made by `snapshot`, so a
change to the directory while they run cannot list a skill the scan did not see.

Input this port cannot render exactly as Hermes does raises HermesIndexError, and the command
exits 2: a listed SKILL.md that cannot be read or is not UTF-8, has no frontmatter, or whose
frontmatter is not a YAML mapping (Hermes then falls back to its own error handling); YAML that Hermes's parser
(ruamel.yaml 0.18.16 in YAML 1.1 mode) reads differently from PyYAML, as far as known, or that
PyYAML cannot read; a listed skill that sets `platforms`, `environments`, `requires_apps` or a
Hermes condition key, which make the index depend on the machine or the session; a name another
listed skill also answers to; a link that leads out of the tree, into a cycle or to nothing; a
directory the walk cannot list, the root included; an entry it cannot look up, such as a link
into a loop of links; and a file in a skill's folder that is not a
regular file, directory or link.
"""
import datetime
import json
import os
import re
import stat
import subprocess
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..files import inside as _inside
from ..frontmatter import _load, _WrittenInt
from .hermes_source import HERMES_COMMIT, HermesIndexError, HermesSource  # noqa: F401 (re-exported)


@dataclass(frozen=True)
class Skill:
    path: str  # the SKILL.md below the root, '/'-separated
    name: str  # the name the index lists
    category: str
    description: str  # as the index shows it, after the 60-character cut


# agent/skill_utils.py
EXCLUDED_SKILL_DIRS = frozenset((
    ".git", ".github", ".hub", ".archive", ".curator_backups", ".locks", ".hermes-dist",
    ".venv", "venv", "node_modules", "site-packages", "__pycache__",
    ".tox", ".nox", ".pytest_cache", ".mypy_cache", ".ruff_cache",
))
SKILL_SUPPORT_DIRS = frozenset(("references", "templates", "assets", "scripts"))
SKILL_PROMPT_DESC_LIMIT = 60
_LAST_WHITESPACE_RE = re.compile(r"\s\S*$")
_CLIP_TRAIL_RE = re.compile(r"[\s.,;:\-\u2013\u2014(/]+$")
_FENCE_END_RE = re.compile(r"\n---\s*\n")
# YAML 1.1 line breaks besides \n and \r: Hermes's C parser, its pure-Python parser and PyYAML
# each read them differently, and a failure of both of Hermes's sends it to splitting lines.
_LINE_BREAKS = ("\x85", "\u2028", "\u2029")
_GATE_KEYS = ("platforms", "environments", "requires_apps")
_CONDITION_KEYS = ("fallback_for_toolsets", "requires_toolsets", "fallback_for_tools", "requires_tools",
                   "session_platforms")


def skill_files(root: Path) -> list[str]:
    """The SKILL.md files Hermes finds below `root`, '/'-separated, in Hermes's order.
    Excluded directories are pruned, and so are support directories inside a skill. Links
    are followed, as Hermes follows them. Then each skill's whole folder, which Hermes's
    scanner reads, is walked too. A link that leads out of the tree, or a directory link into
    its own path, raises HermesIndexError: the first would read files from elsewhere, the
    second never ends."""
    return _survey(os.path.realpath(root)).found


@dataclass
class _Survey:
    """What Hermes reads below a root, each path relative to the root's real path: the
    directories, the files and the links (location: target), by their real locations."""
    found: list[str]
    dirs: set[str] = field(default_factory=set)
    files: set[str] = field(default_factory=set)
    links: dict[str, str] = field(default_factory=dict)

    def visit(self, real_root: str, current: str, dirs: list[str], files: Iterable[str]) -> None:
        """Note the directory `current`, the links among `dirs`, and `files`, which are read."""
        here = os.path.realpath(current)
        self.dirs.add(_rel(real_root, here))
        for name in [*dirs, *files]:
            path = os.path.join(current, name)
            rel = _rel(real_root, os.path.join(here, name))
            to_file = False  # a link to a regular file
            try:
                is_link = stat.S_ISLNK(os.lstat(path).st_mode)
                if is_link:
                    # Asked of the OS: realpath reads absent/../x as x even where absent does not
                    # exist, and the copy would then make a link Hermes cannot read readable.
                    try:
                        to_file = stat.S_ISREG(os.stat(path).st_mode)
                    except (FileNotFoundError, NotADirectoryError):
                        raise HermesIndexError(f"{rel}: cannot be read: the link leads to nothing") from None
            except OSError as exc:  # such as a loop of links, or a folder without the right to search
                raise _unpassable("cannot look up", exc.strerror, rel) from None
            except ValueError as exc:  # a path too long for Windows
                raise _unpassable("cannot look up", exc, rel) from None
            if is_link:
                target = os.path.realpath(path)
                self.links[rel] = _rel(real_root, target)
                if name not in dirs and to_file:
                    self.files.add(_rel(real_root, target))
            elif name not in dirs:
                self.files.add(rel)


def _survey(real_root: str) -> _Survey:
    found = []
    survey = _Survey(found)
    for current, dirs, files in _walk(real_root, real_root, prune=True):
        skill_md = [name for name in files if name == "SKILL.md"]
        for name in skill_md:
            _check_file(real_root, os.path.join(current, name))
            found.append(os.path.relpath(os.path.join(current, name), real_root))
        survey.visit(real_root, current, dirs, skill_md)
    found.sort()  # Hermes sorts the native paths: on Windows, a0 then comes before a.
    for path in found:
        for current, dirs, files in _walk(real_root, os.path.join(real_root, os.path.dirname(path)), prune=False):
            for name in files:
                _check_file(real_root, os.path.join(current, name))
            survey.visit(real_root, current, dirs, files)
    found[:] = [Path(path).as_posix() for path in found]
    return survey


def _walk(real_root: str, top: str, prune: bool) -> Iterator[tuple[str, list[str], list[str]]]:
    """os.walk from `top`, following links, pruned as Hermes prunes when `prune` is set. It
    refuses a directory outside `real_root`, and one whose real path is already on the path
    walked down to it, which would repeat forever; two links to one directory are fine."""
    above = {top: frozenset([os.path.realpath(top)])}
    def unlisted(exc: OSError) -> None:
        raise _unpassable("cannot list", exc.strerror, _rel(real_root, exc.filename))

    for current, dirs, files in os.walk(top, onerror=unlisted, followlinks=True):
        if prune:
            has_skill_md = "SKILL.md" in files
            dirs[:] = [d for d in dirs if d not in EXCLUDED_SKILL_DIRS
                       and not (has_skill_md and d in SKILL_SUPPORT_DIRS)]
        on_path = above.pop(current)
        for name in dirs:
            path = os.path.join(current, name)
            try:
                # os.walk hands only an OSError to onerror: the ValueError Python raises for a
                # path too long for Windows would end the walk with a traceback when it lists
                # this folder, so the path is passed to the OS here first.
                os.lstat(path)
            except OSError:  # refused with the reason where the survey looks up current's entries
                pass
            except ValueError as exc:
                raise _unpassable("cannot list", exc, _rel(real_root, path)) from None
            try:
                real = os.path.realpath(path)
            except OSError as exc:  # such as a path through a junction that Windows refuses
                raise HermesIndexError(f"cannot list ({exc.strerror}): {_rel(real_root, path)}") from None
            if not _inside(real, real_root):
                raise HermesIndexError(f"{_rel(real_root, path)}: the link leads out of the skills directory")
            if real in on_path:
                raise HermesIndexError(f"{_rel(real_root, path)}: the link leads into its own path, a cycle")
            above[path] = on_path | {real}
        yield current, dirs, files


def _unpassable(failed: str, reason: ValueError | str | None, rel: str) -> HermesIndexError:
    # The reason before the path, which can be too long to show: a message is cut short.
    return HermesIndexError(f"{failed} ({reason}): {rel}")


def _check_file(real_root: str, path: str) -> None:
    if os.path.islink(path) and not _inside(os.path.realpath(path), real_root):
        raise HermesIndexError(f"{_rel(real_root, path)}: the link leads out of the skills directory")


@dataclass(frozen=True)
class Snapshot:
    """A private copy of a skills directory, made by `snapshot`."""
    root: Path  # named as the directory copied: a SKILL.md at the root is named after it
    files: tuple[str, ...]  # its SKILL.md files, as `skill_files` gives them


@contextmanager
def snapshot(root: Path) -> Iterator[Snapshot]:
    """A private copy of what Hermes reads below `root`, removed on exit: the directories the
    walk visits, each SKILL.md it finds, and every file and link in those skills' folders.
    Files keep their bytes and permission bits, which the scanner checks; each link is made
    again at its place in the copy, to the same place in the copy. A file that is not a
    regular file, directory or link raises HermesIndexError, as do the walk's refusals, a
    directory that changes while it is copied, and a folder, file or link of the copy that
    cannot be made, such as one whose path is too long where its source's is not."""
    real_root = os.path.realpath(root)
    survey = _survey(real_root)
    with tempfile.TemporaryDirectory(prefix="skillchecker-skills-") as tmp:
        top = os.path.join(tmp, os.path.basename(real_root))
        for d in survey.dirs:  # "." among them: the copy's top too
            try:
                os.makedirs(os.path.join(top, d), exist_ok=True)
            except OSError as exc:
                raise _unpassable("cannot copy", exc.strerror, d) from None
            except ValueError as exc:  # a copy's path too long for Windows, where its source's fits
                raise _unpassable("cannot copy", exc, d) from None
        for f in survey.files:
            _copy(real_root, f, os.path.join(top, f))
        for at, target in survey.links.items():
            link, target = os.path.join(top, at), os.path.join(top, target)
            try:
                os.symlink(os.path.relpath(target, os.path.dirname(link)), link,
                           target_is_directory=os.path.isdir(target))
            except OSError as exc:
                raise _unpassable("cannot copy", exc.strerror, at) from None
            except ValueError as exc:
                raise _unpassable("cannot copy", exc, at) from None
        files = skill_files(Path(top))
        if files != survey.found:
            raise HermesIndexError("the skills directory changed while it was copied")
        yield Snapshot(Path(top), tuple(files))


# A FIFO opens at once, to be refused, instead of waiting for a writer.
_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)


def _open_below(real_root: str, rel: str) -> int:
    """Open the file `rel` below `real_root` one directory at a time, each directory opened
    from the one before it and refused when it is a link: every directory on a surveyed path
    is real, so one replaced since the survey cannot lead the read elsewhere. Windows has no
    such call, and opens the path."""
    if os.open not in os.supports_dir_fd:
        return os.open(os.path.join(real_root, rel), _OPEN_FLAGS)
    *parents, name = rel.split("/")
    fd = os.open(real_root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for parent in parents:
            child = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return os.open(name, _OPEN_FLAGS, dir_fd=fd)
    finally:
        os.close(fd)


def _copy(real_root: str, rel: str, to: str) -> None:
    try:
        fd = _open_below(real_root, rel)
        with open(fd, "rb") as source:
            mode = os.fstat(fd).st_mode
            if not stat.S_ISREG(mode):
                raise HermesIndexError(f"{rel}: not a regular file, directory or link")
            data = source.read()
    except OSError as exc:
        raise HermesIndexError(f"{rel}: cannot be read: {exc.strerror}") from None
    except ValueError as exc:  # a path too long for Windows
        raise _unpassable("cannot copy", exc, rel) from None
    # The copy's path is longer than the source's: it can be too long where the source's is not.
    try:
        os.makedirs(os.path.dirname(to), exist_ok=True)
        with open(to, "xb") as copy:
            copy.write(data)
        os.chmod(to, stat.S_IMODE(mode))
    except OSError as exc:
        raise _unpassable("cannot copy", exc.strerror, rel) from None
    except ValueError as exc:
        raise _unpassable("cannot copy", exc, rel) from None


def _rel(real_root: str, path: str) -> str:
    return Path(os.path.relpath(path, real_root)).as_posix()


@dataclass(frozen=True)
class Scan:
    """Hermes's verdict on each skill of a snapshot, made by `quarantined`: one of safe,
    caution and dangerous for each SKILL.md path in `snapshot.files`."""
    snapshot: Snapshot
    verdicts: Mapping[str, str]

    def __post_init__(self) -> None:
        if set(self.verdicts) != set(self.snapshot.files) or not all(
                isinstance(verdict, str) and verdict in _VERDICTS for verdict in self.verdicts.values()):
            raise HermesIndexError("the scan does not give one known verdict for each skill")

    @property
    def hidden(self) -> frozenset[str]:
        """The SKILL.md files Hermes quarantines: their folder's verdict is dangerous."""
        return frozenset(path for path, verdict in self.verdicts.items() if verdict == "dangerous")


def read_skills(scan: Scan) -> list[Skill]:
    """The skills of the scanned snapshot the index lists: all but the quarantined, which are
    not read. Hermes drops a quarantined skill before it reads its frontmatter, so its
    frontmatter and its name cannot stop the index."""
    root, hidden, skills = scan.snapshot.root, scan.hidden, []
    for path in scan.snapshot.files:
        if path in hidden:
            continue
        try:
            skills.append(_read_skill(root, path))
        except HermesIndexError as exc:
            raise HermesIndexError(f"{path}: {exc}") from None
    _check_names(skills, Path(os.path.realpath(root)).name)
    return skills


def _read_skill(root: Path, path: str) -> Skill:
    try:
        text = (root / path).read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HermesIndexError("not UTF-8 text") from None
    except OSError as exc:
        raise HermesIndexError(f"cannot be read: {exc.strerror}") from None
    # Path.read_text, which Hermes uses, reads with universal newlines.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    frontmatter = _frontmatter(text)
    for key in _GATE_KEYS:
        if key in frontmatter:
            raise HermesIndexError(f"sets {key}, which makes the index depend on the machine")
    metadata = frontmatter.get("metadata")
    hermes = metadata.get("hermes") if isinstance(metadata, dict) else None
    for key in _CONDITION_KEYS:
        if isinstance(hermes, dict) and key in hermes:
            raise HermesIndexError(f"sets metadata.hermes.{key}, which makes the index depend on "
                                   "the session")
    parts = path.split("/")
    folder = parts[-2] if len(parts) > 1 else Path(os.path.realpath(root)).name
    name = _shown("name", frontmatter.get("name", folder)) or folder
    raw = frontmatter.get("description", "")
    description = clip_skill_description(_shown("description", raw).strip().strip("'\"") if raw else "")
    category = "general" if len(parts) < 2 else "/".join(parts[:-2]) if len(parts) > 2 else parts[0]
    return Skill(path, name, category, description)


def _frontmatter(text: str) -> dict:
    """agent/skill_utils.py parse_frontmatter, read with PyYAML, for what Hermes's parser
    reads the same way."""
    text = text.removeprefix("\ufeff")
    end = _FENCE_END_RE.search(text[3:]) if text.startswith("---") else None
    if end is None:
        raise HermesIndexError("has no frontmatter")
    block = text[3:end.start() + 3]
    if any(line_break in block for line_break in _LINE_BREAKS):
        raise HermesIndexError("frontmatter has a Unicode line break (U+0085, U+2028 or U+2029), which "
                               "Hermes's parsers read differently")
    try:
        # Before PyYAML builds a value: some explicit tags make its constructors crash.
        _check_flow_colons(block)
        _check_scalars(yaml.parse(block, Loader=yaml.SafeLoader))
        value, _, repeats = _load(block, "pyyaml")
        loader = yaml.SafeLoader(block)
        try:
            node, directive = loader.get_single_node(), loader.yaml_version
        finally:
            loader.dispose()
    except yaml.YAMLError as exc:
        raise HermesIndexError(f"frontmatter is not valid YAML: {getattr(exc, 'problem', None) or exc}") from None
    except (ValueError, OverflowError) as exc:  # frontmatter.Unwalkable, or chr() of an escape
        raise HermesIndexError(f"frontmatter is not valid YAML: {exc}") from None
    if not isinstance(value, dict):
        raise HermesIndexError("frontmatter is not a YAML mapping")
    if repeats:
        raise HermesIndexError(f"frontmatter repeats the key {'.'.join(map(str, repeats[0][0]))}, "
                               "which Hermes's parser rejects")
    if directive is not None:
        raise HermesIndexError("frontmatter has a %YAML directive, which Hermes's parser does not follow")
    _check_merges(node)
    return value


# ruamel.yaml 0.18.16 (Hermes pins it), VersionedResolver, its YAML 1.1 rows in its order:
# (tag, pattern, first characters). PyYAML's YAML 1.1 table differs: ruamel reads y and n as
# booleans, 1e3 as a float, and ._ as a float it then fails to build.
_RUAMEL_YAML11 = [(tag, re.compile(f"^(?:{pattern})$"), first) for tag, pattern, first in (
    ("bool", r"y|Y|yes|Yes|YES|n|N|no|No|NO|true|True|TRUE|false|False|FALSE|on|On|ON|off|Off|OFF",
     "yYnNtTfFoO"),
    ("float", r"[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+]?[0-9]+)?|[-+]?(?:[0-9][0-9_]*)(?:[eE][-+]?[0-9]+)"
              r"|\.[0-9_]+(?:[eE][-+][0-9]+)?|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*"
              r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)", "-+0123456789."),
    ("int", r"[-+]?0b[0-1_]+|[-+]?0?[0-7_]+|[-+]?(?:0|[1-9][0-9_]*)|[-+]?0x[0-9a-fA-F_]+"
            r"|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+", "-+0123456789"),
    ("merge", r"<<", "<"),
    ("null", r"~|null|Null|NULL|", ("~", "n", "N", "")),
    ("timestamp", r"[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
                  r"|[0-9][0-9][0-9][0-9]-[0-9][0-9]?-[0-9][0-9]?(?:[Tt]|[ \t]+)[0-9][0-9]?"
                  r":[0-9][0-9]:[0-9][0-9](?:\.[0-9]*)?(?:[ \t]*(?:Z|[-+][0-9][0-9]?(?::[0-9][0-9])?))?",
     "0123456789"),
    ("value", r"=", "="),
    ("yaml", r"!|&|\*", "!&*"),
)]
_PYYAML = yaml.resolver.Resolver()
_STR = "tag:yaml.org,2002:str"


def _ruamel_tag(value: str) -> str:
    first = value[:1]
    for tag, pattern, firsts in _RUAMEL_YAML11:
        if first in firsts and pattern.match(value):
            return f"tag:yaml.org,2002:{tag}"
    return _STR


# A timestamp's fraction of a second: PyYAML keeps 6 digits, ruamel rounds to 6.
_FRACTION_RE = re.compile(r":[0-9][0-9]\.([0-9]*)")


def _check_scalars(events: Iterable[yaml.Event]) -> None:
    """Refuse an explicit tag other than !!str, and a plain scalar the two parsers build
    differently: one they type differently, or a timestamp with more than 6 digits of a
    second."""
    for event in events:
        tag, line = getattr(event, "tag", None), event.start_mark.line + 1
        is_scalar = isinstance(event, yaml.ScalarEvent)
        if tag is not None and not (is_scalar and tag == _STR):
            raise HermesIndexError(f"frontmatter tags a value on line {line}; only !!str reads the same "
                                   "in Hermes's parser")
        if not is_scalar or tag is not None or not event.implicit[0]:
            continue  # tagged !!str or quoted: a string in both parsers
        ruamel = _ruamel_tag(event.value)
        if ruamel != _PYYAML.resolve(yaml.ScalarNode, event.value, (True, False)):
            raise HermesIndexError(f"frontmatter has a plain scalar on line {line} that Hermes's YAML 1.1 "
                                   "parser reads as another type; quote it")
        fraction = _FRACTION_RE.search(event.value)
        if ruamel.endswith(":timestamp") and fraction and len(fraction.group(1)) > 6:
            raise HermesIndexError(f"frontmatter has a timestamp on line {line} with more than 6 digits of a "
                                   "second, which Hermes's parser rounds; quote it")


def _check_merges(node: yaml.Node | None) -> None:
    """Refuse a merge of several mappings, whose winner differs between PyYAML versions."""
    seen: set[int] = set()
    pending = [node] if node is not None else []
    while pending:
        n = pending.pop()
        if id(n) in seen:
            continue
        seen.add(id(n))
        if isinstance(n, yaml.MappingNode):
            for key, value in n.value:
                if key.tag == "tag:yaml.org,2002:merge" and isinstance(value, yaml.SequenceNode):
                    raise HermesIndexError(f"frontmatter merges several mappings on line "
                                           f"{key.start_mark.line + 1}")
                pending += [key, value]
        elif isinstance(n, yaml.SequenceNode):
            pending += n.value


_FLOW_STARTS = (yaml.FlowMappingStartToken, yaml.FlowSequenceStartToken)
_FLOW_ENDS = (yaml.FlowMappingEndToken, yaml.FlowSequenceEndToken)


def _check_flow_colons(block: str) -> None:
    """Refuse a plain scalar in a flow collection followed by ':' and a flow indicator, as in
    `{tags:[release]}`. PyYAML reads the ':' as the value indicator; ruamel keeps it in the
    scalar, and then reads another value or fails."""
    depth, previous = 0, None
    for token in yaml.scan(block, Loader=yaml.SafeLoader):
        depth += isinstance(token, _FLOW_STARTS) - isinstance(token, _FLOW_ENDS)
        after = block[token.end_mark.index:token.end_mark.index + 1]
        if (depth and isinstance(token, yaml.ValueToken) and isinstance(previous, yaml.ScalarToken)
                and previous.plain and after and after in ",[]{}"):
            raise HermesIndexError(f"frontmatter has a ':' on line {token.start_mark.line + 1} that a flow "
                                   "indicator follows, which Hermes's parser reads differently; add a space")
        previous = token


# Values whose str() both parsers build alike once their tags agree.
_SCALARS = (str, int, float, bool, type(None), datetime.date)


def _shown(field: str, value: object) -> str:
    if not isinstance(value, _SCALARS):
        raise HermesIndexError(f"{field} is a {type(value).__name__}, not a scalar")
    if isinstance(value, _WrittenInt):  # it prints here, but Hermes's own str() raises
        raise HermesIndexError(f"{field} is an integer with more digits than Python prints")
    return str(value)


def clip_skill_description(desc: str) -> str:
    """agent/skill_utils.py clip_skill_description."""
    if len(desc) <= SKILL_PROMPT_DESC_LIMIT:
        return desc
    head = desc[:SKILL_PROMPT_DESC_LIMIT - 2]
    boundary = _LAST_WHITESPACE_RE.search(head)
    if not boundary or boundary.start() == 0:
        return desc[:SKILL_PROMPT_DESC_LIMIT - 3] + "..."
    return _CLIP_TRAIL_RE.sub("", head[:boundary.start()]) + "..."


def _check_names(skills: list[Skill], root_name: str) -> None:
    """Hermes resolves a skill by its name, its folder name and its folder's path below the
    root. A skill is listed under its name only if no other skill answers to that name."""
    owners: dict[str, list[str]] = {}
    for skill in skills:
        folder = skill.path.rpartition("/")[0] or "."
        for alias in {skill.name, root_name if folder == "." else folder.rpartition("/")[2], folder}:
            owners.setdefault(alias, []).append(skill.path)
    for skill in skills:
        if len(owners[skill.name]) > 1:
            others = ", ".join(p for p in owners[skill.name] if p != skill.path)
            raise HermesIndexError(f"{skill.path}: its name {skill.name!r} is shared with {others}")


def render_index(skills: Iterable[Skill]) -> str:
    """The `## Skills` block of the system prompt; "" when no skill is listed."""
    by_category: dict[str, list[tuple[str, str]]] = {}
    for skill in skills:
        by_category.setdefault(skill.category or "general", []).append(
            (skill.name, f"[project] {skill.description}".strip()))
    if not by_category:
        return ""
    lines = []
    for category in sorted(by_category):
        rows = sorted(by_category[category], key=lambda row: row[0])
        indent = "  " if len(rows) == 1 else "    "
        if len(rows) > 1:
            lines.append(f"  {category}:")
        lines.extend(f"{indent}- {name}: {desc}" for name, desc in rows)
    return (
        "## Skills\n"
        "Before replying, scan the skills below. If a skill matches or is even partially relevant to your "
        "task, you MUST load it with skill_view(name) and follow its instructions. Err on the side of "
        "loading — it is always better to have context you don't need than to miss critical steps, pitfalls, "
        "or established workflows. Skills contain specialized knowledge — API endpoints, tool-specific "
        "commands, and proven workflows that outperform general-purpose approaches. Load the skill "
        "even if you think you could handle the task with basic tools like web_search or terminal. "
        "Skills also encode the user's preferred approach, conventions, and quality standards for tasks like "
        "code review, planning, and testing — load them even for tasks you already know how to do, because "
        "the skill defines how it should be done here.\n"
        "If a skill has issues, fix it with skill_manage(action='patch').\n"
        "After difficult/iterative tasks, offer to save as a skill. If a skill you loaded was missing steps, "
        "had wrong commands, or needed pitfalls you discovered, update it before finishing.\n"
        "\n"
        "<available_skills>\n"
        + "\n".join(lines) + "\n"
        "</available_skills>\n\n"
        "Only proceed without loading a skill if genuinely none are relevant to the task."
    )


# Runs in the child, under Hermes's interpreter: reads {"root", "dirs"} from stdin, the skill
# folders in Hermes's order, and prints {dir: verdict}. The module must come from the export, not
# from an installed copy of Hermes; at the pin it imports datetime.UTC, new in Python 3.11. The
# loop is agent/skill_utils.py is_quarantined_project_skill: one verdict per resolved folder,
# from scan_skill_cached, whose cache, keyed by the folder's content, a later folder with the
# same files reuses. Its digest reads every file and encodes every name, so a folder Hermes
# cannot read fails here too; Hermes would then hide the skill, and the run exits 2.
_SCAN = r"""
import json, os, sys
from pathlib import Path
src, cache = os.path.realpath(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, src)
try:
    from tools import skills_guard
except ImportError:
    if sys.version_info < (3, 11):
        sys.exit("the Hermes scanner at the pin needs Python 3.11 or later")
    raise
if not os.path.realpath(skills_guard.__file__).startswith(src + os.sep):
    raise ImportError("tools.skills_guard does not come from the export")
job = json.load(sys.stdin)
by_folder, verdicts = {}, {}
for d in job["dirs"]:
    skill_dir = Path(job["root"], d)
    try:
        key = str(skill_dir.resolve())
    except OSError:
        key = str(skill_dir)
    if key not in by_folder:
        try:
            result, _ = skills_guard.scan_skill_cached(skill_dir, source="project-local", cache_dir=cache)
        except Exception as exc:
            sys.exit(f"{d}: {type(exc).__name__}: {exc}")
        by_folder[key] = result.verdict
    verdicts[d] = by_folder[key]
json.dump(verdicts, sys.stdout)
"""
_VERDICTS = frozenset({"safe", "caution", "dangerous"})


def _scanner_code(path: str) -> bool:
    """The files of the pinned commit the scan exports: its Python code, without the tests."""
    return path.endswith(".py") and not path.startswith("tests/")


def quarantined(snap: Snapshot, hermes: HermesSource, python: str) -> Scan:
    """The verdict of Hermes's scanner on each skill of `snap`, as Hermes's
    `is_quarantined_project_skill` takes it. The scanner runs under `python`, an interpreter
    for Hermes, from a fresh export of the pinned commit, in a child process with an empty
    environment, so it sees no key."""
    dirs = {path: path.rpartition("/")[0] or "." for path in snap.files}
    env = {"PYTHONDONTWRITEBYTECODE": "1"}
    if os.name == "nt":
        env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
    job = json.dumps({"root": os.path.realpath(snap.root), "dirs": list(dirs.values())})
    with hermes.exported(_scanner_code) as src, tempfile.TemporaryDirectory(prefix="hermes-scan-") as cache:
        try:
            done = subprocess.run([python, "-I", "-B", "-c", _SCAN, str(src), cache], input=job,
                                  capture_output=True, text=True, encoding="utf-8", env=env, cwd=cache)
        except OSError as exc:
            raise HermesIndexError(f"cannot run the Hermes interpreter: {type(exc).__name__}") from None
    if done.returncode != 0:
        last = (done.stderr.strip().splitlines() or ["no error output"])[-1]
        raise HermesIndexError(f"the Hermes scan failed: {last[:300]}")
    try:
        verdicts = json.loads(done.stdout)
    except ValueError:
        raise HermesIndexError("the Hermes scan printed no verdicts") from None
    if not isinstance(verdicts, dict) or set(verdicts) != set(dirs.values()):
        raise HermesIndexError("the Hermes scan gave an unknown verdict")
    return Scan(snap, {path: verdicts[d] for path, d in dirs.items()})
