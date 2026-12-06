"""Load and validate the data: host profiles shipped with the tool and the repository config."""
import json
from pathlib import Path
from collections.abc import Iterator
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError

from .frontmatter import PARSERS
from .model import HostProfile, KindProfile, RepoConfig, Rule, Severity

DATA = Path(__file__).parent / "data"
CONFIG_NAME = ".skillchecker.yaml"
_META = json.loads((DATA / "meta.schema.json").read_text(encoding="utf-8"))


class ConfigError(ValueError):
    """A data file (profile, config, baseline) is unreadable or malformed."""


def validate(doc: Any, definition: str, where: str) -> None:
    validator = Draft202012Validator({**_META, "$ref": f"#/$defs/{definition}"},
                                     format_checker=FormatChecker())
    try:
        # By path as text: a YAML mapping may mix int and str keys, which do not compare.
        error = min(validator.iter_errors(doc), key=lambda e: [str(p) for p in e.path], default=None)
    except RecursionError as exc:  # aliases can nest a value past Python's recursion limit
        raise ConfigError(f"{where}: nested too deeply") from exc
    if error is not None:
        raise ConfigError(f"{where}: {error.json_path}: {error.message}")


def read_text(path: Path) -> str:
    """A data file's text, decoded as UTF-8 whatever the locale."""
    try:
        return path.read_bytes().decode("utf-8")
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
        raise ConfigError(f"{where}: {exc}") from exc


def read_yaml(path: Path) -> Any:
    return parse_yaml(read_text(path), path)


# Keywords that raise a validation error of their own; the others only apply subschemas,
# whose own keywords raise the error. A keyword that applies a subschema raises one itself
# when that subschema is `false`, which _subschemas rejects.
_ASSERTIONS = frozenset({
    "type", "enum", "const", "multipleOf", "maximum", "exclusiveMaximum", "minimum",
    "exclusiveMinimum", "maxLength", "minLength", "pattern", "format", "maxItems", "minItems",
    "uniqueItems", "contains", "maxContains", "minContains", "maxProperties", "minProperties",
    "required", "dependentRequired", "not", "anyOf", "oneOf"})


# Subschemas whose errors never reach the result: their keyword reports one error itself.
_SILENT = frozenset({"not", "if", "anyOf", "oneOf", "contains"})


def _subschemas(node: Any, where: str, surfacing: bool = False) -> Iterator[dict]:
    """Every schema object in a JSON Schema; with `surfacing`, only those whose own errors
    reach the result. A `false` subschema is rejected: it cannot name a rule."""
    if node is False:
        raise ConfigError(f"{where}: a 'false' subschema cannot name a rule; use {{\"not\": {{}}}}")
    if not isinstance(node, dict):
        return
    yield node
    for key, value in node.items():
        if surfacing and key in _SILENT:
            continue
        if key in ("properties", "patternProperties", "$defs", "dependentSchemas"):
            for name, sub in value.items():
                yield from _subschemas(sub, f"{where}/{key}/{name}", surfacing)
        elif key in ("allOf", "anyOf", "oneOf", "prefixItems"):
            for i, sub in enumerate(value):
                yield from _subschemas(sub, f"{where}/{key}/{i}", surfacing)
        elif key in ("not", "if", "then", "else", "items", "contains", "additionalProperties",
                     "propertyNames", "unevaluatedItems", "unevaluatedProperties"):
            yield from _subschemas(value, f"{where}/{key}", surfacing)


def check_schema(schema: dict, where: str) -> None:
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ConfigError(f"{where}: invalid JSON Schema: {exc.message}") from exc
    for sub in _subschemas(schema, where):
        for key in ("$ref", "$dynamicRef"):
            # Only references inside the schema itself: no file or network reads at lint time.
            if key in sub and not str(sub[key]).startswith("#"):
                raise ConfigError(f"{where}: {key} '{sub[key]}' must point inside the schema (#...)")


def check_x_rules(schema: dict, where: str) -> None:
    """Every keyword that can fail names its rule, so a schema error always maps to a rule."""
    for sub in _subschemas(schema, where, surfacing=True):
        ref = sub.get("x-rule")
        keywords = sorted(_ASSERTIONS & sub.keys())
        missing = [k for k in keywords if ref is None or (isinstance(ref, dict) and k not in ref)]
        if missing:
            raise ConfigError(f"{where}: no x-rule names the rule for {missing} in {sub}")


def _rule(raw: dict, host: str) -> Rule:
    return Rule(raw["id"], host, Severity(raw["severity"]), raw["source"], raw["message"],
                raw.get("check"))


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


def load_profile(directory: Path) -> HostProfile:
    raw = read_yaml(directory / "profile.yaml")
    validate(raw, "profile", str(directory / "profile.yaml"))
    host = raw["host"]
    if host != directory.name:
        raise ConfigError(f"{directory}: host '{host}' must equal the directory name")
    prefix = "spec." if host == "spec" else f"host.{host}."
    kinds = {}
    for kind, spec in raw["kinds"].items():
        rules = tuple(_rule(r, host) for r in spec["rules"])
        stray = [r.id for r in rules if not r.id.startswith(prefix)]
        if stray:
            raise ConfigError(f"{directory}: rule ids must start with '{prefix}': {stray}")
        schema = None
        if "schema" in spec:
            schema_path = directory / spec["schema"]
            try:
                schema = json.loads(read_text(schema_path))
            except (json.JSONDecodeError, RecursionError) as exc:
                raise ConfigError(f"{schema_path}: {exc}") from exc
            check_schema(schema, str(schema_path))
            check_x_rules(schema, str(schema_path))
        # Each schema-raised rule must be named by the schema and vice versa, so no schema
        # error lacks an id, severity and source, and no declared rule is dead.
        named = schema_rule_ids(schema) if schema else set()
        declared = {r.id for r in rules if r.check is None}
        if named != declared:
            raise ConfigError(f"{directory}/{kind}: x-rule ids {sorted(named)} != rules "
                              f"without a check {sorted(declared)}")
        kinds[kind] = KindProfile(schema, rules)
    return HostProfile(host, kinds, raw.get("yaml", "pyyaml"))


def load_profiles(extra_dirs: list[Path]) -> dict[str, HostProfile]:
    dirs = sorted(p for p in (DATA / "hosts").iterdir() if p.is_dir())
    for extra in extra_dirs:
        if not extra.is_dir():
            raise ConfigError(f"host-dirs: {extra} is not a directory")
        dirs += sorted(p for p in extra.iterdir() if p.is_dir())
    profiles: dict[str, HostProfile] = {}
    for directory in dirs:
        profile = load_profile(directory)
        if profile.host in profiles:
            raise ConfigError(f"{directory}: host '{profile.host}' is defined twice")
        profiles[profile.host] = profile
    return profiles


def load_config(root: Path, path: Path | None = None) -> RepoConfig:
    """Read <root>/.skillchecker.yaml (or `path`); a missing default file means defaults."""
    if path is None and not (root / CONFIG_NAME).exists():
        raw: Any = {"version": 1}
    else:
        path = path or root / CONFIG_NAME
        raw = read_yaml(path)
    validate(raw, "config", str(path or root / CONFIG_NAME))
    kinds = raw["kinds"] if "kinds" in raw else read_yaml(DATA / "kinds.yaml")
    rules: dict[str, list[Rule]] = {kind: [] for kind in kinds}
    for item in raw.get("rules", []):
        rule = _rule(item, "repo")
        if rule.check["type"] == "schema":
            check_schema(rule.check["schema"], f"rule {rule.id}")
        for kind in item["kinds"]:
            if kind not in rules:
                raise ConfigError(f"rule {rule.id}: unknown kind '{kind}' (known: {list(kinds)})")
            rules[kind].append(rule)
    return RepoConfig(
        hosts=tuple(raw.get("hosts", ())),
        host_dirs=tuple(raw.get("host-dirs", ())),
        kinds={k: tuple(v) for k, v in kinds.items()},
        allowed_keys={k: frozenset(v) for k, v in raw.get("allowed-keys", {}).items()},
        rules={k: tuple(v) for k, v in rules.items()},
        baseline=raw.get("baseline"),
    )
