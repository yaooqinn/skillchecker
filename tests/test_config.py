"""Loading the repository config, the baseline and host profiles: bad input exits 2."""
import json
import os
import subprocess
import sys

import pytest

from helpers import skill
from skillchecker.cli import main, run
from skillchecker.config import ConfigError

ACME = """host: acme
title: Acme agent
kinds:
  skill:
    schema: skill.schema.json
    rules:
      - id: host.acme.name-type
        severity: error
        message: name must be a string
        source: https://example.test
"""


def _acme(tree, schema: str, *files):
    return tree({"hosts/acme/profile.yaml": ACME, "hosts/acme/skill.schema.json": schema,
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}, **dict(files)})


def test_a_config_that_is_not_utf8_exits_2(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": skill("a")})
    (root / ".skillchecker.yaml").write_bytes(b"version: 1\nhosts: [spec]  # caf\xe9\n")
    assert main(["lint", str(root)]) == 2
    assert "not UTF-8" in capsys.readouterr().err


def test_a_baseline_that_is_not_utf8_exits_2(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": skill("a"),
                 ".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"}})
    (root / "baseline.yaml").write_bytes(b"entries: []  # caf\xe9\n")
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    assert "not UTF-8" in capsys.readouterr().err


def test_utf8_data_files_do_not_depend_on_the_locale(tree):
    rules = [{"id": "repo.x", "kinds": ["skill"], "severity": "error", "message": "caf\u00e9",
              "source": "https://example.test", "check": {"type": "max-lines", "max": 1}}]
    root = tree({".agents/skills/a/SKILL.md": skill("a"),
                 ".skillchecker.yaml": {"version": 1, "rules": rules}})
    (root / ".skillchecker.yaml").write_text(
        (root / ".skillchecker.yaml").read_text(encoding="utf-8").replace("caf\\xE9", "caf\u00e9"),
        encoding="utf-8")
    env = {**os.environ, "LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0",
           "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.run([sys.executable, "-m", "skillchecker", "lint", str(root), "--hosts", "spec"],
                          env=env, capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 1, proc.stderr
    assert "repo.x [repo] caf\u00e9" in proc.stdout


def test_an_x_rule_map_must_name_every_keyword_of_its_schema(tree):
    schema = ('{"properties": {"name": {"type": "string", "maxLength": 3, '
              '"x-rule": {"type": "host.acme.name-type"}}}}')
    root = _acme(tree, schema)
    with pytest.raises(ConfigError, match="maxLength"):
        run(root, ["acme"])


def test_an_unknown_extension_contribution_point_is_a_config_error(tree):
    profile = ACME + """      - id: host.acme.not-in-root
        severity: warning
        message: not loaded
        source: test
        check: {type: in-root, roots: [".acme/skills/*/SKILL.md"], extension-contributes: chatSkill}
"""
    root = _acme(tree, '{"properties": {"name": {"type": "string", "x-rule": "host.acme.name-type"}}}')
    (root / "hosts/acme/profile.yaml").write_text(profile, encoding="utf-8")
    with pytest.raises(ConfigError, match="extension-contributes: 'chatSkill' is not one of"):
        run(root, ["acme"])


def test_a_schema_keyword_without_an_x_rule_is_a_config_error(tree):
    root = _acme(tree, '{"required": ["name"], "properties": {"name": {"type": "string", '
                       '"x-rule": "host.acme.name-type"}}}')
    with pytest.raises(ConfigError, match="required"):
        run(root, ["acme"])


@pytest.mark.parametrize("ref", ["#/$defs/name", "#", "#/title", "#/x-lib", "other.json",
                                 "https://example.invalid/s.json"])
@pytest.mark.parametrize("keyword", ["$ref", "$dynamicRef"])
def test_a_schema_reference_is_a_config_error(tree, ref, keyword):
    # A reference could reach a value that is not a schema, or loop, only at lint time.
    schema = {"title": "t", "x-lib": {"type": "string"},
              "$defs": {"name": {"type": "string", "x-rule": "host.acme.name-type"}},
              "properties": {"name": {keyword: ref}}}
    with pytest.raises(ConfigError, match=r"\$ref and \$dynamicRef are not supported"):
        run(_acme(tree, json.dumps(schema), (".agents/skills/a/SKILL.md", skill("a"))), ["acme"])
    rules = [{"id": "repo.x", "kinds": ["skill"], "severity": "error", "message": "m",
              "source": "https://example.test", "check": {"type": "schema", "schema": schema}}]
    root = tree({".skillchecker.yaml": {"version": 1, "rules": rules}})
    with pytest.raises(ConfigError, match=r"\$ref and \$dynamicRef are not supported"):
        run(root, ["spec"])


def test_an_empty_kinds_map_is_a_config_error(tree):
    root = tree({".agents/skills/a/SKILL.md": skill("a", "platforms: linux"),
                 ".skillchecker.yaml": {"version": 1, "kinds": {}}})
    with pytest.raises(ConfigError, match="kinds"):
        run(root, ["spec"])


@pytest.mark.parametrize("check", [
    {"type": "sibling-absent", "file": "../override.md"},
    {"type": "sibling-absent", "file": "sub/override.md"},
    {"type": "sibling-absent", "file": ".."},
    {"type": "text-present", "unless-sibling": "../override.md"},
])
def test_a_sibling_must_be_a_file_name_not_a_path(tree, check):
    rule = {"id": "repo.sibling", "kinds": ["agents-md"], "severity": "warning",
            "message": "m", "source": "https://example.test", "check": check}
    root = tree({"AGENTS.md": "# A\n", ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    with pytest.raises(ConfigError, match=r"\$\.rules\[0\]"):
        run(root, ["spec"])


@pytest.mark.parametrize("check, error", [
    ({"type": "max-lines", "max": 3, "redact": True},
     "$.rules[0].check: Additional properties are not allowed ('redact' was unexpected)"),
    ({"type": "text-absent", "pattern": "x", "redact": "true"},
     "$.rules[0].check.redact: 'true' is not of type 'boolean'"),
])
def test_a_config_error_in_a_check_names_the_bad_property(tree, check, error):
    rule = {"id": "repo.check", "kinds": ["skill"], "severity": "error", "message": "m",
            "source": "https://example.test", "check": check}
    root = tree({".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    with pytest.raises(ConfigError) as exc:
        run(root, ["spec"])
    assert str(exc.value).endswith(error)


def test_an_error_in_one_rule_does_not_hide_a_typo_in_an_earlier_rule(tree):
    rule = {"id": "repo.check", "kinds": ["skill"], "severity": "error", "message": "m",
            "source": "https://example.test", "check": {"type": "text-absent", "pattern": "x"}}
    bad = {**rule, "id": "repo.other", "check": {"type": "text-absent", "pattern": "x",
                                                 "redact": "true"}}
    root = tree({".skillchecker.yaml": {"version": 1, "rules": [{**rule, "typo": True}, bad]}})
    with pytest.raises(ConfigError) as exc:
        run(root, ["spec"])
    assert "$.rules[0]" in str(exc.value) and "typo" in str(exc.value)


def test_validation_does_not_keep_every_error_in_memory(tree):
    import tracemalloc
    from skillchecker.config import validate
    doc = {"version": 1, "allowed-keys": {"skill": [0] * 10000}}
    tracemalloc.start()
    with pytest.raises(ConfigError):
        validate(doc, "config", "c")
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 8 * 2**20, peak


@pytest.mark.parametrize("config", [
    "version: 1\nbaseline: 2024-02-31\n",  # a date PyYAML cannot build
    "version: 1\nallowed-keys: {1: 5, skill: 3}\n",  # errors under an int and a str key
    "version: 1\nallowed-keys: {1.5: 5}\n",  # an error under a key that is not a JSON key
    "version: 1\nallowed-keys: {2024-01-01: 5}\n",
    "version: 1\nhosts: " + "[" * 5000 + "]" * 5000 + "\n",
])
def test_a_malformed_config_exits_2_not_a_crash(tree, capsys, config):
    root = tree({".skillchecker.yaml": config})
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    assert "skillchecker: " in capsys.readouterr().err


@pytest.mark.parametrize("config, at", [
    ('version: 1\nallowed-keys: {"a.b": 5}\n', "$.allowed-keys['a.b']"),  # not a.b nested
    ('version: 1\nallowed-keys: {"team[0]": 5}\n', "$.allowed-keys['team[0]']"),  # not a list
    ("version: 1\nallowed-keys: {team: [5]}\n", "$.allowed-keys.team[0]"),
    ("version: 1\nallowed-keys: {\"a'b\": 5}\n", "$.allowed-keys[\"a'b\"]"),
    ("version: 1\nhosts: [spec, 5]\n", "$.hosts[1]"),
    ("version: 1\nallowed-keys: {1: 5}\n", "$.allowed-keys.1"),  # a key, not an index
])
def test_a_config_error_names_the_path_to_the_bad_value(tree, config, at):
    root = tree({".skillchecker.yaml": config})
    with pytest.raises(ConfigError) as exc:
        run(root, ["spec"])
    assert f": {at}: " in str(exc.value)


@pytest.mark.parametrize("schema", [
    # unevaluatedProperties raises its own error; its subschema's errors never surface.
    '{"unevaluatedProperties": {"type": "string", "x-rule": "host.acme.name-type"}}',
])
def test_every_error_a_schema_can_raise_names_a_rule(tree, schema):
    root = _acme(tree, schema, (".agents/skills/a/SKILL.md", "---\nname: 1\nx: 1\n---\n"))
    with pytest.raises(ConfigError, match="no x-rule"):
        run(root, ["acme"])


def test_a_subschema_used_only_inside_not_needs_no_x_rule(tree):
    schema = ('{"properties": {"name": '
              '{"not": {"type": "integer"}, "x-rule": "host.acme.name-type"}}}')
    root = _acme(tree, schema, (".agents/skills/a/SKILL.md", "---\nname: 1\n---\n"))
    assert [(f.id, f.line) for f in run(root, ["acme"])] == [("host.acme.name-type", 2)]


def test_a_host_rule_with_an_inline_schema_reference_is_a_config_error(tree):
    profile = ACME + """      - id: host.acme.inline
        severity: error
        message: m
        source: https://example.test
        check: {type: schema, schema: {properties: {name: {$ref: "#/missing"}}}}
"""
    root = tree({"hosts/acme/profile.yaml": profile,
                 "hosts/acme/skill.schema.json": '{"properties": {"name": {"type": "string", '
                                                 '"x-rule": "host.acme.name-type"}}}',
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]},
                 ".agents/skills/a/SKILL.md": skill("a")})
    with pytest.raises(ConfigError, match=r"\$ref and \$dynamicRef are not supported"):
        run(root, ["acme"])


def test_a_subschema_in_another_dialect_is_a_config_error(tree):
    # Another dialect has keywords, such as draft-07 "dependencies", that this check does not
    # walk, so a reference could hide there.
    schema = {"properties": {"name": {"$schema": "http://json-schema.org/draft-07/schema#",
                                      "dependencies": {"x": {"$ref": "#/missing"}}}}}
    rules = [{"id": "repo.x", "kinds": ["skill"], "severity": "error", "message": "m",
              "source": "https://example.test", "check": {"type": "schema", "schema": schema}}]
    root = tree({".skillchecker.yaml": {"version": 1, "rules": rules},
                 ".agents/skills/a/SKILL.md": skill("a")})
    with pytest.raises(ConfigError, match="draft 2020-12"):
        run(root, ["spec"])


def test_a_host_dir_that_is_not_a_valid_path_exits_2(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": skill("a")})
    (root / ".skillchecker.yaml").write_text('version: 1\nhost-dirs: ["a\\0b"]\n', encoding="utf-8")
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    assert "host-dirs" in capsys.readouterr().err


def test_a_host_checks_each_file_with_the_first_entry_of_its_kind_whose_paths_match(tree):
    profile = """host: acme
title: Acme agent
kinds:
  strict-skill:
    kind: skill
    paths: ["**/strict/**"]
    rules:
      - {id: host.acme.strict, severity: error, message: m, source: test, check: {type: max-lines, max: 1}}
  skill:
    rules:
      - {id: host.acme.loose, severity: error, message: m, source: test, check: {type: max-lines, max: 2}}
"""
    root = tree({"hosts/acme/profile.yaml": profile,
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]},
                 "strict/a/SKILL.md": skill("a"), "loose/b/SKILL.md": skill("b")})
    assert sorted((f.id, f.path) for f in run(root, ["acme"])) == [
        ("host.acme.loose", "loose/b/SKILL.md"), ("host.acme.strict", "strict/a/SKILL.md")]


def test_a_host_entry_with_an_empty_schema_still_reports_frontmatter_that_does_not_parse(tree):
    profile = "host: acme\ntitle: Acme agent\nkinds:\n  skill:\n    schema: skill.schema.json\n    rules: []\n"
    root = tree({"hosts/acme/profile.yaml": profile, "hosts/acme/skill.schema.json": "{}",
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]},
                 ".agents/skills/a/SKILL.md": "---\nname: [a\ndescription: x\n---\n# A\n"})
    assert [f.id for f in run(root, ["acme"])] == ["repo.frontmatter-unchecked"]


def test_a_host_entry_with_an_empty_name_checks_its_files(tree):
    profile = """host: acme
title: Acme agent
kinds:
  "":
    kind: skill
    rules:
      - {id: host.acme.short, severity: error, message: m, source: test, check: {type: max-lines, max: 1}}
"""
    root = tree({"hosts/acme/profile.yaml": profile,
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]},
                 ".agents/skills/a/SKILL.md": skill("a")})
    assert [f.id for f in run(root, ["acme"])] == ["host.acme.short"]


def _acme_inline(tree, check_schema_yaml: str, *files):
    profile = ACME + f"""      - id: host.acme.closed
        severity: error
        message: unexpected field
        source: https://example.test
        check: {{type: schema, schema: {check_schema_yaml}}}
"""
    return tree({"hosts/acme/profile.yaml": profile,
                 "hosts/acme/skill.schema.json": '{"properties": {"name": {"type": "string", '
                                                 '"x-rule": "host.acme.name-type"}}}',
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}, **dict(files)})


def test_an_inline_false_subschema_is_a_config_error_that_names_the_fix(tree):
    # jsonschema reports a `false` subschema without its path, and sorts extra keys of mixed
    # types; `{"not": {}}` has neither problem.
    closed = "{additionalProperties: false, properties: {name: {}, description: {}}}"
    root = _acme_inline(tree, closed, (".agents/skills/a/SKILL.md", skill("a")))
    with pytest.raises(ConfigError, match=r'use \{"not": \{\}\}'):
        run(root, ["acme"])


def test_an_inline_not_subschema_reports_each_extra_field(tree):
    closed = "{additionalProperties: {not: {}}, properties: {name: {}, description: {}}}"
    root = _acme_inline(tree, closed, (".agents/skills/a/SKILL.md", skill("a")),
                        (".agents/skills/b/SKILL.md", skill("b", "1: x", "extra: y")))
    found = [(f.id, f.path.rsplit("/", 2)[-2], f.line) for f in run(root, ["acme"])]
    assert sorted(found) == [("host.acme.closed", "b", 4), ("host.acme.closed", "b", 5)]


def test_a_recursive_inline_schema_is_a_config_error(tree, capsys):
    root = _acme_inline(tree, "&s {properties: {name: *s}}",
                        (".agents/skills/a/SKILL.md", skill("a")))
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    assert "host.acme.closed" in capsys.readouterr().err


def test_the_2020_12_dialect_uri_may_end_with_an_empty_fragment(tree):
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema#"}
    rules = [{"id": "repo.x", "kinds": ["skill"], "severity": "error", "message": "m",
              "source": "https://example.test", "check": {"type": "schema", "schema": schema}}]
    root = tree({".skillchecker.yaml": {"version": 1, "rules": rules},
                 ".agents/skills/a/SKILL.md": skill("a")})
    assert list(run(root, ["spec"])) == []


def test_a_definition_in_another_dialect_is_a_config_error(tree):
    schema = {"$defs": {"unused": {"$schema": "http://json-schema.org/draft-07/schema#"}}}
    rules = [{"id": "repo.x", "kinds": ["skill"], "severity": "error", "message": "m",
              "source": "https://example.test", "check": {"type": "schema", "schema": schema}}]
    root = tree({".skillchecker.yaml": {"version": 1, "rules": rules},
                 ".agents/skills/a/SKILL.md": skill("a")})
    with pytest.raises(ConfigError, match="draft 2020-12"):
        run(root, ["spec"])


def test_a_content_schema_in_another_dialect_is_a_config_error(tree):
    schema = {"contentSchema": {"$schema": "http://json-schema.org/draft-07/schema#"}}
    rules = [{"id": "repo.x", "kinds": ["skill"], "severity": "error", "message": "m",
              "source": "https://example.test", "check": {"type": "schema", "schema": schema}}]
    root = tree({".skillchecker.yaml": {"version": 1, "rules": rules},
                 ".agents/skills/a/SKILL.md": skill("a")})
    with pytest.raises(ConfigError, match="draft 2020-12"):
        run(root, ["spec"])


def test_a_schema_that_contains_itself_through_an_annotation_is_a_config_error(tree, capsys):
    root = _acme_inline(tree, "&s {default: *s}", (".agents/skills/a/SKILL.md", skill("a")))
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    assert "contains itself" in capsys.readouterr().err


def _citing(source: str) -> dict:
    """A repository rule whose source is `source`."""
    return {"id": "repo.x", "kinds": ["skill"], "severity": "error", "message": "m",
            "source": source, "check": {"type": "max-lines", "max": 9}}


@pytest.mark.parametrize("source", [
    "https://example.test/guide#rules (the rule)", "http://example.test/guide",
    "docs/rules.md#L3", "docs/rules.md and the review that set it"])
def test_a_rule_source_may_cite_a_url_or_a_file_from_the_config_directory(tree, source):
    root = tree({"repo/docs/rules.md": "# Rules\n", "repo/.agents/skills/a/SKILL.md": skill("a"),
                 "repo/.skillchecker.yaml": {"version": 1, "rules": [_citing(source)]}}) / "repo"
    assert run(root, ["spec"]) == []


@pytest.mark.parametrize("source", ["TODO", "docs/missing.md", "docs", "../outside.md",
                                    "ftp://example.test/guide", "https:///guide", "docs/\0.md",
                                    " "])
def test_a_rule_source_that_cites_nothing_in_the_repository_is_a_config_error(tree, capsys, source):
    root = tree({"outside.md": "# Outside\n", "repo/docs/rules.md": "# Rules\n",
                 "repo/.skillchecker.yaml": {"version": 1, "rules": [_citing(source)]}}) / "repo"
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    assert f"rule repo.x: source {source.split(' ')[0]!r} is not an http(s) URL or the path of " \
           "a file" in capsys.readouterr().err


def test_a_rule_source_in_a_named_config_is_a_path_from_that_config(tree):
    base = tree({"ci/rules.md": "# Rules\n", "repo/.agents/skills/a/SKILL.md": skill("a"),
                 "ci/lint.yaml": {"version": 1, "rules": [_citing("rules.md")]}})
    assert run(base / "repo", ["spec"], base / "ci" / "lint.yaml") == []


@pytest.mark.parametrize("source, error", [("notes.md", None), ("TODO", "source 'TODO'")])
def test_a_host_rule_source_is_a_url_or_a_path_from_its_profile(tree, source, error):
    schema = '{"properties": {"name": {"type": "string", "x-rule": "host.acme.name-type"}}}'
    root = _acme(tree, schema, ("hosts/acme/notes.md", "# Notes\n"))
    profile = ACME.replace("source: https://example.test", f"source: {source}")
    (root / "hosts/acme/profile.yaml").write_text(profile, encoding="utf-8")
    if error is None:
        assert run(root, ["acme"]) == []
    else:
        with pytest.raises(ConfigError, match=error):
            run(root, ["acme"])
