"""Load and validate the data: host profiles shipped with the tool and the repository config."""
import json
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError

from .model import HostProfile, KindProfile, RepoConfig, Rule, Severity

DATA = Path(__file__).parent / "data"
CONFIG_NAME = ".skillchecker.yaml"
_META = json.loads((DATA / "meta.schema.json").read_text())


class ConfigError(ValueError):
    """A data file (profile, config, baseline) is unreadable or malformed."""


def validate(doc: Any, definition: str, where: str) -> None:
    validator = Draft202012Validator({**_META, "$ref": f"#/$defs/{definition}"},
                                     format_checker=FormatChecker())
    error = next(iter(sorted(validator.iter_errors(doc), key=lambda e: list(e.path))), None)
    if error is not None:
        raise ConfigError(f"{where}: {error.json_path}: {error.message}")


def read_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc


def check_schema(schema: dict, where: str) -> None:
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ConfigError(f"{where}: invalid JSON Schema: {exc.message}") from exc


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
            try:
                schema = json.loads((directory / spec["schema"]).read_text())
            except (OSError, json.JSONDecodeError) as exc:
                raise ConfigError(f"{directory / spec['schema']}: {exc}") from exc
            check_schema(schema, str(directory / spec["schema"]))
        # Each schema-raised rule must be named by the schema and vice versa, so no schema
        # error lacks an id, severity and source, and no declared rule is dead.
        named = schema_rule_ids(schema) if schema else set()
        declared = {r.id for r in rules if r.check is None}
        if named != declared:
            raise ConfigError(f"{directory}/{kind}: x-rule ids {sorted(named)} != rules "
                              f"without a check {sorted(declared)}")
        kinds[kind] = KindProfile(schema, rules)
    return HostProfile(host, kinds)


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
    kinds = raw.get("kinds") or read_yaml(DATA / "kinds.yaml")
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
