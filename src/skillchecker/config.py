"""Load and validate the data: host profiles shipped with the tool and the repository config."""
import errno
import json
import math
import os
import re
import stat
from pathlib import Path
from collections.abc import Iterable, Iterator
from typing import Any
from urllib.parse import unquote, urlsplit

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError, ValidationError

from . import files
from .formats import REGEX_ERRORS, is_regex
from .frontmatter import PARSERS, position
from .model import HostProfile, KindGlobs, KindProfile, RepoConfig, Rule, Severity

DATA = Path(__file__).parent / "data"
PACKS = DATA / "packs"
CONFIG_NAME = ".skillchecker.yaml"
# The kind items that name a plugin's files, {<item>: <role>}, by the host whose plugin format
# (engine.PLUGIN_FORMATS) finds them; meta.schema.json lists the roles of each.
PLUGIN_ITEMS = {"claude-plugin": "claude-code", "copilot-plugin": "copilot",
                "codex-plugin": "codex"}
_META = json.loads((DATA / "meta.schema.json").read_text(encoding="utf-8"))


class ConfigError(ValueError):
    """A data file (profile, config, baseline) is unreadable or malformed."""


# The formats of the data files' schema: the standard ones, and `path`, a string the OS takes
# as a file path. A lookup of one with a NUL, or with a character the file system encoding
# cannot encode (a lone surrogate on Linux), raises a ValueError.
_FORMATS = FormatChecker()


@_FORMATS.checks("path", raises=UnicodeEncodeError)
def _is_path(value: object) -> bool:
    if isinstance(value, str):
        os.fsencode(value)
        return "\0" not in value
    return True


_FORMATS.checks("regex", raises=REGEX_ERRORS)(is_regex)


def validate(doc: Any, definition: str, where: str, quote: bool = True) -> None:
    """Raise ConfigError for the first error of `doc` against `definition`; with `quote`
    False, the error names the keyword it fails but not the value, for a file whose values must
    not be printed."""
    validator = Draft202012Validator({**_META, "$ref": f"#/$defs/{definition}"},
                                     format_checker=_FORMATS)
    try:
        error = _first(_causes(validator.iter_errors(doc)))
    except RecursionError as exc:  # aliases can nest a value past Python's recursion limit
        raise ConfigError(f"{where}: nested too deeply") from exc
    if error is not None:
        problem = error.message if quote else (f"does not meet {error.validator}: "
                                               f"{json.dumps(error.validator_value)} (the value "
                                               "is not shown)")
        raise ConfigError(f"{where}: {_json_path(doc, error.absolute_path)}: {problem}")


def _key(error: ValidationError) -> list[str]:
    # By path as text: a YAML mapping may mix int and str keys, which do not compare.
    return [str(p) for p in error.path]


def _causes(errors: Iterable[ValidationError]) -> list[ValidationError]:
    """The first other error, and each unevaluatedProperties error no other error sits under.

    unevaluatedProperties also rejects the properties of a subschema that failed at the same
    object: the other error is the cause. Keeps one other error, not all: a long list of bad
    items would otherwise hold every error in memory."""
    first = None
    under: set[tuple] = set()  # every object path some other error sits at or under
    unevaluated = []
    for error in errors:
        if error.validator == "unevaluatedProperties":
            unevaluated.append(error)
            continue
        path = tuple(error.path)
        under.update(path[:i] for i in range(len(path) + 1))
        if first is None or _key(error) < _key(first):
            first = error
    return [first] * (first is not None) + [e for e in unevaluated if tuple(e.path) not in under]


def _first(errors: Iterable[ValidationError]) -> ValidationError | None:
    """The error at the first path, or under a oneOf, at the first path of the one branch whose
    `const` matched (the check type a rule chose), so the error names the bad property."""
    error = min(errors, key=_key, default=None)
    if error is not None and error.validator == "oneOf":
        branches: dict[str | int, list[ValidationError]] = {}
        for sub in error.context:
            branches.setdefault(sub.relative_schema_path[0], []).append(sub)
        chosen = [b for b in branches.values() if all(e.validator != "const" for e in b)]
        if len(chosen) == 1:
            return _first(chosen[0])
    return error


def _json_path(doc: Any, keys: Iterable) -> str:
    """'$' and the keys to a value: [i] for a list index, ['a.b'] for a key whose text has path
    syntax (a dot, a bracket or a quote), .key for any other key. jsonschema's json_path reads a
    YAML int key as an index and fails on a key like 1.5."""
    at = "$"
    for key in keys:
        quote = any(c in str(key) for c in ".[]'\"")
        at += f"[{key}]" if isinstance(doc, list) else f"[{key!r}]" if quote else f".{key}"
        doc = doc[key]
    return at


def read_text(path: Path, within: Path | None = None) -> str:
    """A data file's text, decoded as UTF-8 whatever the locale. With `within`, the checkout
    chose the file, so it is read like a linted file: a regular file inside `within`, up to
    1 MiB. Without, the user named it (--config) or it ships with the tool."""
    try:
        if within is None:
            data = path.read_bytes()
        elif not files.inside(os.path.abspath(path), os.path.abspath(within)):
            raise ConfigError(f"{path}: outside the lint root")
        else:
            data = files.read(path, within)
            if isinstance(data, str):
                raise ConfigError(f"{path}: {data}")
        return data.decode("utf-8")
    except OSError as exc:
        raise ConfigError(f"{path}: {exc.strerror or exc}") from exc
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{path}: not UTF-8 (byte {exc.start})") from exc


def parse_yaml(text: str, where: object) -> Any:
    """yaml.safe_load, but a value PyYAML cannot build (2024-02-31) or too deep a nesting is a
    YAML error at its line, as in frontmatter."""
    try:
        return yaml.load(text, Loader=PARSERS["pyyaml"])
    except yaml.YAMLError as exc:
        # The error's own message names each mark's line and column; PyYAML counts them with
        # U+2028, U+2029 and NEL as line breaks too, so count them again from the index.
        for mark in (getattr(exc, "context_mark", None), getattr(exc, "problem_mark", None)):
            if mark is not None:
                line, column = position(text, mark.index)
                mark.line, mark.column = line - 1, column - 1
        raise ConfigError(f"{where}: {exc}") from exc


def read_yaml(path: Path, within: Path | None = None) -> Any:
    return parse_yaml(read_text(path, within), path)


# Keywords that raise a validation error of their own; the others only apply subschemas,
# whose own keywords raise the error. A keyword that applies a subschema raises one itself
# when that subschema is `false`, which _subschemas rejects.
_ASSERTIONS = frozenset({
    "type", "enum", "const", "multipleOf", "maximum", "exclusiveMaximum", "minimum",
    "exclusiveMinimum", "maxLength", "minLength", "pattern", "format", "maxItems", "minItems",
    "uniqueItems", "contains", "maxContains", "minContains", "maxProperties", "minProperties",
    "required", "dependentRequired", "not", "anyOf", "oneOf", "unevaluatedItems",
    "unevaluatedProperties"})


# Subschemas whose errors never reach the result: their keyword reports one error itself.
_SILENT = frozenset({"not", "if", "anyOf", "oneOf", "contains", "unevaluatedItems",
                     "unevaluatedProperties"})
# Keywords whose value is one subschema, a list of them, or a map of names to them.
_ONE = frozenset({"not", "if", "then", "else", "items", "contains", "additionalProperties",
                  "propertyNames", "unevaluatedItems", "unevaluatedProperties"})
_LIST = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})
_MAP = frozenset({"properties", "patternProperties", "dependentSchemas"})


def _subschemas(schema: dict, where: str, surfacing: bool = False) -> Iterator[dict]:
    """Every schema object a validation can reach, and those under `$defs` and
    `contentSchema`; with `surfacing`, only those whose own errors reach the result. A `false`
    subschema is rejected: it cannot name a rule, and jsonschema reports it without its path."""

    def walk(node: Any, at: str) -> Iterator[dict]:
        if node is False:
            raise ConfigError(f"{at}: a 'false' subschema cannot name a rule; use {{\"not\": {{}}}}")
        if not isinstance(node, dict):
            return
        yield node
        for key, value in node.items():
            if surfacing and key in _SILENT:
                continue
            if key in _MAP or (key == "$defs" and not surfacing):
                for name, sub in value.items():
                    yield from walk(sub, f"{at}/{key}/{name}")
            elif key in _LIST:
                for i, sub in enumerate(value):
                    yield from walk(sub, f"{at}/{key}/{i}")
            elif key in _ONE or (key == "contentSchema" and not surfacing):
                yield from walk(value, f"{at}/{key}")

    yield from walk(schema, where)


_DIALECT = "https://json-schema.org/draft/2020-12/schema"


def check_schema(schema: dict, where: str) -> None:
    try:
        json.dumps(schema)  # YAML can build what JSON cannot: a schema that contains itself
    except (TypeError, ValueError, RecursionError) as exc:
        raise ConfigError(f"{where}: the schema is not JSON data, contains itself or nests "
                          "too deeply") from exc
    try:
        Draft202012Validator.check_schema(schema, format_checker=_FORMATS)
    except SchemaError as exc:
        raise ConfigError(f"{where}: invalid JSON Schema: {exc.message}") from exc
    subs = list(_subschemas(schema, where))
    # A reference could reach a value that is not a schema, or loop, only at lint time; and
    # a lint run must not fetch a file or a URL.
    if any("$ref" in sub or "$dynamicRef" in sub for sub in subs):
        raise ConfigError(f"{where}: $ref and $dynamicRef are not supported")
    # Another dialect brings keywords the walk above does not visit.
    if any(sub.get("$schema", _DIALECT) not in (_DIALECT, _DIALECT + "#") for sub in subs):
        raise ConfigError(f"{where}: only JSON Schema draft 2020-12 is supported")
    # YAML reads .inf and .nan, numbers JSON does not have, and engine's multipleOf takes none.
    for multiple in (sub.get("multipleOf") for sub in subs):
        if isinstance(multiple, float) and not math.isfinite(multiple):
            raise ConfigError(f"{where}: multipleOf: {multiple!r} is not a finite number")
    # YAML reads a name such as 1 as an int, which jsonschema's meta-schema lets through and
    # `re` cannot use as a pattern.
    for name in (n for sub in subs for n in sub.get("patternProperties", {})):
        if not isinstance(name, str):
            raise ConfigError(f"{where}: patternProperties: {name!r} is not a string; quote it")
    # jsonschema leaves a null name out of an error's schema path, so engine could not tell
    # the keywords of that path from the names.
    for key in ("properties", "dependentSchemas"):
        if any(None in sub.get(key, {}) for sub in subs):
            raise ConfigError(f"{where}: {key}: a null name is not supported; quote it")


def _one_class(schema: Any) -> Any:
    """A copy of `schema`, or `true` as is, without the `$schema` of a subschema below the root,
    which makes jsonschema validate that subschema, and those below it, by its own class, without
    the multipleOf of formats.SchemaValidator. check_schema accepts only this dialect, so the name
    changes nothing else. Only subschemas are copied, each once however many YAML aliases name
    it: a value such as a const stays as written, even when an alias shares it with a subschema."""
    copies: dict[int, dict] = {}

    def applied(key: str, value: Any) -> Any:
        if key in _MAP:
            return {name: subschema(sub) for name, sub in value.items()}
        if key in _LIST:
            return [subschema(sub) for sub in value]
        return subschema(value) if key in _ONE else value

    def subschema(node: Any) -> Any:
        if not isinstance(node, dict):
            return node
        if id(node) not in copies:
            copies[id(node)] = {key: applied(key, value) for key, value in node.items()
                                if key != "$schema"}
        return copies[id(node)]

    if not isinstance(schema, dict):
        return schema
    return {key: applied(key, value) for key, value in schema.items()}


def check_x_rules(schema: dict, where: str) -> None:
    """Every keyword that can fail names its rule, so a schema error always maps to a rule."""
    for sub in _subschemas(schema, where, surfacing=True):
        ref = sub.get("x-rule")
        keywords = sorted(_ASSERTIONS & sub.keys())
        missing = [k for k in keywords if ref is None or (isinstance(ref, dict) and k not in ref)]
        if missing:
            raise ConfigError(f"{where}: no x-rule names the rule for {missing} in {sub}")


NOT_CITED = "does not start with an http(s) URL or a relative path"
NOT_A_FILE = "does not cite a regular file"


def check_sources(rules: list[dict], base: Path, within: Path | None, where: str) -> None:
    """Each rule's source starts with what it cites: an http(s) URL with a host, or a relative
    URL reference to a regular file, from `base`, such as docs/Team%20Guide.md#L3. Any text may
    follow. With `within`, the checkout chose the rules: the file must be inside `within`, which
    is decided from the text before any name is looked up, and no name below `within` on the way
    to it may be a link. A source is checked once, however many rules share it. The error does
    not quote the source: it may hold a token pasted by mistake."""
    checked = set()
    for raw in rules:
        source = raw["source"]
        if source not in checked:
            why = _cited(source, base, within)
            if why is not None:
                raise ConfigError(f"{where}: rule {raw['id']}: source {why}")
            checked.add(source)


def _cited(source: str, base: Path, within: Path | None) -> str | None:
    """Why `source` cites nothing, or None; as for check_sources."""
    cited = (source.split(maxsplit=1) or [""])[0]
    end = len(source) - len(source.lstrip()) + len(cited)
    # urlsplit drops leading C0 control characters, as the WHATWG URL standard does, and
    # str.split takes some, such as U+001F, for spaces. Up to the character after what the
    # source cites, only tab, LF or CR may be one, so that the text checked is the text a
    # reader sees.
    if any(c < " " and c not in "\t\n\r" for c in source[:end + 1]):
        return NOT_CITED
    try:
        url = urlsplit(cited)
    except ValueError:  # such as an unclosed IPv6 bracket
        return NOT_CITED
    if url.scheme or url.netloc:
        return None if url.scheme in ("http", "https") and url.hostname else NOT_CITED
    path = unquote(url.path)
    # Only '/' separates names: a backslash, a drive or a root could name another drive or a
    # network share, whose lookup is a network request on Windows.
    if not path or path.startswith("/") or any(c in path for c in "\\:\0"):
        return NOT_CITED
    if path.rsplit("/", 1)[-1] in (".", "..", ""):
        return NOT_A_FILE
    if within is None:
        return None if os.path.isfile(os.path.join(base, path)) else NOT_A_FILE
    top = os.path.realpath(within)
    target = os.path.normpath(os.path.join(os.path.realpath(base), path))
    if not files.inside(target, top):
        return "cites a path outside the lint root"
    here, mode = top, 0
    for name in target[len(top):].split(os.sep):
        if name:
            here = os.path.join(here, name)
            try:
                st = os.lstat(here)
            except (OSError, ValueError):  # ValueError: a name the OS cannot encode
                return NOT_A_FILE
            if files.is_link(st):
                return "goes through a link"
            mode = st.st_mode
    return None if stat.S_ISREG(mode) else NOT_A_FILE


def _rule(raw: dict, host: str, where: str) -> Rule:
    """The rule, which builds the validator of a `schema` check: one per rule, however many
    kinds it checks and however many runs use the config. `where` names the rule in a config
    error."""
    check = raw.get("check")
    if check and check["type"] == "schema":
        check_schema(check["schema"], f"{where}rule {raw['id']}")
        check = {**check, "schema": _one_class(check["schema"])}
    return Rule(raw["id"], host, Severity(raw["severity"]), raw["source"], raw["message"], check)


def schema_rule_ids(node: object) -> set[str]:
    """Every rule id named by an x-rule annotation anywhere in a JSON Schema."""
    found: set[str] = set()
    if isinstance(node, dict):
        ref = node.get("x-rule")
        if isinstance(ref, str):
            found.add(ref)
        elif isinstance(ref, dict):
            found.update(ref.values())
        for value in node.values():
            found |= schema_rule_ids(value)
    elif isinstance(node, list):
        for value in node:
            found |= schema_rule_ids(value)
    return found


def _same_kinds(seen: dict[str, frozenset[str]], rule_id: str, kinds: frozenset[str],
                where: str) -> None:
    """Two rules with one id must check the same kinds: a file of two kinds runs the rules of
    both, and two such rules give findings of one fingerprint, so the rule of a kind the file
    gained could take the number of a finding it had (#32)."""
    if seen.setdefault(rule_id, kinds) != kinds:
        raise ConfigError(f"{where}rule {rule_id}: another rule with this id checks other kinds "
                          f"({sorted(seen[rule_id])}, not {sorted(kinds)}); give it its own id")


def load_profile(directory: Path, within: Path | None = None) -> HostProfile:
    """The host profile in `directory`; `within` as for read_text."""
    raw = read_yaml(directory / "profile.yaml", within)
    validate(raw, "profile", str(directory / "profile.yaml"))
    host = raw["host"]
    if host != directory.name:
        raise ConfigError(f"{directory}: host '{host}' must equal the directory name")
    prefix = "spec." if host == "spec" else f"host.{host}."
    kinds = {}
    ids: dict[str, frozenset[str]] = {}
    check_sources([r for spec in raw["kinds"].values() for r in spec["rules"]], directory, within,
                  str(directory))
    for name, spec in raw["kinds"].items():
        rules = tuple(_rule(r, host, f"{directory}: ") for r in spec["rules"])
        stray = [r.id for r in rules if not r.id.startswith(prefix)]
        if stray:
            raise ConfigError(f"{directory}: rule ids must start with '{prefix}': {stray}")
        for rule in rules:
            _same_kinds(ids, rule.id, frozenset({spec.get("kind", name)}), f"{directory}: ")
        schema = None
        if "schema" in spec:
            schema_path = directory / spec["schema"]
            try:
                schema = json.loads(read_text(schema_path, within))
            except (json.JSONDecodeError, RecursionError) as exc:
                raise ConfigError(f"{schema_path}: {exc}") from exc
            check_schema(schema, str(schema_path))
            check_x_rules(schema, str(schema_path))
            schema = _one_class(schema)
        # Each schema-raised rule must be named by the schema and vice versa, so no schema
        # error lacks an id, severity and source, and no declared rule is dead.
        named = schema_rule_ids(schema) if schema else set()
        declared = {r.id for r in rules if r.check is None}
        if named != declared:
            raise ConfigError(f"{directory}/{name}: x-rule ids {sorted(named)} != rules "
                              f"without a check {sorted(declared)}")
        kinds[name] = KindProfile(spec.get("kind", name), schema, rules,
                                  tuple(spec.get("skip-in-plugin", ())),
                                  _kind_globs(spec["paths"], ()) if "paths" in spec else None,
                                  spec.get("yaml"))
    return HostProfile(host, kinds, raw.get("yaml", "pyyaml"))


def _host_folders(extra: Path, within: Path | None) -> list[Path]:
    """The folders in the `host-dirs` entry `extra`. A checkout's entry, with `within`, and
    each name in it are resolved name by name from the lint root, as read_text reads a file,
    and the entry's real path is listed, so no name outside the root is looked up: on Windows
    a link to a network path would make that lookup a network request. A name in it that
    leaves the root counts as a folder, so reading its profile refuses it."""
    try:
        top = os.fspath(extra) if within is None else files.resolve_inside(extra, within)
        is_dir = top is not None and stat.S_ISDIR(os.stat(top).st_mode)
    except ValueError as exc:  # a NUL, or a path too long for Windows
        raise ConfigError(f"host-dirs: {extra!r}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"host-dirs: {extra} is not a directory") from exc
    if top is None:
        raise ConfigError(f"host-dirs: {extra} is outside the lint root")
    if not is_dir:
        raise ConfigError(f"host-dirs: {extra} is not a directory")
    folders = []
    try:
        # Paths, not names, sort the listing, as before: Windows sorts Paths without case.
        for path in sorted(extra / name for name in os.listdir(top)):
            if within is None:
                is_dir = path.is_dir()  # the user named the config: followed as before
            else:
                try:
                    child = files.resolve_inside(path, within)
                    is_dir = child is None or stat.S_ISDIR(os.stat(child).st_mode)
                except ValueError:
                    is_dir = False
                except OSError as exc:
                    if not _ignored(exc):
                        raise
                    is_dir = False  # as Path.is_dir: a dangling link is no folder
            if is_dir:
                folders.append(path)
    except OSError as exc:
        raise ConfigError(f"host-dirs: {extra}: {exc.strerror or exc}") from exc
    return folders


def _ignored(exc: OSError) -> bool:
    """Whether Path.is_dir of Python 3.10 to 3.13 takes `exc` for 'not a folder' rather than
    raising it: a missing or looping target, or on Windows a name it cannot resolve. Python
    3.14 takes every OSError so."""
    return exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP) \
        or getattr(exc, "winerror", None) in (21, 123, 1921)


def load_profiles(extra_dirs: list[Path], within: Path | None = None) -> dict[str, HostProfile]:
    """The shipped profiles and those in `extra_dirs`, read as read_text reads with `within`."""
    dirs = [(p, None) for p in sorted((DATA / "hosts").iterdir()) if p.is_dir()]
    for extra in extra_dirs:
        dirs += [(p, within) for p in _host_folders(extra, within)]
    profiles: dict[str, HostProfile] = {}
    for directory, data_root in dirs:
        profile = load_profile(directory, data_root)
        if profile.host in profiles:
            raise ConfigError(f"{directory}: host '{profile.host}' is defined twice")
        profiles[profile.host] = profile
    return profiles


def load_pack(name: str) -> list[dict]:
    """The rules of the shipped rule pack `name`, in the repository rule format. Each id starts
    with '<name>.', so a pack rule never shares an id with a repository rule ('repo.')."""
    known = sorted(p.stem for p in PACKS.glob("*.yaml"))
    if name not in known:
        raise ConfigError(f"rule-packs: unknown pack '{name}' (known: {known})")
    path = PACKS / f"{name}.yaml"
    raw = read_yaml(path)
    validate(raw, "pack", str(path))
    stray = [r["id"] for r in raw["rules"] if not r["id"].startswith(f"{name}.")]
    if stray:
        raise ConfigError(f"{path}: rule ids must start with '{name}.': {stray}")
    check_sources(raw["rules"], PACKS, None, str(path))
    return raw["rules"]


def _kind_globs(value: list | dict, everywhere: tuple[str, ...]) -> KindGlobs:
    """A `kinds` entry: a list of globs, or {globs, exclude}, that also excludes the config's
    top-level `exclude` (`everywhere`). An item {skill-folder: files} of the globs stands for
    the files in or below a folder of the lint root that holds a SKILL.md, and an item
    {<host>-plugin: <role>} (PLUGIN_ITEMS) for the files a plugin of that host gives the role:
    `manifest`, the manifest the host reads for a plugin; `agents`, the files a Claude Code
    plugin loads as subagents; `mcp-servers`, the files a manifest, or a Copilot CLI
    marketplace entry, names in `mcpServers`; `marketplace`, the marketplace file Copilot CLI
    reads in a folder."""
    globs = value if isinstance(value, list) else value["globs"]
    exclude = () if isinstance(value, list) else tuple(value.get("exclude", ()))
    plugin_files = frozenset((PLUGIN_ITEMS[item], role) for g in globs if isinstance(g, dict)
                             for item, role in g.items() if item in PLUGIN_ITEMS)
    return KindGlobs(tuple(g for g in globs if isinstance(g, str)), exclude + everywhere,
                     {"skill-folder": "files"} in globs, plugin_files)


def _from_root(globs: list[str], where: str) -> tuple[str, ...]:
    """Globs matched against paths from the lint root and above it, which a rooted glob or a
    '..' name never matches: such a glob is a config error."""
    for glob in globs:
        if re.match(r"[/\\]|[A-Za-z]:", glob):
            raise ConfigError(f"{where}: {glob!r} is absolute or names a drive")
        if ".." in re.split(r"[/\\]", glob):
            raise ConfigError(f"{where}: {glob!r} has a '..' name")
    return tuple(globs)


def _host_roots(raw: dict, where: Path) -> dict[str, tuple[str, ...]]:
    return {host: _from_root(globs, f"{where}: host-roots: {host}")
            for host, globs in raw.get("host-roots", {}).items()}


def _user_dirs(raw: dict, where: Path) -> dict[str, tuple[str, ...]]:
    """`user-dirs`: each user location -> its folders, globs from the lint root that end at a
    folder. '.' is the root itself; a '.' or empty name elsewhere would never match a path."""
    out = {}
    for location, folders in raw.get("user-dirs", {}).items():
        at = f"{where}: user-dirs: {location}"
        out[location] = _from_root(folders, at)
        for folder in out[location]:
            names = re.split(r"[/\\]", folder)
            if folder != "." and "." in names:
                raise ConfigError(f"{at}: {folder!r} has a '.' name")
            if "" in names:
                raise ConfigError(f"{at}: {folder!r} has an empty name")
    return out


def _built_in_ids() -> frozenset[str]:
    """The ids of the findings that skillchecker raises in code, not from a rule in a file."""
    from . import baseline, engine  # baseline imports this module
    return frozenset(v.id for m in (baseline, engine) for v in vars(m).values()
                     if isinstance(v, Rule))


def _baseline(value: str, path: Path, within: Path | None) -> Path:
    """The baseline the config at `path` names. A checkout's config, in `within`, must name a
    file inside it, decided from the name before any file is read or written: on Windows a
    path string inside the root can still open a file outside it."""
    if within is not None and not files.stays_inside(os.path.realpath(within), value):
        raise ConfigError(f"{path}: baseline: outside the lint root")
    return path.parent / value


def load_config(root: Path, path: Path | None = None) -> RepoConfig:
    """Read <root>/.skillchecker.yaml, or `path` for every root; a missing default file means
    the defaults. The config's paths are relative to its own directory."""
    within = root if path is None else None
    if path is None:
        path = root / CONFIG_NAME
        raw: Any = read_yaml(path, within) if os.path.lexists(path) else {"version": 1}
    else:
        raw = read_yaml(path)
    validate(raw, "config", str(path))
    kinds = raw["kinds"] if "kinds" in raw else read_yaml(DATA / "kinds.yaml")
    exclude = _from_root(raw.get("exclude", []), f"{path}: exclude")
    rules: dict[str, list[Rule]] = {kind: [] for kind in kinds}
    packs = [item for name in raw.get("rule-packs", ()) for item in load_pack(name)]
    # A config the user names is read as named, but one inside the root is still the checkout's.
    in_root = within or (root if files.inside(os.path.realpath(path), os.path.realpath(root))
                         else None)
    check_sources(raw.get("rules", []), path.parent, in_root, str(path))
    # One id has one SARIF rule descriptor, so a rule must not share a built-in finding's id.
    reserved = _built_in_ids() if raw.get("rules") or packs else frozenset()
    ids: dict[str, frozenset[str]] = {}
    for item in raw.get("rules", []) + packs:
        rule = _rule(item, "repo", "")
        if rule.id in reserved:
            raise ConfigError(f"{path}: rule {rule.id}: the id of a built-in rule; built-in ids: "
                              f"{sorted(reserved)}")
        _same_kinds(ids, rule.id, frozenset(item["kinds"]), f"{path}: ")
        for kind in item["kinds"]:
            if kind not in rules:
                raise ConfigError(f"rule {rule.id}: unknown kind '{kind}' (known: {list(kinds)})")
            rules[kind].append(rule)
    return RepoConfig(
        hosts=tuple(raw.get("hosts", ())),
        host_dirs=tuple(path.parent / d for d in raw.get("host-dirs", ())),
        kinds={k: _kind_globs(v, exclude) for k, v in kinds.items()},
        allowed_keys={k: frozenset(v) for k, v in raw.get("allowed-keys", {}).items()},
        host_roots=_host_roots(raw, path),
        user_dirs=_user_dirs(raw, path),
        rules={k: tuple(v) for k, v in rules.items()},
        baseline=_baseline(raw["baseline"], path, within) if "baseline" in raw else None,
        data_root=within,
        packs=tuple(raw.get("rule-packs", ())),
    )
