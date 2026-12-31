"""Walk the tree, classify files by kind and run the data-defined rules on each file."""
import base64
import json
import os
import posixpath
import re
import shlex
import stat
import sys
import unicodedata
from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import lru_cache
from html.entities import html5
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Any, NamedTuple, cast
from urllib.parse import unquote, urlsplit

import yaml
from jsonschema import ValidationError
from jsonschema.protocols import Validator

from .files import (discover, exists_inside, file_state, inside, plain, read, resolve_inside,
                    resolve_names, same_tree)
from .formats import FORMATS, SchemaValidator, strip_nfkc
from .frontmatter import (JS_SPACE, Document, Header, anchors_aliases_tags, jsonc_as_json,
                          loads_json, not_json, parse, parse_bytes)
from .model import (Finding, HostProfile, KindGlobs, RepoConfig, Rule, Severity, Unmasked)
from .model import number as number_findings

# Check types that read the parsed frontmatter mapping; they cannot run when it does not parse.
MAPPING_CHECKS = frozenset({"schema", "name-matches-dir", "duplicate-keys", "field-pattern",
                            "field-max-length", "field-true", "mcp-unpinned-package",
                            "mcp-all-tools", "mcp-literal-credential"})

# The kinds whose files the hosts read as Markdown, whatever their name. In the role of one of
# them a file is never read as JSON; in the role of any other kind it is read as JSON when its
# name ends in .json.
MARKDOWN_KINDS = frozenset({"skill", "agent", "agents-md", "instructions", "plugin-agent"})
# The kinds of files that declare MCP servers, read by their format whatever their name: a plugin
# manifest as strict JSON, as the hosts read it; a .toml file, Codex's config.toml, as TOML; any
# other as JSON with comments and trailing commas, as Copilot CLI reads its workspace MCP files
# and VS Code its configuration files (docs/mcp-config.md).
MCP_KINDS = frozenset({"mcp-config"})


def _parser(kind: str, rel: str, parser: str, plugins: dict[str, "Plugins"]) -> str:
    """The parser that reads the file at `rel` in the role of `kind`, whose readers' YAML
    parser is `parser`. A `plugin.json` is read as a plugin manifest, as strict JSON, unless a
    host's manifest or marketplace entry names it in `mcpServers`: then it is an MCP server
    file, read as JSON with comments as every such file (docs/mcp-config.md)."""
    if kind in MCP_KINDS:
        return ("toml" if rel.endswith(".toml")
                else "json" if posixpath.basename(rel) == "plugin.json" and not any(
                    p.names_mcp(rel) for p in plugins.values())
                else "jsonc")
    return "json" if rel.endswith(".json") and kind not in MARKDOWN_KINDS else parser


FRONTMATTER_UNCHECKED = Rule(
    id="repo.frontmatter-unchecked", host="repo", severity=Severity.ERROR,
    source="https://github.com/yaooqinn/skillchecker#frontmatter-that-does-not-parse (a file "
           "whose frontmatter checks could not run must not pass)",
    message="frontmatter does not parse, so these checks did not run", check=None)
# What its v2 fingerprint hashes for its detail: the hosts it names are the run's selection, in
# the run's order, and the profiles' roots decide which load the file (#260).
UNCHECKED = "frontmatter not checked"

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
    the Git root: a checkout inside another tree's folder is not in it. Outside a Git checkout,
    with no .git above the root's path nor above the real path it leads to, only the root's
    own path counts, as a host outside a repository reads only its working directory. Above
    the root, only the names and whether .git exists are used (and, for an in-root check's
    `support-dirs`, whether a folder holds a SKILL.md)."""
    out, prefix, directory = [""], "", Path(os.path.abspath(root))
    real = os.path.realpath(root)
    # exists(), not lexists(): a dangling .git link is neither a Git directory nor a .git file,
    # but one whose target leaves the root counts (see _present). The root's own .git is looked
    # up inside it, those above it by their path.
    found = _present(real, [".git"])
    while not found and directory.parent != directory:
        prefix = f"{directory.name}/{prefix}"
        out.append(prefix)
        directory = directory.parent
        found = os.path.exists(directory / ".git")
    # A root linked into a checkout keeps the names of its own path, to the file system root.
    if found or any(os.path.exists(Path(p) / ".git") for p in Path(real).parents):
        return tuple(out)
    return ("",)


def _present(real_root: str, names: list[str]) -> bool:
    """Whether the path `names` from `real_root` exists, as os.path.exists tells, looked up as
    read looks up a path, so no name outside the root is looked up. A link whose target leaves
    the root is taken as present, as where it leads cannot be told."""
    return exists_inside(real_root, names) is not False


def kinds_of(rel: str, above: tuple[str, ...], kinds: dict[str, KindGlobs],
             plugins: dict[str, "Plugins"], skills: "SkillFolders") -> tuple[str, ...]:
    """Every kind, in the order of `kinds`, that the file has (see has_kind). `plugins`: by
    format (PLUGIN_FORMATS). A host or a skill may read one file in several roles (#32)."""
    return tuple(k for k, spec in kinds.items() if has_kind(spec, rel, above, plugins, skills))


def has_kind(spec: KindGlobs, rel: str, above: tuple[str, ...], plugins: dict[str, "Plugins"],
             skills: "SkillFolders") -> bool:
    """Whether `spec`'s globs match the file's path from the root or a directory above it
    (`above`: the root's prefixes), or a plugin of a format of `spec.plugin_files` gives the
    file its role there (Plugins.gives), or, for a kind of skill folders, the file is in or
    below a folder of the root that holds a SKILL.md; and `spec.exclude` matches none of the
    paths from the root or above it."""
    paths = [p + rel for p in above]
    if spec.globs and any(matches(p, spec.globs) for p in paths):
        return not any(matches(p, spec.exclude) for p in paths)
    # The exclusion before the plugin checks, which may read a manifest.
    return bool(spec.plugin_files or spec.skill_folders) and (
        not any(matches(p, spec.exclude) for p in paths)
        and (any(plugins[fmt].gives(role, rel) for fmt, role in sorted(spec.plugin_files))
             or spec.skill_folders and skills.holds(rel)))


def whole_dirs(exclude: tuple[str, ...]) -> tuple[str, ...]:
    """Globs of the directories an `exclude` leaves out whole: for each `<g>/**`,
    `<g>` for a directory that `<g>` matches, since every path below it matches `<g>/**`, and
    `<g>/**` itself for a directory below one, such as a lint root two levels down. Other
    globs, such as `docs/*`, may leave out only some paths below a directory."""
    return tuple(d for g in exclude if g.endswith("/**") for d in (g[:-len("/**")], g))


def none_below(rel: str, above: tuple[str, ...], kinds: dict[str, KindGlobs]) -> bool:
    """Whether no path below the directory `rel` can get a kind (see kinds_of): for each kind,
    it takes no files from plugins nor the files of skill folders, and each of
    its globs starts with folders (_scanned_from) that neither hold the directory nor lie in
    it, from the root and from each directory above it, or a glob of its `exclude` leaves the
    directory out whole (see whole_dirs). It can be False when no path below gets a kind, as
    for `*.md` below `a`, never True when one does. The walk asks it of each directory, so a
    kind whose globs could match and that excludes no directory whole answers without matching
    a path."""
    dirs = _dir_paths(rel, above)
    folders = [p + rel + "/" for p in above] if rel else list(above)

    def none_of(spec: KindGlobs) -> bool:
        if spec.plugin_files or spec.skill_folders or any(
                start.startswith(f) or f.startswith(start)
                for start in map(_scanned_from, spec.globs) for f in folders):
            whole = whole_dirs(spec.exclude)
            return bool(whole) and any(matches(d, whole) for d in dirs)
        return True
    return all(none_of(spec) for spec in kinds.values())


def _dir_paths(rel: str, above: tuple[str, ...]) -> list[str]:
    """The paths of the directory `rel` from the root and each directory above it. The root
    ('') has them only from above: from the root, its files' paths do not start with '/'."""
    return [p + rel for p in above] if rel else [p[:-1] for p in above if p]


@dataclass(frozen=True)
class Context:
    path: str
    doc: Document
    parser: str  # the parser that read `doc` (_parser)
    root: Path
    real_root: str  # os.path.realpath(root), found once per lint run
    above: tuple[str, ...]  # prefixes(root)
    data: bytes  # the file as read
    # The validator of each `schema` check, by id() of the check, while the rules that hold
    # the checks and their validators are alive.
    validators: dict[int, Validator]
    # The paths each (extension manifest, contribution point) lists, read once per lint run.
    contributions: dict[tuple[Path, str], frozenset[str]]
    # The plugins inside the root by plugin format (PLUGIN_FORMATS), their manifests and skill
    # folders, filled as files need them: a manifest is read once per lint run, however many
    # files it loads.
    plugins: dict[str, "Plugins"]
    host_roots: tuple[str, ...]  # the config's more roots for the in-root rules being run
    user_dirs: dict[str, tuple[str, ...]]  # the config's user locations -> their folders
    # The budget left after each folder by (id() of a chain-max-bytes check, folder from the
    # root), filled as files need them: the files above a folder are counted once per lint run,
    # not once per file below them.
    chains: dict[tuple[int, str], "Chain"]
    # The locations the VS Code workspace settings inside the root add, read once per run.
    settings: "SettingsLocations"

    @property
    def size(self) -> int:
        return len(self.data)


# (line or None, detail), or (line, detail, anchor), and then the measured size of a size
# limit. The anchor is the detail before masking, kept to tell findings apart, or the text the
# fingerprint hashes in place of the detail: a fixed text for a detail that moves with edits
# that do not change the finding, or the detail without data the tool owns (see Finding.make).
# A check may also yield a finding of its own, such as a file it needed but could not check.
Hit = (tuple[int | None, str] | tuple[int | None, str, str | Unmasked]
       | tuple[int | None, str, str | Unmasked, int] | Finding)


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


def _key_path(path: Iterable[Hashable]) -> str:
    """`path` as JSON pairs of each key's type and text: what tells apart (see Unmasked) the
    findings of two key paths that read alike when joined with dots, as `a` > `b.c` and `a.b`
    > `c` do, or that differ in a key's type only, as YAML's 1 and '1' do (#144)."""
    return json.dumps([(type(key).__name__, str(key)) for key in path])


def _document_path(frontmatter: object, path: tuple, mappings: dict[int, dict]) -> tuple:
    """`path` with each key the document's: `properties` puts the schema's key in the path,
    which in a YAML schema may be an equal key of another type, as true is to 1. `mappings`
    holds each mapping's keys, by id."""
    node: Any = frontmatter  # the path's keys are the document's, so node[key] is found
    keys = []
    for key in path:
        if isinstance(node, dict):
            if id(node) not in mappings:
                mappings[id(node)] = {k: k for k in node}
            key = mappings[id(node)][key]
        keys.append(key)
        node = node[key]
    return tuple(keys)


def _schema_errors(validator: Validator, doc: Document, allowed: frozenset[str],
                   rel: str) -> Iterator[tuple[ValidationError, int, str, Unmasked] | Finding]:
    """(error, line, detail, the detail before masking). A key that the schema does not name is
    masked in the detail; the detail before masking names the path by the document's keys (see
    _document_path), as _key_path does.

    jsonschema matches the patterns of patternProperties with `re`, which raises a TypeError on
    a key that is not a string, such as YAML's 1 or true. Then the check reports only a
    SCHEMA_UNCHECKED finding for the file. It names no key or line, and keeps no error found
    before: which key jsonschema meets first, and what it finds before, can follow set order.
    jsonschema also recurses through the value, such as uniqueItems comparing two deeply nested
    arrays, and can pass Python's recursion limit; then it reports a NOT_CHECKED finding for
    the file, in the same way (#445)."""
    try:
        errors = list(validator.iter_errors(doc.frontmatter))
    except TypeError as exc:
        if not _searched_a_key(exc, doc.frontmatter):
            raise
        yield Finding.make(SCHEMA_UNCHECKED, rel, None)
        return
    except RecursionError:
        yield Finding.make(NOT_CHECKED, rel, None, "the schema check stopped: nests too deeply")
        return
    mappings: dict[int, dict] = {}
    for err in errors:
        path = tuple(err.absolute_path)
        if "propertyNames" in _keywords(err):
            # propertyNames does not extend the path; the failing instance is the key itself.
            if not path and err.instance in allowed:
                continue
            path += (err.instance,)
            shown, what = redact(str(err.instance)), ""
        elif err.validator == "required":
            shown = what = err.message
        else:
            field = ".".join(map(str, path)) or "frontmatter"
            shown = f"{field if _named(err) else redact(field)} ({err.validator})"
            what = f"({err.validator})"
        keys = _key_path(_document_path(doc.frontmatter, path, mappings))
        line = doc.line_of(path)
        yield err, line, shown, Unmasked(f"{keys} {what}")


def _x_rule(err: ValidationError) -> str:
    ref = err.schema["x-rule"]  # config.check_x_rules: every keyword that can fail has one
    return ref[err.validator] if isinstance(ref, dict) else ref


def check_frontmatter_parses(check: dict, ctx: Context) -> Iterator[Hit]:
    if ctx.doc.error and not ctx.doc.unclosed:  # frontmatter-closed reports the unclosed case
        message, line = ctx.doc.error
        yield (line, "" if check.get("redact", False) else message,  # it can quote a value
               Unmasked(ctx.doc.error_text or message))


def check_frontmatter_closed(check: dict, ctx: Context) -> Iterator[Hit]:
    if ctx.doc.unclosed:
        yield 1, ctx.doc.error[0]


def check_frontmatter_present(check: dict, ctx: Context) -> Iterator[Hit]:
    if not ctx.doc.present:
        yield 1, "line 1 is not '---'"
    elif not check.get("allow-bom", True) and ctx.doc.lines and ctx.doc.lines[0].startswith("\ufeff"):
        yield 1, "a UTF-8 BOM comes before the '---'"


PLUGIN_MANIFEST = ".claude-plugin/plugin.json"
MARKETPLACE = ".claude-plugin/marketplace.json"
# A marketplace or plugin name Claude Code can install from: letters, digits, '.', '_' and '-',
# starting with a letter or digit.
_INSTALLABLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
# The component fields of a marketplace entry that conflict with plugin.json under strict: false.
_COMPONENTS = ("commands", "agents", "skills", "hooks", "outputStyles", "themes")


def _in_plugin(roots: tuple[str, ...], rel: str, plugins: "Plugins",
               scanning_skills: bool = False) -> bool:
    """The file `rel` sits where a plugin loads it: at a path that matches `roots` below a
    plugin of the lint root (see Plugins.roots), with `scanning_skills` one whose default
    skills/ folder Claude Code scans. Only the plugin's presence counts, so its plugin.json is
    not read."""
    return bool(roots) and any(matches(rel[len(plugin) + 1:] if plugin else rel, roots)
                               for plugin in plugins.roots(posixpath.dirname(rel))
                               if not scanning_skills or plugins.scans_skills(plugin))


EXTENSION_MANIFEST = "package.json"


def _contributed_paths(manifest: Path, root: Path, point: str) -> frozenset[str]:
    """The absolute POSIX path that each entry of `contributes.<point>` in a VS Code extension
    manifest names, joined to the manifest's folder as VS Code joins it (path.posix.join, which
    keeps a leading '/' inside the folder) and normalized. Nothing if the manifest is not a
    regular file inside `root` holding JSON, or lacks the string engines.vscode without which
    VS Code does not load the extension; no entry whose `when` is the constant false."""
    data = read(manifest, root)
    try:
        value = json.loads(data, parse_constant=not_json) if isinstance(data, bytes) else None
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


VSCODE_SETTINGS = ".vscode/settings.json"
# What a location that a VS Code workspace setting adds holds, as a test of the names below it
# and of whether the location is the workspace folder itself (the settings' descriptions, and
# promptFilesLocator.ts#L641-L676: instruction folders are searched 5 levels deep, but not
# below a location that is the workspace folder).
SETTING_FILES: dict[str, Callable[[list[str], bool], bool]] = {
    "chat.agentSkillsLocations": lambda names, _: len(names) == 2 and names[1] == "SKILL.md",
    "chat.agentFilesLocations":
        lambda names, _: len(names) == 1 and names[0].endswith(".agent.md"),
    "chat.instructionsFilesLocations": lambda names, workspace: (
        len(names) <= (1 if workspace else 6) and names[-1].endswith(".instructions.md")),
}

SETTINGS_LOCATION_IGNORED = Rule(
    id="repo.settings-location-ignored", host="repo", severity=Severity.INFO,
    source="https://github.com/yaooqinn/skillchecker#add-a-repository-rule (in-root with "
           "settings: only a relative location inside the lint root is read)",
    message="a location in this VS Code workspace settings file is not read", check=None)


def _unread_reason(key: str) -> str | None:
    """Why a location is not read, for the forms VS Code's setting description names."""
    if key.startswith("~/"):
        return "in the home folder"
    if "\\" in key:
        return "a '\\' separator"
    if key.startswith("/") or re.match(r"[A-Za-z]:", key):
        return "an absolute path"
    if re.search(r"[*?\[\]{}]", key):
        return "a glob pattern"
    return None


@dataclass(frozen=True)
class SettingsLocations:
    """The folders that the VS Code workspace settings inside the lint root add, by setting, as
    (names of the location from the root; whether it is the folder that holds `.vscode`
    itself), and (settings file, detail) of each note on what is not read."""
    locations: dict[str, tuple[tuple[tuple[str, ...], bool], ...]]
    notes: tuple[tuple[str, str], ...]


def _settings_value(root: Path, rel: str) -> dict | str | None:
    """The settings in `rel`, None when there is no such file, or why it is not read."""
    data = read(root / rel, root)
    if data == "file not found":
        return None
    if not isinstance(data, bytes):
        return ("not read (over 1 MiB, or not a regular file inside the root), so no location "
                "in it is read")
    try:
        text = jsonc_as_json(data.decode("utf-8-sig"))
        # VS Code reads an empty settings file as no settings. No setting here is a number, so
        # one is not built: a very long one would raise.
        value = (json.loads(text, parse_constant=not_json, parse_int=lambda _: 0)
                 if text.strip(" \t\r\n") else {})
    except (UnicodeDecodeError, ValueError, RecursionError):
        value = None
    if isinstance(value, dict):
        return value
    return "not JSON with comments, so no location in it is read"


def _name_key(name: str) -> str:
    """The form in which a file name matches another on the system: on Windows without case,
    as os.path.normcase folds it; on macOS with Unicode's full case folding, as the default
    volume (APFS) folds it, which also folds whatever HFS+ folds. A volume formatted case
    sensitive is not told apart: a name that differs only in case may name the same folder,
    so it is taken as that folder. APFS on macOS also finds a name in any of its canonically
    equivalent forms, such as 'é' as one code point or as 'e' and a combining accent: it looks
    a name up by its canonical decomposition (NFD), not by NFKD, which would also join other
    names such as '²' and '2'. So on macOS names match by Unicode's canonical caseless match,
    NFD(casefold(NFD(name))) (The Unicode Standard, 3.13, D145). HFS+ does not decompose the
    characters U+2000 to U+2FFF and U+F900 to U+FAFF (TN1150), so on an HFS+ volume a name
    with one of those that has a canonical decomposition, such as U+2126 OHM SIGN, can name
    another folder than its NFD form."""
    if sys.platform == "darwin":
        return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name).casefold())
    return os.path.normcase(name)


def _names(path: str) -> list[str]:
    """The names of `path` after its drive, with '.' and '..' folded by name."""
    rest = os.path.splitdrive(path)[1]
    # posixpath folds in one pass; ntpath's Python fallback deletes from a list per name.
    folded = posixpath.normpath(rest.replace(os.sep, "/") or "/")
    return [name for name in folded.split("/") if name]


def _below(top: str, path: str) -> tuple[str, ...] | None:
    """The names of `path`, normalised, below the folder `top`, which is absolute and normal;
    None when it is not at or below `top`. As the system's paths: on Windows, '..' stops at a
    drive or a share, and a drive compares without case; a name compares by _name_key, also
    one that ends in '.' or a space, which Windows trims from a path it normalises: Node.js,
    through which VS Code reads, hands each path to Windows with a \\\\?\\ prefix, which turns
    that off. The part after the drive is normalised and compared on its own: Python 3.10
    normalises nothing under a \\\\?\\ prefix, and its relpath reads a name such as 'D:x' as a
    drive."""
    names, top_names = _names(path), _names(top)
    if (os.path.normcase(os.path.splitdrive(path)[0])
            != os.path.normcase(os.path.splitdrive(top)[0])
            or [_name_key(n) for n in names[:len(top_names)]]
            != [_name_key(n) for n in top_names]):
        return None
    return tuple(names[len(top_names):])


def workspace_settings(root: Path, files: Iterable[str]) -> SettingsLocations:
    """The locations that the VS Code workspace settings in each folder of the lint root at or
    above one of `files` add. As VS Code reads a setting (config.ts), a path is trimmed and an
    entry whose value is not a boolean is dropped; a later one of the same path wins, and only
    `true` adds it. A relative path is joined to the folder that holds `.vscode`, as VS Code
    resolves it from the workspace folder, with the system's rules (on Windows, VS Code joins it
    with win32.join: URI.joinPath); one that leaves the lint root by name is not read."""
    # Without the prefix of an extended-length UNC path, whose share '..' must stop at.
    top = plain(os.path.abspath(root))
    folders = sorted({"/".join(parts[:i]) for parts in (f.split("/") for f in files)
                      for i in range(len(parts))})
    locations: dict[str, list[tuple[tuple[str, ...], bool]]] = {
        setting: [] for setting in SETTING_FILES}
    notes: list[tuple[str, str]] = []
    for folder in folders:
        rel = f"{folder}/{VSCODE_SETTINGS}" if folder else VSCODE_SETTINGS
        value = _settings_value(root, rel)
        if isinstance(value, str):
            notes.append((rel, value))
        if not isinstance(value, dict):
            continue
        for setting in SETTING_FILES:
            entries = value.get(setting)
            # VS Code trims a location's path with String.prototype.trim.
            paths = {k.strip(JS_SPACE): v for k, v in entries.items() if isinstance(v, bool)
                     } if isinstance(entries, dict) else {}
            for key in (k for k, v in paths.items() if k and v):
                reason = _unread_reason(key)
                # After './', so that Windows reads no drive in it, such as '1:', which VS Code
                # reads as a name.
                path = os.path.join(top, folder, os.curdir + os.sep + key)
                names = None if reason else _below(top, path)
                if names is not None:
                    # VS Code tells the workspace folder itself by its URI, with case
                    # (resources.ts isEqual), so by its names as written; joinPath keeps a
                    # trailing '/', which makes another URI.
                    locations[setting].append((names, not key.endswith("/") and _names(path)
                                               == _names(os.path.join(top, folder))))
                else:
                    notes.append((rel, f"{setting}, {reason or 'outside the lint root'}"))
    return SettingsLocations({k: tuple(v) for k, v in locations.items()}, tuple(notes))


def _in_settings_location(setting: str, ctx: Context) -> bool:
    """The file is one that a location the workspace settings add for `setting` holds. Like
    VS Code, the check compares names, by _name_key, and does not follow links."""
    names = ctx.path.split("/")
    same = [_name_key(name) for name in names]
    for location, workspace in ctx.settings.locations.get(setting, ()):
        folded = [_name_key(name) for name in location]
        if same[:len(folded)] == folded and len(names) > len(folded) and SETTING_FILES[setting](
                names[len(folded):], workspace):
            return True
    return False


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
    (`direct`) or whose subfolders' SKILL.md (`parents`) the plugin loads."""
    direct: frozenset[str] = frozenset()
    parents: frozenset[str] = frozenset()


_UNREAD = object()  # what _json_file may return for a file it cannot read as JSON


def _json_file(path: Path, root: Path, failed: Any = None, unique: bool = False) -> Any:
    """The JSON value of the file at `path`, read as read reads it; `failed` when it cannot be
    read or is not JSON, or, with `unique`, when an object of it repeats a name (loads_json)."""
    data = read(path, root)
    try:
        return (loads_json(data.decode("utf-8"), unique)
                if isinstance(data, bytes) else failed)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return failed


class JsonFiles:
    """The JSON value of each manifest, the marketplace files Copilot CLI and Claude Code read,
    and each file a Claude Code manifest names in `mcpServers`, as the plugin formats read them,
    read once per lint run
    however many formats read it; _UNREAD for one that cannot be read as JSON, or that repeats a
    name in an object, at any depth. Which value a host reads for such a name is not documented
    for any format, and a reader may refuse the object (RFC 8259, section 4), so it is read as
    one that cannot be read: what it installs does not depend on which value counts (#358)."""

    def __init__(self, root: Path):
        self.root = root
        self._values: dict[Path, Any] = {}

    def __call__(self, path: Path) -> Any:
        if path not in self._values:
            self._values[path] = _json_file(path, self.root, _UNREAD, unique=True)
        return self._values[path]


def _claude_manifest(plugin: Path, root: Path, json_of: JsonFiles) -> tuple[str, object] | None:
    """The manifest file Claude Code reads for `plugin`: its path from the plugin and its JSON
    value, None when it cannot be read or is not JSON; None when it is not a regular file
    inside the root, as for the other formats."""
    if file_state(plugin / PLUGIN_MANIFEST, root) is not True:
        return None
    value = json_of(plugin / PLUGIN_MANIFEST)
    return PLUGIN_MANIFEST, None if value is _UNREAD else value


def _claude_installs(plugin: Path, at: str, manifest: object, root: Path) -> bool:
    """Whether Claude Code installs `plugin` by `manifest`: an object that breaks no rule of
    _CLAUDE_REFUSING, a `name` that keeps the manifest reference's name rules as far as Claude
    Code holds them on every way it installs a plugin."""
    return isinstance(manifest, dict) and _passes(_CLAUDE_SCHEMA, _CLAUDE_REFUSING, manifest)


def _plugin_skills(plugin: Path, manifest: dict, root: Path) -> PluginSkills:
    """The skills that `manifest`, a manifest of `plugin`, loads: the folders its `skills`
    key lists (paths that start with './', or '.') and that resolve inside the plugin, each
    holding one SKILL.md or <name>/SKILL.md folders; or, with no `skills` key and no skills/
    folder, the SKILL.md at the plugin root. A `skills` value that is not a list of such paths
    loads none."""
    if "skills" not in manifest:
        # A skills link whose target leaves the root is taken as the folder its name says.
        has_folder = _is_dir(plugin / "skills", root) is not False
        return PluginSkills() if has_folder else PluginSkills(frozenset({"."}))
    listed = manifest["skills"]
    listed = [listed] if isinstance(listed, str) else listed
    if not isinstance(listed, list) or not all(
            isinstance(p, str) and (p == "." or p.startswith("./")) for p in listed):
        return PluginSkills()
    # Containment is checked on the resolved path: a listed link out of the plugin is dropped.
    folders = frozenset(folder for folder in map(posixpath.normpath, listed)
                        if _resolves_inside(plugin / folder, plugin, root))
    return PluginSkills(folders, folders)


def _is_dir(path: Path, root: Path) -> bool | None:
    """Whether `path` is a folder once links are followed, as os.path.isdir tells, looked up
    as read looks up a path, so no name outside `root` is looked up; None when that cannot be
    told inside the root, as for a link whose target leaves it."""
    try:
        real = resolve_inside(path, root)
        return None if real is None else stat.S_ISDIR(os.lstat(real).st_mode)
    except (OSError, ValueError):
        return False


def _resolves_inside(path: Path, folder: Path, root: Path) -> bool:
    """Whether `path` resolves inside `folder`, both looked up as read looks up a path, so no
    name outside `root` is looked up: not when it leaves the root, even to come back, nor when
    Python cannot resolve it, as on Windows a path longer than it allows; but when the OS
    cannot, such as a dangling link, which read reports when the walk lists it."""
    try:
        real, top = resolve_inside(path, root), resolve_inside(folder, root)
    except OSError:
        return True
    except ValueError:
        return False
    return real is not None and top is not None and inside(real, top)


@dataclass(frozen=True)
class PluginAgents:
    """The files a plugin loads as agents, as normalized paths from its root: every .md below a
    folder of `trees`, every .agent.md directly in a folder of `folders`, and the .md `files`."""
    trees: frozenset[str] = frozenset()
    folders: frozenset[str] = frozenset()
    files: frozenset[str] = frozenset()

    def loads(self, path: str) -> bool:
        return path.endswith(".md") and (
            path in self.files or any(path.startswith(f"{tree}/") for tree in self.trees)
            or path.endswith(".agent.md") and (posixpath.dirname(path) or ".") in self.folders)


def _plugin_agents(plugin: Path, manifest: dict, root: Path) -> PluginAgents:
    """The subagents that `manifest`, a manifest of `plugin`, loads in Claude Code: the paths its
    `agents` key lists, which must start with './', or every .md under agents/."""
    if "agents" not in manifest:
        return PluginAgents(trees=frozenset({"agents"}))
    listed = manifest["agents"]
    listed = [listed] if isinstance(listed, str) else listed
    if not isinstance(listed, list) or not all(
            isinstance(p, str) and p.startswith("./") for p in listed):
        return PluginAgents()
    # A listed path that resolves outside the plugin, through '..' or a link, is dropped.
    return PluginAgents(files=frozenset(
        path for path in map(posixpath.normpath, listed)
        if _resolves_inside(plugin / path, plugin, root)))


def _claude_mcp(manifest: dict) -> frozenset[str]:
    """The files Claude Code reads for the `mcpServers` of `manifest`: each path
    (_claude_mcp_file), alone or in a list. None from a list that holds anything but paths and
    inline maps, which fails Claude Code's validation."""
    listed = _claude_mcp_sources(manifest.get("mcpServers"))
    return frozenset(path for path in map(_claude_mcp_file, listed) if path is not None)


def _claude_mcp_sources(value: object) -> list:
    """The sources of a Claude Code manifest's `mcpServers` value, in the order it loads them:
    a path or an inline map, alone or in a list; none from a list that holds anything else,
    which fails Claude Code's validation."""
    listed = value if isinstance(value, list) else [value]
    return listed if all(isinstance(p, (str, dict)) for p in listed) else []


def _claude_mcp_file(source: object) -> str | None:
    """The normalized path from the plugin of the file a source of a Claude Code manifest's
    `mcpServers` names: a path (_mcp_path) that passes the manifest path rules
    (_component_path); None for any other source."""
    if not (_mcp_path(source) and _component_path("mcpServers", source)):
        return None
    return posixpath.normpath(cast(str, source))


def _claude_loads(server: object) -> bool:
    """Whether Claude Code loads a server definition, as Claude Code 2.1.357 was observed to
    (docs/mcp-config.md, Claude Code's merge of a plugin's sources): a local one with a
    non-empty string `command`, and `args` a list of strings and `env` an object of strings if
    given; a remote one whose `type` is http, sse or ws, with a non-empty string `url` and
    `headers` an object of strings if given. Where unsure it says no, so a definition replaces
    another only when it surely loads."""
    if not isinstance(server, dict) or server.get("type", "stdio") not in (
            "stdio", "http", "sse", "ws"):
        return False
    local = server.get("type", "stdio") == "stdio"
    target = server.get("command" if local else "url")
    strings = server.get("env" if local else "headers", {})
    args = server.get("args", []) if local else []
    return (isinstance(target, str) and target != "" and isinstance(strings, dict)
            and all(isinstance(v, str) for v in strings.values())
            and isinstance(args, list) and all(isinstance(a, str) for a in args))


# Where Copilot CLI looks for a plugin's manifest, from the plugin root, in its order.
COPILOT_MANIFESTS = (".plugin/plugin.json", "plugin.json", ".github/plugin/plugin.json",
                     PLUGIN_MANIFEST)
# Where it looks for a marketplace's file, from the marketplace root, in its order.
COPILOT_MARKETPLACES = ("marketplace.json", ".plugin/marketplace.json",
                        ".github/plugin/marketplace.json", MARKETPLACE)
# The Agent Plugins `$schema` identifiers Copilot CLI recognises, by specification version.
AGENT_PLUGINS = {"https://agent-plugins.org/schemas/1.0.0/plugin.schema.json": "1.0.0",
                 "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json": "1.1.0"}
_AGENT_PLUGINS_SCHEMAS = "https://agent-plugins.org/schemas/"
# The copilot host's schema of a plugin manifest: its rules are the manifest's findings, and
# those of _COPILOT_REFUSING decide here which manifests Copilot CLI installs a plugin by.
_COPILOT_SCHEMA = SchemaValidator(json.loads(
    (Path(__file__).parent / "data" / "hosts" / "copilot" / "plugin-manifest.schema.json")
    .read_text(encoding="utf-8")), format_checker=FORMATS)
# An Agent Plugins break rejects the plugin (the specification, section 5.2); a $schema under
# its prefix that names no version, and a legacy name outside lowercase kebab-case, are taken as
# no plugin (docs/copilot-plugins.md, questions 7 and 6).
_COPILOT_REFUSING = frozenset({"host.copilot.plugin-manifest-rejected",
                               "host.copilot.plugin-manifest-schema",
                               "host.copilot.plugin-manifest-name"})
# The codex host's schema, as the copilot one: a compatibility manifest with a $schema, or
# without a name, installs no plugin (docs/codex-plugins.md, question 4).
_CODEX_SCHEMA = SchemaValidator(json.loads(
    (Path(__file__).parent / "data" / "hosts" / "codex" / "plugin-manifest.schema.json")
    .read_text(encoding="utf-8")), format_checker=FORMATS)
_CODEX_REFUSING = frozenset({"host.codex.plugin-manifest-schema",
                             "host.codex.plugin-manifest-name"})
# The claude-code host's schema, as the copilot one: a manifest without a name that keeps the
# name rules installs no plugin (the schema's $comment).
_CLAUDE_SCHEMA = SchemaValidator(json.loads(
    (Path(__file__).parent / "data" / "hosts" / "claude-code" / "plugin-manifest.schema.json")
    .read_text(encoding="utf-8")), format_checker=FORMATS)
_CLAUDE_REFUSING = frozenset({"host.claude-code.plugin-manifest-name"})


def _passes(validator: Validator, refusing: frozenset[str], manifest: dict) -> bool:
    """Whether `manifest` breaks none of the `refusing` rules of a host's manifest schema."""
    return not any(_x_rule(err) in refusing for err in validator.iter_errors(manifest))


def _agent_plugins_first(locations: tuple[str, ...]) -> Callable[
        [Path, Path, JsonFiles], tuple[str, object] | None]:
    """The PluginFormat.reads of a host that reads a root plugin.json that targets Agent
    Plugins before its own manifest `locations`, in their order."""
    # A manifest location's folder, such as .plugin/, belongs to the plugin above it.
    folders = tuple(f"/{posixpath.dirname(at)}" for at in locations if posixpath.dirname(at))

    def reads(plugin: Path, root: Path, json_of: JsonFiles) -> tuple[str, object] | None:
        """The manifest file the host reads for `plugin`: its path from the plugin and its JSON
        value, _UNREAD when it cannot be read as JSON; None when it reads none. A root
        plugin.json whose `$schema` is an Agent Plugins identifier comes first, and so does one
        that cannot be read as JSON, as it might be one. Otherwise the first of `locations`
        that is a regular file inside the root, unless it targets Agent Plugins outside the
        plugin root."""
        if f"/{plugin.relative_to(root).as_posix()}".endswith(folders):
            return None
        # A root plugin.json that cannot be looked at might target Agent Plugins too, so no
        # other manifest stands in for it.
        top_state = file_state(plugin / "plugin.json", root)
        if isinstance(top_state, str):
            return None
        top = json_of(plugin / "plugin.json") if top_state is True else None
        if top is _UNREAD or isinstance(top, dict) and _agent_plugins_schema(top):
            return "plugin.json", top
        present = next((at for at in locations if (
            top_state if at == "plugin.json" else file_state(plugin / at, root)) is True), None)
        if present is None:
            return None
        first = top if present == "plugin.json" else json_of(plugin / present)
        # An Agent Plugins manifest anywhere but the plugin root is no manifest the host reads.
        return (None if isinstance(first, dict) and _agent_plugins_schema(first)
                else (present, first))

    return reads


_copilot_manifest = _agent_plugins_first(COPILOT_MANIFESTS)


def _copilot_installs(plugin: Path, at: str, manifest: object, root: Path) -> bool:
    """Whether Copilot CLI installs `plugin` by `manifest`, its file at `at`: a JSON object that
    breaks no rule of _COPILOT_REFUSING and resolves inside the plugin."""
    return (isinstance(manifest, dict) and _resolves_inside(plugin / at, plugin, root)
            and _passes(_COPILOT_SCHEMA, _COPILOT_REFUSING, manifest))


def _agent_plugins_schema(manifest: dict) -> bool:
    """Whether the `$schema` of `manifest` names an Agent Plugins version, supported or not."""
    schema = manifest.get("$schema")
    return isinstance(schema, str) and schema.startswith(_AGENT_PLUGINS_SCHEMAS)


def _agent_plugins_version(manifest: dict) -> str | None:
    """The Agent Plugins version that the `$schema` of `manifest` names, if Copilot CLI
    supports it."""
    schema = manifest.get("$schema")
    return AGENT_PLUGINS.get(schema) if isinstance(schema, str) else None


def _copilot_paths(plugin: Path, value: object, root: Path) -> frozenset[str]:
    """The paths a legacy component path field lists, folders or a file: each string that
    passes the path rules (_copilot_path) and resolves inside the plugin. Nothing from a value
    that is not a string or a list."""
    listed = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    return frozenset(folder for folder in map(_copilot_path, listed)
                     if folder is not None and _resolves_inside(plugin / folder, plugin, root))


def _copilot_path(path: object) -> str | None:
    """A legacy component path as Copilot CLI reads one: a string from the plugin root, with
    or without './', normalized; None for one that is absolute (on any system), has a '..'
    name or a backslash, or is not a string."""
    if not isinstance(path, str) or not path or "\\" in path or ".." in path.split("/"):
        return None
    folder = posixpath.normpath(path)
    # A drive, as in C:/lib or C:lib, is no path from the plugin root on Windows.
    return None if folder.startswith("/") or PureWindowsPath(folder).drive else folder


def _rooted_nowhere(path: object) -> bool:
    """A string that is a path from some folder: not empty, not absolute, and with no drive
    (_copilot_paths)."""
    return (isinstance(path, str) and path != "" and not path.startswith("/")
            and not PureWindowsPath(path).drive)


def _copilot_skills(plugin: Path, manifest: dict, root: Path) -> PluginSkills:
    """The skills Copilot CLI loads by `manifest`, a manifest of `plugin`: in an Agent Plugins
    plugin, those one folder below skills/; in a legacy one, those one folder below each folder
    its `skills` key lists, else below skills/, or, with neither the key nor a skills/ folder,
    the SKILL.md at the plugin root."""
    if _agent_plugins_version(manifest) is not None:
        return PluginSkills(parents=frozenset({"skills"}))
    if "skills" in manifest:
        return PluginSkills(parents=_copilot_paths(plugin, manifest["skills"], root))
    if _is_dir(plugin / "skills", root) is False:
        return PluginSkills(direct=frozenset({"."}))
    return PluginSkills(parents=frozenset({"skills"}))


def _copilot_agents(plugin: Path, manifest: dict, root: Path) -> PluginAgents:
    """The agents Copilot CLI loads by `manifest`, a manifest of `plugin`: the .agent.md files
    in com.github.copilot/agents/ of an Agent Plugins 1.0.0 plugin, the only version whose
    agent location the docs give; in a legacy one, those in each folder its `agents` key lists,
    else in agents/."""
    version = _agent_plugins_version(manifest)
    if version is not None:
        return PluginAgents(folders=frozenset(
            {"com.github.copilot/agents"} if version == "1.0.0" else ()))
    if "agents" in manifest:
        return PluginAgents(folders=_copilot_paths(plugin, manifest["agents"], root))
    return PluginAgents(folders=frozenset({"agents"}))


def _mcp_path(value: object) -> bool:
    """Whether a manifest's `mcpServers` value is a path, as written, to a `.json` file: each
    host's page names a JSON file there, such as `.mcp.json`, and a path such as `s.json/`
    names a folder, though it normalizes to the file's path. Claude Code reads a bundle
    (`.mcpb`, `.dxt`) for one, which is no file of servers."""
    return isinstance(value, str) and value.endswith(".json")


def _copilot_mcp(manifest: dict) -> frozenset[str]:
    """The file Copilot CLI reads for the `mcpServers` of `manifest`, a legacy manifest: a
    path (_mcp_path) that passes the other component path fields' path rules (_copilot_path).
    An Agent Plugins manifest has no such field: its servers are in mcp.json."""
    value = manifest.get("mcpServers")
    path = _copilot_path(value) if _mcp_path(value) else None
    return frozenset(() if _agent_plugins_version(manifest) is not None or path is None
                     else (path,))


# Codex's compatibility manifest, read when the plugin root has no Agent Plugins plugin.json.
CODEX_MANIFEST = ".codex-plugin/plugin.json"
_codex_manifest = _agent_plugins_first((CODEX_MANIFEST,))


def _codex_installs(plugin: Path, at: str, manifest: object, root: Path) -> bool:
    """Whether Codex installs `plugin` by `manifest`, its file at `at`, which resolves inside
    the plugin: a root plugin.json that targets Agent Plugins 1.0.0, the one version the OpenAI
    docs give, and breaks none of its rules (the copilot schema holds them, see
    _copilot_installs); or a .codex-plugin/plugin.json object that breaks no rule of
    _CODEX_REFUSING: it has no `$schema` and a `name` of 1 to 64 characters. Its listing and
    review metadata does not decide it (docs/codex-plugins.md, question 4). PluginFormat.reads
    gives no compatibility manifest whose `$schema` targets Agent Plugins outside the plugin
    root, as for Copilot CLI."""
    if at == "plugin.json":
        return (isinstance(manifest, dict) and _agent_plugins_version(manifest) == "1.0.0"
                and _copilot_installs(plugin, at, manifest, root))
    return (isinstance(manifest, dict) and _passes(_CODEX_SCHEMA, _CODEX_REFUSING, manifest)
            and _resolves_inside(plugin / at, plugin, root))


def _codex_skills(plugin: Path, manifest: dict, root: Path) -> PluginSkills:
    """The skills Codex loads by `manifest`, a manifest of `plugin`: in an Agent Plugins plugin,
    those one folder below skills/; in a compatibility one, those one folder below each folder
    its `skills` key lists, a string or a list of strings, by a path that starts with './' and
    names a folder below the plugin root, and none without the key (docs/codex-plugins.md,
    questions 1 and 5)."""
    if _agent_plugins_version(manifest) is not None:
        return PluginSkills(parents=frozenset({"skills"}))
    listed = manifest.get("skills", [])
    listed = [listed] if isinstance(listed, str) else listed
    if not (isinstance(listed, list) and all(isinstance(p, str) for p in listed)):
        return PluginSkills()
    return PluginSkills(parents=_codex_paths(plugin, listed, root) - {"."})


def _codex_paths(plugin: Path, listed: list[str], root: Path) -> frozenset[str]:
    """The paths of a compatibility manifest's path field that `listed` holds: each that
    passes the path rules (_codex_path) and resolves inside the plugin."""
    return _copilot_paths(plugin, [p for p in listed if _codex_path(p) is not None], root)


def _codex_path(path: object) -> str | None:
    """A compatibility manifest's path: one that starts with './' (the packaging page's path
    rules), read as Copilot CLI reads one (_copilot_path). What follows './' is a path from the
    plugin root: './/skills' names no such path."""
    return (_copilot_path(path) if isinstance(path, str) and path.startswith("./")
            and not path.startswith(".//") else None)


def _codex_mcp(manifest: dict) -> frozenset[str]:
    """The file Codex reads for the `mcpServers` of `manifest`, a compatibility manifest: a
    path (_mcp_path, _codex_path). A portable plugin's servers are in mcp.json, whatever the
    manifests declare."""
    value = manifest.get("mcpServers")
    path = _codex_path(value) if _mcp_path(value) else None
    return frozenset(() if _agent_plugins_version(manifest) is not None or path is None
                     else (path,))


def _no_agents(plugin: Path, manifest: dict, root: Path) -> PluginAgents:
    return PluginAgents()


def _entry_path(source: object, base: object) -> str | None:
    """The normalized path from the marketplace root that a relative-path `source` of a
    marketplace entry names: '.' or a path that starts with './', or a bare name (no '/') under
    `base`, the marketplace's metadata.pluginRoot. None for any other source, or for a path with
    a '..' name, a backslash, or a leading '/', which Claude Code refuses."""
    if not isinstance(source, str):
        return None
    if source == "." or source.startswith("./"):
        path = source
    elif source and "/" not in source and isinstance(base, str):
        path = f"{base}/{source}"
    else:
        return None
    if "\\" in path or path.startswith("/") or ".." in path.split("/"):
        return None
    return posixpath.normpath(path)


def _installable(name: object) -> bool:
    return isinstance(name, str) and _INSTALLABLE.match(name) is not None


# Names Claude Code refuses for any marketplace: the members every JavaScript object has, and
# the names it gives plugins that come from no marketplace.
_RESERVED = frozenset({"constructor", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable",
                       "toLocaleString", "toString", "valueOf",
                       "inline", "builtin", "skills-dir", "synced", "claude-plugin-test"})


def _marketplace_named(value: dict) -> bool:
    """The marketplace file's object has a `name` Claude Code can register (letters, digits,
    '.', '_' and '-', no '..', not reserved (see _RESERVED), not starting with 'claudeai-'),
    an `owner` with a non-empty string `name`, and a `plugins` list."""
    name, owner = value.get("name"), value.get("owner")
    return (isinstance(name, str) and _installable(name) and ".." not in name
            and name not in _RESERVED
            and not name.startswith("claudeai-") and isinstance(owner, dict)
            and isinstance(owner.get("name"), str) and owner["name"] != ""
            and isinstance(value.get("plugins"), list))


def _component_path(key: str, path: object) -> bool:
    """A component path that passes the manifest path rules: it starts with './', or, for
    `skills`, is '.', and has no '..' name."""
    return (isinstance(path, str) and (path.startswith("./") or key == "skills" and path == ".")
            and ".." not in path.split("/"))


def _valid_entry(entry: object) -> bool:
    """A plugin entry that passes the entry schema on the fields read here: a `name` Claude Code
    can install, a boolean `strict` if any, and `skills` and `agents`, if any, each a component
    path or a list of them."""
    return (isinstance(entry, dict) and _installable(entry.get("name"))
            and isinstance(entry.get("strict", True), bool)
            and all(_component_path(key, entry[key]) or isinstance(entry[key], list)
                    and all(_component_path(key, p) for p in entry[key])
                    for key in ("skills", "agents") if key in entry))


def _marketplace_plugins(market: Path, root: Path, json_of: JsonFiles
                         ) -> dict[str, tuple[tuple[int, dict], ...]]:
    """The plugins that the marketplace file of the folder `market` adds from inside it, by
    their normalized path from it ('.' for the folder itself), each with the entries that add
    it and their index in `plugins`. An entry adds one when it is valid (see _valid_entry),
    each entry on its own, and its relative-path `source` (see _entry_path) resolves inside the
    folder. Nothing when Claude Code installs nothing from the file: it cannot be read, is not
    JSON, or is not an object that _marketplace_named accepts; nor when it repeats a name in an
    object, read as a manifest that does (JsonFiles)."""
    value = json_of(market / MARKETPLACE)
    if not (isinstance(value, dict) and _marketplace_named(value)):
        return {}
    metadata = value.get("metadata")
    base = metadata.get("pluginRoot") if isinstance(metadata, dict) else None
    found: dict[str, list[tuple[int, dict]]] = {}
    for i, entry in enumerate(value["plugins"]):
        path = _entry_path(entry.get("source"), base) if _valid_entry(entry) else None
        # A path through a link that leaves the folder is refused, as Claude Code refuses it.
        if path is not None and _resolves_inside(market / path, market, root):
            found.setdefault(path, []).append((i, entry))
    return {path: tuple(entries) for path, entries in found.items()}


def _paths(value: object) -> list:
    if isinstance(value, str):
        return [value]
    return list(value) if isinstance(value, list) else [None]


def _with_entry(manifest: dict, entry: dict) -> dict:
    """plugin.json `manifest` with the skills and subagents of a marketplace `entry` appended,
    as strict mode appends them. A value that is not a path or a list spoils the list, as it
    would in either file alone."""
    combined = dict(manifest)
    for key in ("skills", "agents"):
        if key in entry:
            combined[key] = _paths(manifest.get(key, [])) + _paths(entry[key])
    return combined


@dataclass(frozen=True)
class PluginFormat:
    """How a host finds its plugins inside the lint root and reads what each loads (see
    Plugins)."""
    manifests: tuple[str, ...]  # paths from a folder, any of which makes the folder a plugin
    marketplace: bool  # whether a MARKETPLACE file adds plugins (see _marketplace_plugins)
    # (plugin, root, the run's JsonFiles): the manifest file the host reads for the plugin, as
    # (its path from the plugin, its JSON value), or None
    reads: Callable[[Path, Path, JsonFiles], tuple[str, object] | None]
    # (plugin, that path, that value, root): whether the host installs the plugin by it
    installs: Callable[[Path, str, object, Path], bool]
    skills: Callable[[Path, dict, Path], PluginSkills]  # (plugin, manifest, root)
    agents: Callable[[Path, dict, Path], PluginAgents]  # (plugin, manifest, root)
    # (manifest): the normalized paths from the plugin of the files the manifest names in
    # `mcpServers`, by the host's path rules; where each leads is looked up by Plugins.real
    mcp_servers: Callable[[dict], frozenset[str]]
    contained: bool  # a skill or agent loads only if it resolves inside its plugin
    hidden: bool = True  # a skill loads from a folder whose name starts with '.'
    # Paths from a folder, in the host's order, of the marketplace file whose entries' own
    # mcpServers the host reads (Plugins.reads_marketplace); Copilot CLI's only.
    marketplaces: tuple[str, ...] = ()


# Claude Code's default skills/ folder is a profile's `plugin-roots`, which needs no manifest.
PLUGIN_FORMATS = {
    "claude-code": PluginFormat((PLUGIN_MANIFEST,), True, _claude_manifest, _claude_installs,
                                _plugin_skills, _plugin_agents, _claude_mcp, False),
    "copilot": PluginFormat(COPILOT_MANIFESTS, False, _copilot_manifest, _copilot_installs,
                            _copilot_skills, _copilot_agents, _copilot_mcp, True,
                            marketplaces=COPILOT_MARKETPLACES),
    "codex": PluginFormat(("plugin.json", CODEX_MANIFEST), False, _codex_manifest,
                          _codex_installs, _codex_skills, _no_agents, _codex_mcp, True,
                          hidden=False)}


class Plugins:
    """The plugins of one format inside the lint root, found as the files ask: each directory
    is looked at once, and each manifest or marketplace file is read once, for its skills, its
    subagents and the MCP server files it names alike. A plugin is a directory that holds one
    of the format's manifests as a regular file inside the root, or, for a format with
    marketplaces, that an entry of a MARKETPLACE file at or above it adds."""

    def __init__(self, root: Path, plugin_format: PluginFormat, json_of: JsonFiles):
        self.root = root
        self.format = plugin_format
        self._json_of = json_of  # shared by the formats of a run
        self._above: dict[str, tuple[str, ...]] = {}  # directory -> plugin roots at or above it
        self._markets: dict[str, tuple[str, ...]] = {}  # directory -> marketplaces at or above
        self._added: dict[str, dict[str, tuple[tuple[int, dict], ...]]] = {}  # _marketplace_plugins
        self._own: dict[str, bool] = {}  # plugin -> whether it holds a manifest
        self._read: dict[str, tuple[str, object] | None] = {}  # see PluginFormat.reads
        self._manifests: dict[str, dict | None] = {}
        self._agents: dict[str, PluginAgents] = {}
        self._skills: dict[str, PluginSkills] = {}
        self._mcp: dict[str, frozenset[str]] = {}  # plugin -> real of each PluginFormat.mcp_servers
        self._real: dict[str, str | None] = {}  # path -> see real
        self._market_at: dict[str, str | None] = {}  # folder -> see _marketplace_at
        self._market_mcp: dict[str, frozenset[str]] = {}  # folder -> see _marketplace_mcp
        self._entry_loads: dict[str, bool] = {}  # plugin -> see entry_loads
        self._mcp_merge: dict[str, dict[str | None, tuple[frozenset, frozenset]]] = {}  # mcp_merge
        # A marketplace location's folder, such as .github/plugin, belongs to the folder above.
        self._market_folders = tuple(f"/{posixpath.dirname(at)}"
                                     for at in plugin_format.marketplaces if posixpath.dirname(at))

    def gives(self, role: str, rel: str) -> bool:
        """Whether a plugin gives the file `rel` the role of a kind item (KindGlobs.plugin_files):
        `manifest`, `agents`, `mcp-servers` or `marketplace`."""
        return {"manifest": self.reads_manifest, "agents": self.loads_agent,
                "mcp-servers": self.names_mcp, "marketplace": self.reads_marketplace}[role](rel)

    def names_mcp(self, rel: str) -> bool:
        """Whether a manifest that a plugin above the file `rel` is installed by names it in
        `mcpServers` (PluginFormat.mcp_servers), or an entry of a marketplace file above it does
        (_marketplace_mcp): whether `rel` resolves to the file a named path resolves to (real),
        as the hosts follow links in the path. Either names only a `.json` file (_mcp_path), so
        no other file asks."""
        if not rel.endswith(".json"):
            return False
        for plugin in self.roots(posixpath.dirname(rel)):
            if plugin not in self._mcp:
                self._mcp[plugin] = frozenset(
                    self.real(f"{plugin}/{path}" if plugin else path)
                    for manifest in self.manifests(plugin)
                    for path in self.format.mcp_servers(manifest)) - {None}
            if self.real(rel) in self._mcp[plugin]:
                return True
        folder = rel
        while self.format.marketplaces and folder:
            folder = posixpath.dirname(folder)
            if self.real(rel) in self._marketplace_mcp(folder):
                return True
        return False

    def real(self, rel: str) -> str | None:
        """The path from the lint root of the file at `rel` once its links are followed, looked
        up as read looks up a path, so no name outside the root is looked up (resolve_names):
        each path to one file gives the same, by its names as spelled. For a file that does not
        resolve, such as a dangling link, which read reports where the walk lists it, the path
        its folder resolves to and its own name, or `rel` as written when its folder does not
        resolve either, as the walk lists no file there; None when resolving it leaves the
        root, or Python cannot resolve it."""
        if rel not in self._real:
            try:
                names = resolve_names(self._path(rel), self.root)
                self._real[rel] = None if names is None else "/".join(names)
            except OSError:
                folder, _, name = rel.rpartition("/")
                try:
                    above = resolve_names(self._path(folder), self.root) if folder else []
                    self._real[rel] = None if above is None else "/".join([*above, name])
                except (OSError, ValueError):
                    self._real[rel] = rel
            except ValueError:
                self._real[rel] = None
        return self._real[rel]

    def reads_marketplace(self, rel: str) -> bool:
        """Whether the file `rel` is the marketplace file the host reads in its folder."""
        return self.marketplace_root(rel) is not None

    def marketplace_root(self, rel: str) -> str | None:
        """The folder, from the lint root, whose marketplace file (_marketplace_at) is `rel`."""
        for at in self.format.marketplaces:
            if rel == at or rel.endswith(f"/{at}"):
                folder = rel[:-len(at)].rstrip("/")
                if self._marketplace_at(folder) == at:
                    return folder
        return None

    def _marketplace_at(self, folder: str) -> str | None:
        """The marketplace file the host reads in `folder`, as its path from it: the first of
        the format's locations that is a regular file inside the root, whether or not it can
        be read, as for a manifest. None in a location's own folder (_market_folders)."""
        if folder not in self._market_at:
            path = self._path(folder)
            self._market_at[folder] = None if f"/{folder}".endswith(self._market_folders) else next(
                (at for at in self.format.marketplaces if file_state(path / at, self.root) is True),
                None)
        return self._market_at[folder]

    def source_folder(self, market: str, marketplace: dict, source: object) -> str | None:
        """The folder, from the lint root, that a marketplace entry's `source` names: a string,
        a path from the marketplace root `market` with or without './', below the marketplace's
        `metadata.pluginRoot` if it has one, as Copilot CLI 1.0.129 was observed to read it for
        every such source, read as a legacy component path (_copilot_paths). None for a path
        the host refuses."""
        metadata = marketplace.get("metadata")
        base = metadata.get("pluginRoot") if isinstance(metadata, dict) else None
        base = base if isinstance(base, str) and base else None
        # Each part is a path from the folder above it, so neither may be empty, absolute or
        # on a drive; a '..' name or a backslash stays in the joined path, which refuses it.
        if not (_rooted_nowhere(source) and (base is None or _rooted_nowhere(base))):
            return None
        for path in _copilot_paths(self._path(market),
                                   f"{base}/{source}" if base else source, self.root):
            return "/".join(name for name in (market, path) if name and name != ".")
        return None

    def entry_loads(self, plugin: str) -> bool:
        """Whether the host uses a marketplace entry's `mcpServers` for the plugin at `plugin`:
        a folder whose files are a legacy plugin's, or no plugin's, that ships no MCP
        configuration of its own (.mcp.json, .github/mcp.json or a manifest's `mcpServers`).
        Not for an Agent Plugins plugin, nor where a manifest is present that the host installs
        no plugin by, as one in an Agent Plugins plugin's .plugin folder, nor for a folder that
        is not there, which the host installs nothing from (docs/mcp-config.md, A marketplace
        entry's servers)."""
        if plugin not in self._entry_loads:
            path, manifest = self._path(plugin), self.manifest(plugin)
            if manifest is None:
                loads = _is_dir(path, self.root) is not False and not any(
                    file_state(path / at, self.root) is True for at in self.format.manifests)
            else:
                loads = not _agent_plugins_schema(manifest) and "mcpServers" not in manifest
            self._entry_loads[plugin] = loads and not any(
                file_state(path / at, self.root) is True for at in (".mcp.json", ".github/mcp.json"))
        return self._entry_loads[plugin]

    def _marketplace_mcp(self, market: str) -> frozenset[str]:
        """The files, from the lint root, that the entries of the marketplace file of `market`
        name in `mcpServers` (_mcp_path), each from its plugin's source folder as a legacy
        manifest's path (_copilot_path), for a plugin the host uses them for (entry_loads), by
        the path it resolves to (real), when that is inside the plugin's. None from a file that
        cannot be read as JSON or repeats a name (JsonFiles)."""
        if market not in self._market_mcp:
            at = self._marketplace_at(market)
            value = self._json_of(self._path(market) / at) if at else None
            entries = value.get("plugins") if isinstance(value, dict) else None
            named: set[str] = set()
            for entry in entries if isinstance(entries, list) else ():
                named_by = entry.get("mcpServers") if isinstance(entry, dict) else None
                plugin = (self.source_folder(market, cast(dict, value), entry.get("source"))
                          if _mcp_path(named_by) else None)
                path = _copilot_path(named_by)
                if plugin is None or path is None or not self.entry_loads(plugin):
                    continue
                # Copilot CLI 1.0.129 ignores an entry's path that resolves out of the plugin;
                # a file that does not resolve counts by its folder (real).
                top, file = self.real(plugin), self.real(f"{plugin}/{path}" if plugin else path)
                if top is not None and file is not None and (
                        top in ("", file) or file.startswith(f"{top}/")):
                    named.add(file)
            self._market_mcp[market] = frozenset(named)
        return self._market_mcp[market]

    def _manifest_file(self, plugin: str) -> tuple[str, object] | None:
        if plugin not in self._read:
            self._read[plugin] = self.format.reads(self._path(plugin), self.root, self._json_of)
        return self._read[plugin]

    def manifest(self, plugin: str) -> dict | None:
        """The manifest the host installs the plugin at `plugin` from the root by, or None."""
        if plugin not in self._manifests:
            found = self._manifest_file(plugin)
            installs = found is not None and self.format.installs(self._path(plugin), *found,
                                                                  self.root)
            self._manifests[plugin] = cast(dict, found[1]) if installs else None
        return self._manifests[plugin]

    def reads_manifest(self, rel: str) -> bool:
        """Whether the file `rel` is the manifest the host reads for a plugin (see
        PluginFormat.reads), installed by it or not."""
        for at in self.format.manifests:
            if rel == at or rel.endswith(f"/{at}"):
                found = self._manifest_file(rel[:-len(at)].rstrip("/"))
                if found is not None and found[0] == at:
                    return True
        return False

    def _path(self, rel: str) -> Path:
        return self.root.joinpath(*rel.split("/"))

    def _added_by(self, directory: str) -> list[tuple[str, int, dict]]:
        """(marketplace, index, entry) for each marketplace entry that adds the directory as a
        plugin."""
        return [(market, i, entry) for market in self._markets[directory]
                for i, entry in self._added[market].get(
                    (directory[len(market) + 1:] if market else directory) or ".", ())]

    def _entries(self, directory: str) -> list[dict]:
        """The marketplace entries that add the directory as a plugin."""
        return [entry for _, _, entry in self._added_by(directory)]

    def scans_skills(self, plugin: str) -> bool:
        """Whether Claude Code scans the plugin's default skills/ folder: unless it has no
        plugin.json and each entry that adds it has the marketplace root as its source and
        lists skills of its own, whose folders then load instead."""
        return self._own[plugin] or any(market != plugin or "skills" not in entry
                                        for market, _, entry in self._added_by(plugin))

    def manifests(self, plugin: str) -> list[dict]:
        """The manifests the host may install the plugin by: its own, and each marketplace
        entry that adds it, which is the manifest when the plugin has no plugin.json, else
        appends its skills and subagents to plugin.json, or with strict: false and a component
        field of its own conflicts with it and installs nothing (Claude Code's rules)."""
        own = self.manifest(plugin) if self._own[plugin] else None
        found = [own] if own is not None else []
        for entry in self._entries(plugin):
            if not self._own[plugin]:
                found.append(entry)
            elif own is not None and not (entry.get("strict", True) is False
                                          and any(key in entry for key in _COMPONENTS)):
                found.append(_with_entry(own, entry))
        return found

    def added(self, market: str) -> list[str]:
        """The plugins, from the lint root, that the MARKETPLACE file of the folder `market`
        adds (_marketplace_plugins)."""
        self.roots(market)
        return ["/".join(name for name in (market, path) if name and name != ".")
                for path in self._added.get(market, {})]

    def mcp_merge(self, plugin: str) -> dict[str | None, tuple[frozenset, frozenset]]:
        """By file, by the path it resolves to (real), the key paths of the servers in it that a
        way Claude Code may install the plugin at `plugin` by loads, and of those that one of
        them keeps: no later source of its `mcpServers` declares the name again with a
        definition Claude Code
        loads (_claude_loads). With a plugin.json, by that file alone, as a marketplace entry's
        `mcpServers` does not apply then; else by each entry that adds the plugin (manifests),
        if its folder is there. The plugin's .mcp.json, which Claude Code loads first, replaces
        nothing, so it is left out (docs/mcp-config.md, Claude Code's merge of a plugin's
        sources)."""
        self.roots(plugin)
        if plugin not in self._mcp_merge:
            if self._own[plugin]:
                own = self.manifest(plugin)
                places = [] if own is None else [
                    (f"{plugin}/{PLUGIN_MANIFEST}" if plugin else PLUGIN_MANIFEST,
                     ("mcpServers",), own)]
            elif _is_dir(self._path(plugin), self.root):
                places = [(f"{market}/{MARKETPLACE}" if market else MARKETPLACE,
                           ("plugins", i, "mcpServers"), entry)
                          for market, i, entry in self._added_by(plugin)]
            else:  # an entry whose source folder is not there installs nothing
                places = []
            loaded: dict[str | None, set] = {}
            kept: dict[str | None, set] = {}
            for at, key, manifest in places:
                later: set[str] = set()  # the names that a later source of the list loads
                for rel, path, name, loads in reversed(
                        self._loads(plugin, at, key, manifest.get("mcpServers"))):
                    loaded.setdefault(rel, set()).add(path)
                    if name not in later:
                        kept.setdefault(rel, set()).add(path)
                    if loads:
                        later.add(name)
            self._mcp_merge[plugin] = {rel: (frozenset(paths), frozenset(kept.get(rel, ())))
                                       for rel, paths in loaded.items()}
        return self._mcp_merge[plugin]

    def _loads(self, plugin: str, at: str, key: tuple[str | int, ...], value: object
               ) -> list[tuple[str | None, tuple[str | int, ...], str, bool]]:
        """The servers that the `mcpServers` value of a manifest of `plugin` loads, at `key` in
        the file `at`, in order: (the file, by the path it resolves to (real), the server's key
        path in it, its name, whether it replaces an earlier one). A file is read as Claude Code
        was observed to read it, as JSON, under `mcpServers` if it has the key, else in the bare
        format, once, at the last place the list names it by any path, where its servers count.
        A path is followed through links as Claude Code 2.1.357 was observed to follow it, out
        of the plugin too, but never out of the lint root. A file that a path names and that
        the reading does not take as read gives its servers as loaded, so they stay, but
        replacing nothing: one whose path breaks the manifest path rules (_claude_mcp_file),
        such as with a '..' name, which Claude Code 2.1.357 was observed to load; one whose
        path has a folder that resolves out of the plugin (_within), even where the file leads
        back, which Claude Code does not load from a marketplace that does not hold that
        folder; and one whose
        servers the pack reads otherwise (_mcp_servers): one with `servers` and no
        `mcpServers`, whose top-level members Claude Code reads and the pack does not."""
        sources: list[tuple[str | None, tuple[str | int, ...], object, bool, bool]] = []
        for i, source in enumerate(_claude_mcp_sources(value)):
            where = (*key, i) if isinstance(value, list) else key
            if isinstance(source, dict):
                sources.append((self.real(at), where, source, True, False))
                continue
            path = (posixpath.normpath(cast(str, source))
                    if _mcp_path(source) and _rooted_nowhere(source) else "")
            joined = posixpath.normpath(f"{plugin}/{path}") if plugin else path
            rel = self.real(joined) if path else None
            data = None if rel is None else self._json_of(self._path(rel))
            if not isinstance(data, dict):
                continue  # a bundle, a URL, a path out of the root, or no JSON: no server known
            wrapped = "mcpServers" in data
            # A file replaces only where every way Claude Code installs the plugin loads it.
            read = (_component_path("mcpServers", source) and (wrapped or "servers" not in data)
                    and _within(self._path(plugin), path, self.root))
            sources.append((rel, ("mcpServers",) if wrapped else (),
                            data["mcpServers"] if wrapped else data, read, True))
        last = {source[0]: n for n, source in enumerate(sources) if source[4]}
        return [(rel, (*where, name), name, read and _claude_loads(server))
                for n, (rel, where, group, read, file) in enumerate(sources)
                if not file or last[rel] == n
                for name, server in (group.items() if isinstance(group, dict) else ())]

    def skills(self, plugin: str) -> PluginSkills:
        if plugin not in self._skills:
            each = [self.format.skills(self._path(plugin), m, self.root)
                    for m in self.manifests(plugin)]
            self._skills[plugin] = PluginSkills(frozenset().union(*(s.direct for s in each)),
                                                frozenset().union(*(s.parents for s in each)))
        return self._skills[plugin]

    def roots(self, directory: str) -> tuple[str, ...]:
        missing = []
        while directory not in self._above:
            missing.append(directory)
            if not directory:
                break
            directory = posixpath.dirname(directory)
        for directory in reversed(missing):
            parent = posixpath.dirname(directory)
            above = self._above.get(parent, ()) if directory else ()
            markets = self._markets.get(parent, ()) if directory else ()
            path = self._path(directory)
            if self.format.marketplace and file_state(path / MARKETPLACE, self.root) is True:
                self._added[directory] = _marketplace_plugins(path, self.root, self._json_of)
                markets += (directory,)
            self._markets[directory] = markets
            own = self._own[directory] = any(file_state(path / at, self.root) is True
                                             for at in self.format.manifests)
            here = (directory,) if own or self._entries(directory) else ()
            self._above[directory] = above + here
        return self._above[missing[0] if missing else directory]

    def loads_skill(self, rel: str) -> bool:
        """Whether a plugin above the SKILL.md `rel` loads it by any of its manifests."""
        if posixpath.basename(rel) != "SKILL.md":
            return False
        for plugin in self.roots(posixpath.dirname(rel)):
            skills = self.skills(plugin)
            folder = posixpath.dirname(rel[len(plugin) + 1:] if plugin else rel) or "."
            # A listed folder holds skill folders: the plugin root is never one below it.
            below = folder != "." and (posixpath.dirname(folder) or ".") in skills.parents
            if ((folder in skills.direct or below and (
                    self.format.hidden or not posixpath.basename(folder).startswith(".")))
                    and self._inside(rel, plugin)):
                return True
        return False

    def loads_agent(self, rel: str) -> bool:
        """Whether a plugin above the file `rel` loads it as an agent by any of its manifests."""
        if not rel.endswith(".md"):  # spares the lookups above the many files of other kinds
            return False
        for plugin in self.roots(posixpath.dirname(rel)):
            if plugin not in self._agents:
                path = self._path(plugin)
                each = [self.format.agents(path, m, self.root) for m in self.manifests(plugin)]
                self._agents[plugin] = PluginAgents(
                    frozenset().union(*(a.trees for a in each)),
                    frozenset().union(*(a.folders for a in each)),
                    frozenset().union(*(a.files for a in each)))
            if (self._agents[plugin].loads(rel[len(plugin) + 1:] if plugin else rel)
                    and self._inside(rel, plugin)):
                return True
        return False

    def _inside(self, rel: str, plugin: str) -> bool:
        """Whether the file `rel` may load from `plugin`: for a format whose files must stay
        inside their plugin, when it and each folder between them resolve inside it
        (_within)."""
        if not self.format.contained:
            return True
        return _within(self._path(plugin), rel[len(plugin) + 1:] if plugin else rel, self.root)


def _within(top: Path, path: str, root: Path) -> bool:
    """Whether `path`, from the folder `top`, and each folder on the way resolve inside `top`,
    looked up as read looks up a path: none resolves out of it, even where a later name leads
    back in. A link is judged by where it resolves, not by the links on its way there."""
    parts = path.split("/")
    return all(_resolves_inside(top.joinpath(*parts[:n]), top, root)
               for n in range(1, len(parts) + 1))


def _scanned_from(glob: str) -> str:
    """The folders a root glob starts with, before its first wildcard: where the host starts
    its scan ('.agents/skills/' of '.agents/skills/*/SKILL.md')."""
    first = _glob_parts(glob)[0]
    return "" if first in ("**/", "**", "*") else first[:first.rfind("/") + 1]


def _scan_starts(glob: str, path: str) -> list[str]:
    """Where the host starts its scan of the root `glob` for `path`, a path the glob matches:
    the folders before its first wildcard (_scanned_from), or, for a glob of `**/` and folders,
    such as '**/.agents/skills/*/SKILL.md', those folders at each place in the path that holds
    them with the rest of the glob matching below ('pkg/.agents/skills/' of
    'pkg/.agents/skills/a/SKILL.md'). `**/**/` is `**/`."""
    parts = _glob_parts(glob)
    k = next((k for k, part in enumerate(parts) if part != "**/"), len(parts))
    literal = 0 < k < len(parts) and parts[k] not in ("**", "*")
    folders = parts[k][:parts[k].rfind("/") + 1] if literal else ""
    if not folders:
        return [_scanned_from(glob)]
    rest = "".join(parts[k:])[len(folders):]
    starts = []
    for i in range(len(path)):
        end = i + len(folders)
        if (i == 0 or path[i - 1] == "/") and path.startswith(folders, i) and glob_match(
                rest, path[end:]):
            starts.append(path[:end])
    return starts


def _holds_skill_md(folder: Path, root: Path | None) -> bool:
    """Whether a walk of `folder` lists a SKILL.md among its files, as os.walk does: an entry
    that is not a directory once links are followed, a dangling link included. The entry is
    found by its exact name in the listing: a lookup of the path would also find `skill.md` on
    a file system that ignores case. A folder inside the lint root `root` is looked up inside
    it, as read looks up a path, so no name outside the root is looked up; one above the root
    (`root` None) by its path."""
    entry = None
    try:
        real = folder if root is None else resolve_inside(folder, root)
        if real is None:
            return False
        with os.scandir(real) as entries:
            entry = next((e for e in entries if e.name == "SKILL.md"), None)
            if entry is None or root is None:
                return entry is not None and not entry.is_dir()
            # One whose target leaves the root is listed among the files, as below.
            return _is_dir(folder / "SKILL.md", root) is not True
    except (OSError, ValueError):
        # os.walk lists an entry whose type it cannot tell among the files.
        return entry is not None


class SkillFolders:
    """The folders of the lint root, the root included, that hold a SKILL.md (see
    _holds_skill_md), found as the files ask: each folder is looked at once. Folders above the
    root are not looked at, so a tree gets the same files wherever it sits."""

    def __init__(self, root: Path):
        self.root = root
        self._holds: dict[str, bool] = {}  # folder from the root -> whether it holds a SKILL.md

    def holds(self, rel: str) -> bool:
        """Whether the file `rel` is in or below a folder of the root that holds a SKILL.md."""
        folder = rel
        while folder:
            folder = posixpath.dirname(folder)
            if folder not in self._holds:
                self._holds[folder] = _holds_skill_md(
                    self.root.joinpath(*folder.split("/")), self.root)
            if self._holds[folder]:
                return True
        return False


def _directory_of(ctx: Context, prefix: str) -> Path:
    """The directory that `prefix` turns a path from: the root, or the one that many levels
    above it."""
    directory = Path(os.path.abspath(ctx.root))
    for _ in range(prefix.count("/")):
        directory = directory.parent
    return directory


def _skipped_folder(check: dict, ctx: Context, prefix: str, start: str) -> str | None:
    """Why the host does not load the file at `prefix` + its path, which a root matches whose
    scan starts at the folders `start` ('' or ending in '/'): a folder between that start and
    the file that the scan skips, by its name (`skip-dirs`), or as a support folder
    (`support-dirs`) directly in a folder that holds a SKILL.md; or None."""
    names = (prefix + ctx.path)[len(start):].split("/")[:-1]
    folder = start.rstrip("/")
    for name in names:
        parent, folder = folder, f"{folder}/{name}" if folder else name
        if any(glob_match(pattern, name) for pattern in check.get("skip-dirs", ())):
            return f"it skips the folder {folder}"
        if name in check.get("support-dirs", ()) and _holds_skill_md(
                *_folder_at(ctx, prefix, parent)):
            return f"it skips the folder {folder}, a support folder of the skill {parent or '.'}"
    return None


def _folder_at(ctx: Context, prefix: str, folder: str) -> tuple[Path, Path | None]:
    """The path of `folder`, a path from the directory that `prefix` turns a path from, and the
    lint root when the folder is at or below it, else None."""
    below = f"{folder}/" if folder else ""
    if below.startswith(prefix):
        return ctx.root.joinpath(*below[len(prefix):].split("/")[:-1]), ctx.root
    return _directory_of(ctx, prefix) / folder, None


def check_in_root(check: dict, ctx: Context) -> Iterator[Hit]:
    roots = tuple(check["roots"])
    skipped = None  # why the first root that matches skips the file
    # A glob with no folder before its first wildcard may match from several of the directories
    # (with folders after a leading `**/`, its scan starts at them: _scan_starts). Inside a Git
    # checkout it is then judged from the outermost, so linting a folder sees, and names, the
    # skipped folders as linting the checkout does. A root linked into a checkout keeps the
    # names of its path up to the file system root, whose folders are not the tree's: then any
    # counts.
    from_git_root = len(ctx.above) > 1 and os.path.exists(
        _directory_of(ctx, ctx.above[-1]) / ".git")
    for i, prefix in enumerate(ctx.above):
        for glob in roots + ctx.host_roots:
            if glob_match(glob, prefix + ctx.path):
                if from_git_root and not _scanned_from(glob) and any(
                        glob_match(glob, above + ctx.path) for above in ctx.above[i + 1:]):
                    continue
                for start in _scan_starts(glob, prefix + ctx.path):
                    why = _skipped_folder(check, ctx, prefix, start)
                    if why is None:
                        return
                    skipped = skipped or why
    # A user location is a folder of the lint root, so its globs match the path from the root
    # only: from a folder above, `*/SKILL.md` would take a SKILL.md at its top for a skill.
    if ctx.user_dirs and "user-roots" in check:
        for location, glob in _user_locations_of(ctx.path, check["user-roots"], ctx.user_dirs):
            # The host scans from the location, a folder name and no glob, so a skipped folder
            # counts only inside it.
            below = ctx.path[len(location) + 1:] if location else ctx.path
            for start in _scan_starts(glob, below):
                why = _skipped_folder(check, ctx, "", f"{location}/{start}" if location else start)
                if why is None:
                    return
                skipped = skipped or why
    if "plugin-roots" in check and _in_plugin(tuple(check["plugin-roots"]), ctx.path,
                                              ctx.plugins["claude-code"], scanning_skills=True):
        return
    if "extension-contributes" in check and _contributed(check["extension-contributes"], ctx):
        return
    if "settings" in check and _in_settings_location(check["settings"], ctx):
        return
    # `plugin-skills: true` is the Claude Code format, named before there were others.
    skills = check.get("plugin-skills", False)
    if skills and ctx.plugins["claude-code" if skills is True else skills].loads_skill(ctx.path):
        return
    if "plugin-agents" in check and ctx.plugins[check["plugin-agents"]].loads_agent(ctx.path):
        return
    # The finding lists the profile's roots, not a config's, or the skipped folder. Its v2
    # fingerprint hashes neither: a release corrects a host's roots as it learns how the host
    # loads files, which leaves the finding the same, and a file gets one finding of the rule.
    yield None, skipped or _roots_detail(roots), NOT_IN_ROOT


def _roots_detail(roots: Iterable[str]) -> str:
    return f"roots {', '.join(roots)}"


def user_location_below(stated: str, location: str) -> str | None:
    """The path from the user location `stated` down to `location`, '' when they are one, or
    None when `location` is not at or below it: '~' is above '~/.copilot/skills'."""
    if location == stated:
        return ""
    return location[len(stated) + 1:] if location.startswith(stated + "/") else None


def user_locations(rules: Iterable[Rule]) -> set[str]:
    """The user locations that the in-root checks of `rules` hold roots in."""
    return {location for r in rules if r.check and r.check["type"] == "in-root"
            for location in r.check.get("user-roots", ())}


def _user_locations_of(path: str, roots: dict[str, list[str]],
                       user_dirs: dict[str, tuple[str, ...]]) -> Iterator[tuple[str, str]]:
    """(location, glob) for each user location of an in-root check's `user-roots` (location ->
    globs from it) that holds `path` at one of its globs: the folder of the lint root, '' for
    the root, that a `user-dirs` folder glob matches whole, followed by the path between the
    stated location and the check's one, such as `.copilot/skills` below `~`, by name."""
    names = path.split("/")[:-1]
    for stated, folders in user_dirs.items():
        for location, globs in roots.items():
            between = user_location_below(stated, location)
            if between is None:
                continue
            for i in range(len(names) + 1):
                top = "/".join(names[:i])
                # `.` is the root; a folder glob names a folder below it, as `*` names `team`.
                if not any(f == "." if i == 0 else f != "." and glob_match(f, top)
                           for f in folders):
                    continue
                at = "/".join(part for part in (top, between) if part)
                if at and not path.startswith(at + "/"):
                    continue
                below = path[len(at) + 1:] if at else path
                yield from ((at, glob) for glob in globs if glob_match(glob, below))


# What an in-root finding's v2 fingerprint hashes for its detail (see check_in_root).
NOT_IN_ROOT = "not in a root"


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
    prefilter = re.compile(check["prefilter"]) if "prefilter" in check else None
    for number, text in enumerate(ctx.doc.lines, start=1):
        if prefilter is not None and not prefilter.search(text):
            continue  # the rule's author vouches that the pattern cannot match this line
        match = pattern.search(text)
        if match:
            found = match.group(0)
            if check.get("redact", False):
                yield number, redact(found), Unmasked(repr(found))
            else:
                # repr(): an invisible match (a zero-width space, a tab) shows as an escape.
                yield number, repr(found)


def check_body_present(check: dict, ctx: Context) -> Iterator[Hit]:
    """Closed frontmatter with only whitespace after it; reported at the closing '---'."""
    doc = ctx.doc
    if doc.present and not doc.unclosed and doc.lines \
            and not "\n".join(doc.lines[doc.body_line - 1:]).strip():
        yield doc.body_line - 1, "nothing after the frontmatter"


def check_second_frontmatter(check: dict, ctx: Context) -> Iterator[Hit]:
    """A body that opens, after blank lines, with '---', lines that parse as a YAML mapping
    with a key, and '---': frontmatter written twice, such as a header followed by an appended
    SKILL.md. A thematic break followed by plain prose is a string, not a mapping; prose such
    as 'Note: x' is a mapping and is reported. PyYAML recognizes a possible block whatever the
    host's parser: it does not validate the host's frontmatter. One per file."""
    doc = ctx.doc
    if not doc.present or doc.unclosed:
        return
    start = next((i for i in range(doc.body_line - 1, len(doc.lines))
                  if doc.lines[i].strip(" \t")), None)  # a CommonMark blank line
    if start is None:
        return
    second = parse("\n".join(doc.lines[start:]), "pyyaml")
    if second.present and second.error is None and second.frontmatter:
        yield start + 1, "its keys are Markdown body text, not fields"


def _sibling(ctx: Context, name: str) -> bool | Finding:
    """Whether a regular file named `name` is next to this one (it is not read), or, when that
    cannot be told inside the root, a not-checked finding for it."""
    state = file_state((ctx.root / ctx.path).parent / name, ctx.root)
    if isinstance(state, str):
        return Finding.make(NOT_CHECKED, posixpath.join(posixpath.dirname(ctx.path), name),
                            None, state)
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
    """An empty or whitespace-only file, as Rust's str::trim() sees it, whether or not it
    parses. Bytes that are not text have no lines but are not blank."""
    return doc.text and not "".join(doc.lines).strip(RUST_WHITESPACE)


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
        return Finding.make(NOT_CHECKED, first[0], None, first[1])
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


def _marked(ctx: Context, folder: str, markers: list[str]) -> bool:
    # exists(): a dangling link is no marker, as its metadata is not found, but one whose target
    # leaves the root is (see _present).
    names = folder.split("/") if folder else []
    return any(_present(ctx.real_root, [*names, marker]) for marker in markers)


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
        # The lookup gives the reason that the walk and read() give, so a file that is also
        # linted gets one finding.
        return Finding.make(NOT_CHECKED, first[0], None, first[1])
    left, total = chain
    if left == 0:
        return chain
    path = posixpath.join(folder, first)
    data = read(ctx.root / path, ctx.root)
    if isinstance(data, str):
        return Finding.make(NOT_CHECKED, path, None, data)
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
        if _marked(ctx, folder, check["markers"]):
            chain: Chain = full
            break
        if not folder:
            key = (id(check), "..")  # not a folder name: a path from the root has no '..'
            if key not in ctx.chains:
                # Above the root, by their path.
                ctx.chains[key] = full if any(
                    os.path.exists(directory / marker)
                    for directory in Path(os.path.abspath(ctx.root)).parents
                    for marker in check["markers"]) else None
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
            yield Finding.make(NOT_CHECKED, first[0], None, first[1])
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
               Unmasked(f"'{value}' vs directory '{directory}'"))


def check_field_pattern(check: dict, ctx: Context) -> Iterator[Hit]:
    present, value = _field(check, ctx)
    if present and isinstance(value, str) and not re.search(check["pattern"], value):
        line = ctx.doc.line_of((check["field"],))
        yield line, redact(value), Unmasked(repr(value))


def check_field_max_length(check: dict, ctx: Context) -> Iterator[Hit]:
    present, value = _field(check, ctx)
    if present and isinstance(value, str) and len(value) > check["max"]:
        length = f"{len(value):,} characters"  # the anchor: the limit is the profile's (#235)
        yield ctx.doc.line_of((check["field"],)), f"{length}, limit {check['max']:,}", length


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
        yield line, f"{redact(key)} repeated", Unmasked(f"{_key_path(path)} repeated")


def check_anchors_aliases_tags(check: dict, ctx: Context) -> Iterator[Hit]:
    seen: Counter[tuple[int, str]] = Counter()
    for line, what in anchors_aliases_tags(ctx.doc, ctx.data):
        seen[line, what] += 1
        # Two of a kind on one line are two findings, numbered on that line.
        yield line, what, Unmasked(f"{what} {seen[line, what]}")


# Markdown as CommonMark 0.31.2 reads it, for links-exist; section numbers are the spec's.
# A backslash escapes the ASCII punctuation character after it (2.4).
_ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")
# What may separate the parts of an inline link and of a link reference definition: spaces,
# tabs and at most one line ending (6.3, 4.7), not other white space such as U+00A0.
_SEPARATOR = r"[ \t]*(?:\n[ \t]*)?"
# An inline link after its text (6.3): '(', a destination, which may be in '<...>', an
# optional title and ')'. A title in parentheses holds a parenthesis only escaped, so each
# pattern stops at the next unescaped delimiter of its kind.
_OPEN = re.compile(r"\(" + _SEPARATOR)
_ANGLE = re.compile(r"<((?:[^<>\\\n]|\\.)*)>")
_BARE = re.compile(r"[^\x00-\x20\x7f()\\]+")  # a run of a bare destination's other characters
_TITLE_TEXT = (r"""(?:"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*'"""
               r"""|\((?:[^()\\]|\\[\s\S])*\))""")
_TITLE = re.compile(r"(?:(?:[ \t]+(?:\n[ \t]*)?|\n[ \t]*)" + _TITLE_TEXT + ")?" + _SEPARATOR
                    + r"\)")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+:")
# A link label (6.3): '[', text with no unescaped bracket, ']'. It holds at most 999
# characters, at least one of them not a space, tab or line ending; callers check both. The
# bound keeps the match from holding a longer run, which is no label.
_LABEL = re.compile(r"\[((?:[^\\\[\]]|\\[\s\S]){0,999})\]")
_MAX_LABEL = 999
# A link reference definition (4.7): its parts are separated as an inline link's are, and
# nothing but spaces or tabs follows it on its last line.
_SPACES_AND_LINE = re.compile(_SEPARATOR)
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
# A block quote marker (5.1), and a list item marker (5.2), which a space, a tab or the end of
# the line follows.
_QUOTE = re.compile(r" {0,3}>")
_ITEM = re.compile(r" {0,3}(?:[-+*]|([0-9]{1,9})[.)])(?=[ \t]|$)")
# How deep parentheses nest in a destination, as markdown-it and cmark limit it (6.3 allows a
# limit), and block quotes and list items, which a blank line continues: so a line takes time
# in proportion to its length.
_MAX_NESTING = 32


def _expand(text: str, column: int) -> str:
    """`text`, which starts at `column`, with each tab in the spaces and tabs it starts with
    replaced by the spaces up to the next multiple of 4 columns, as block structure reads a tab
    (2.2). The block scan keeps a line's text so, which makes a column one character."""
    indent = len(text) - len(text.lstrip(" \t"))
    if "\t" not in text[:indent]:
        return text
    pad = column % 4
    return (" " * pad + text[:indent]).expandtabs(4)[pad:] + text[indent:]


def _quote(text: str, column: int) -> tuple[str, int] | None:
    """(the text after the block quote marker `text` starts with, its column), or None (5.1).
    The marker takes one space after the '>', or one column of a tab."""
    match = _QUOTE.match(text)
    if not match:
        return None
    column += match.end()
    text = _expand(text[match.end():], column)
    return (text[1:], column + 1) if text.startswith(" ") else (text, column)


def _item(text: str, column: int, interrupts: bool) -> tuple[str, int] | None:
    """(`text`, which starts at `column`, with the spaces and tabs after the list item marker
    it starts with expanded, the width of the item, which its other lines are indented by), or
    None (5.2). Past a blank start or more than 4 columns, the marker and one column. An item
    that `interrupts` a paragraph starts with text, and an ordered one at 1."""
    match = _ITEM.match(text)
    if not match:
        return None
    rest = _expand(text[match.end():], column + match.end())
    blank = not rest.strip(" \t")  # spaces and tabs only (2.1)
    if interrupts and (blank or int(match.group(1) or 1) != 1):
        return None
    spaces = len(rest) - len(rest.lstrip(" "))
    return text[:match.end()] + rest, match.end() + (1 if blank or spaces > 4 else spaces)


def _fence(text: str) -> re.Match | None:
    """The opening code fence `text` starts with, or None (4.5)."""
    match = _FENCE.match(text)
    return None if not match or match.group(1)[0] == "`" and "`" in match.group(2) else match


def _continued(line: str, containers: list[str | int], empty: bool) -> tuple[int, str, int]:
    """(how many of the open `containers` the line continues, the text after their markers,
    the column it starts at): a block quote ('>') needs its marker, a list item (its width)
    that many columns of indentation or a blank line. A list item can begin with at most one
    blank line (5.2, example 280): a blank line does not continue the last container when it
    is a list item that holds no block yet (`empty`)."""
    text, column = _expand(line, 0), 0
    for count, container in enumerate(containers):
        if container == ">":
            if not (quoted := _quote(text, column)):
                return count, text, column
            text, column = quoted
        elif text.strip(" \t"):
            if text[:container].strip(" "):
                return count, text, column
            text, column = text[container:], column + container
        elif empty and count == len(containers) - 1:
            return count, text, column
    return len(containers), text, column


def _lazy(text: str, column: int) -> bool:
    """Whether `text`, the rest of a line after the containers it continues, which ends the
    others, is paragraph continuation text: it starts no block (5.1, 5.2). There an indented
    code block cannot start, a setext heading underline is text (example 93), and a list item
    starts with no condition, as the reference implementation commonmark.js reads it."""
    return bool(text.strip(" \t")) and not (
        _QUOTE.match(text) or _BREAK.match(text) or _ATX.match(text) or _fence(text)
        or _item(text, column, interrupts=False))


def _paragraphs(doc: Document) -> Iterator[list[tuple[int, str]]]:
    """The (line number, text) lines of each paragraph or heading in the body, which hold the
    inline content, outside code and without block quote and list item markers."""
    containers: list[str | int] = []
    empty = False  # the last container is a list item that holds no block yet
    fence, depth = "", 0  # an open fence, and how many containers hold it
    run: list[tuple[int, str]] = []  # the open paragraph

    def paragraph() -> Iterator[list[tuple[int, str]]]:
        if run:
            yield run[:]
            run.clear()

    for number in range(doc.body_line, len(doc.lines) + 1):
        # CommonMark reads U+0000 as U+FFFD (2.3).
        line = doc.lines[number - 1].replace("\0", "\ufffd")
        count, text, column = _continued(line, containers, empty)
        if fence and count >= depth:
            match = _FENCE.match(text)
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence) \
                    and not match.group(2).strip(" \t"):  # spaces and tabs only after it (4.5)
                fence = ""
            continue
        fence = ""  # if open, it ends with the block quote or list item that holds it (4.5)
        if count < len(containers):
            if run and _lazy(text, column):
                run.append((number, text))
                continue
            yield from paragraph()
            del containers[count:]
        opened = len(containers)
        while len(containers) < _MAX_NESTING and not _BREAK.match(text):
            if quoted := _quote(text, column):
                containers.append(">")
                text, column = quoted
            elif item := _item(text, column, interrupts=bool(run)):
                text, width = item
                containers.append(width)
                text, column = text[width:], column + width
            else:
                break
            yield from paragraph()
        # Any text after the markers is a block in the last container; a container opened
        # inside another is a block of that one.
        empty = len(containers) > opened and containers[-1] != ">" and not text.strip(" \t")
        if not text.strip(" \t") or _BREAK.match(text):  # blank: spaces and tabs only (2.1)
            yield from paragraph()
        elif not run and text.startswith("    "):
            continue  # indented code, which cannot interrupt a paragraph (4.4)
        elif match := _fence(text):
            yield from paragraph()
            fence, depth = match.group(1), len(containers)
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
    they start with (4.8)."""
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
           definitions: dict[str, str]) -> Iterator[tuple[int, str]]:
    """(line number, destination) of the links and images ('![alt](...)') in a paragraph,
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
            if link is None and active and definitions:
                link = _reference(text, i, start, bracketed, definitions)
            if link:
                target, start, i = link
                while start >= offset:
                    line += 1
                    offset += ends[line] + 1
                yield paragraph[line][0], target
                if not image:
                    inactive = len(openers)


# A link target a finding shows, as written and as the lookup reads it: printable text with an
# optional drive, not starting with two slashes or backslashes, as an address on another
# machine does ('//user:password@host/x'), and without the characters that delimit a user
# part, a port, a query or a fragment, or that encode another character ('&', '%' but in
# '%XX'). Any other target may hold a credential.
_PLAIN = re.compile(r"(?:[A-Za-z]:)?(?![/\\]{2})(?:[^@:?#=&;%]|%[0-9A-Fa-f]{2})*")
# What ends the path of a link as written: '?' or '#', escaped or not, after any escapes.
_PATH_END = re.compile(_ESCAPE.pattern + "|[?#]")
# A backslash escape (2.4), or an entity or numeric character reference (2.5): '&', a name, or
# '#' and 1-7 decimal digits, or '#x' or '#X' and 1-6 hexadecimal digits, then ';'. Read in one
# pass, so an escaped '&' starts no reference (example 14).
_DECODE = re.compile(_ESCAPE.pattern + r"|&(?:#([0-9]{1,7})|#[xX]([0-9A-Fa-f]{1,6})"
                     r"|([A-Za-z][A-Za-z0-9]{0,31}));")


def _decoded(match: re.Match) -> str:
    """The character an escape or a reference stands for. A name stands for the characters
    of the HTML5 entity it names, which `html.entities.html5` lists as the spec's entities.json
    does; another name is text. A code point of 0, a surrogate or past U+10FFFF is U+FFFD."""
    escaped, decimal, hexadecimal, name = match.groups()
    if escaped is not None:
        return escaped
    if name is not None:
        return html5.get(name + ";", match.group())
    code = int(decimal, 10) if decimal is not None else int(hexadecimal, 16)
    return chr(code) if 0 < code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF else "\ufffd"


def _shown_link(target: str, path: str) -> str | None:
    """What a finding quotes of a link whose `target` the lookup reads as `path`, or None when
    it hides the target and shows the link's number on its line instead."""
    end = next((m.start() for m in _PATH_END.finditer(target) if m.group()[-1] in "?#"),
               len(target))
    shown = target[:end]
    if all(_PLAIN.fullmatch(text) and text.isprintable() for text in (shown, path)):
        return f"'{shown}'"
    return None


def _lookup(target: str, real_root: str,
            folder: tuple[str, ...]) -> tuple[str, bool | None] | None:
    """(the path a link's `target` names, whether it exists inside the root or None when it
    leaves it), or None for an anchor, a URL or an empty path, which name no file. Escapes and
    references are decoded first, as CommonMark reads a destination (6.3)."""
    href = _DECODE.sub(_decoded, target)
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
    # Definitions count wherever they are and are not paragraph text (4.7).
    paragraphs = list(_paragraphs(ctx.doc))
    definitions: dict[str, str] = {}
    # One string for each target text, so a dict finds a target that many links use by the
    # string itself, not by comparing its text with an equal one again for each use.
    same: dict[str, str] = {}
    for k, paragraph in enumerate(paragraphs):
        found, taken = _definitions(paragraph)
        for key, target in found:
            definitions.setdefault(key, same.setdefault(target, target))
        paragraphs[k] = paragraph[taken:]
    # Each target looked up once, with what its findings show of it and, for a missing one,
    # what tells them apart: a definition's target can be used any number of times, and each
    # use then takes time in proportion to what its finding shows, not to the target (#333).
    targets: dict[str, tuple[bool | None, str | None, Unmasked | None] | None] = {}
    shown_on: set[tuple[int, str]] = set()  # (line, target) of a finding that shows its target
    for paragraph in filter(None, paragraphs):
        for number, target in _links(paragraph, definitions):
            target = same.setdefault(target, target)  # an inline link's is new text
            links[number] = links.get(number, 0) + 1
            if target not in targets:
                lookup = _lookup(target, ctx.real_root, folder)
                targets[target] = None if lookup is None else (
                    lookup[1], _shown_link(target, lookup[0]),
                    Unmasked(f"'{target}'") if lookup[1] is False else None)
            if (reported := targets[target]) is None:
                continue
            found, shown, missing = reported
            detail = shown or f"link {links[number]} on its line (target not shown)"
            if found is None:
                # Each link outside the root is a finding of its own, told apart by its
                # number on its line.
                yield Finding.make(LINK_OUTSIDE_ROOT, ctx.path, number, detail,
                                   Unmasked(str(links[number])))
            elif missing is not None and (number, target) not in shown_on:
                # Links to one target on one line are one finding where it shows the target,
                # made once; where it hides it, each shows its own number.
                if shown:
                    shown_on.add((number, target))
                yield number, detail, missing


def check_schema(check: dict, ctx: Context) -> Iterator[Hit]:
    if ctx.doc.error:
        return  # nothing to validate; the parse error is reported once per file
    for hit in _schema_errors(ctx.validators[id(check)], ctx.doc, frozenset(), ctx.path):
        yield hit if isinstance(hit, Finding) else hit[1:]


def _inline_servers(value: object) -> list[tuple[str, tuple[str | int, ...], dict]]:
    """(name, key path, entry) of each server a manifest's `mcpServers` value declares inline,
    in order: the members of an object, or of each object in a list."""
    groups: list[tuple[int | None, object]] = (
        list(enumerate(value)) if isinstance(value, list) else [(None, value)])
    return [(name, ("mcpServers", *(() if i is None else (i,)), name), entry)
            for i, group in groups
            for name, entry in (group.items() if isinstance(group, dict) else ())
            if isinstance(entry, dict)]


# The names of the mcp-config kind's own globs (kinds.yaml): files a host reads on their own,
# such as a .mcp.json at a project's root, which Claude Code and Copilot CLI read, and a
# plugin's, which Copilot CLI 1.0.129 was observed to load whatever its manifest declares.
_SHARED_MCP_FILES = frozenset({".mcp.json", "mcp.json", "mcp-config.json"})


def _claude_replaced(ctx: Context) -> frozenset[tuple[str | int, ...]]:
    """The key paths of the servers of the file that Claude Code replaces wherever it loads
    them: each that a manifest Claude Code may install a plugin by loads (Plugins.mcp_merge),
    where in each that does, a later source of its `mcpServers` declares the name again with a
    definition Claude Code loads ("a server name declared later replaces an earlier one", the
    manifest reference). None in a file that another host reads on its own (_SHARED_MCP_FILES)
    or that a Copilot CLI or Codex manifest or marketplace entry names: those hosts load what
    it declares, whatever Claude Code replaces; nor the object of servers of a manifest
    Copilot CLI reads, which it loads, unless the manifest targets Agent Plugins, whose
    `mcpServers` it ignores."""
    if posixpath.basename(ctx.path) in _SHARED_MCP_FILES or any(
            ctx.plugins[host].names_mcp(ctx.path) for host in ("copilot", "codex")):
        return frozenset()
    claude = ctx.plugins["claude-code"]
    plugins = list(claude.roots(posixpath.dirname(ctx.path)))
    if ("/" + ctx.path).endswith("/" + MARKETPLACE):  # its entries add plugins below it
        plugins += claude.added(ctx.path[:-len(MARKETPLACE)].rstrip("/"))
    loaded, kept = set(), set()
    real = claude.real(ctx.path)  # the merge counts a file once, by any path to it
    for plugin in dict.fromkeys(plugins) if real is not None else ():
        found, keeps = claude.mcp_merge(plugin).get(real, ((), ()))
        loaded.update(found)
        kept.update(keeps)
    if (ctx.plugins["copilot"].reads_manifest(ctx.path)
            and not _agent_plugins_schema(ctx.doc.frontmatter)):
        kept.update(path for path in loaded if len(path) == 2 and path[0] == "mcpServers")
    return frozenset(loaded - kept)


def _mcp_servers(ctx: Context, keys: tuple[str, ...], pack: bool, loaded: bool = True
                 ) -> Iterator[tuple[tuple[str | int, ...], str, dict]]:
    """(key path, name, entry) of each MCP server the file declares, whose value is an object:
    the members of the object under the first of `keys` the file has, else, in a `.mcp.json`,
    a `.github/mcp.json` or a file a plugin's manifest names in `mcpServers`, of the file's own
    object, the bare format Copilot CLI reads for project files. A file called `plugin.json` is
    read as a plugin manifest, which declares servers only under `mcpServers`, an Agent Plugins
    manifest none; and, if a manifest names it, also as any file a manifest names, whatever its
    `$schema`, as Claude Code 2.1.357 and Copilot CLI 1.0.129 were observed to load it.
    With `pack`, as the security pack reads a file for any host: a file any host's manifest
    names is read in the bare format, and as Claude Code reads a plugin, its manifest may list
    servers (_inline_servers), and a server Claude Code replaces wherever it loads it is left
    out (_claude_replaced). Else as Copilot CLI reads: only a file a Copilot CLI
    manifest names is read in the bare format. A file read as TOML, Codex's config.toml,
    declares its servers under `mcp_servers` only, and only with `pack`: Copilot CLI reads no
    TOML. Without `loaded`, each server the file writes, whether or not a host loads it: under
    each of `keys` (of a key a JSON object repeats, the parser keeps the last value), and the
    servers a host leaves out or replaces (an Agent Plugins manifest's, and those Claude Code
    replaces). A file named `marketplace.json` also
    declares the servers of its entries (_entry_servers): with `pack`, after the others; for
    the copilot host, in its plugin-marketplace role only, where it declares no other."""
    top = ctx.doc.frontmatter
    marketplace = posixpath.basename(ctx.path) == "marketplace.json"
    # The copilot host reads a marketplace file's entries in its plugin-marketplace role, which
    # reads the file as JSON, and a file a manifest or an entry names in its mcp-config role,
    # which reads it as JSON with comments (_parser): one role each, so no server twice.
    if marketplace and not pack and ctx.parser == "json":
        yield from _entry_servers(ctx, pack)
        return
    if ctx.parser == "toml":
        if not pack:
            return
        keys = ("mcp_servers",)
    namers = ctx.plugins.values() if pack else (ctx.plugins["copilot"],)
    named = any(plugins.names_mcp(ctx.path) for plugins in namers)
    manifest = posixpath.basename(ctx.path) == "plugin.json"
    servers: list[tuple[str, tuple[str | int, ...], dict]] = []
    # A file is read in each role it has: a plugin.json may be a plugin's manifest, as any
    # folder may be a plugin's root, and an MCP server file a manifest names, which only the
    # MCP reader takes as one (_parser): a host's manifest kind reads it as JSON, as a manifest.
    if manifest and not (loaded and _agent_plugins_schema(top)):
        value = top.get("mcpServers")
        listed = not loaded or pack and ("/" + ctx.path).endswith("/" + PLUGIN_MANIFEST)
        servers = _inline_servers(value if listed or not isinstance(value, list) else None)
    if not manifest or named and ctx.parser != "json":
        present = [k for k in keys if k in top][:1 if loaded else None]
        bare = not present and (
            posixpath.basename(ctx.path) == ".mcp.json"
            or any(("/" + p + ctx.path).endswith("/.github/mcp.json") for p in ctx.above) or named)
        groups = [((key,), top[key]) for key in present] or ([((), top)] if bare else [])
        servers += [(name, (*path, name), entry) for path, group in groups
                    for name, entry in (group.items() if isinstance(group, dict) else ())
                    if isinstance(entry, dict)]
    # A server both roles read is one server.
    found = list({path: (path, name, entry) for name, path, entry in servers}.values())
    if marketplace and pack:
        found += _entry_servers(ctx, pack)
    replaced = _claude_replaced(ctx) if pack and loaded else frozenset()
    yield from (server for server in found if server[0] not in replaced)


def _entry_servers(ctx: Context, pack: bool
                   ) -> Iterator[tuple[tuple[str | int, ...], str, dict]]:
    """(key path, name, entry) of each MCP server that the entries of a Copilot CLI marketplace
    file declare inline: the members of an entry's `mcpServers` object. With `pack`, those of
    every entry, as the security pack reads what a file declares, also in a list of paths and
    server maps, Claude Code's form (_inline_servers); else those
    Copilot CLI uses: in the marketplace file it reads, of an entry whose source is no path
    from it, such as a GitHub repository, or a path to a plugin it uses an entry's servers for
    (Plugins.entry_loads). Each entry is a plugin of its own, so two may declare one name."""
    plugins = ctx.plugins["copilot"]
    market = plugins.marketplace_root(ctx.path)
    if not pack and market is None:
        return
    entries = ctx.doc.frontmatter.get("plugins")
    for i, entry in enumerate(entries if isinstance(entries, list) else ()):
        value = entry.get("mcpServers") if isinstance(entry, dict) else None
        if not isinstance(value, dict if not pack else (dict, list)):
            continue
        source = entry.get("source")
        # Copilot CLI uses the servers of an entry whose source is an object, such as a GitHub
        # repository, or a path to a plugin it uses them for; no other entry installs.
        if not pack and not (isinstance(source, dict) or isinstance(source, str) and (
                (plugin := plugins.source_folder(cast(str, market), ctx.doc.frontmatter,
                                                 source)) is not None
                and plugins.entry_loads(plugin))):
            continue
        for name, path, server in _inline_servers(value):
            yield ("plugins", i, *path), name, server


def _options(args: list, start: int, valued: frozenset[str], booleans: frozenset[str] = frozenset(),
             interleaved: bool = False) -> tuple[list[tuple[str, str | None, int]], int | None]:
    """The options of `args` from `start` as a launcher reads them, each as (name, value, index
    of the value), and the index of the first positional argument, or None. An option of
    `valued` takes the next argument as its value unless it has `=value`; one of `booleans`
    takes the next if it is `true` or `false`; any other option is a flag. `--` ends the
    options, and so does the first positional argument unless `interleaved`, as npm reads
    options anywhere before `--`."""
    found: list[tuple[str, str | None, int]] = []
    first = None
    i = start
    while i < len(args) and isinstance(args[i], str):
        arg = args[i]
        if arg == "--":
            if first is None and i + 1 < len(args) and isinstance(args[i + 1], str):
                first = i + 1
            return found, first
        if not arg.startswith("-") or arg == "-":
            if not interleaved:
                return found, i
            first = i if first is None else first
        else:
            name, equals, value = arg.partition("=")
            following = args[i + 1] if i + 1 < len(args) else None
            if not equals and (name in valued and isinstance(following, str)
                               or name in booleans and following in ("true", "false")):
                i += 1
                found.append((name, following, i))
            else:
                found.append((name, value if equals else None, i))
        i += 1
    return found, first


# The npm options that take a value, from the `npm exec` page and Copilot CLI's list of the
# ones that come before the package name (docs/mcp-config.md), and the flags the npm exec page
# names; npm takes any of its configuration options, most with a value.
_NPM_VALUED = frozenset({"--package", "--call", "-c", "--workspace", "-w", "--registry",
                         "--userconfig", "--globalconfig", "--prefix", "--cache", "--node-options",
                         "--script-shell", "--loglevel", "--allow-scripts"})
# The npm options after which npm runs no command, by the setting each sets: `usage`, which
# its short forms and `--help` also set, prints the usage, and `version` (also `-v`) and
# `versions` print versions or run `npm version` (lib/npm.js; @npmcli/config's definitions).
# As nopt reads a Boolean setting, the last value given counts and any value but `false`
# turns it on.
_NPM_NO_EXEC = MappingProxyType({
    "-h": "usage", "-H": "usage", "-?": "usage", "--help": "usage", "-v": "version"})
# A setting's own name, as nopt reads one: after one dash or more, and each `no-` before it,
# in any case, turns the value over (`--no-usage` turns usage off, `--no-no-usage` on). Not a
# short form: nopt expands one only as written, so `--no-help` sets no usage.
_NPM_SETTING = re.compile(r"-+((?i:no-)*)(usage|version|versions)")
_NPM_FLAGS = frozenset({"-y", "--yes", "--no", "--no-install", "--ws", "--workspaces",
                        "--include-workspace-root", "--prefer-online", "--prefer-offline",
                        "--offline", "-q", "--quiet", "--silent", "--strict-allow-scripts",
                        "--dangerously-allow-all-scripts", *_NPM_NO_EXEC})
# The `uv tool run` options that take a value, as its CLI reference lists them.
_UV_VALUED = frozenset({
    "--allow-insecure-host", "--trusted-host", "--build-constraint", "--build-constraints", "-b",
    "--cache-dir", "--color", "--config-file", "--config-setting", "--config-settings", "-C",
    "--config-settings-package", "--constraint", "--constraints", "-c", "--default-index",
    "--directory", "--env-file", "--exclude-newer", "--exclude-newer-package",
    "--extra-index-url", "--find-links", "-f", "--fork-strategy", "--from", "--index",
    "--index-strategy", "--index-url", "-i", "--keyring-provider", "--link-mode",
    "--no-binary-package", "--no-build-isolation-package", "--no-build-package",
    "--no-sources-package", "--override", "--overrides", "--prerelease", "--prerelease-package",
    "--project", "--python", "-p", "--python-platform", "--refresh-package",
    "--reinstall-package", "--resolution", "--tls-ca-store", "--torch-backend",
    "--upgrade-group", "--upgrade-package", "-P", "--with", "-w", "--with-editable",
    "--with-requirements"})
# A Python interpreter uv runs in the command's place, such as `python`, `python3.13t`,
# `cpython@3.12` or `pypy3`: `python` or an implementation's long name, in any case, alone or
# with `@` (uv reads a version after it, or refuses the command) or a version request of its
# documented formats right after it (`PythonRequest::try_from_tool_name`): a version of one
# to three numbers, with a PEP 440 pre-release when it has a minor version (`312` is 3.12),
# or comma-separated specifiers, whose versions may also have PEP 440's post- and
# dev-release segments, after any whitespace; then a variant, which uv reads only after the
# last digit (`python3.13rct` is a package). Any other name, such as `python-lsp-server` or
# `cp312`, is a package.
_UV_RELEASE = r"\d+(?:\.\d+){0,2}"
_UV_PRE = r"(?:[-_.]?(?:a|b|c|rc|alpha|beta|pre|preview)[-_.]?\d*)?"
# A separator before a post- or dev-release segment is matched only where no label ends
# before it: a label's own separator takes the first one after it, as uv's parser does, so a
# version has one reading and a long list of specifiers that does not match fails in linear
# time.
_UV_POST_DEV = (r"(?:(?<![a-z])-\d+|(?:(?<![a-z])[-_.])?(?:post|rev|r)[-_.]?\d*)?"
                r"(?:(?:(?<![a-z])[-_.])?dev[-_.]?\d*)?")
_UV_SPECIFIER = (rf"(?:===|==|~=|!=|<=|>=|<|>)\s*{_UV_RELEASE}"
                 rf"(?:\.\*|{_UV_PRE}{_UV_POST_DEV})\s*")
_UV_PYTHON = re.compile(
    r"(?:python|cpython|pypy|graalpy|pyodide)(?:@.*|(?:"
    rf"(?:\d+\.\d+(?:\.\d+)?|\d\d+){_UV_PRE}|\d"
    rf"|\s*{_UV_SPECIFIER}(?:,\s*{_UV_SPECIFIER})*"
    r")(?:(?<=\d)\+?(?:t|d|td|freethreaded|debug|freethreaded\+debug|gil|gil\+debug)?)?)?",
    re.I | re.S)


class _Runner(NamedTuple):
    """How a runner of npm packages reads its options: those that take a value, its flags,
    those that name a package to install, and those after which the command is a call or a
    shell string, so that only the named packages are installed. `interleaved`: it reads
    options anywhere before `--`, as npm does, not only up to the package; `booleans`: the
    flags that take a following `true` or `false` as their value; `no_exec`: the options
    after which it runs nothing, by the setting each sets."""
    valued: frozenset[str]
    flags: frozenset[str]
    package: frozenset[str]
    call: frozenset[str]
    interleaved: bool = False
    booleans: frozenset[str] = frozenset()
    no_exec: Mapping[str, str] = MappingProxyType({})


_RUNNERS = {
    # npx reads its options up to the package (`-p` is npx's `--package`, npm's
    # `--parseable`), and, as npx-cli.js splits them, no value after an npm Boolean option,
    # but one after `--no`, which it expands to `--no-yes`, and the other `--no-` options,
    # which it does not know as Boolean (_npm_packages adds a setting's); npm exec up to `--`,
    # and a following `true` or `false` after any flag.
    "npx": _Runner(_NPM_VALUED, _NPM_FLAGS, frozenset({"--package", "-p"}),
                   frozenset({"--call", "-c"}), booleans=frozenset({"--no"}),
                   no_exec=_NPM_NO_EXEC),
    "npm exec": _Runner(_NPM_VALUED, _NPM_FLAGS, frozenset({"--package"}),
                        frozenset({"--call", "-c"}), interleaved=True, booleans=_NPM_FLAGS,
                        no_exec=_NPM_NO_EXEC),
    # bunx's options, from its page and its parser (bunx_command.rs), which also takes npm's
    # `-y`/`--yes` and `--no`/`-n` as flags; it reads them before the package.
    "bunx": _Runner(frozenset({"--cwd", "--env-file", "--minimum-release-age", "--registry"}),
                    frozenset({"--bun", "-b", "--no-install", "--no", "-n", "--yes", "-y",
                               "--use-system-ca", "--use-openssl-ca", "--use-bundled-ca",
                               "--trust", "--verbose", "--silent"}),
                    frozenset({"--package", "-p"}), frozenset()),
    # pnpm dlx's options, from its page; in shell mode it still installs the command's
    # package without --package (`opts.package ?? [command]`).
    "pnpm dlx": _Runner(frozenset({"--allow-build", "--minimum-release-age",
                                   "--minimum-release-age-exclude", "--cpu", "--os", "--libc"}),
                        frozenset({"--shell-mode", "-c", "--silent", "-s"}),
                        frozenset({"--package"}), frozenset()),
    "yarn dlx": _Runner(frozenset(), frozenset({"--quiet", "-q"}), frozenset({"--package", "-p"}),
                        frozenset()),
}


def _npm_packages(args: list, start: int, runner: _Runner) -> list[tuple[int, str]]:
    """(index, spec) of each package a runner of npm packages, such as `npx`, installs for
    `args`: the values of its package options, else, unless an option makes the command a
    call or a shell string, the first positional argument, unless an option the runner's
    lists do not know comes before it, which may take it as its value; none when an option
    makes npm run no command, such as `--usage`, unless a later value of its setting turns it
    off (`--usage=false`, `--no-usage`)."""
    flags, booleans = runner.flags, runner.booleans
    if runner.no_exec:  # npm's own runners
        # A setting's own name is a flag. nopt reads a following `true` or `false` as its
        # value; npx, which splits off the options first (npm exec hands them all to nopt),
        # only after a `no-` one, which it does not know as Boolean.
        named = [own for arg in args[start:] if isinstance(arg, str)
                 if (own := _NPM_SETTING.fullmatch(arg.partition("=")[0]))]
        flags = flags | {own[0] for own in named}
        booleans = booleans | {own[0] for own in named if own[1] or runner.interleaved}
    options, first = _options(args, start, runner.valued | runner.package, booleans,
                              interleaved=runner.interleaved)
    settings = {}
    for name, value, _ in options:
        if runner.no_exec and (own := _NPM_SETTING.fullmatch(name)):
            settings[own[2]] = (value != "false") == (len(own[1]) // 3 % 2 == 0)
        elif name in runner.no_exec:
            settings[runner.no_exec[name]] = value != "false"
    if any(settings.values()):
        return []
    packages = [(i, value) for name, value, i in options if name in runner.package and value]
    if (packages or first is None or any(name in runner.call for name, _, _ in options)
            or any(value is None and name not in flags
                   for name, value, i in options if i < first)):
        return packages
    return [(first, args[first])]


def _short(arg: object, valued: frozenset[str], flags: frozenset[str] | None = None,
           stops: frozenset[str] = frozenset()) -> object:
    """A cluster of short options, such as `-vp3.12`, `-whelper` or `-ite`, as the option that
    takes a value in it with that value (`-p=3.12`), as uv and docker read one; with `flags`,
    a cluster of flags only as its last (`-t`), and one with a letter that is neither as it
    is; without, any letters before the option that takes a value are flags, and a cluster
    with none stays as it is, unless a letter of `stops`, such as uv's help, comes first: the
    cluster is then that option (`-vh` is `-h`). Any other argument as it is."""
    if not isinstance(arg, str) or not re.match(r"-[A-Za-z]", arg):
        return arg
    for at, letter in enumerate(arg[1:], 1):
        if f"-{letter}" in valued:
            value = arg[at + 1:].removeprefix("=")
            return f"-{letter}={value}" if value else f"-{letter}"
        if f"-{letter}" in stops:
            return f"-{letter}"
        if not letter.isalpha() or flags is not None and f"-{letter}" not in flags:
            return arg
    return arg if flags is None else f"-{arg[-1]}"


def _uv_packages(args: list, start: int) -> list[tuple[int, str]]:
    """(index, spec) of each package `uv tool run` installs for `args`: the `--from` value,
    else the command, unless it names a Python interpreter, and each requirement of each
    `--with` value, a list split at each comma before a name; none for help or the version,
    also inside a cluster of short options (`-vh`), where uv reads each letter as an option."""
    # clap reads a cluster's letters in turn, and stops at help or the version.
    args = [_short(arg, _UV_VALUED, stops=frozenset({"-h", "-V"})) for arg in args]
    options, first = _options(args, start, _UV_VALUED)
    if any(name in ("-h", "--help", "-V", "--version") for name, _, _ in options):
        return []
    packages = [(i, value) for name, value, i in options
                if name == "--from" and value and not _UV_PYTHON.fullmatch(value)]
    packages += [(i, requirement) for name, value, i in options
                 if name in ("--with", "-w") and value
                 for requirement in re.split(r",(?=\s*[A-Za-z0-9])(?![^\[]*\])", value)]
    if (first is not None and not any(name == "--from" for name, _, _ in options)
            and not _UV_PYTHON.fullmatch(args[first])):
        packages.append((first, args[first]))
    return sorted(packages)


_NPM_NAME = r"(?:@[a-z0-9~-][a-z0-9._~-]*/)?[a-z0-9~-][a-z0-9._~-]*"
# A version as npm reads it, loosely: '=', 'v' and spaces may come first.
_IDENTIFIERS = r"[0-9a-z-]+(?:\.[0-9a-z-]+)*"
_SEMVER = rf"[v=\s]*\d+\.\d+\.\d+(?:-?{_IDENTIFIERS})?(?:\+{_IDENTIFIERS})?\s*"
# A Git source npm installs from: a host shorthand, a git URL, or <owner>/<repo>, which a path
# is not (it starts with '.', '/' or '~').
_NPM_GIT = re.compile(r"(?:github|gitlab|bitbucket|gist):|git\+|git://|[A-Za-z0-9][\w.-]*/[\w.-]+(?:#|$)")
# An archive file, which a launcher installs from a path even without './'.
_ARCHIVE = re.compile(r".*\.(?:tgz|tar|tar\.gz|tar\.bz2|zip|whl)", re.I | re.S)


def _npm_git_unpinned(spec: str) -> bool:
    """Whether an npm Git source names no commit, tag or branch: none of the '::'-separated
    parts after '#' does but a `path:` folder or a `semver:` range, percent-encoded or not,
    that is not one version."""
    for part in spec.partition("#")[2].split("::"):
        if part.startswith("semver:"):
            if re.fullmatch(_SEMVER, unquote(part[len("semver:"):]), re.I):
                return False
        elif part and not part.startswith("path:"):
            return False
    return True


def _npm_unpinned(spec: str) -> bool:
    """Whether an npm package spec names a registry package with no exact version, or a Git
    source with no ref; `<name>@<spec>` is read as its spec, and an alias `<name>@npm:<spec>`
    as its own, which npm does not let be an alias again. Any other spec, such as a path or an
    archive, is not."""
    spec = spec.strip()
    named = re.fullmatch(rf"({_NPM_NAME})@(.*)", spec, re.I | re.S)
    target = named[2].strip() if named else spec
    if named and target[:4].lower() == "npm:":
        target = target[4:]
        named = re.fullmatch(rf"({_NPM_NAME})(?:@(.*))?", target, re.I | re.S)
        if named is None or (named[2] or "").lower().startswith("npm:"):
            return False
        target = (named[2] or "").strip()
    if _NPM_GIT.match(target):
        return _npm_git_unpinned(target)
    if named:  # a version, a range or a tag, or a URL, a path or an archive
        return not (re.fullmatch(_SEMVER, target, re.I) or re.search(r"[:/\\]", target)
                    or target.startswith(".") or _ARCHIVE.fullmatch(target))
    return bool(re.fullmatch(_NPM_NAME, spec, re.I)) and not _ARCHIVE.fullmatch(spec)


_PYTHON_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
_CLAUSE = re.compile(r"\s*(===|==|~=|!=|<=|>=|<|>)\s*([^\s,;]+)\s*")


def _git_unpinned(url: str) -> bool:
    """Whether a `git+` URL of a Python requirement names no ref (`@ref` after its path); not
    for one that is no URL."""
    try:
        return "@" not in urlsplit(url).path
    except ValueError:  # such as an unclosed '[' in the host
        return False


def _python_unpinned(spec: str) -> bool:
    """Whether a Python requirement (PEP 508), or uv's `<name>@<version>`, names a package with
    no exact version (`==` without a wildcard, `===`, `@<version>` other than `@latest`), or a
    Git source with no ref. Any other spec, such as a path, an archive or a URL, is not."""
    spec = spec.strip()
    if spec.startswith("git+"):
        return _git_unpinned(spec)
    match = re.fullmatch(rf"({_PYTHON_NAME})\s*(\[[^\]]*\])?\s*(.*)", spec, re.S)
    if match is None or _ARCHIVE.fullmatch(spec):
        return False
    rest = match[3].strip()
    if rest.startswith("@"):
        # A URL may hold ';': PEP 508 starts the markers after a URL at whitespace.
        target = re.split(r"\s+;", rest[1:].strip(), maxsplit=1)[0]
        if target.startswith("git+"):
            return _git_unpinned(target)
        return target == "latest"  # else a version, or a URL or path that is not a package
    rest = rest.split(";", 1)[0].strip()
    if rest.startswith("(") and rest.endswith(")"):
        rest = rest[1:-1]
    clauses = [_CLAUSE.fullmatch(clause) for clause in rest.split(",") if clause.strip()]
    if not all(clauses):
        return False
    return not any(c[1] == "===" or c[1] == "==" and "*" not in c[2] for c in clauses if c)


# The `pipx run` options that take a value, and its flags, as its CLI reference lists them.
_PIPX_VALUED = frozenset({"--python-args", "--with", "--spec", "--python", "--fetch-python",
                          "--index-url", "-i", "--pip-args", "--cooldown", "--backend"})
_PIPX_FLAGS = frozenset({"-h", "--help", "-q", "--quiet", "-v", "--verbose", "--skip-maintenance",
                         "--global", "--no-cache", "--refresh", "--no-path-check", "--path",
                         "--pypackages", "--fetch-missing-python", "--system-site-packages",
                         "--editable", "-e"})


def _pipx_packages(args: list, start: int) -> list[tuple[int, str]]:
    """(index, spec) of each package `pipx run` installs for `args`: each `--with` value, and
    the last `--spec` value, else the app, which pipx reads as a requirement, unless it names
    a script (`.py`) or `--path` or `--pypackages` asks for a local one. Options come before
    the app; none for help, or after an option the reference does not list, which may take
    the next argument, or with no app, which pipx refuses."""
    args = [_short(arg, _PIPX_VALUED) for arg in args]
    options, first = _options(args, start, _PIPX_VALUED)
    if first is None or any(name in ("-h", "--help") or value is None and name not in _PIPX_FLAGS
                            for name, value, _ in options):
        return []
    packages = [(i, value) for name, value, i in options if name == "--with"]
    specs = [(i, value) for name, value, i in options if name == "--spec"]
    if specs:
        packages.append(specs[-1])
    elif (not args[first].lower().endswith(".py")
          and not any(name in ("--path", "--pypackages") for name, _, _ in options)):
        packages.append((first, args[first]))
    return sorted(packages)


# What a launcher installs: (index in `args`, package spec, whether the spec names no exact
# version), and the launcher as a finding shows it.
_Package = tuple[int, str, Callable[[str], bool]]

# The `dotnet tool exec` options that take a value, and its flags: those its page lists, and
# `--version`, which the SDK's command defines (docs/mcp-config.md).
_DNX_VALUED = frozenset({"-a", "--arch", "--add-source", "--configfile", "--framework",
                         "--source", "-v", "--verbosity", "--version"})
_DNX_FLAGS = frozenset({"--allow-roll-forward", "--disable-parallel", "--ignore-failed-sources",
                        "--interactive", "--no-http-cache", "--prerelease", "-y", "--yes",
                        "-h", "--help", "-?"})
# A NuGet version as NuGetVersion parses it: one to four numbers, a release label and build
# metadata; the SDK reads a bare one as exact, as it does a range of one version ('[1.2.3]').
_NUGET_VERSION = r"\s*\d+(?:\.\d+){0,3}(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?\s*"


def _dnx_packages(args: list, start: int) -> list[tuple[int, str]]:
    """(index, spec) of the package `dotnet tool exec` runs: the first positional argument,
    `<id>[@<version>]`, with the `--version` value as its version when it has none. Options
    may come before or after it, up to `--`, their value after a space, '=' or ':', as
    System.CommandLine reads them; none for help, or after an option the lists do not know
    before it, which may take it as its value."""
    args = [re.sub(r"\A(-[^:=]+):", r"\1=", arg)
            if isinstance(arg, str) and arg.split(":", 1)[0] in _DNX_VALUED else arg
            for arg in args]
    options, first = _options(args, start, _DNX_VALUED, interleaved=True)
    if first is None or any(name in ("-h", "--help", "-?") or i < first and (
            value is None and name not in _DNX_FLAGS) for name, value, i in options):
        return []
    versions = [value for name, value, _ in options if name == "--version" and value]
    spec = args[first]
    return [(first, f"{spec}@{versions[-1]}" if versions and "@" not in spec else spec)]


def _nuget_unpinned(spec: str) -> bool:
    """Whether `<id>[@<version>]` names a NuGet package and no exact version; the SDK splits
    it at each '@' and reads the first two parts. Any other spec, such as a path, is not."""
    package, *versions = spec.split("@")
    version = versions[0] if versions else ""
    # A range of one version: `[1.2.3]`, or equal inclusive bounds, `[1.2.3,1.2.3]`.
    single = re.fullmatch(rf"\[({_NUGET_VERSION})(?:,({_NUGET_VERSION}))?\]", version)
    return bool(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", package)) and not (
        re.fullmatch(_NUGET_VERSION, version)
        or single and (single[2] is None or _nuget_key(single[1]) == _nuget_key(single[2])))


def _nuget_key(version: str) -> tuple:
    """A NuGet version as NuGet compares it: four numbers, missing ones 0 (`1.0` is
    `1.0.0.0`), and the release label in any case; build metadata is ignored. Each number is
    compared as its digits without leading zeros, which needs no int of unbounded length."""
    core, _, label = version.strip().split("+")[0].partition("-")
    numbers = [part.lstrip("0") or "0" for part in core.split(".")]
    return (*numbers, *["0"] * (4 - len(numbers)), label.lower())


# The `docker run` options that take a value, and its flags (type bool), as its reference's
# options table lists them.
_DOCKER_VALUED = frozenset({
    "--add-host", "--annotation", "--attach", "-a", "--blkio-weight", "--blkio-weight-device",
    "--cap-add", "--cap-drop", "--cgroup-parent", "--cgroupns", "--cidfile", "--cpu-count",
    "--cpu-percent", "--cpu-period", "--cpu-quota", "--cpu-rt-period", "--cpu-rt-runtime",
    "--cpu-shares", "-c", "--cpus", "--cpuset-cpus", "--cpuset-mems", "--detach-keys",
    "--device", "--device-cgroup-rule", "--device-read-bps", "--device-read-iops",
    "--device-write-bps", "--device-write-iops", "--dns", "--dns-option", "--dns-search",
    "--domainname", "--entrypoint", "--env", "-e", "--env-file", "--expose", "--gpus",
    "--group-add", "--health-cmd", "--health-interval", "--health-retries",
    "--health-start-interval", "--health-start-period", "--health-timeout", "--hostname", "-h",
    "--io-maxbandwidth", "--io-maxiops", "--ip", "--ip6", "--ipc", "--isolation", "--label",
    "-l", "--label-file", "--link", "--link-local-ip", "--log-driver", "--log-opt",
    "--mac-address", "--memory", "-m", "--memory-reservation", "--memory-swap",
    "--memory-swappiness", "--mount", "--name", "--network", "--network-alias",
    "--oom-score-adj", "--pid", "--pids-limit", "--platform", "--publish", "-p", "--pull",
    "--restart", "--runtime", "--security-opt", "--shm-size", "--stop-signal", "--stop-timeout",
    "--storage-opt", "--sysctl", "--tmpfs", "--ulimit", "--umask", "--user", "-u", "--userns",
    "--uts", "--volume", "-v", "--volume-driver", "--volumes-from", "--workdir", "-w",
    # Hidden in the reference, and registered with a value in cli/command/container/opts.go.
    "--dns-opt", "--net", "--net-alias"})
_DOCKER_FLAGS = frozenset({
    "--detach", "-d", "--help", "--init", "--interactive", "-i", "--no-healthcheck",
    "--oom-kill-disable", "--privileged", "--publish-all", "-P", "--quiet", "-q", "--read-only",
    "--rm", "--sig-proxy", "--tty", "-t", "--use-api-socket"})
# The `podman run` options that take a value (`**--name**=*value*`), and its flags, as its man
# page and the option files it includes list them.
_PODMAN_VALUED = frozenset({
    "--add-host", "--annotation", "--arch", "--attach", "-a", "--authfile", "--blkio-weight",
    "--blkio-weight-device", "--cap-add", "--cap-drop", "--cert-dir", "--cgroup-conf",
    "--cgroup-parent", "--cgroupns", "--cgroups", "--chrootdirs", "--cidfile",
    "--conmon-pidfile", "--cpu-period", "--cpu-quota", "--cpu-shares", "-c", "--cpus",
    "--cpuset-cpus", "--cpuset-mems", "--creds", "--decryption-key", "--detach-keys",
    "--device", "--device-cgroup-rule", "--device-read-bps", "--device-read-iops",
    "--device-write-bps", "--device-write-iops", "--dns", "--dns-option", "--dns-search",
    "--entrypoint", "--env", "-e", "--env-file", "--env-merge", "--expose", "--gidmap", "--gpus",
    "--group-add", "--group-entry", "--health-cmd", "--health-interval",
    "--health-log-destination", "--health-max-log-count", "--health-max-log-size",
    "--health-on-failure", "--health-retries", "--health-start-interval",
    "--health-start-period", "--health-startup-cmd", "--health-startup-interval",
    "--health-startup-retries", "--health-startup-success", "--health-startup-timeout",
    "--health-timeout", "--hostname", "-h", "--hosts-file", "--hostuser", "--image-volume",
    "--init-path", "--ip", "--ip6", "--ipc", "--label", "-l", "--label-file", "--link-local-ip",
    "--log-driver", "--log-opt", "--mac-address", "--memory", "-m", "--memory-reservation",
    "--memory-swap", "--memory-swappiness", "--mount", "--name", "--net", "--network",
    "--network-alias", "--oom-score-adj", "--os", "--passwd-entry", "--personality", "--pid",
    "--pidfile", "--pids-limit", "--platform", "--pod", "--pod-id-file", "--preserve-fds",
    "--publish", "-p", "--pull", "--rdt-class", "--requires", "--restart", "--retry",
    "--retry-delay", "--runtime", "--sched-policy", "--sdnotify", "--seccomp-policy",
    "--secret", "--security-opt", "--shm-size", "--shm-size-systemd", "--stop-signal",
    "--stop-timeout", "--subgidname", "--subuidname", "--sysctl", "--systemd", "--timeout",
    "--tmpfs", "--tz", "--uidmap", "--ulimit", "--umask", "--unsetenv", "--user", "-u",
    "--userns", "--uts", "--variant", "--volume", "-v", "--volumes-from", "--workdir", "-w"})
_PODMAN_FLAGS = frozenset({
    "--detach", "-d", "--disable-content-trust", "--env-host", "--help", "--http-proxy",
    "--init", "--interactive", "-i", "--no-healthcheck", "--no-hostname", "--no-hosts",
    "--oom-kill-disable", "--passwd", "--privileged", "--publish-all", "-P", "--quiet", "-q",
    "--read-only", "--read-only-tmpfs", "--replace", "--rm", "--rmi", "--rootfs", "--sig-proxy",
    "--tls-verify", "--tty", "-t", "--unsetenv-all"})
# A path component of an image name, as the distribution reference grammar writes it.
_IMAGE_COMPONENT = re.compile(r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*")


def _image(args: list, start: int, valued: frozenset[str], flags: frozenset[str]
           ) -> list[tuple[int, str]]:
    """(index, reference) of the image `docker run` or `podman run` starts: the first
    positional argument, as both read their options up to it; none for help, for podman's
    `--rootfs`, whose argument is a folder, or after an option the lists do not know, which
    may take the next argument as its value."""
    args = [_short(arg, valued, flags) for arg in args]
    options, first = _options(args, start, valued)
    # A flag given a false value is off, as both read a boolean (Go's strconv.ParseBool).
    if first is None or any(name in ("--help", "--rootfs") and value not in _GO_FALSE
                            or value is None and name not in flags
                            for name, value, _ in options):
        return []
    return [(first, args[first])]


_GO_FALSE = frozenset({"0", "f", "F", "false", "FALSE", "False"})


# Podman's transports for an image it does not pull from a registry.
_PODMAN_LOCAL = re.compile(
    r"(?:containers-storage|dir|docker-archive|docker-daemon|oci|oci-archive|sif):")


def _image_unpinned(ref: str, *, podman: bool = False) -> bool:
    """Whether an image reference names an image in a registry by a name, with or without a
    tag, and no digest. An image ID, a digest, podman's local transports (`oci-archive:` and
    the like; for docker, such a prefix is a name and a tag) and text that is no reference,
    such as one with an upper-case name, are not."""
    if podman:
        if ref.startswith("docker://"):
            ref = ref.removeprefix("docker://")
        elif _PODMAN_LOCAL.match(ref):
            return False
    if re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", ref) or "@" in ref:
        return False
    head, slash, last = ref.rpartition("/")
    name, colon, tag = last.partition(":")
    if colon and not re.fullmatch(r"\w[\w.-]{0,127}", tag, re.A):
        return False
    components = f"{head}{slash}{name}".split("/")
    # The first of several components is a registry host when it has a '.' or a port, is
    # localhost or an IPv6 address in brackets, or has an upper-case letter, which no
    # repository name has (docker's splitDockerDomain).
    if len(components) > 1 and re.fullmatch(
            r"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]+)?", components[0]) and (
            re.search(r"[.:A-Z]", components[0]) or components[0] == "localhost"):
        components = components[1:]
    return all(_IMAGE_COMPONENT.fullmatch(component) for component in components)


def _npm_specs(runner: str) -> Callable[[list, int], list[tuple[int, str]]]:
    return lambda args, start: _npm_packages(args, start, _RUNNERS[runner])


def _image_refs(valued: frozenset[str], flags: frozenset[str]
                ) -> Callable[[list, int], list[tuple[int, str]]]:
    return lambda args, start: _image(args, start, valued, flags)


def _podman_image_unpinned(ref: str) -> bool:
    return _image_unpinned(ref, podman=True)


# Each launcher, by the command's base name and the arguments that name it, with the reader of
# the packages it installs and the test of their specs.
_LAUNCHERS: dict[tuple[str, tuple[str, ...]],
                 tuple[Callable[[list, int], list[tuple[int, str]]], Callable[[str], bool]]] = {
    ("npx", ()): (_npm_specs("npx"), _npm_unpinned),
    ("npm", ("exec",)): (_npm_specs("npm exec"), _npm_unpinned),
    ("npm", ("x",)): (_npm_specs("npm exec"), _npm_unpinned),
    ("bunx", ()): (_npm_specs("bunx"), _npm_unpinned),
    ("bun", ("x",)): (_npm_specs("bunx"), _npm_unpinned),
    ("pnpm", ("dlx",)): (_npm_specs("pnpm dlx"), _npm_unpinned),
    ("pnpx", ()): (_npm_specs("pnpm dlx"), _npm_unpinned),
    ("pnx", ()): (_npm_specs("pnpm dlx"), _npm_unpinned),
    ("yarn", ("dlx",)): (_npm_specs("yarn dlx"), _npm_unpinned),
    ("uvx", ()): (_uv_packages, _python_unpinned),
    ("uv", ("tool", "run")): (_uv_packages, _python_unpinned),
    ("pipx", ("run",)): (_pipx_packages, _python_unpinned),
    ("dnx", ()): (_dnx_packages, _nuget_unpinned),
    ("dotnet", ("tool", "exec")): (_dnx_packages, _nuget_unpinned),
    ("dotnet", ("tool", "execute")): (_dnx_packages, _nuget_unpinned),
    ("dotnet", ("dnx",)): (_dnx_packages, _nuget_unpinned),
    ("docker", ("run",)): (_image_refs(_DOCKER_VALUED, _DOCKER_FLAGS), _image_unpinned),
    ("docker", ("container", "run")): (_image_refs(_DOCKER_VALUED, _DOCKER_FLAGS),
                                       _image_unpinned),
    ("podman", ("run",)): (_image_refs(_PODMAN_VALUED, _PODMAN_FLAGS), _podman_image_unpinned),
    ("podman", ("container", "run")): (_image_refs(_PODMAN_VALUED, _PODMAN_FLAGS),
                                       _podman_image_unpinned),
}


class _Unread(NamedTuple):
    """A shell's command string, at `index` in a server's `args`, that names a launcher in a
    form the check does not read; `shell` is the shell and its switch, such as `sh -c`."""
    index: int
    shell: str


def _launched(command: str, args: list, depth: int = 0
              ) -> tuple[str, list[_Package]] | _Unread | None:
    """(the launcher as shown, each package it installs) for a server that starts one of
    `_LAUNCHERS`, by the command's base name without .exe or .cmd, also inside a shell's
    command string (`_shell_launched`), `depth` shells deep; else None."""
    name = re.sub(r"\.(?:exe|cmd)\Z", "", re.split(r"[/\\]", command)[-1].lower())
    for (launcher, words), (packages, unpinned) in _LAUNCHERS.items():
        if name == launcher and args[:len(words)] == list(words):
            return (" ".join([name, *words]),
                    [(i, spec, unpinned) for i, spec in packages(args, len(words))])
    return _shell_launched(name, args, depth)


# A launcher's name and the words that name it, as a word of a shell string.
_LAUNCHER_WORDS = re.compile("|".join(
    r"(?<![\w.-])" + re.escape(name) + r"(?:\.exe|\.cmd)?"
    + "".join(r"\s+" + re.escape(word) for word in words) + r"(?![\w.-])"
    for name, words in _LAUNCHERS), re.I)


def _names_launcher(text: str, posix: bool) -> bool:
    """Whether a shell string the check does not read names a launcher, as written or with
    what the shell takes out of a word first: for a POSIX shell, quotes, backslashes and line
    continuations (`"do"cker`, `docker \\` and a new line, then `run`); for cmd, quotes and
    `^`."""
    return any(_LAUNCHER_WORDS.search(form) for form in (
        text, re.sub(r"\\\r?\n|[\"'\\]" if posix else r"[\"^]", "", text)))
# How many shells deep a launcher is read, so that a chain such as `cmd /c cmd /c ...` is
# reported as not read, not followed until Python's recursion limit.
_SHELL_DEPTH = 8
# The POSIX shells read, and their long options: those that take a value, and flags. A short
# option cluster with `o` or `O` takes the next argument as its value (`-o pipefail`).
_SHELLS = frozenset({"sh", "bash", "zsh", "dash"})
_SHELL_VALUED = frozenset({"--rcfile", "--init-file"})
_SHELL_FLAGS = frozenset({"--login", "--noprofile", "--norc", "--posix", "--restricted",
                          "--noediting", "--verbose"})
# The reserved words that start a compound command, and bash's `time`, which times a pipeline.
_SHELL_RESERVED = frozenset({"!", "{", "}", "case", "coproc", "do", "done", "elif", "else",
                             "esac", "fi", "for", "function", "if", "in", "select", "then",
                             "time", "until", "while", "[[", "]]"})


def _posix_command(args: list) -> int | None:
    """The index in `args` of the command string a POSIX shell runs with `-c`: the first
    argument after its options, which come first, in clusters such as `-lc` or `-eo VALUE`;
    None without `-c`, with `-n` or `-o noexec` (`set`: read commands but do not execute
    them), or after an option the lists do not know."""
    command, noexec, i = False, False, 0
    while i < len(args) and isinstance(args[i], str):
        arg = args[i]
        if arg == "--":
            i += 1
            break
        if arg in _SHELL_FLAGS:
            i += 1
        elif arg in _SHELL_VALUED:
            i += 2
        elif re.fullmatch(r"[-+][A-Za-z]+", arg):
            command = command or arg[0] == "-" and "c" in arg
            if "n" in arg[1:] or "o" in arg[1:] and args[i + 1:i + 2] == ["noexec"]:
                noexec = arg[0] == "-"
            i += 2 if re.search("[oO]", arg[1:]) else 1
        elif arg.startswith(("-", "+")):
            return None
        else:
            break
    return i if command and not noexec and i < len(args) and isinstance(args[i], str) else None


def _posix_words(text: str) -> list[str] | None:
    """The words of `text` as a POSIX shell splits it (`shlex`), after the variables set for
    the command (`NAME=value`, whose `=` is not quoted), when it is one simple command with
    nothing for the shell to expand: no operator, redirection, substitution, pattern or line
    break outside quotes, no `$`, backquote or backslash inside double quotes, no `#` or `~`
    that starts a word, and no unclosed quote; else None."""
    quote, start, raw = "", True, [""]
    for ch in text:
        if quote:
            if ch == quote:
                quote = ""
            elif quote == '"' and ch in "$`\\":
                return None
        elif ch in "'\"":
            quote = ch
        elif ch in "|&;<>()$`\\*?[{}!\n" or start and ch in "#~":
            return None
        start = not quote and ch in " \t"
        if start:
            raw.append("")
        else:
            raw[-1] += ch
    if quote:
        return None
    words, raw = shlex.split(text), [word for word in raw if word]
    assignments = 0
    while assignments < len(raw) and re.match(r"[A-Za-z_]\w*=", raw[assignments], re.A):
        assignments += 1
    return words[assignments:]


def _cmd_words(args: list) -> list[str] | None:
    """The words cmd runs after `/c` or `/k` for `args`, when they hold none of cmd's special
    characters (`&<>()^|`, `%` and `!` of variables, and `@` before the command) nor a quote:
    one argument with spaces, which a host quotes and cmd unquotes, is split at them; of
    several, each is a word, when the first, the command, has no space and so no quote
    before it for cmd to strip; else None."""
    if not args or not all(isinstance(arg, str) for arg in args) or args[0].startswith("@") or any(
            re.search(r"[\"&<>()^|%!]", arg) for arg in args):
        return None
    if len(args) == 1:
        return args[0].split()
    return None if re.search(r"\s", args[0]) or not args[0] else list(args)


def _shell_launched(name: str, args: list, depth: int
                    ) -> tuple[str, list[_Package]] | _Unread | None:
    """For a POSIX shell's `-c` string or cmd's `/c` (or `/k`) command, the launcher it
    starts, read as `_launched` reads a server's command, when the string is one simple
    command, after `exec` and the variables set for it; `_Unread` when it is not one and
    names a launcher, or when it is `_SHELL_DEPTH` shells deep; else None."""
    if name in _SHELLS:
        at, shell = _posix_command(args), f"{name} -c"
        words = None if at is None else _posix_words(args[at])
        text = "" if at is None else args[at]
    elif name == "cmd":
        at = 0
        while at < len(args) and isinstance(args[at], str) and re.fullmatch(
                r"/(?:[dqaus]|[efv]:(?:on|off)|t:[0-9a-f]{1,2})", args[at], re.I):
            at += 1
        if not (at < len(args) and isinstance(args[at], str) and args[at].lower() in ("/c", "/k")):
            return None
        at, shell = at + 1, "cmd /c"
        words = _cmd_words(args[at:])
        text = " ".join(arg for arg in args[at:] if isinstance(arg, str))
    else:
        return None
    if at is None:
        return None
    named = _names_launcher(text, name in _SHELLS)
    if depth >= _SHELL_DEPTH:
        return _Unread(at, shell) if named else None
    if name in _SHELLS and words and words[0] == "exec":  # cmd has no exec
        words = None if words[1:2] and words[1].startswith("-") else words[1:]
    # cmd reads its commands in any case; a POSIX shell's reserved words are lower case.
    first = words[0] if words and name in _SHELLS else words[0].lower() if words else None
    if words is None or first in _SHELL_RESERVED:
        return _Unread(at, shell) if named else None
    launch = _launched(words[0], words[1:], depth + 1) if words else None
    if isinstance(launch, _Unread):
        return _Unread(at, shell)
    if launch is None:
        return None
    # One argument after /c may hold every word; else each word is its own argument there.
    single = name in _SHELLS or len(args) - at == 1
    return (f"{shell} {launch[0]}",
            [(at if single else at + 1 + i, spec, unpinned) for i, spec, unpinned in launch[1]])


def check_mcp_unpinned_package(check: dict, ctx: Context) -> Iterator[Hit]:
    for path, name, entry in _mcp_servers(ctx, ("mcpServers", "servers"), pack=True):
        command, args = entry.get("command"), entry.get("args", [])
        launch = (_launched(command, args)
                  if isinstance(command, str) and isinstance(args, list) else None)
        if launch is None:
            continue
        if isinstance(launch, _Unread):
            # A check that could not read what it reads must not pass (NOT_CHECKED).
            detail = (f"server {name!r}: the {launch.shell} string names a package launcher in "
                      "a form the mcp-unpinned-package check does not read")
            yield Finding.make(
                NOT_CHECKED, ctx.path, ctx.doc.line_of((*path, "args", launch.index)), detail,
                Unmasked(f"{detail} {path!r}"))
            continue
        launcher, packages = launch
        for i, spec, unpinned in packages:
            # A host substitution such as ${VERSION} leaves the version out of the file.
            if "$" not in spec and unpinned(spec):
                # A URL's user and password, up to the last '@' before the host, a query and a
                # fragment, which can hold a token, are not shown: each to the end of the
                # spec, as a URL parser drops tabs and line breaks and whitespace ends nothing.
                shown = re.sub(r"(?<=://)[^/]*@", "***@", spec)
                shown = re.sub(r"\?[^#]*", "?***", shown, count=1)
                shown = re.sub(r"#.*", "#***", shown, count=1, flags=re.S)
                # The server's key path keeps apart two marketplace entries that declare one
                # server alike on one line.
                detail = f"server {name!r}: {launcher} {shown}"
                yield ctx.doc.line_of((*path, "args", i)), detail, Unmasked(f"{detail} {path!r}")


def check_mcp_all_tools(check: dict, ctx: Context) -> Iterator[Hit]:
    # Copilot CLI reads mcpServers or the bare format, not VS Code's servers, and skips an
    # entry with neither a command nor a URL.
    for path, name, entry in _mcp_servers(ctx, ("mcpServers",), pack=False):
        tools = entry.get("tools")
        if (isinstance(tools, list) and "*" in tools
                and isinstance(entry.get("command", entry.get("url")), str)):
            yield (ctx.doc.line_of((*path, "tools", tools.index("*"))), f"server {name!r}",
                   Unmasked(f"server {name!r} {path!r}"))


# A credential by the shape its issuer documents (docs/mcp-config.md, A credential in env or
# headers): a prefix, then a random part (_random).
_CREDENTIAL_SHAPES = tuple((label, re.compile(r"(?<![A-Za-z0-9_])" + shape)) for label, shape in (
    ("a GitHub token", r"(?:gh[pousr]|github_pat)_([A-Za-z0-9_]{30,})"),
    ("an AWS access key ID", r"(?:AKIA|ASIA)([A-Z0-9]{16})(?![A-Za-z0-9])"),
    ("a Slack token", r"(?:xox[a-z]|xapp|xwfp)-([A-Za-z0-9-]{10,})"),
    ("an sk- API key", r"sk-([A-Za-z0-9_-]{20,})"),
    ("a Supabase access token", r"sbp_(?:oauth_|v0_)?([A-Za-z0-9]{30,})"),
    ("a Context7 API key", r"ctx7sk-([A-Za-z0-9-]{30,})"),
))
# An Authorization header's credentials (RFC 9110, section 11.4): an optional scheme, then a
# token68.
_AUTHORIZATION = re.compile(r"(?:([A-Za-z0-9!#$%&'*+.^_`|~-]+) +)?([A-Za-z0-9._~+/-]+=*)")
# The hosts' variable references (docs/mcp-config.md, Variable references): `${NAME}`,
# `${env:NAME}`, `${input:id}` and `$NAME` stand for text that is not in the file;
# `${NAME:-default}` for its default, which is.
_REFERENCE = re.compile(r"\$\{([^{}]*)\}|\$[A-Za-z_][A-Za-z0-9_]*")


def _random(part: str) -> bool:
    """Whether `part` holds a random run: 8 or more letters and digits, both, between other
    characters. A placeholder (`xxxx...`, `your-key-here`, `1234...`) holds none, nor does a
    version in a prefix, such as `v1-` or `api03-`."""
    return any(re.search(r"[A-Za-z]", run) and re.search(r"[0-9]", run)
               for run in re.findall(r"[A-Za-z0-9]{8,}", part))


def _basic(token: str) -> bool:
    """Whether `token` is Basic credentials (RFC 7617): base64 of a user-id, ':' and a
    password."""
    try:
        return b":" in base64.b64decode(token, validate=True)
    except ValueError:
        return False


def _credential(header: str | None, value: str) -> str | None:
    """What credential `value` holds as written in the file, or None; `header` is the
    lower-case name of the header it is sent in, None for an environment variable, whose value
    is read as an Authorization header's after the scheme `Bearer` or `Basic`, as mcp-remote
    passes one. A reference with no default reads as `$`, which no credential holds, so the
    text on its two sides is not read as one."""
    written = _REFERENCE.sub(
        lambda ref: ref[1].partition(":-")[2] if ref[1] and ":-" in ref[1] else "$", value)
    for label, shape in _CREDENTIAL_SHAPES:
        if any(_random(match[1]) for match in shape.finditer(written)):
            return label
    match = _AUTHORIZATION.fullmatch(written.strip())
    if match is None or header != "authorization" and (
            header is not None or (match[1] or "").lower() not in ("bearer", "basic")):
        return None
    if (match[1] or "").lower() == "basic":
        return "credentials" if _basic(match[2]) else None
    return "credentials" if len(match[2]) >= 16 and _random(match[2]) else None


def check_mcp_literal_credential(check: dict, ctx: Context) -> Iterator[Hit]:
    # Codex names the headers it sends as written `http_headers`, in its config.toml and in a
    # plugin's JSON file alike; its `env_http_headers` and `bearer_token_env_var` name
    # variables, as `env_vars` does.
    fields = ("env", "headers", "http_headers")
    for path, _, entry in _mcp_servers(ctx, ("mcpServers", "servers"), pack=True, loaded=False):
        for field in fields:
            values = entry.get(field)
            for key, value in values.items() if isinstance(values, dict) else ():
                label = isinstance(value, str) and _credential(
                    None if field == "env" else str(key).lower(), value)
                if label:
                    # The finding shows only the field and the shape; the line locates it. A
                    # server name or a key is the file's text, which can hold the credential
                    # itself, so neither is shown. Findings that show alike stay apart by path.
                    yield (ctx.doc.line_of((*path, field, key)), f"{field} value: {label}",
                           Unmasked(repr((*path, field, key))))


CHECKS: dict[str, Callable[[dict, Context], Iterator[Hit]]] = {
    "frontmatter-parses": check_frontmatter_parses,
    "in-root": check_in_root,
    "max-lines": check_max_lines,
    "text-absent": check_text_absent,
    "name-matches-dir": check_name_matches_dir,
    "schema": check_schema,
    "duplicate-keys": check_duplicate_keys,
    "anchors-aliases-tags": check_anchors_aliases_tags,
    "links-exist": check_links_exist,
    "frontmatter-closed": check_frontmatter_closed,
    "frontmatter-present": check_frontmatter_present,
    "bom": check_bom,
    "symlink": check_symlink,
    "body-present": check_body_present,
    "second-frontmatter": check_second_frontmatter,
    "field-pattern": check_field_pattern,
    "field-max-length": check_field_max_length,
    "field-true": check_field_true,
    "text-present": check_text_present,
    "max-bytes": check_max_bytes,
    "chain-max-bytes": check_chain_max_bytes,
    "sibling-absent": check_sibling_absent,
    "mcp-unpinned-package": check_mcp_unpinned_package,
    "mcp-all-tools": check_mcp_all_tools,
    "mcp-literal-credential": check_mcp_literal_credential,
}


def _run_checks(rules: tuple[Rule, ...], ctx: Context, reported: set[Finding]) -> Iterator[Finding]:
    """The rules' findings; a finding a check yields itself only if it is not in `reported` yet,
    since several checks may report the same sibling as not checked."""
    for rule in rules:
        if rule.check is not None:
            for hit in CHECKS[rule.check["type"]](rule.check, ctx):
                if not isinstance(hit, Finding):
                    yield Finding.make(rule, ctx.path, *hit)
                elif hit not in reported:
                    reported.add(hit)
                    yield hit


# (validator, rule by id, the keys the config allows in the kind it checks) of a host's schema
SchemaCheck = tuple[Validator, dict[str, Rule], frozenset[str]]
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
    """(document, names of the owners whose checks need its mapping, each once, in the order of
    `owners`) for each parse error no selected rule reports: a host that reads the file as two
    kinds, or is selected twice, is named once (#324). One error seen under two scalar modes is
    reported once. Two errors on one line share a fingerprint, and their order numbers them
    (#260): by the error as shown, not the parser's own message, which may quote hidden text,
    then by parser name, so neither the hosts' order nor a host that joins an error moves a
    number unless two errors show alike."""
    by_error: dict[tuple[tuple[str, int], str | None], list[Owner]] = {}
    for owner in owners:
        doc = docs[owner[3]]
        if doc.error is not None:
            by_error.setdefault((doc.error, doc.error_text), []).append(owner)
    for key in sorted(by_error, key=lambda key: (key[0], min(o[3] for o in by_error[key]))):
        group = by_error[key]
        doc = docs[group[0][3]]
        lost = list(dict.fromkeys(owner[0] for owner in group if _needs_mapping(owner)))
        if lost and not any(_reports(owner, doc) for owner in group):
            yield doc, lost


def _entry(profile: HostProfile, kind: str, rel: str, above: tuple[str, ...],
           plugins: dict[str, "Plugins"], skills: SkillFolders) -> str | None:
    """The name of the first entry of `profile` that checks a file of `kind` at `rel`."""
    return next((name for name, kp in profile.kinds.items() if kp.kind == kind
                 and (kp.paths is None or has_kind(kp.paths, rel, above, plugins, skills))),
                None)


def lint(root: Path, config: RepoConfig,
         profiles: dict[str, HostProfile]) -> tuple[list[Finding], Counter[str], int]:
    """The findings of `root`, numbered (see model.number); the number of files of each kind
    that a selected rule or schema checked, where a file of two kinds counts under each; and
    the number of those files. A host named twice gives each of its findings twice: they are
    one."""
    checked: Counter[str] = Counter()
    with same_tree():
        found, files = _lint(root, config, profiles, checked)
    by_line = sorted(dict.fromkeys(found), key=lambda f: f.line or 0)  # stable: yield order
    return sorted(number_findings(by_line), key=Finding.sort_key), checked, files


def _lint(root: Path, config: RepoConfig, profiles: dict[str, HostProfile],
          checked: Counter[str]) -> tuple[list[Finding], int]:
    selected = [profiles[h] for h in config.hosts]
    validators: dict[tuple[str, str], SchemaCheck] = {
        (p.host, name): (SchemaValidator(kp.schema, format_checker=FORMATS),
                         {r.id: r for r in kp.rules},
                         config.allowed_keys.get(kp.kind, frozenset()))
        for p in selected for name, kp in p.kinds.items() if kp.schema is not None}
    checks = {id(r.check): r.validator
              for rules in [*(kp.rules for p in selected for kp in p.kinds.values()),
                            *config.rules.values()]
              for r in rules if r.validator is not None}
    above, real_root = prefixes(root), os.path.realpath(root)
    json_files = JsonFiles(root)
    plugins = {name: Plugins(root, fmt, json_files) for name, fmt in PLUGIN_FORMATS.items()}
    # {claude-plugin: agents} and skip-in-plugin name Claude Code plugins.
    claude, skills = plugins["claude-code"], SkillFolders(root)
    files, problems = discover(
        root, lambda rel: kinds_of(rel, above, config.kinds, plugins, skills),
        lambda rel: none_below(rel, above, config.kinds))
    findings = [Finding.make(NOT_CHECKED, rel, None, reason) for rel, reason in problems]
    # Read only when a selected in-root rule takes the locations VS Code settings add, and only
    # above the files of a kind such a rule checks.
    settings_kinds = {kind for kind, rules in [
        *((kp.kind, kp.rules) for p in selected for kp in p.kinds.values()),
        *config.rules.items()]
        for r in rules if r.check and r.check["type"] == "in-root" and "settings" in r.check}
    settings = (workspace_settings(root, [rel for rel, kinds, _ in files
                                          if settings_kinds.intersection(kinds)])
                if settings_kinds else SettingsLocations({}, ()))
    findings += [Finding.make(SETTINGS_LOCATION_IGNORED, rel, None, detail)
                 for rel, detail in settings.notes]
    reported: set[Finding] = set()
    contributions: dict[tuple[Path, str], frozenset[str]] = {}
    chains: dict[tuple[int, str], Chain] = {}
    headers: dict[tuple[str, str], Header] = {}  # see frontmatter.parse
    read_files = 0
    for rel, kinds, path in files:
        # Each selected host's rules for each of the file's kinds, in the order of the kinds,
        # so the rules of the kind that came first when a file had one kind still run first.
        by_kind: dict[str, list[Owner]] = {}
        for kind in kinds:
            entries = [(p, name) for p in selected
                       if (name := _entry(p, kind, rel, above, plugins, skills)) is not None]
            by_kind[kind] = [
                (p.host, p.kinds[name].rules, validators.get((p.host, name)),
                 _parser(kind, rel, p.kinds[name].parser or p.parser, plugins),
                 config.host_roots.get(p.host, ()))
                for p, name in entries
                if not _in_plugin(p.kinds[name].skip_in_plugin, rel, claude)]
        by_host = [owner for owners in by_kind.values() for owner in owners]
        # A repository rule that two of the kinds name runs once for each parser they read the
        # file with.
        shared: dict[str, dict[int, Rule]] = {}
        for kind in kinds:
            for r in config.rules.get(kind, ()):
                shared.setdefault(_parser(kind, rel, "pyyaml", plugins), {})[id(r)] = r
        repo: list[Owner] = [("repo", tuple(rules.values()), None, parser, ())
                             for parser, rules in shared.items()]
        if not by_host and not repo:
            continue  # no selected rule reads this file, so it is never opened
        data = read(path, root)
        if isinstance(data, str):
            findings.append(Finding.make(NOT_CHECKED, rel, None, data))
            continue
        # A host may load a kind with no rule or schema for it.
        roles = [kind for kind, owners in by_kind.items() if config.rules.get(kind)
                 or any(rules or schema for _, rules, schema, _, _ in owners)]
        checked.update(roles)
        read_files += bool(roles)
        docs = {parser: parse_bytes(data, parser, headers)
                for parser in {o[3] for o in by_host + repo}}

        def context(owner: Owner) -> Context:
            return Context(rel, docs[owner[3]], owner[3], root, real_root, above, data, checks,
                           contributions, plugins, owner[4], config.user_dirs, chains, settings)

        owners: list[Owner] = []
        for owner in by_host:
            # A host that does not load the file in a role gets its location finding for that
            # role and no other rule of it: they describe how it reads a file it never reads.
            host, rules, *rest = owner
            located = tuple(r for r in rules if r.check and r.check["type"] == "in-root")
            elsewhere = list(_run_checks(located, context(owner), reported))
            findings.extend(elsewhere)
            if not elsewhere:
                owners.append((host, tuple(r for r in rules if r not in located), *rest))
        owners += repo
        for doc, lost in _unchecked(docs, owners):
            message, line = doc.error
            findings.append(Finding.make(FRONTMATTER_UNCHECKED, rel, line,
                                         f"{message} ({', '.join(lost)})", UNCHECKED))
        for owner in owners:
            _, rules, schema, parser, _ = owner
            doc = docs[parser]
            # A profile that reports a missing frontmatter does not also report each missing key.
            reports_absent = any(r.check and r.check["type"] == "frontmatter-present" for r in rules)
            if schema is not None and doc.error is None and (doc.present or not reports_absent):
                validator, by_id, allowed = schema
                for hit in _schema_errors(validator, doc, allowed, rel):
                    if isinstance(hit, Finding):  # once per file, whatever schema stopped
                        if hit not in reported:
                            reported.add(hit)
                            findings.append(hit)
                        continue
                    err, line, detail, unmasked = hit
                    findings.append(Finding.make(by_id[_x_rule(err)], rel, line, detail,
                                                 unmasked))
            findings.extend(_run_checks(rules, context(owner), reported))
    return findings, read_files
