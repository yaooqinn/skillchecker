"""Walk the tree, classify files by kind and run the data-defined rules on each file."""
import hashlib
import json
import os
import posixpath
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import unquote

import yaml
from jsonschema import ValidationError
from jsonschema.protocols import Validator

from .files import discover, exists_inside, file_state, inside, read
from .formats import FORMATS, SchemaValidator, strip_nfkc
from .frontmatter import Document, parse_bytes
from .model import (Finding, HostProfile, KindGlobs, LineAnchor, RepoConfig, Rule, Severity,
                    forget_lines, hashing_lines_once, line_anchor)
from .model import number as number_findings

# Check types that read the parsed frontmatter mapping; they cannot run when it does not parse.
MAPPING_CHECKS = frozenset({"schema", "name-matches-dir", "duplicate-keys", "field-pattern",
                            "field-max-length", "field-true"})

FRONTMATTER_UNCHECKED = Rule(
    id="repo.frontmatter-unchecked", host="repo", severity=Severity.ERROR,
    source="https://github.com/yaooqinn/skillchecker#frontmatter-that-does-not-parse (a file "
           "whose frontmatter checks could not run must not pass)",
    message="frontmatter does not parse, so these checks did not run", check=None)

NOT_CHECKED = Rule(
    id="repo.not-checked", host="repo", severity=Severity.ERROR,
    source="https://github.com/yaooqinn/skillchecker#files-it-checks (only regular files inside "
           "the lint root are read)",
    message="not checked", check=None)

LINK_OUTSIDE_ROOT = Rule(
    id="repo.link-outside-root", host="repo", severity=Severity.INFO,
    source="https://github.com/yaooqinn/skillchecker#add-a-repository-rule (links-exist checks "
           "only links inside the lint root)",
    message="link leaves the lint root and is not checked", check=None)

SCHEMA_UNCHECKED = Rule(
    id="repo.schema-unchecked", host="repo", severity=Severity.ERROR,
    source="https://github.com/yaooqinn/skillchecker#frontmatter-that-does-not-parse (a file "
           "whose frontmatter checks could not run must not pass)",
    message="a schema pattern met a key that YAML read as another type than a string, such as "
            "1, true or null, so the schema check stopped; quote such keys", check=None)


@lru_cache(maxsize=None)
def _glob_parts(pattern: str) -> tuple[str, ...]:
    """The glob as literal text and wildcards: `**/` = any directories (or none), `**` =
    anything, `*` = anything within one path segment."""
    return tuple(part for part in re.split(r"(\*\*/|\*\*|\*)", pattern) if part)


def glob_match(pattern: str, path: str) -> bool:
    """Whether the glob matches all of `path`. Paths come from the checkout, so this does not
    backtrack: it carries the set of positions in `path` where the parts so far can end, so
    its time grows with the length of the path times the length of the glob."""
    parts = _glob_parts(pattern)
    if parts and parts[-1] not in ("**/", "**", "*"):  # most paths fail on the suffix
        if not path.endswith(parts[-1]):
            return False
        path, parts = path[:len(path) - len(parts[-1])], parts[:-1]
    ends = {0}
    for part in parts:
        if part == "**":
            ends = set(range(min(ends), len(path) + 1))
        elif part == "**/":
            slash = path.find("/", min(ends))
            while slash >= 0:
                ends.add(slash + 1)
                slash = path.find("/", slash + 1)
        elif part == "*":
            reached, reach = set(), 0
            for start in sorted(ends):
                if start >= reach:  # else its segment's positions are in already
                    stop = path.find("/", start)
                    reach = len(path) if stop < 0 else stop
                    reached.update(range(start, reach + 1))
                    reach += 1
            ends = reached
        else:
            ends = {end + len(part) for end in ends if path.startswith(part, end)}
        if not ends:
            return False
    return len(path) in ends


def matches(path: str, globs: tuple[str, ...]) -> bool:
    return any(glob_match(g, path) for g in globs)


def prefixes(root: Path) -> tuple[str, ...]:
    """Prefixes that turn a path from the lint root into the path from the root itself (''),
    then from each directory above it, so a root that is itself inside a host's folder
    (linting .agents/skills or .github/agents) keeps that location. The walk stops at the
    nearest directory, the root included, that holds .git, as the Copilot CLI search stops at
    the Git root: a checkout inside another tree's folder is not in it. Above the root, only
    the names and whether .git exists are used (and, for an in-root check's `support-dirs`,
    whether a folder holds a SKILL.md)."""
    out, prefix, directory = [""], "", Path(os.path.abspath(root))
    # exists(), not lexists(): a dangling .git link is neither a Git directory nor a .git file.
    while not os.path.exists(directory / ".git") and directory.parent != directory:
        prefix = f"{directory.name}/{prefix}"
        out.append(prefix)
        directory = directory.parent
    return tuple(out)


def kind_of(rel: str, above: tuple[str, ...], kinds: dict[str, KindGlobs],
            plugins: "Plugins") -> str | None:
    """The first kind whose globs match the file's path from the root or a directory above it
    (`above`: the root's prefixes), or, for a kind of plugin subagents, that a plugin loads;
    and whose `exclude` matches none of the paths from the root or above it."""
    paths = [p + rel for p in above]
    return next((k for k, spec in kinds.items()
                 if (spec.globs and any(matches(p, spec.globs) for p in paths)
                     or spec.plugin_agents and plugins.loads_agent(rel))
                 and not any(matches(p, spec.exclude) for p in paths)), None)


def whole_dirs(exclude: tuple[str, ...]) -> tuple[str, ...]:
    """Globs of the directories the top-level `exclude` leaves out whole: for each `<g>/**`,
    `<g>` for a directory that `<g>` matches, since every path below it matches `<g>/**`, and
    `<g>/**` itself for a directory below one, such as a lint root two levels down. Other
    globs, such as `docs/*`, may leave out only some paths below a directory."""
    return tuple(d for g in exclude if g.endswith("/**") for d in (g[:-len("/**")], g))


def _dir_paths(rel: str, above: tuple[str, ...]) -> list[str]:
    """The paths of the directory `rel` from the root and each directory above it. The root
    ('') has them only from above: from the root, its files' paths do not start with '/'."""
    return [p + rel for p in above] if rel else [p[:-1] for p in above if p]


@dataclass(frozen=True)
class Context:
    path: str
    doc: Document
    root: Path
    real_root: str  # os.path.realpath(root), found once per lint run
    above: tuple[str, ...]  # prefixes(root)
    data: bytes  # the file as read
    # The validator of each `schema` check, by id() of the check, while the rules that hold
    # the checks and their validators are alive.
    validators: dict[int, Validator]
    # The paths each (extension manifest, contribution point) lists, read once per lint run.
    contributions: dict[tuple[Path, str], frozenset[str]]
    # The skill folders of each plugin by its path from the root, filled as files need them:
    # a manifest is read once per lint run, however many skills it loads.
    plugins: dict[str, "PluginSkills"]
    host_roots: tuple[str, ...]  # the config's more roots for the in-root rules being run
    # The budget left after each folder by (id() of a chain-max-bytes check, folder from the
    # root), filled as files need them: the files above a folder are counted once per lint run,
    # not once per file below them.
    chains: dict[tuple[int, str], "Chain"]

    @property
    def size(self) -> int:
        return len(self.data)


# (line or None, detail), or (line, detail, anchor), and then the measured size of a size
# limit. The anchor is a LineAnchor that holds the unmasked detail a v1 fingerprint hashes, or a
# fixed text that both fingerprints hash, for a detail that moves with edits that do not change
# the finding (see Finding.make). A check may also yield a finding of its own, such as a file
# it needed but could not check.
Hit = (tuple[int | None, str] | tuple[int | None, str, str | LineAnchor]
       | tuple[int | None, str, str | LineAnchor, int] | Finding)


def redact(text: str) -> str:
    """`text` as a report shows text that may be a credential: `***` and its length, plus its
    first 4 characters when it has 12 or more, so that they are a small part of it. Reports
    leave the file's access boundary."""
    shown = text[:4] if len(text) >= 12 else ""
    return f"{shown + '***'!r} ({len(text)} characters)"


# The schema keywords followed, in an error's absolute schema path, by an entry that names
# their subschema: a property name, a pattern or a position.
_NAMED_BY = frozenset({"properties", "patternProperties", "dependentSchemas", "prefixItems",
                       "allOf", "anyOf", "oneOf"})
# The schema keywords that lead to a key or an array index of the frontmatter only through a
# name the schema gives (`properties`) or an index (`items`, `prefixItems`), or lead to none.
# An error under `if` is never reported; one under `then` or `else` has that keyword in its
# path, not `if`.
_NAMING = frozenset({"properties", "items", "prefixItems", "allOf", "anyOf", "oneOf", "then",
                     "else", "dependentSchemas", "$ref", "$dynamicRef"})


def _keywords(err: ValidationError) -> list[str]:
    """The keywords of the error's absolute schema path, without the entries that name a
    subschema, so a property the schema calls `propertyNames` is not one. The last is the
    keyword that reported the error, such as `enum`, or `contains` for `maxContains`."""
    schema_path, keywords, i = list(err.absolute_schema_path), [], 0
    while i < len(schema_path):
        keywords.append(schema_path[i])
        i += 2 if schema_path[i] in _NAMED_BY else 1
    return keywords


def _named(err: ValidationError) -> bool:
    """Every key in the error's path is a name the schema gives under `properties` at that
    depth. A key reached any other way, as under `additionalProperties`, is one the file chose."""
    return all(keyword in _NAMING for keyword in _keywords(err)[:-1])


def _holds(root: object, target: object) -> bool:
    """`target` is `root` or a mapping or list inside it, by identity; aliases may make cycles."""
    stack, seen = [root], set()
    while stack:
        node = stack.pop()
        if node is target:
            return True
        if id(node) not in seen:
            seen.add(id(node))
            stack.extend(node.values() if isinstance(node, dict)
                         else node if isinstance(node, list) else ())
    return False


def _searched_a_key(exc: TypeError, frontmatter: object) -> bool:
    """jsonschema called `re.search`, which raised `exc`, on a key that is not a string of a
    mapping of the frontmatter: how patternProperties meets a key such as YAML's 1 or true."""
    tb, frames = exc.__traceback__, []
    while tb is not None:
        frames.append(tb.tb_frame)
        tb = tb.tb_next
    if len(frames) < 2:
        return False
    caller, frame = frames[-2:]
    if (frame.f_globals.get("__name__") != "re" or frame.f_code.co_name != "search"
            or not caller.f_globals.get("__name__", "").startswith("jsonschema.")):
        return False
    key, mapping = frame.f_locals.get("string"), caller.f_locals.get("instance")
    return (not isinstance(key, str) and isinstance(mapping, dict) and key in mapping
            and _holds(frontmatter, mapping))


def _typed_path(frontmatter: object, path: tuple, mappings: dict[int, tuple[dict, Counter]]
                ) -> str | None:
    """`path` as JSON pairs of each key's type and text, for the v1 anchor (see Finding.v1) of a
    finding whose path holds a key that is not a string and shares its text with another key of
    its mapping, as YAML's 1 does with '1'. None for any other path, whose v1 anchor keeps the
    plain text that v1 entries pin, and for a path through a mapping with a null key, which the
    validator leaves out of paths. `mappings` holds each mapping's keys and key texts, by id."""
    steps, node, typed = [], frontmatter, False
    for key in path:
        if isinstance(node, dict):
            if id(node) not in mappings:
                mappings[id(node)] = ({k: k for k in node}, Counter(map(str, node)))
            keys, texts = mappings[id(node)]
            if None in keys or key not in keys:
                return None
            key = keys[key]  # the document's key; the path may hold an equal key of the schema
            typed = typed or (not isinstance(key, str) and texts[str(key)] > 1)
            node = node[key]
        elif isinstance(node, list) and isinstance(key, int) and 0 <= key < len(node):
            node = node[key]
        else:
            return None
        steps.append((type(key).__name__, str(key)))
    return json.dumps(steps) if typed else None


def _schema_errors(validator: Validator, doc: Document, allowed: frozenset[str],
                   rel: str) -> Iterator[tuple[ValidationError, int, str, LineAnchor] | Finding]:
    """(error, line, detail, v1 anchor). A key that the schema does not name is redacted in
    the detail, but not in the v1 anchor, so v1 baseline entries keep matching.

    jsonschema matches the patterns of patternProperties with `re`, which raises a TypeError on
    a key that is not a string, such as YAML's 1 or true. Then the check reports only a
    SCHEMA_UNCHECKED finding for the file. It names no key or line, and keeps no error found
    before: which key jsonschema meets first, and what it finds before, can follow set order.

    An anchor with a typed path (see _typed_path) ends with a NUL, which no other anchor does."""
    try:
        errors = list(validator.iter_errors(doc.frontmatter))
    except TypeError as exc:
        if not _searched_a_key(exc, doc.frontmatter):
            raise
        yield Finding.make(SCHEMA_UNCHECKED, rel, None, doc.lines)
        return
    mappings: dict[int, tuple[dict, Counter]] = {}
    for err in errors:
        path = tuple(err.absolute_path)
        if "propertyNames" in _keywords(err):
            # propertyNames does not extend the path; the failing instance is the key itself.
            if not path and err.instance in allowed:
                continue
            path += (err.instance,)
            typed = _typed_path(doc.frontmatter, path, mappings)
            detail = f"'{err.instance}'" if typed is None else f"{typed}\0"
            shown = redact(str(err.instance))
        elif err.validator == "required":
            detail = shown = err.message
        else:
            field = ".".join(map(str, path)) or "frontmatter"
            typed = _typed_path(doc.frontmatter, path, mappings)
            detail = f"{field} ({err.validator})" if typed is None \
                else f"{typed} ({err.validator})\0"
            shown = f"{field if _named(err) else redact(field)} ({err.validator})"
        line = doc.line_of(path)
        yield err, line, shown, line_anchor(doc.lines, line, detail)


def _x_rule(err: ValidationError) -> str:
    ref = err.schema["x-rule"]  # config.check_x_rules: every keyword that can fail has one
    return ref[err.validator] if isinstance(ref, dict) else ref


def check_frontmatter_parses(check: dict, ctx: Context) -> Iterator[Hit]:
    if ctx.doc.error and not ctx.doc.unclosed:  # frontmatter-closed reports the unclosed case
        message, line = ctx.doc.error
        yield (line, "" if check.get("redact", False) else message,  # it can quote a value
               line_anchor(ctx.doc.lines, line, ctx.doc.error_text or message))


def check_frontmatter_closed(check: dict, ctx: Context) -> Iterator[Hit]:
    if ctx.doc.unclosed:
        yield 1, ctx.doc.error[0]


def check_frontmatter_present(check: dict, ctx: Context) -> Iterator[Hit]:
    if not ctx.doc.present:
        yield 1, "line 1 is not '---'"
    elif not check.get("allow-bom", True) and ctx.doc.lines and ctx.doc.lines[0].startswith("\ufeff"):
        yield 1, "a UTF-8 BOM comes before the '---'"


PLUGIN_MANIFEST = ".claude-plugin/plugin.json"


def _in_plugin(roots: tuple[str, ...], rel: str, root: Path) -> bool:
    """The file `rel` sits where a plugin loads it: at a path that matches `roots` below a
    directory of the lint root that holds PLUGIN_MANIFEST, a regular file inside the root. Only
    its presence counts, so it is not read."""
    parts = rel.split("/")
    return any(matches("/".join(parts[i:]), roots)
               and file_state(root.joinpath(*parts[:i], PLUGIN_MANIFEST), root) is True
               for i in range(len(parts)))


EXTENSION_MANIFEST = "package.json"


def _not_json(constant: str) -> object:
    raise ValueError(f"{constant} is not JSON")


def _contributed_paths(manifest: Path, root: Path, point: str) -> frozenset[str]:
    """The absolute POSIX path that each entry of `contributes.<point>` in a VS Code extension
    manifest names, joined to the manifest's folder as VS Code joins it (path.posix.join, which
    keeps a leading '/' inside the folder) and normalized. Nothing if the manifest is not a
    regular file inside `root` holding JSON, or lacks the string engines.vscode without which
    VS Code does not load the extension; no entry whose `when` is the constant false."""
    data = read(manifest, root)
    try:
        value = json.loads(data, parse_constant=_not_json) if isinstance(data, bytes) else None
    except (UnicodeDecodeError, ValueError, RecursionError):
        return frozenset()
    engines = value.get("engines") if isinstance(value, dict) else None
    if not (isinstance(engines, dict) and isinstance(engines.get("vscode"), str)):
        return frozenset()
    for key in ("contributes", point):
        value = value.get(key) if isinstance(value, dict) else None
    folder = Path(os.path.abspath(manifest.parent)).as_posix()
    entries = [e for e in (value if isinstance(value, list) else ())
               if isinstance(e, dict) and isinstance(e.get("path"), str)]
    return frozenset(posixpath.normpath(f"{folder}/{e['path']}") for e in entries
                     if not (isinstance(e.get("when"), str) and e["when"].strip() == "false"))


def _contributed(point: str, ctx: Context) -> bool:
    """The file is one that a VS Code extension in a directory of the lint root at or above it
    lists in `contributes.<point>` of its EXTENSION_MANIFEST. That directory is above the file,
    so a path that resolves to the file is inside the extension, as VS Code requires; like
    VS Code, the check compares paths and does not follow links."""
    parts = ctx.path.split("/")
    file = Path(os.path.abspath(ctx.root / ctx.path)).as_posix()
    for i in range(len(parts)):
        key = (ctx.root.joinpath(*parts[:i], EXTENSION_MANIFEST), point)
        if key not in ctx.contributions:
            ctx.contributions[key] = _contributed_paths(key[0], ctx.root, point)
        if file in ctx.contributions[key]:
            return True
    return False


@dataclass(frozen=True)
class PluginSkills:
    """The folders of a plugin, as normalized paths from its root, whose own SKILL.md
    (`direct`) or whose subfolders' SKILL.md (`parents`) Claude Code loads."""
    direct: frozenset[str] = frozenset()
    parents: frozenset[str] = frozenset()


def _no_constant(name: str) -> object:
    raise ValueError(f"{name} is not JSON")  # Python's decoder accepts NaN and Infinity


def _plugin_manifest(plugin: Path, root: Path) -> dict | None:
    """The manifest of `plugin`, or None when Claude Code would not install the plugin by it:
    it cannot be read, is not JSON, or is not an object with a non-empty string `name`."""
    data = read(plugin / PLUGIN_MANIFEST, root)
    try:
        manifest = (json.loads(data.decode("utf-8"), parse_constant=_no_constant)
                    if isinstance(data, bytes) else None)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    name = manifest.get("name") if isinstance(manifest, dict) else None
    return manifest if isinstance(name, str) and name else None


def _plugin_skills(plugin: Path, root: Path) -> PluginSkills:
    """The skills that the manifest of `plugin` loads: the folders its `skills` key lists
    (paths that start with './', or '.') and that resolve inside the plugin, each holding one
    SKILL.md or <name>/SKILL.md folders; or, with no `skills` key and no skills/ folder, the
    SKILL.md at the plugin root. A manifest Claude Code does not install, or a `skills` value
    that is not a list of such paths, loads none."""
    manifest = _plugin_manifest(plugin, root)
    if manifest is None:
        return PluginSkills()
    if "skills" not in manifest:
        has_folder = os.path.isdir(plugin / "skills")
        return PluginSkills() if has_folder else PluginSkills(frozenset({"."}))
    listed = manifest["skills"]
    listed = [listed] if isinstance(listed, str) else listed
    if not isinstance(listed, list) or not all(
            isinstance(p, str) and (p == "." or p.startswith("./")) for p in listed):
        return PluginSkills()
    # Containment is checked on the resolved path: a listed link out of the plugin is dropped.
    real = os.path.realpath(plugin)
    folders = frozenset(folder for folder in map(posixpath.normpath, listed)
                        if _resolves_inside(plugin / folder, real))
    return PluginSkills(folders, folders)


def _resolves_inside(path: Path, real: str) -> bool:
    """Whether `path` resolves inside the real path `real`: not when it cannot be resolved, as
    on Windows a path longer than it allows."""
    try:
        return inside(os.path.realpath(path), real)
    except (OSError, ValueError):
        return False


def _plugin_skill(ctx: Context) -> bool:
    """A SKILL.md that the manifest of a plugin above it, inside the lint root, loads."""
    parts = ctx.path.split("/")
    if parts[-1] != "SKILL.md":
        return False
    for i in range(len(parts)):
        plugin = "/".join(parts[:i])
        if plugin not in ctx.plugins:
            path = ctx.root.joinpath(*parts[:i])
            ctx.plugins[plugin] = (_plugin_skills(path, ctx.root)
                                   if file_state(path / PLUGIN_MANIFEST, ctx.root) is True
                                   else PluginSkills())
        skills = ctx.plugins[plugin]
        folder = posixpath.dirname("/".join(parts[i:])) or "."
        if folder in skills.direct or (posixpath.dirname(folder) or ".") in skills.parents:
            return True
    return False


@dataclass(frozen=True)
class PluginAgents:
    """The files a plugin loads as subagents: every .md under agents/ (`scan`), or the paths
    from the plugin root that its manifest's `agents` key lists instead."""
    scan: bool
    listed: frozenset[str] = frozenset()


def _plugin_agents(plugin: Path, root: Path) -> PluginAgents:
    manifest = _plugin_manifest(plugin, root)
    if manifest is None:
        return PluginAgents(False)
    if "agents" not in manifest:
        return PluginAgents(True)
    listed = manifest["agents"]
    listed = [listed] if isinstance(listed, str) else listed
    if not isinstance(listed, list) or not all(
            isinstance(p, str) and p.startswith("./") for p in listed):
        return PluginAgents(False)
    # A listed path that resolves outside the plugin, through '..' or a link, is dropped.
    real = os.path.realpath(plugin)
    return PluginAgents(False, frozenset(
        path for path in map(posixpath.normpath, listed)
        if _resolves_inside(plugin / path, real)))


class Plugins:
    """The Claude Code plugins inside the lint root, found as the files ask: each directory is
    looked at once, and each manifest is read once."""

    def __init__(self, root: Path):
        self.root = root
        self._above: dict[str, tuple[str, ...]] = {}  # directory -> plugin roots at or above it
        self._agents: dict[str, PluginAgents] = {}

    def roots(self, directory: str) -> tuple[str, ...]:
        missing = []
        while directory not in self._above:
            missing.append(directory)
            if not directory:
                break
            directory = posixpath.dirname(directory)
        for directory in reversed(missing):
            above = self._above.get(posixpath.dirname(directory), ()) if directory else ()
            manifest = self.root.joinpath(*directory.split("/"), PLUGIN_MANIFEST)
            here = (directory,) if file_state(manifest, self.root) is True else ()
            self._above[directory] = above + here
        return self._above[missing[0] if missing else directory]

    def loads_agent(self, rel: str) -> bool:
        if not rel.endswith(".md"):
            return False
        for plugin in self.roots(posixpath.dirname(rel)):
            if plugin not in self._agents:
                self._agents[plugin] = _plugin_agents(self.root.joinpath(*plugin.split("/")),
                                                      self.root)
            agents, path = self._agents[plugin], rel[len(plugin) + 1:] if plugin else rel
            if path in agents.listed or agents.scan and path.startswith("agents/"):
                return True
        return False


def _scanned_from(glob: str) -> str:
    """The folders a root glob starts with, before its first wildcard: where the host starts
    its scan ('.agents/skills/' of '.agents/skills/*/SKILL.md')."""
    first = _glob_parts(glob)[0]
    return "" if first in ("**/", "**", "*") else first[:first.rfind("/") + 1]


def _holds_skill_md(folder: Path) -> bool:
    """Whether a walk of `folder` lists a SKILL.md among its files, as os.walk does: an entry
    that is not a directory once links are followed, a dangling link included. The entry is
    found by its exact name in the listing: a lookup of the path would also find `skill.md` on
    a file system that ignores case."""
    entry = None
    try:
        with os.scandir(folder) as entries:
            entry = next((e for e in entries if e.name == "SKILL.md"), None)
            return entry is not None and not entry.is_dir()
    except OSError:  # os.walk lists an entry whose type it cannot tell among the files
        return entry is not None


def _directory_of(ctx: Context, prefix: str) -> Path:
    """The directory that `prefix` turns a path from: the root, or the one that many levels
    above it."""
    directory = Path(os.path.abspath(ctx.root))
    for _ in range(prefix.count("/")):
        directory = directory.parent
    return directory


def _skipped_folder(check: dict, ctx: Context, prefix: str, glob: str) -> str | None:
    """Why the host does not load the file at `prefix` + its path, which the root `glob`
    matches: a folder between the scan's start and the file that the scan skips, by its name
    (`skip-dirs`), or as a support folder (`support-dirs`) directly in a folder that holds a
    SKILL.md; or None."""
    start = _scanned_from(glob)
    names = (prefix + ctx.path)[len(start):].split("/")[:-1]
    base = _directory_of(ctx, prefix)
    folder = start.rstrip("/")
    for name in names:
        parent, folder = folder, f"{folder}/{name}" if folder else name
        if any(glob_match(pattern, name) for pattern in check.get("skip-dirs", ())):
            return f"it skips the folder {folder}"
        if name in check.get("support-dirs", ()) and _holds_skill_md(base / parent):
            return f"it skips the folder {folder}, a support folder of the skill {parent or '.'}"
    return None


def check_in_root(check: dict, ctx: Context) -> Iterator[Hit]:
    roots = tuple(check["roots"])
    skipped = None  # why the first root that matches skips the file
    # A glob with no folder before its first wildcard scans from the directory it is matched
    # from. When it matches from several, it is judged from the outermost, so linting a folder
    # sees the skipped folders above it as linting the checkout does. Without a Git root the
    # walk ends at the file system root, whose folders are not the tree's: then any counts.
    from_git_root = len(ctx.above) > 1 and os.path.exists(
        _directory_of(ctx, ctx.above[-1]) / ".git")
    for i, prefix in enumerate(ctx.above):
        for glob in roots + ctx.host_roots:
            if glob_match(glob, prefix + ctx.path):
                if from_git_root and not _scanned_from(glob) and any(
                        glob_match(glob, above + ctx.path) for above in ctx.above[i + 1:]):
                    continue
                why = _skipped_folder(check, ctx, prefix, glob)
                if why is None:
                    return
                skipped = skipped or why
    if "plugin-roots" in check and _in_plugin(tuple(check["plugin-roots"]), ctx.path, ctx.root):
        return
    if "extension-contributes" in check and _contributed(check["extension-contributes"], ctx):
        return
    if check.get("plugin-skills", False) and _plugin_skill(ctx):
        return
    # The finding lists the profile's roots, not a config's, or the skipped folder. Its v2
    # fingerprint hashes neither: a release corrects a host's roots as it learns how the host
    # loads files, which leaves the finding the same, and a file gets one finding of the rule.
    yield None, skipped or _roots_detail(roots), NOT_IN_ROOT


def _roots_detail(roots: Iterable[str]) -> str:
    return f"roots {', '.join(roots)}"


# What an in-root finding's v2 fingerprint hashes for its detail (see check_in_root).
NOT_IN_ROOT = "not in a root"

# The roots of each shipped in-root rule in 0.8.0, whose fingerprint hashed its message's
# detail, "roots " and these, with no line. Goes with v1 (see Finding.v1).
_ROOTS_0_8_0 = {
    "host.claude-code.not-in-root": ("**/.claude/skills/*/SKILL.md",),
    "host.claude-code.agent-not-in-root": ("**/.claude/agents/**",),
    # Folders 1 to 6 deep below each root.
    "host.codex.not-in-root": tuple(f".{name}/skills/{'*/' * depth}SKILL.md"
                                    for name in ("agents", "codex") for depth in range(1, 7)),
    "host.copilot.not-in-root": ("**/.github/skills/*/SKILL.md", "**/.agents/skills/*/SKILL.md",
                                 "**/.claude/skills/*/SKILL.md"),
    "host.copilot.agent-not-in-root": ("**/.github/agents/**", "**/.claude/agents/**"),
    "host.hermes.not-in-root": (".hermes/skills/*/**/SKILL.md", ".agents/skills/*/**/SKILL.md"),
    "host.vscode.not-in-root": ("**/.github/skills/*/SKILL.md", "**/.claude/skills/*/SKILL.md",
                                "**/.agents/skills/*/SKILL.md"),
    "host.vscode.agent-not-in-root": ("**/.github/agents/**",),
    "host.vscode.instructions-not-in-root": ("**/.github/instructions/**/*.instructions.md",),
}


def _v1_in_root(rule_id: str, check: dict, detail: str) -> LineAnchor:
    """What the v1 fingerprint of an in-root finding with `detail` hashes. 0.8.0 printed the
    rule's roots for every finding, so one that lists the roots hashes those of 0.8.0 for a
    shipped rule, and a 0.8.0 entry keeps matching whatever the roots are now. 0.8.0 skipped no
    folder, so it did not report a file in a skipped one: its v1 hashes the detail, which no
    0.8.0 entry matches."""
    if detail == _roots_detail(check["roots"]):
        detail = _roots_detail(_ROOTS_0_8_0.get(rule_id, check["roots"]))
    return line_anchor([], None, detail)


def check_symlink(check: dict, ctx: Context) -> Iterator[Hit]:
    # The file itself, not a linked folder on its way: hosts treat the two differently.
    if os.path.islink(ctx.root / ctx.path):
        yield None, "a symbolic link"


def check_max_lines(check: dict, ctx: Context) -> Iterator[Hit]:
    count = len(ctx.doc.lines)
    if count > check["max"]:
        # One per file: the anchor is empty, since the count and the text at the limit move.
        yield check["max"] + 1, f"{count} lines, limit {check['max']}", "", count


def check_text_absent(check: dict, ctx: Context) -> Iterator[Hit]:
    pattern = re.compile(check["pattern"])
    for number, text in enumerate(ctx.doc.lines, start=1):
        match = pattern.search(text)
        if match:
            found = match.group(0)
            if check.get("redact", False):
                # v1 hashes it as if unredacted: the hashed line text holds the match anyway.
                yield number, redact(found), line_anchor(ctx.doc.lines, number, repr(found))
            else:
                # repr(): an invisible match (a zero-width space, a tab) shows as an escape.
                yield number, repr(found)


def check_body_present(check: dict, ctx: Context) -> Iterator[Hit]:
    """Closed frontmatter with only whitespace after it; reported at the closing '---'."""
    doc = ctx.doc
    if doc.present and not doc.unclosed and doc.lines \
            and not "\n".join(doc.lines[doc.body_line - 1:]).strip():
        yield doc.body_line - 1, "nothing after the frontmatter"


def _sibling(ctx: Context, name: str) -> bool | Finding:
    """Whether a regular file named `name` is next to this one (it is not read), or, when that
    cannot be told inside the root, a not-checked finding for it."""
    state = file_state((ctx.root / ctx.path).parent / name, ctx.root)
    if isinstance(state, str):
        return Finding.make(NOT_CHECKED, posixpath.join(posixpath.dirname(ctx.path), name),
                            None, [], state)
    return state


def _unless_sibling(check: dict, ctx: Context, hit: Hit) -> Iterator[Hit]:
    """`hit`, unless the host reads the `unless-sibling` file next to this one instead; the
    not-checked finding for that file when it cannot be told."""
    sibling = "unless-sibling" in check and _sibling(ctx, check["unless-sibling"])
    if isinstance(sibling, Finding):
        yield sibling
    elif not sibling:
        yield hit


# What Rust's str::trim() strips: the Unicode White_Space property
# (https://doc.rust-lang.org/std/primitive.char.html#method.is_whitespace). Python's
# str.strip() also strips U+001C-U+001F; neither strips a BOM.
RUST_WHITESPACE = ("\t\n\v\f\r \x85\xa0\u1680" + "".join(map(chr, range(0x2000, 0x200B)))
                   + "\u2028\u2029\u202f\u205f\u3000")


def _whitespace_only(doc: Document) -> bool:
    """An empty or whitespace-only file, as Rust's str::trim() sees it. Bytes that are not text
    have no lines but are not blank."""
    return doc.error is None and not "".join(doc.lines).strip(RUST_WHITESPACE)


def _loads(data: bytes, left: int) -> bool:
    """Whether a host that keeps the first `left` bytes of `data` loads it: when their text,
    decoded as Rust's String::from_utf8_lossy does, is not blank. A cut inside a character
    keeps a part that decodes to U+FFFD, which is not whitespace."""
    return bool(data[:left].decode("utf-8", "replace").strip(RUST_WHITESPACE))


def _splittable(doc: Document) -> bool:
    """Whether a cut can fall inside one of the file's characters: one outside ASCII."""
    return not "".join(doc.lines).isascii()


def check_text_present(check: dict, ctx: Context) -> Iterator[Hit]:
    if not _whitespace_only(ctx.doc):
        return
    # The host reads the sibling instead, before it counts any budget.
    sibling = "unless-sibling" in check and _sibling(ctx, check["unless-sibling"])
    if isinstance(sibling, Finding):
        yield sibling
        return
    if sibling:
        return
    if "budget" in check and _splittable(ctx.doc):
        loaded = _loaded_cut(check["budget"], ctx)
        if isinstance(loaded, Finding):
            yield loaded
            return
        if loaded:
            return
    yield None, "empty or whitespace only"


def _loaded_cut(budget: dict, ctx: Context) -> bool | Finding:
    """Whether the host loads this blank file cut to what the files it reads before it leave of
    the budget; False when it reads another of the budget's `names` in this folder; or the
    not-checked finding of a file it cannot tell."""
    folder, name = posixpath.split(ctx.path)
    first = _first_file(budget, ctx, folder)
    if isinstance(first, tuple):
        return Finding.make(NOT_CHECKED, first[0], None, [], first[1])
    if first != name:
        return False
    chain = _chain_to(budget, ctx, folder)
    if isinstance(chain, Finding):
        return chain
    # None: no project root, so the host reads this folder alone, with all of its budget.
    return _loads(ctx.data, budget["max"] if chain is None else chain[0])


def check_max_bytes(check: dict, ctx: Context) -> Iterator[Hit]:
    if ctx.size > check["max"]:
        # One per file: the anchor is empty, since the size moves with every edit.
        detail = f"{ctx.size:,} bytes, limit {check['max']:,}"
        yield from _unless_sibling(check, ctx, (None, detail, "", ctx.size))


# Where a host is in its budget after a folder's file, on the way from the project root to a
# working folder: (bytes left, whole bytes of the files it loaded there and above); None when
# no folder at or above it holds a marker, so the host reads the working folder alone; or the
# not-checked finding of a file it could not look up or read.
Chain = tuple[int, int] | Finding | None


def _first_file(check: dict, ctx: Context, folder: str) -> str | tuple[str, str] | None:
    """The first of the check's `names` that is a regular file in `folder`, the one the host
    reads there; None when there is none; or (its path, why) when one cannot be told inside
    the root."""
    for name in check["names"]:
        path = posixpath.join(folder, name)
        state = file_state(ctx.root / path, ctx.root)
        if isinstance(state, str):
            return path, state
        if state:
            return name
    return None


def _marked(folder: Path, markers: list[str]) -> bool:
    # exists(): a dangling link is no marker, as its metadata is not found.
    return any(os.path.exists(folder / marker) for marker in markers)


def _read_into(check: dict, ctx: Context, folder: str, chain: Chain) -> Chain:
    """The chain after the host reads `folder`'s file into the budget: it finds the file
    first, skips it unread once nothing is left, cuts it to what is left, and loads it only if
    the text it keeps is not blank."""
    if chain is None or isinstance(chain, Finding):
        return chain
    first = _first_file(check, ctx, folder)
    if first is None:
        return chain
    if isinstance(first, tuple):
        # One finding per file: a file named as the one checked is linted itself, and read()
        # gives the reason; another is reported as a sibling, with the lookup's reason.
        path, why = first
        if posixpath.basename(path) == posixpath.basename(ctx.path):
            data = read(ctx.root / path, ctx.root)
            why = data if isinstance(data, str) else why
        return Finding.make(NOT_CHECKED, path, None, [], why)
    left, total = chain
    if left == 0:
        return chain
    path = posixpath.join(folder, first)
    data = read(ctx.root / path, ctx.root)
    if isinstance(data, str):
        return Finding.make(NOT_CHECKED, path, None, [], data)
    if _loads(data, left):
        # Whole, so the sum passes the budget whenever the file below does not fit.
        return left - min(left, len(data)), total + len(data)
    return chain


def _chain_to(check: dict, ctx: Context, folder: str) -> Chain:
    """The chain as the host comes to `folder`: it starts at the nearest folder at or above
    `folder` that holds a marker. Folders above the lint root are not read, so a marker there
    starts the chain at the root."""
    full = (check["max"], 0)
    needed = []  # the folders above `folder` to read, nearest first
    while True:
        if _marked(ctx.root / folder, check["markers"]):
            chain: Chain = full
            break
        if not folder:
            key = (id(check), "..")  # not a folder name: a path from the root has no '..'
            if key not in ctx.chains:
                ctx.chains[key] = full if any(_marked(directory, check["markers"]) for directory
                                              in Path(os.path.abspath(ctx.root)).parents) else None
            chain = ctx.chains[key]
            break
        folder = posixpath.dirname(folder)
        if (id(check), folder) in ctx.chains:
            chain = ctx.chains[(id(check), folder)]
            break
        needed.append(folder)
    for above in reversed(needed):
        chain = ctx.chains[(id(check), above)] = _read_into(check, ctx, above, chain)
    return chain


def check_chain_max_bytes(check: dict, ctx: Context) -> Iterator[Hit]:
    """A file the host cuts or skips because the files it reads first, one per folder from the
    project root down, leave less of the budget than the file's size. A file over the budget
    alone is max-bytes's finding, and a blank one loses nothing, unless a cut inside one of its
    characters makes the host load it."""
    blank = _whitespace_only(ctx.doc)
    if ctx.size > check["max"] or blank and not _splittable(ctx.doc):
        return
    folder, name = posixpath.split(ctx.path)
    first = _first_file(check, ctx, folder)
    if first != name:  # the host reads another file here, or none of the check's names
        if isinstance(first, tuple):  # as the max-bytes check's unless-sibling reports it
            yield Finding.make(NOT_CHECKED, first[0], None, [], first[1])
        return
    chain = _chain_to(check, ctx, folder)
    if isinstance(chain, Finding):
        yield chain
    elif chain is not None and ctx.size > chain[0] and (not blank or _loads(ctx.data, chain[0])):
        total = chain[1] + ctx.size
        # One per file: the anchor is empty, since the size moves with every edit.
        yield None, f"{total:,} bytes from the project root, limit {check['max']:,}", "", total


def check_sibling_absent(check: dict, ctx: Context) -> Iterator[Hit]:
    sibling = _sibling(ctx, check["file"])
    if isinstance(sibling, Finding):
        yield sibling
    elif sibling:
        yield None, f"{check['file']} next to it"


def check_bom(check: dict, ctx: Context) -> Iterator[Hit]:
    if ctx.doc.lines and ctx.doc.lines[0].startswith("\ufeff"):
        yield 1, "U+FEFF"


# How a check reads a field: as is, or as the host's own Python code turns it into a string.
COERCE: dict[str, Callable[[object], object]] = {
    "none": lambda v: v,
    "str": str,
    "str-strip": lambda v: str(v).strip(),
    "str-strip-quotes": lambda v: str(v).strip().strip("'\""),
    "strip-nfkc": strip_nfkc,
}


def _field(check: dict, ctx: Context, default: str | None = None) -> tuple[bool, object]:
    """(present, value after `coerce`) of the check's field."""
    field = check.get("field", default)
    if field not in ctx.doc.frontmatter:
        return False, None
    return True, COERCE[check.get("coerce", "none")](ctx.doc.frontmatter[field])


def check_name_matches_dir(check: dict, ctx: Context) -> Iterator[Hit]:
    present, value = _field(check, ctx, "name")
    # An empty name is a format error; a non-string one a type error. Both hosts with a
    # directory check skip it then, and so does this check.
    if not present or not isinstance(value, str) or not value:
        return
    directory = Path(os.path.abspath(ctx.root / ctx.path)).parent.name
    if check.get("coerce") == "strip-nfkc":
        directory = unicodedata.normalize("NFKC", directory)  # validator.py#L61 does too
    if value != directory:
        line = ctx.doc.line_of((check.get("field", "name"),))
        yield (line, f"{redact(value)} vs directory '{directory}'",
               line_anchor(ctx.doc.lines, line, f"'{value}' vs directory '{directory}'"))


def check_field_pattern(check: dict, ctx: Context) -> Iterator[Hit]:
    present, value = _field(check, ctx)
    if present and isinstance(value, str) and not re.search(check["pattern"], value):
        line = ctx.doc.line_of((check["field"],))
        yield line, redact(value), line_anchor(ctx.doc.lines, line, repr(value))


def check_field_max_length(check: dict, ctx: Context) -> Iterator[Hit]:
    present, value = _field(check, ctx)
    if present and isinstance(value, str) and len(value) > check["max"]:
        yield ctx.doc.line_of((check["field"],)), f"{len(value):,} characters, limit {check['max']:,}"


def _is_true(value: object) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _companion_value(check: dict, ctx: Context) -> object:
    """The value at `unless.path` in the YAML file `unless.file` next to this file, or None."""
    unless = check["unless"]
    data = read((ctx.root / ctx.path).parent / unless["file"], ctx.root)
    if isinstance(data, str):
        return None
    try:
        value = yaml.safe_load(data.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError, ValueError, OverflowError, RecursionError):
        return None
    for key in unless["path"]:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def check_field_true(check: dict, ctx: Context) -> Iterator[Hit]:
    """The field is true (true, or the string 'true' in any case), unless a companion file
    holds `unless.equals` at `unless.path`."""
    present, value = _field(check, ctx)
    if not present or not _is_true(value):
        return
    if "unless" in check:
        expected, actual = check["unless"]["equals"], _companion_value(check, ctx)
        if type(actual) is type(expected) and actual == expected:
            return
    yield ctx.doc.line_of((check["field"],)), check["field"]


def check_duplicate_keys(check: dict, ctx: Context) -> Iterator[Hit]:
    for path, line in ctx.doc.duplicate_keys:
        key = ".".join(map(str, path))
        yield line, f"{redact(key)} repeated", line_anchor(ctx.doc.lines, line, f"'{key}' repeated")


# Markdown as CommonMark 0.31.2 reads it, for links-exist; section numbers are the spec's.
# A backslash escapes the ASCII punctuation character after it (2.4).
_ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")
# An inline link after its text (6.3): '(', a destination, which may be in '<...>', an
# optional title and ')'. A title in parentheses holds a parenthesis only escaped, so each
# pattern stops at the next unescaped delimiter of its kind.
_OPEN = re.compile(r"\(\s*")
_ANGLE = re.compile(r"<((?:[^<>\\\n]|\\.)*)>")
_BARE = re.compile(r"[^\x00-\x20\x7f()\\]+")  # a run of a bare destination's other characters
_TITLE_TEXT = (r"""(?:"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*'"""
               r"""|\((?:[^()\\]|\\[\s\S])*\))""")
_TITLE = re.compile(r"(?:\s+" + _TITLE_TEXT + r")?\s*\)")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+:")
# A link label (6.3): '[', text with no unescaped bracket, ']'. It holds at most 999
# characters, at least one of them not a space, tab or line ending; callers check both. The
# bound keeps the match from holding a longer run, which is no label.
_LABEL = re.compile(r"\[((?:[^\\\[\]]|\\[\s\S]){0,999})\]")
_MAX_LABEL = 999
# A link reference definition (4.7): spaces, tabs and at most one line ending between its
# parts, and nothing but spaces or tabs after it on its last line.
_SPACES_AND_LINE = re.compile(r"[ \t]*(?:\n[ \t]*)?")
_REF_TITLE = re.compile(_TITLE_TEXT)
_LINE_END = re.compile(r"[ \t]*(?:\n|\Z)")
# What the inline scan acts on, left to right as CommonMark parses (6): an escape, a backtick
# string, which opens a code span (6.1), and the brackets of a link or image (6.3, 6.4).
_INLINE = re.compile(_ESCAPE.pattern + r"|`+|!?\[|\]")
# A fence opens with 3+ backticks or tildes after at most 3 spaces; a backtick fence's info
# string has no backtick (4.5). It closes with a run of the same character at least as long,
# and nothing else, or with the block quote or list item that holds it.
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
# Leaf blocks of one line, which end a paragraph: a thematic break (4.1), an ATX heading
# (4.2) and a setext heading underline (4.3).
_BREAK = re.compile(r" {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
_ATX = re.compile(r" {0,3}#{1,6}(?:[ \t]|$)")
_SETEXT = re.compile(r" {0,3}(?:=+|-+)[ \t]*$")
# A block quote marker (5.1), and a list item marker with the spaces after it (5.2). Tabs are
# not expanded.
_QUOTE = re.compile(r" {0,3}> ?")
_ITEM = re.compile(r"( {0,3}(?:[-+*]|([0-9]{1,9})[.)]))( +|$)")
# How deep parentheses nest in a destination, as markdown-it and cmark limit it (6.3 allows a
# limit), and block quotes and list items, which a blank line continues: so a line takes time
# in proportion to its length.
_MAX_NESTING = 32


def _item(text: str, interrupts: bool) -> int | None:
    """The width of the list item that `text` starts, which its other lines are indented by,
    or None (5.2). Past a blank start or more than 4 spaces, the marker and one space. An item
    that `interrupts` a paragraph starts with text, and an ordered one at 1."""
    match = _ITEM.match(text)
    if not match:
        return None
    blank = not text[match.end():].strip()
    if interrupts and (blank or int(match.group(2) or 1) != 1):
        return None
    spaces = len(match.group(3))
    return match.end(1) + (1 if blank or spaces > 4 else spaces)


def _continued(text: str, containers: list[str | int]) -> tuple[int, str]:
    """(how many of the open `containers` the line continues, the text after their markers): a
    block quote ('>') needs its marker, a list item (its width) that many spaces or a blank
    line. A lazy continuation line is not modeled: it ends them."""
    for count, container in enumerate(containers):
        if container == ">":
            match = _QUOTE.match(text)
            if not match:
                return count, text
            text = text[match.end():]
        elif text.strip():
            if text[:container].strip(" "):
                return count, text
            text = text[container:]
    return len(containers), text


def _paragraphs(doc: Document) -> Iterator[list[tuple[int, str]]]:
    """The (line number, text) lines of each paragraph or heading in the body, which hold the
    inline content, outside fenced code and without block quote and list item markers."""
    containers: list[str | int] = []
    fence, depth = "", 0  # an open fence, and how many containers hold it
    run: list[tuple[int, str]] = []  # the open paragraph

    def paragraph() -> Iterator[list[tuple[int, str]]]:
        if run:
            yield run[:]
            run.clear()

    for number in range(doc.body_line, len(doc.lines) + 1):
        count, text = _continued(doc.lines[number - 1], containers)
        if fence and count >= depth:
            match = _FENCE.match(text)
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence) \
                    and not match.group(2).strip():
                fence = ""
            continue
        fence = ""  # if open, it ends with the block quote or list item that holds it (4.5)
        if count < len(containers):
            yield from paragraph()
            del containers[count:]
        while len(containers) < _MAX_NESTING and not _BREAK.match(text):
            if match := _QUOTE.match(text):
                containers.append(">")
                text = text[match.end():]
            elif (width := _item(text, interrupts=bool(run))) is not None:
                containers.append(width)
                text = text[width:]
            else:
                break
            yield from paragraph()
        match = _FENCE.match(text)
        if match and not (match.group(1)[0] == "`" and "`" in match.group(2)):
            yield from paragraph()
            fence, depth = match.group(1), len(containers)
        elif not text.strip(" \t") or _BREAK.match(text):  # blank: spaces and tabs only (2.1)
            yield from paragraph()
        elif run and _SETEXT.match(text) and _definitions(run)[1] < len(run):
            yield from paragraph()  # a heading; after definitions alone, the line is text (4.7)
        elif _ATX.match(text):
            yield from paragraph()
            yield [(number, text)]
        else:
            run.append((number, text))
    yield from paragraph()


def _link_destination(text: str, i: int) -> tuple[str, int, int] | None:
    """(destination, its start, end) of the link destination at text[i], which may be in
    '<...>', or None (6.3). A bare destination includes a parenthesis only when it is escaped
    or balanced, up to _MAX_NESTING deep, and may be empty."""
    if text[i:i + 1] == "<":
        match = _ANGLE.match(text, i)
        return (match.group(1), i + 1, match.end()) if match else None
    start, nested = i, 0
    while i < len(text) and " " < text[i] != "\x7f":  # no space or ASCII control
        if match := _BARE.match(text, i):
            i = match.end()
            continue
        if _ESCAPE.match(text, i):
            i += 2
            continue
        if text[i] == "(":
            nested += 1
            if nested > _MAX_NESTING:
                return None
        elif text[i] == ")":
            if not nested:
                break
            nested -= 1
        i += 1
    return None if nested else (text[start:i], start, i)


def _destination(text: str, i: int) -> tuple[str, int, int] | None:
    """(destination, its start, end) of the '(destination "title")' at text[i] after a link
    text, or None (6.3)."""
    match = _OPEN.match(text, i)
    found = _link_destination(text, match.end()) if match else None
    if found is None:
        return None
    target, start, i = found
    match = _TITLE.match(text, i)
    return (target, start, match.end()) if match else None


def _label_key(label: str) -> str | None:
    """What a link label is matched by (6.3): its text case-folded, without the spaces, tabs
    and line endings around it and with each run of them inside it one space; None when it is
    too long or blank to be a label. Escapes are not read: '[a\\!]' does not match '[a!]'."""
    if len(label) > _MAX_LABEL:
        return None
    return re.sub(r"[ \t\n]+", " ", label).strip(" ").casefold() or None


def _definition(text: str, i: int) -> tuple[str, str, int] | None:
    """(label key, destination, end after its last line) of the link reference definition at
    text[i], the start of a line, or None (4.7). A title on its last line must end the line,
    or the definition ends before it."""
    match = _LABEL.match(text, i)
    if not match or not text.startswith(":", match.end()):
        return None
    key = _label_key(match.group(1))
    start = _SPACES_AND_LINE.match(text, match.end() + 1).end()
    found = _link_destination(text, start)
    # A bare destination is not empty here; '<>' is.
    if key is None or found is None or not found[0] and not text.startswith("<", start):
        return None
    target, _, i = found
    gap = _SPACES_AND_LINE.match(text, i).end()
    if gap > i and (title := _REF_TITLE.match(text, gap)) \
            and (end := _LINE_END.match(text, title.end())):
        return key, target, end.end()
    end = _LINE_END.match(text, i)
    return (key, target, end.end()) if end else None


def _definitions(paragraph: list[tuple[int, str]]) -> tuple[list[tuple[str, str]], int]:
    """([(label key, destination)] of the link reference definitions a paragraph starts with,
    how many of its lines they take) (4.7). Its lines are read without the spaces and tabs
    they start with (4.8), but a first line indented 4 columns is indented code (4.4), a tab
    taking it to the next multiple of 4 (2.2)."""
    first, column = paragraph[0][1], 0
    for char in first[:4]:
        if char not in " \t":
            break
        column += 1 if char == " " else 4 - column % 4
    if column >= 4:
        return [], 0
    text = "\n".join(line.lstrip(" \t") for _, line in paragraph)
    found: list[tuple[str, str]] = []
    i = 0
    while text.startswith("[", i) and (definition := _definition(text, i)):
        key, target, i = definition
        found.append((key, target))
    return found, len(paragraph) if i >= len(text) else text.count("\n", 0, i)


def _reference(text: str, i: int, start: int, bracketed: bool,
               definitions: dict[str, str]) -> tuple[str, int, int] | None:
    """(destination, where its link text closes, end) of the reference link whose text,
    text[start:i - 1], closes at text[i - 1], or None (6.3). A link label right after it
    makes a full reference link; else '[]' after it makes a collapsed one, and nothing a
    shortcut one, both labelled by the link text, which then holds no unescaped '['
    (`bracketed`).
    A full one whose label no definition has is no link, not even a shortcut."""
    match = _LABEL.match(text, i)
    if match and (key := _label_key(match.group(1))):
        end = match.end()
    elif bracketed or i - 1 - start > _MAX_LABEL:
        return None
    else:
        key = _label_key(text[start:i - 1])
        end = match.end() if match and not match.group(1) else i
    target = definitions.get(key) if key else None
    return None if target is None else (target, i - 1, end)


def _links(paragraph: list[tuple[int, str]],
           definitions: dict[str, str]) -> Iterator[tuple[int, str, int | None]]:
    """(line number, destination, the column of an inline link's destination on its line, or
    None for a reference link) of the links and images ('![alt](...)') in a paragraph,
    inline ones and those that reference `definitions`, read left to right (6). A code span
    starts at a backtick string and ends at the next one as long (6.1). A ']' closes the
    nearest open '[' or '![' before it, and a link holds no link: one deactivates the '['
    openers before it (6.3, 6.4).

    A reference link is reported at the line of the ']' that closes its text."""
    # A line's leading spaces and tabs are not paragraph text (4.8).
    paragraph = [(number, row.lstrip(" \t")) for number, row in paragraph]
    text = "\n".join(line for _, line in paragraph)
    # The start of each backtick string, by its length: a code span's closer is the first one
    # as long after its opener, and openers come in order, so each list is read once.
    strings: dict[int, list[int]] = {}
    for match in re.finditer("`+", text):
        strings.setdefault(len(match.group()), []).append(match.start())
    read: dict[int, int] = {}  # how many of each list are before the scan
    # Each open '[' or '![': [an image, where its text starts, another opener came after it].
    openers: list[list] = []
    inactive = 0  # how many openers at the bottom of the stack can no longer open a link
    line, ends = 0, [len(row) for _, row in paragraph]
    offset = ends[0] + 1  # where the next line of the paragraph starts
    i = 0
    while match := _INLINE.search(text, i):
        token, i = match.group(), match.end()
        if token[0] == "\\":
            continue  # an escaped character is text
        if token[0] == "`":
            starts, k = strings.get(len(token), []), read.get(len(token), 0)
            while k < len(starts) and starts[k] < i:
                k += 1
            read[len(token)] = k
            if k < len(starts):
                i = starts[k] + len(token)
        elif token[-1] == "[":
            if openers:
                openers[-1][2] = True
            openers.append([token[0] == "!", i, False])
        elif token == "]" and openers:
            image, start, bracketed = openers.pop()
            active = image or len(openers) >= inactive
            inactive = min(inactive, len(openers))
            link = _destination(text, i) if active else None
            inline = link is not None
            if link is None and active and definitions:
                link = _reference(text, i, start, bracketed, definitions)
            if link:
                target, start, i = link
                while start >= offset:
                    line += 1
                    offset += ends[line] + 1
                column = start - (offset - ends[line] - 1)
                yield paragraph[line][0], target, column if inline else None
                if not image:
                    inactive = len(openers)


def _legacy_links(links: Iterable[tuple[int, str, int | None]]
                  ) -> tuple[dict[tuple[int, int], int], set[tuple[int, str]]]:
    """Of `links`, as _links yields them, the inline links, the only links 0.8.0 read:
    ({(line, column of the destination): its number on its line}, {(line, destination)})."""
    count: Counter[int] = Counter()
    places, targets = {}, set()
    for number, target, column in links:
        if column is not None:
            count[number] += 1
            places[number, column] = count[number]
            targets.add((number, target))
    return places, targets


# A link target a finding shows, as written and as the lookup reads it: printable text with an
# optional drive, not starting with two slashes or backslashes, as an address on another
# machine does ('//user:password@host/x'), and without the characters that delimit a user
# part, a port, a query or a fragment, or that encode another character ('&', '%' but in
# '%XX'). Any other target may hold a credential.
_PLAIN = re.compile(r"(?:[A-Za-z]:)?(?![/\\]{2})(?:[^@:?#=&;%]|%[0-9A-Fa-f]{2})*")
# What ends the path of a link as written: '?' or '#', escaped or not, after any escapes.
_PATH_END = re.compile(_ESCAPE.pattern + "|[?#]")


def _shown_link(target: str, path: str, ordinal: int) -> str:
    """What a finding quotes of the link `ordinal` on its line, whose `target` the lookup reads
    as `path`."""
    end = next((m.start() for m in _PATH_END.finditer(target) if m.group()[-1] in "?#"),
               len(target))
    shown = target[:end]
    if all(_PLAIN.fullmatch(text) and text.isprintable() for text in (shown, path)):
        return f"'{shown}'"
    return f"link {ordinal} on its line (target not shown)"


def _lookup(target: str, real_root: str,
            folder: tuple[str, ...]) -> tuple[str, bool | None] | None:
    """(the path a link's `target` names, whether it exists inside the root or None when it
    leaves it), or None for an anchor, a URL or an empty path, which name no file."""
    href = _ESCAPE.sub(r"\1", target)
    if href.startswith("#") or _SCHEME.match(href):
        return None
    path = unquote(href.split("#", 1)[0].split("?", 1)[0])
    if not path:
        return None
    # Rooted by the rules of either OS ('/x', '\x', 'c:x'), even once decoded, so every
    # machine gives the same findings. Not os.path.isabs: on Windows, Python 3.13 and later
    # count '/x' as relative.
    rooted = PurePosixPath(path).anchor or PureWindowsPath(path).anchor
    # From the root, through the file's own folder: a link in the root on the way to it is
    # resolved as the OS resolves it, so '..' goes to the parent of its target.
    return path, None if rooted else exists_inside(real_root, [*folder, *path.split("/")])


def check_links_exist(check: dict, ctx: Context) -> Iterator[Hit]:
    """Relative markdown link targets in the body, outside code, must exist on disk. A target
    that leaves the lint root is not looked up: it gets one LINK_OUTSIDE_ROOT finding."""
    folder = PurePosixPath(ctx.path).parent.parts
    links: dict[int, int] = {}  # line number -> links read on it so far
    digests: dict[int, str] = {}  # line number -> the digest of its text, hashed once
    # Definitions count wherever they are and are not paragraph text (4.7).
    whole = list(_paragraphs(ctx.doc))
    paragraphs = []
    definitions: dict[str, str] = {}
    for paragraph in whole:
        found, taken = _definitions(paragraph)
        for key, target in found:
            definitions.setdefault(key, target)
        paragraphs.append(paragraph[taken:])
    # Each target looked up once: a definition's can be used any number of times.
    lookups: dict[str, tuple[str, bool | None] | None] = {}
    for full, paragraph in zip(whole, paragraphs):
        if not paragraph:
            continue
        read = list(_links(paragraph, definitions))
        # The v1 anchors hold what 0.8.0 read: inline links only, in the whole paragraph. With
        # no definition in the file, that is what the scan above read.
        places, legacy = _legacy_links(_links(full, {}) if definitions else read)
        for number, target, column in read:
            links[number] = links.get(number, 0) + 1
            if target not in lookups:
                lookups[target] = _lookup(target, ctx.real_root, folder)
            lookup = lookups[target]
            if lookup is None:
                continue
            path, found = lookup
            if found is None:
                if number not in digests:
                    text = ctx.doc.lines[number - 1].strip()
                    digests[number] = hashlib.sha256(
                        text.encode("utf-8", "surrogateescape")).hexdigest()
                # The line and the link's number on it. A link 0.8.0 did not read gets an
                # anchor no 0.8.0 entry holds, so an entry keeps hiding the link it was made for.
                place = None if column is None else places.get((number, column))
                old = f"{digests[number]}\0{place}" if place is not None \
                    else f"{digests[number]}\0new {links[number]}"
                yield Finding.make(LINK_OUTSIDE_ROOT, ctx.path, number, ctx.doc.lines,
                                   _shown_link(target, path, links[number]), v1=old)
            elif not found:
                shown = _shown_link(target, path, links[number])
                # v1 hashes the whole target, as before it was cut, so v1 entries keep matching,
                # for a link 0.8.0 read. Another link to that target on the line gets it only
                # when its finding shows the target, so it is one finding with that link's; else
                # it gets an anchor no 0.8.0 entry holds.
                same = (number, target) in legacy and (
                    shown[0] == "'" or column is not None and (number, column) in places)
                old = f"'{target}'" if same else f"'{target}'\0new"
                yield number, shown, line_anchor(ctx.doc.lines, number, old)


def check_schema(check: dict, ctx: Context) -> Iterator[Hit]:
    if ctx.doc.error:
        return  # nothing to validate; the parse error is reported once per file
    for hit in _schema_errors(ctx.validators[id(check)], ctx.doc, frozenset(), ctx.path):
        yield hit if isinstance(hit, Finding) else hit[1:]


CHECKS: dict[str, Callable[[dict, Context], Iterator[Hit]]] = {
    "frontmatter-parses": check_frontmatter_parses,
    "in-root": check_in_root,
    "max-lines": check_max_lines,
    "text-absent": check_text_absent,
    "name-matches-dir": check_name_matches_dir,
    "schema": check_schema,
    "duplicate-keys": check_duplicate_keys,
    "links-exist": check_links_exist,
    "frontmatter-closed": check_frontmatter_closed,
    "frontmatter-present": check_frontmatter_present,
    "bom": check_bom,
    "symlink": check_symlink,
    "body-present": check_body_present,
    "field-pattern": check_field_pattern,
    "field-max-length": check_field_max_length,
    "field-true": check_field_true,
    "text-present": check_text_present,
    "max-bytes": check_max_bytes,
    "chain-max-bytes": check_chain_max_bytes,
    "sibling-absent": check_sibling_absent,
}


def _run_checks(rules: tuple[Rule, ...], ctx: Context, reported: set[Finding]) -> Iterator[Finding]:
    """The rules' findings; a finding a check yields itself only if it is not in `reported` yet,
    since several checks may report the same sibling as not checked."""
    for rule in rules:
        if rule.check is not None:
            in_root = rule.check["type"] == "in-root"
            for hit in CHECKS[rule.check["type"]](rule.check, ctx):
                if not isinstance(hit, Finding):
                    v1 = _v1_in_root(rule.id, rule.check, hit[1]) if in_root else None
                    yield Finding.make(rule, ctx.path, hit[0], ctx.doc.lines, *hit[1:], v1=v1)
                elif hit not in reported:
                    reported.add(hit)
                    yield hit


# (validator, rule by id) of a host's schema
SchemaCheck = tuple[Validator, dict[str, Rule]]
# (host or "repo", rules, schema check, parser, the config's more in-root roots for the rules)
Owner = tuple[str, tuple[Rule, ...], SchemaCheck | None, str, tuple[str, ...]]


def _needs_mapping(owner: Owner) -> bool:
    _, rules, schema, _, _ = owner
    return schema is not None or any(r.check and r.check["type"] in MAPPING_CHECKS for r in rules)


def _reports(owner: Owner, doc: Document) -> bool:
    """The owner has a rule that reports `doc.error` (unclosed, or another parse error)."""
    wanted = "frontmatter-closed" if doc.unclosed else "frontmatter-parses"
    return any(r.check and r.check["type"] == wanted for r in owner[1])


def _unchecked(docs: dict[str, Document], owners: list[Owner]) -> Iterator[tuple[Document, list[str]]]:
    """(document, owners whose checks need its mapping) for each parse error no selected rule
    reports. One error seen under two scalar modes is reported once."""
    by_error: dict[tuple[tuple[str, int], str | None], list[Owner]] = {}
    for owner in owners:
        doc = docs[owner[3]]
        if doc.error is not None:
            by_error.setdefault((doc.error, doc.error_text), []).append(owner)
    for group in by_error.values():
        doc = docs[group[0][3]]
        lost = [owner[0] for owner in group if _needs_mapping(owner)]
        if lost and not any(_reports(owner, doc) for owner in group):
            yield doc, lost


def _entry(profile: HostProfile, kind: str, rel: str, above: tuple[str, ...]) -> str | None:
    """The name of the first entry of `profile` that checks a file of `kind` at `rel`."""
    return next((name for name, kp in profile.kinds.items() if kp.kind == kind
                 and (not kp.paths or any(matches(p + rel, kp.paths) for p in above))), None)


def lint(root: Path, config: RepoConfig,
         profiles: dict[str, HostProfile]) -> tuple[list[Finding], Counter[str]]:
    """The findings of `root`, numbered (see model.number), and the number of files of each
    kind that a selected rule or schema checked. A host named twice gives each of its findings
    twice: they are one."""
    checked: Counter[str] = Counter()
    with hashing_lines_once():
        found = _lint(root, config, profiles, checked)
    by_line = sorted(dict.fromkeys(found), key=lambda f: f.line or 0)  # stable: yield order
    return sorted(number_findings(by_line), key=Finding.sort_key), checked


def _lint(root: Path, config: RepoConfig, profiles: dict[str, HostProfile],
          checked: Counter[str]) -> list[Finding]:
    selected = [profiles[h] for h in config.hosts]
    validators: dict[tuple[str, str], SchemaCheck] = {
        (p.host, name): (SchemaValidator(kp.schema, format_checker=FORMATS),
                         {r.id: r for r in kp.rules})
        for p in selected for name, kp in p.kinds.items() if kp.schema is not None}
    checks = {id(r.check): r.validator
              for rules in [*(kp.rules for p in selected for kp in p.kinds.values()),
                            *config.rules.values()]
              for r in rules if r.validator is not None}
    above, real_root = prefixes(root), os.path.realpath(root)
    plugins: dict[str, PluginSkills] = {}
    claude_plugins = Plugins(root)
    pruned = whole_dirs(config.exclude)  # matched from the root and above it, as kind_of does
    files, problems = discover(
        root, lambda rel: kind_of(rel, above, config.kinds, claude_plugins),
        lambda rel: bool(pruned) and any(matches(d, pruned) for d in _dir_paths(rel, above)))
    findings = [Finding.make(NOT_CHECKED, rel, None, [], reason) for rel, reason in problems]
    reported: set[Finding] = set()
    contributions: dict[tuple[Path, str], frozenset[str]] = {}
    chains: dict[tuple[int, str], Chain] = {}
    for rel, kind, path in files:
        forget_lines()  # the previous file's lines
        entries = [(p, name) for p in selected
                   if (name := _entry(p, kind, rel, above)) is not None]
        by_host: list[Owner] = [
            (p.host, p.kinds[name].rules, validators.get((p.host, name)),
             p.kinds[name].parser or p.parser, config.host_roots.get(p.host, ()))
            for p, name in entries if not _in_plugin(p.kinds[name].skip_in_plugin, rel, root)]
        repo: list[Owner] = ([("repo", config.rules[kind], None, "pyyaml", ())]
                             if config.rules.get(kind) else [])
        if not by_host and not repo:
            continue  # no selected rule reads this file, so it is never opened
        data = read(path, root)
        if isinstance(data, str):
            findings.append(Finding.make(NOT_CHECKED, rel, None, [], data))
            continue
        if any(rules or schema for _, rules, schema, _, _ in by_host + repo):
            checked[kind] += 1  # a host may load the kind with no rule or schema for it
        docs = {parser: parse_bytes(data, parser) for parser in {o[3] for o in by_host + repo}}

        def context(owner: Owner) -> Context:
            return Context(rel, docs[owner[3]], root, real_root, above, data, checks,
                           contributions, plugins, owner[4], chains)

        owners: list[Owner] = []
        for owner in by_host:
            # A host that does not load the file gets its location finding and no other: its
            # other rules describe how it reads a file it never reads.
            host, rules, *rest = owner
            located = tuple(r for r in rules if r.check and r.check["type"] == "in-root")
            elsewhere = list(_run_checks(located, context(owner), reported))
            findings.extend(elsewhere)
            if not elsewhere:
                owners.append((host, tuple(r for r in rules if r not in located), *rest))
        owners += repo
        for doc, lost in _unchecked(docs, owners):
            (message, line), hosts = doc.error, ", ".join(lost)
            text = doc.error_text or message
            findings.append(Finding.make(FRONTMATTER_UNCHECKED, rel, line, doc.lines,
                                         f"{message} ({hosts})",
                                         line_anchor(doc.lines, line, f"{text} ({hosts})")))
        for owner in owners:
            _, rules, schema, parser, _ = owner
            doc = docs[parser]
            # A profile that reports a missing frontmatter does not also report each missing key.
            reports_absent = any(r.check and r.check["type"] == "frontmatter-present" for r in rules)
            if schema is not None and doc.error is None and (doc.present or not reports_absent):
                validator, by_id = schema
                allowed = config.allowed_keys.get(kind, frozenset())
                for hit in _schema_errors(validator, doc, allowed, rel):
                    if isinstance(hit, Finding):  # once per file, whatever schema stopped
                        if hit not in reported:
                            reported.add(hit)
                            findings.append(hit)
                        continue
                    err, line, detail, anchor = hit
                    findings.append(Finding.make(by_id[_x_rule(err)], rel, line, doc.lines, detail,
                                                 anchor))
            findings.extend(_run_checks(rules, context(owner), reported))
    return findings
