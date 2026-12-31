"""Loading the repository config, the baseline and host profiles: bad input exits 2."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from helpers import TOO_LONG, skill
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
    # Not one usable name: a NUL, which no file name holds, and a ':', which on Windows starts
    # a drive or a stream.
    {"type": "sibling-absent", "file": "a\0b"},
    {"type": "max-bytes", "max": 1, "unless-sibling": "D:marker"},
    {"type": "chain-max-bytes", "max": 1, "names": ["AGENTS.md"], "markers": ["C:.git"]},
    {"type": "sibling-absent", "file": "marker:alt"},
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
    ({"type": "text-absent", "pattern": "x", "prefilter": 1},
     "$.rules[0].check.prefilter: 1 is not of type 'string'"),
    # A repeat count past Python's limit raises OverflowError, not re.error; one with more
    # digits than int() converts raises ValueError.
    ({"type": "text-absent", "pattern": "x{4294967296}"},
     "$.rules[0].check.pattern: 'x{4294967296}' is not a 'regex'"),
    ({"type": "text-absent", "pattern": "x", "prefilter": "x{4294967296}"},
     "$.rules[0].check.prefilter: 'x{4294967296}' is not a 'regex'"),
    ({"type": "text-absent", "pattern": "x{" + "9" * 5000 + "}"}, " is not a 'regex'"),
    ({"type": "text-absent", "pattern": "x", "prefilter": "x{" + "9" * 5000 + "}"},
     " is not a 'regex'"),
    # The same in a schema check's own schema, which the dialect's meta-schema checks (#450).
    ({"type": "schema", "schema": {"properties": {"a": {"pattern": "x{4294967296}"}}}},
     "rule repo.check: invalid JSON Schema: 'x{4294967296}' is not a 'regex'"),
    ({"type": "schema", "schema": {"patternProperties": {"x{" + "9" * 5000 + "}": {}}}},
     " is not a 'regex'"),
    ({"type": "schema", "schema": {"properties": {"a": {"pattern": "(" * 500 + ")" * 500}}}},
     " is not a 'regex'"),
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


@pytest.mark.parametrize("escape", ["\\U00110000", "\\UFFFFFFFF"])
def test_an_escape_past_the_last_code_point_is_a_yaml_error_at_its_line(tree, capsys, escape):
    root = tree({".skillchecker.yaml": f'version: 1\nbaseline: "{escape}"\n'})
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    err = capsys.readouterr().err
    assert ".skillchecker.yaml: " in err and "line 2, column 14" in err


@pytest.mark.parametrize("brk", ["\u2028", "\u2029", "\x85"])
def test_a_config_yaml_error_after_a_unicode_line_separator_names_its_file_line(tree, capsys,
                                                                                brk):
    # Only CR, LF and CRLF end a line, as for a frontmatter or baseline error; PyYAML's own
    # marks also count U+2028, U+2029 and NEL.
    root = tree({".skillchecker.yaml": f'version: 1\nbaseline: "x{brk}" [\n'})
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    err = capsys.readouterr().err
    assert "line 2, column 16" in err and "line 3" not in err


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


@pytest.mark.parametrize("roots, error", [
    ({"acme": ["x/*/SKILL.md"]}, ".skillchecker.yaml: host-roots: unknown host 'acme'"),
    ({"copilot": ["../x/*/SKILL.md"]}, "'../x/*/SKILL.md' has a '..' name"),
    ({"copilot": ["x/../../*/SKILL.md"]}, "'x/../../*/SKILL.md' has a '..' name"),
    ({"copilot": ["/home/u/.copilot/skills/*/SKILL.md"]},
     "'/home/u/.copilot/skills/*/SKILL.md' is absolute or names a drive"),
    ({"copilot": ["C:/skills/*/SKILL.md"]}, "'C:/skills/*/SKILL.md' is absolute or names a drive"),
    ({"copilot": ["c:skills/*/SKILL.md"]}, "'c:skills/*/SKILL.md' is absolute or names a drive"),
    ({"copilot": ["\\\\server\\skills\\*\\SKILL.md"]}, "is absolute or names a drive"),
])
def test_a_host_root_must_be_a_known_host_and_a_glob_inside_the_lint_root(tree, capsys, roots,
                                                                          error):
    root = tree({".skillchecker.yaml": {"version": 1, "host-roots": roots}})
    assert main(["lint", str(root), "--hosts", "copilot"]) == 2
    assert error in capsys.readouterr().err


@pytest.mark.parametrize("user_dirs, error", [
    # Claude Code's personal folder: no copilot or vscode rule names it, so no host knows it.
    ({"~/.claude/skills": ["."]}, "user-dirs: '~/.claude/skills' is no location a host knows"),
    # A folder inside a location, such as one skill: not a location of its own.
    ({"~/.copilot/skills/a": ["."]}, "user-dirs: '~/.copilot/skills/a' is no location"),
    ({"$COPILOT_HOME": ["."]}, "user-dirs: '$COPILOT_HOME' is no location"),
    ({"~": ["../home"]}, "user-dirs: ~: '../home' has a '..' name"),
    ({"~": ["/home/u"]}, "user-dirs: ~: '/home/u' is absolute or names a drive"),
    ({"~": ["./home"]}, "user-dirs: ~: './home' has a '.' name"),
    ({"~": ["home/"]}, "user-dirs: ~: 'home/' has an empty name"),
    ({".copilot/skills": ["."]}, "$.user-dirs"),
    ({"~/../x": ["."]}, "$.user-dirs"),
    # A location is a name, not a glob.
    ({"~/team*": ["."]}, "$.user-dirs"),
    ({"~": []}, "$.user-dirs"),
])
def test_a_user_dir_must_be_a_known_location_and_a_folder_inside_the_lint_root(tree, capsys,
                                                                             user_dirs, error):
    root = tree({".skillchecker.yaml": {"version": 1, "user-dirs": user_dirs}})
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    assert error in capsys.readouterr().err


@pytest.mark.parametrize("exclude, error", [
    (["../x/**"], "exclude: '../x/**' has a '..' name"),
    (["/home/u/x/**"], "exclude: '/home/u/x/**' is absolute or names a drive"),
    (["C:/x/**"], "exclude: 'C:/x/**' is absolute or names a drive"),
    ([], "$.exclude"),
])
def test_a_top_level_exclude_is_a_list_of_globs_inside_the_lint_root(tree, capsys, exclude,
                                                                     error):
    root = tree({".skillchecker.yaml": {"version": 1, "exclude": exclude}})
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    assert error in capsys.readouterr().err


def test_a_host_root_may_hold_a_colon_that_names_no_drive(tree):
    roots = {"copilot": ["*:skills/*/SKILL.md", "1:skills/*/SKILL.md"]}
    root = tree({".github/skills/a/SKILL.md": skill("a"),
                 ".skillchecker.yaml": {"version": 1, "host-roots": roots}})
    assert run(root, ["copilot"]) == []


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


def _rule(check, **fields):
    return {"id": "repo.x", "kinds": ["skill"], "severity": "error", "message": "m",
            "source": "https://example.test", "check": check, **fields}


# Each config value the lint opens as a path, by where a bad one is reported.
PATH_VALUES = [pytest.param(key, config, id=key) for key, config in [
    ("$.baseline", lambda bad: {"baseline": bad}),
    ("$.host-dirs[0]", lambda bad: {"host-dirs": [bad]}),
    ("$.rules[0].check.file",
     lambda bad: {"rules": [_rule({"type": "sibling-absent", "file": bad})]}),
    ("$.rules[0].check.unless-sibling",
     lambda bad: {"rules": [_rule({"type": "max-bytes", "max": 1, "unless-sibling": bad})]}),
    ("$.rules[0].check.names[0]", lambda bad: {"rules": [_rule({
        "type": "chain-max-bytes", "max": 1, "names": [bad], "markers": ["m"]})]}),
    ("$.rules[0].check.markers[0]", lambda bad: {"rules": [_rule({
        "type": "chain-max-bytes", "max": 1, "names": ["n"], "markers": [bad]})]}),
    ("$.rules[0].check.unless.file", lambda bad: {"rules": [_rule({
        "type": "field-true", "field": "a", "unless": {"file": bad, "path": [], "equals": 1}})]}),
    ("rule repo.x: source",
     lambda bad: {"rules": [_rule({"type": "max-bytes", "max": 1}, source=bad)]}),
]]
# A lone surrogate, which a UTF-8 file system encoding cannot encode; Windows file names can
# hold one.
NOT_PATHS = [pytest.param("b\0.yaml", id="nul"),
             pytest.param("b\ud800.yaml", id="surrogate", marks=pytest.mark.skipif(
                 os.name == "nt", reason="a Windows file name can hold a lone surrogate"))]


@pytest.mark.parametrize("bad", NOT_PATHS)
@pytest.mark.parametrize("key, config", PATH_VALUES)
def test_a_config_path_the_os_cannot_take_exits_2_and_names_the_key(tree, capsys, bad, key,
                                                                    config):
    # JSON is YAML whose strings escape a NUL and a lone surrogate. The field `a` makes a
    # field-true rule read its `unless` file.
    root = tree({".agents/skills/a/SKILL.md": skill("a", "a: true"),
                 ".skillchecker.yaml": json.dumps({"version": 1, **config(bad)})})
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    # The key, not a key under it or one that only starts the same.
    assert re.search(re.escape(key) + r"(?![\w.\[-])", capsys.readouterr().err)


@pytest.mark.parametrize("bad", NOT_PATHS)
def test_a_profile_schema_path_the_os_cannot_take_exits_2_and_names_the_key(tree, capsys, bad):
    profile = {"host": "acme", "title": "Acme", "kinds": {"skill": {"rules": [], "schema": bad}}}
    root = tree({".agents/skills/a/SKILL.md": skill("a"),
                 "hosts/acme/profile.yaml": json.dumps(profile),
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}})
    assert main(["lint", str(root), "--hosts", "acme"]) == 2
    assert "$.kinds.skill.schema: " in capsys.readouterr().err


# Rooted, a drive or a network share, or a '\', which separates names only on Windows: each is
# rejected on every OS, as a local `source` is.
@pytest.mark.parametrize("value", ["/etc/x.yaml", "//server/share/x.yaml",
                                   "\\\\server\\share\\x.yaml", "D:x.yaml", "D:/x.yaml",
                                   "agents\\x.yaml"])
def test_an_unless_file_that_is_not_a_path_from_the_folder_exits_2(tree, capsys, value):
    rule = _rule({"type": "field-true", "field": "a", "unless": {"file": value, "path": [],
                                                                 "equals": 1}})
    root = tree({".agents/skills/a/SKILL.md": skill("a", "a: true"),
                 ".skillchecker.yaml": json.dumps({"version": 1, "rules": [rule]})})
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    assert "$.rules[0].check.unless.file: " in capsys.readouterr().err


@pytest.mark.skipif(sys.platform != "linux", reason="a file name that is not UTF-8 needs Linux")
def test_a_baseline_whose_name_is_not_utf8_is_read(tree):
    # Python names such a file with a lone surrogate (surrogateescape), which a config can write.
    name = os.fsdecode(b"b\xff.yaml")
    root = tree({".agents/skills/a/SKILL.md": skill("a"), name: "entries: []\n",
                 ".skillchecker.yaml": json.dumps({"version": 1, "baseline": name})})
    assert main(["lint", str(root), "--hosts", "spec"]) == 0


@pytest.mark.parametrize("command", [["lint"], ["baseline", "write", "--reason", "r"]])
def test_a_baseline_path_with_a_nul_exits_2_and_names_the_key(tree, capsys, command):
    root = tree({".agents/skills/a/SKILL.md": skill("a")})
    (root / ".skillchecker.yaml").write_text('version: 1\nbaseline: "b\\0.yaml"\n',
                                             encoding="utf-8")
    assert main([*command, str(root), "--hosts", "spec"]) == 2
    assert ": $.baseline: " in capsys.readouterr().err


def _run_with_config(tree, command, config, named):
    """`command` on a root whose config is `config`: in the root, or named with --config."""
    base = tree({"r/.agents/skills/a/SKILL.md": skill("a"), "c.yaml": config})
    args = [*command, str(base / "r"), "--hosts", "spec"]
    if named:
        return main([*args, "--config", str(base / "c.yaml")])
    os.replace(base / "c.yaml", base / "r/.skillchecker.yaml")
    return main(args)


@pytest.mark.parametrize("named", [False, True], ids=["in-root", "named"])
@pytest.mark.parametrize("name", TOO_LONG)
@pytest.mark.parametrize("command", [["lint"], ["baseline", "write", "--reason", "r"]])
def test_a_baseline_path_too_long_to_open_exits_2(tree, capsys, command, name, named):
    config = {"version": 1, "baseline": name + ".yaml"}
    assert _run_with_config(tree, command, config, named) == 2
    assert "b.yaml: " in capsys.readouterr().err


@pytest.mark.parametrize("named", [False, True], ids=["in-root", "named"])
@pytest.mark.parametrize("name", TOO_LONG)
def test_a_host_dir_too_long_to_open_exits_2(tree, capsys, name, named):
    assert _run_with_config(tree, ["lint"], {"version": 1, "host-dirs": [name]}, named) == 2
    assert "host-dirs: " in capsys.readouterr().err


@pytest.mark.parametrize("name", TOO_LONG[:2])
def test_a_sibling_name_too_long_to_look_up_is_not_checked(tree, capsys, name):
    config = {"version": 1, "rules": [_rule({"type": "sibling-absent", "file": name})]}
    root = tree({".agents/skills/a/SKILL.md": skill("a"), ".skillchecker.yaml": config})
    assert main(["lint", str(root), "--hosts", "spec", "--format", "json"]) == 1
    findings = json.loads(capsys.readouterr().out)["findings"]
    assert [f["id"] for f in findings] == ["repo.not-checked"]
    assert findings[0]["path"].endswith(f".agents/skills/a/{name}")
    assert re.fullmatch(r"not checked: not resolvable \([^()]+\)", findings[0]["message"])


# write puts the finding in the baseline.
@pytest.mark.parametrize("name", TOO_LONG[:2])
def test_baseline_write_takes_a_sibling_name_too_long_to_look_up(tree, capsys, name):
    config = {"version": 1, "baseline": "baseline.yaml",
              "rules": [_rule({"type": "sibling-absent", "file": name})]}
    root = tree({".agents/skills/a/SKILL.md": skill("a"), ".skillchecker.yaml": config,
                 "baseline.yaml": "entries: []\n"})
    command = ["baseline", "write", "--reason", "r", "--force"]
    assert main([*command, str(root), "--hosts", "spec"]) == 0, capsys.readouterr().err


def test_a_host_checks_each_file_with_the_first_entry_of_its_kind_whose_paths_match(tree):
    profile = """host: acme
title: Acme agent
kinds:
  strict-skill:
    kind: skill
    paths: ["**/strict/**"]
    rules:
      - {id: host.acme.strict, severity: error, message: m, source: https://example.test, check: {type: max-lines, max: 1}}
  skill:
    rules:
      - {id: host.acme.loose, severity: error, message: m, source: https://example.test, check: {type: max-lines, max: 2}}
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
      - {id: host.acme.short, severity: error, message: m, source: https://example.test, check: {type: max-lines, max: 1}}
"""
    root = tree({"hosts/acme/profile.yaml": profile,
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]},
                 ".agents/skills/a/SKILL.md": skill("a")})
    assert [f.id for f in run(root, ["acme"])] == ["host.acme.short"]


def _settings_entry(tree, name: str, kind: str, setting: str, *files):
    profile = f"""host: acme
title: Acme agent
kinds:
  {name}:
    kind: {kind}
    rules:
      - {{id: host.acme.where, severity: warning, message: m, source: https://example.test, check: {{type: in-root, roots: [none/*], settings: {setting}}}}}
      - {{id: host.acme.short, severity: error, message: m, source: https://example.test, check: {{type: max-lines, max: 1}}}}
"""
    return tree({"hosts/acme/profile.yaml": profile,
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}, **dict(files)})


def test_a_host_entry_named_other_than_its_kind_takes_the_settings_locations(tree):
    # The location is accepted, so the entry's other checks run; the absolute path is noted.
    settings = '{"chat.agentSkillsLocations": {"my-skills": true, "/abs": true}}'
    root = _settings_entry(tree, "acme-skill", "skill", "chat.agentSkillsLocations",
                           (".vscode/settings.json", settings), ("my-skills/a/SKILL.md", skill("a")))
    assert [(f.id, f.path) for f in run(root, ["acme"])] == [
        ("repo.settings-location-ignored", ".vscode/settings.json"),
        ("host.acme.short", "my-skills/a/SKILL.md")]


def test_a_host_entry_named_after_another_kind_reads_no_settings_above_that_kind(tree):
    # The settings do not parse, so a read would note them; no file is of the entry's kind.
    root = _settings_entry(tree, "skill", "agent", "chat.agentFilesLocations",
                           (".vscode/settings.json", "{"), (".agents/skills/a/SKILL.md", skill("a")))
    assert run(root, ["acme"]) == []


def test_the_settings_a_host_entry_reads_add_locations_for_every_host(tree):
    # Only AGENTS.md makes pkg/.vscode/settings.json read; vscode's skill check takes it then.
    settings = '{"chat.agentSkillsLocations": {"../shared": true}}'
    root = _settings_entry(tree, "acme-agents", "agents-md", "chat.agentFilesLocations",
                           ("pkg/.vscode/settings.json", settings),
                           ("pkg/AGENTS.md", "# Agents\n"), ("shared/a/SKILL.md", skill("a")))
    def skill_findings(hosts):
        return [f.id for f in run(root, hosts) if f.path == "shared/a/SKILL.md"]
    assert skill_findings(["vscode"]) == ["host.vscode.not-in-root"]
    assert skill_findings(["vscode", "acme"]) == []


@pytest.mark.parametrize("keys, loaded", [
    # true is the Claude Code plugin format, as before plugin formats had names.
    ("plugin-skills: true", ["claude/skills/a/SKILL.md"]),
    ("plugin-skills: claude-code", ["claude/skills/a/SKILL.md"]),
    ("plugin-skills: copilot", ["copilot/skills/a/SKILL.md"]),
    ("plugin-skills: codex", ["codex/skills/a/SKILL.md"]),
    ("plugin-agents: copilot", ["copilot/agents/r.agent.md"]),
    ("plugin-agents: claude-code", ["claude/agents/r.agent.md"])])
def test_an_in_root_check_accepts_the_files_a_named_plugin_format_loads(tree, keys, loaded):
    profile = f"""host: acme
title: Acme agent
kinds:
  skill:
    rules:
      - {{id: host.acme.skill-where, severity: warning, message: m, source: https://example.test, check: {{type: in-root, roots: [none/*], {keys}}}}}
  agent:
    rules:
      - {{id: host.acme.agent-where, severity: warning, message: m, source: https://example.test, check: {{type: in-root, roots: [none/*], {keys}}}}}
"""
    # A name Claude Code installs and Copilot CLI does not, so each folder is a plugin of one
    # format only.
    files = {"claude/.claude-plugin/plugin.json": '{"name": "c_1", "skills": "./skills"}\n',
             "copilot/.github/plugin/plugin.json": '{"name": "p"}\n',
             "codex/.codex-plugin/plugin.json":
                 '{"name": "x", "version": "1", "description": "d", "skills": "./skills"}\n'}
    for folder in ("claude", "copilot", "codex"):
        files[f"{folder}/skills/a/SKILL.md"] = skill("a")
        files[f"{folder}/agents/r.agent.md"] = "---\ndescription: d\n---\nBody\n"
    root = tree({"hosts/acme/profile.yaml": profile,
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}, **files})
    # Only the key's own component is accepted: each check takes the other kind's files too.
    assert sorted(f.path for f in run(root, ["acme"])) == sorted(
        rel for rel in files if rel not in loaded and not rel.endswith(".json"))


@pytest.mark.parametrize("key", ["plugin-skills", "plugin-agents"])
def test_an_in_root_check_takes_the_codex_format_for_skills_only(tree, key):
    # A Codex plugin loads no agent here: the key would accept nothing, so it is a config error.
    profile = f"""host: acme
title: Acme agent
kinds:
  skill:
    rules:
      - {{id: host.acme.where, severity: warning, message: m, source: https://example.test, check: {{type: in-root, roots: [none/*], {key}: codex}}}}
"""
    root = tree({"hosts/acme/profile.yaml": profile,
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}})
    if key == "plugin-skills":
        assert run(root, ["acme"]) == []
    else:
        with pytest.raises(ConfigError, match=r"plugin-agents"):
            run(root, ["acme"])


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
    return {"id": "repo.x", "kinds": ["skill"], "severity": "error", "message": "m",
            "source": source, "check": {"type": "max-lines", "max": 9}}


@pytest.mark.parametrize("source", [
    "https://example.test/guide#rules (the rule)", "http://example.test/guide",
    "HTTPS://example.test/guide", "docs/rules.md#L3", "docs/rules.md and the review that set it",
    "docs/Team%20Guide.md", "docs/../docs/rules.md", " \tdocs/rules.md",
    "docs/rules.md\nand the review that set it, with \x01 in it"])
def test_a_rule_source_may_cite_a_url_or_a_file_from_the_config_directory(tree, source):
    root = tree({"repo/docs/rules.md": "# Rules\n", "repo/docs/Team Guide.md": "# Guide\n",
                 "repo/.agents/skills/a/SKILL.md": skill("a"),
                 "repo/.skillchecker.yaml": {"version": 1, "rules": [_citing(source)]}}) / "repo"
    assert run(root, ["spec"]) == []


NOT_CITED = "does not start with an http(s) URL or a relative path"
NOT_A_FILE = "does not cite a regular file"
OUTSIDE = "cites a path outside the lint root"


@pytest.mark.parametrize("source, error", [
    ("TODO", NOT_A_FILE), ("docs/missing.md", NOT_A_FILE), ("docs", NOT_A_FILE),
    ("docs/rules.md/", NOT_A_FILE), ("docs/rules.md/.", NOT_A_FILE), (" ", NOT_CITED),
    ("ftp://example.test/guide", NOT_CITED), ("https:///guide", NOT_CITED),
    ("https://#L3", NOT_CITED), ("https://?q=1", NOT_CITED), ("https://:443/guide", NOT_CITED),
    ("docs/\0.md", NOT_CITED), ("bad?token=CANARY", NOT_A_FILE),
    # A URL parser drops leading control characters; the source as written names no file.
    ("\0docs/rules.md", NOT_CITED), ("\x01docs/rules.md", NOT_CITED),
    ("\x01https://example.test/guide", NOT_CITED), ("https://exa\x01mple.test/", NOT_CITED),
    ("docs/rules.md\x01", NOT_CITED),
    # str.split takes these for spaces, though no reader sees a space.
    ("\x1fdocs/rules.md", NOT_CITED), ("\x0bdocs/rules.md", NOT_CITED),
    ("https://exa\x1fmple.test/", NOT_CITED), ("docs/rules.md\x0c(the rule)", NOT_CITED)])
def test_a_rule_source_that_cites_nothing_is_a_config_error(tree, capsys, source, error):
    root = tree({"repo/docs/rules.md": "# Rules\n",
                 "repo/.skillchecker.yaml": {"version": 1, "rules": [_citing(source)]}}) / "repo"
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    err = capsys.readouterr().err
    assert "CANARY" not in err  # the source may hold what was pasted by mistake, such as a token
    assert f"rule repo.x: source {error}" in err


@pytest.fixture
def lookups(monkeypatch):
    """The paths os.stat and os.lstat are asked about."""
    seen = []
    for name in ("stat", "lstat"):
        real = getattr(os, name)
        monkeypatch.setattr(os, name, lambda path, *a, _real=real, **k:
                            seen.append(os.fspath(path)) or _real(path, *a, **k))
    return seen


@pytest.mark.parametrize("source, error", [
    ("../escape.md", OUTSIDE), ("docs/../../escape.md", OUTSIDE), ("%2E%2E/escape.md", OUTSIDE),
    ("{tmp}/escape.md", NOT_CITED), ("//server/share/escape.md", NOT_CITED),
    ("\\\\server\\share\\escape.md", NOT_CITED), ("%5C%5Cserver%5Cshare%5Cescape.md", NOT_CITED),
    ("C:/escape.md", NOT_CITED), ("C:escape.md", NOT_CITED), ("docs/C%3A/escape.md", NOT_CITED)])
def test_a_source_outside_the_lint_root_is_refused_before_any_lookup(tree, capsys, lookups,
                                                                     source, error):
    base = tree({"escape.md": "# Outside\n", "repo/docs/rules.md": "# Rules\n"})
    rule = _citing(source.replace("{tmp}", base.as_posix()))
    (base / "repo/.skillchecker.yaml").write_text(json.dumps({"version": 1, "rules": [rule]}),
                                                 encoding="utf-8")
    assert main(["lint", str(base / "repo"), "--hosts", "spec"]) == 2
    assert not [p for p in lookups if "escape.md" in p]
    assert f"rule repo.x: source {error}" in capsys.readouterr().err


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("cannot make a symlink")


@pytest.mark.parametrize("source", ["docs/link.md", "linked/rules.md"])
def test_a_source_in_the_checkout_does_not_go_through_a_link(tree, capsys, source):
    root = tree({"repo/docs/rules.md": "# Rules\n",
                 "repo/.skillchecker.yaml": {"version": 1, "rules": [_citing(source)]}}) / "repo"
    _link(root / "docs/link.md", root / "docs/rules.md")
    _link(root / "linked", root / "docs")
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    assert "rule repo.x: source goes through a link" in capsys.readouterr().err


def test_a_source_shared_by_many_rules_is_looked_up_once(tree, lookups):
    prose = "docs/rules.md " + "and the review that set it " * 100
    counts = []
    for n in (1, 50):
        rules = [{**_citing(prose), "id": f"repo.x{i}"} for i in range(n)]
        root = tree({f"repo{n}/docs/rules.md": "# Rules\n",
                     f"repo{n}/.skillchecker.yaml": {"version": 1, "rules": rules}}) / f"repo{n}"
        lookups.clear()
        run(root, ["spec"])
        counts.append(len([p for p in lookups if p.endswith("rules.md")]))
    assert counts[0] == counts[1] > 0


def test_a_rule_source_in_a_named_config_is_a_path_from_that_config(tree):
    base = tree({"ci/rules.md": "# Rules\n", "docs/guide.md": "# Guide\n",
                 "repo/.agents/skills/a/SKILL.md": skill("a"),
                 "ci/lint.yaml": {"version": 1, "rules": [_citing("rules.md"),
                                                          {**_citing("../docs/guide.md"),
                                                           "id": "repo.y"}]}})
    assert run(base / "repo", ["spec"], base / "ci" / "lint.yaml") == []


def test_a_named_config_in_the_checkout_cites_files_in_the_checkout(tree, capsys):
    base = tree({"outside.md": "# Outside\n",
                 "repo/.skillchecker.yaml": {"version": 1, "rules": [_citing("../outside.md")]}})
    config = base / "repo" / ".skillchecker.yaml"
    assert main(["lint", str(base / "repo"), "--hosts", "spec", "--config", str(config)]) == 2
    assert f"rule repo.x: source {OUTSIDE}" in capsys.readouterr().err


@pytest.mark.parametrize("source, error", [("notes.md", None), ("TODO", NOT_A_FILE)])
def test_a_host_rule_source_is_a_url_or_a_path_from_its_profile(tree, source, error):
    schema = '{"properties": {"name": {"type": "string", "x-rule": "host.acme.name-type"}}}'
    root = _acme(tree, schema, ("hosts/acme/notes.md", "# Notes\n"))
    profile = ACME.replace("source: https://example.test", f"source: {source}")
    (root / "hosts/acme/profile.yaml").write_text(profile, encoding="utf-8")
    if error is None:
        assert run(root, ["acme"]) == []
    else:
        with pytest.raises(ConfigError, match=f"rule host.acme.name-type: source {error}"):
            run(root, ["acme"])


@pytest.mark.parametrize("rule_id", [
    "repo.not-checked", "repo.frontmatter-unchecked", "repo.link-outside-root",
    "repo.baseline-reason", "repo.baseline-unused", "repo.baseline-size", "repo.schema-unchecked"])
def test_a_repository_rule_cannot_take_the_id_of_a_built_in_rule(tree, capsys, rule_id):
    # Findings of one id share one SARIF rule descriptor, so the built-in's would be lost.
    rule = {"id": rule_id, "kinds": ["skill"], "severity": "warning", "message": "m",
            "source": "https://example.test", "check": {"type": "text-absent", "pattern": "x"}}
    root = tree({".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    assert main(["lint", str(root), "--hosts", "spec"]) == 2
    err = capsys.readouterr().err
    assert f"rule {rule_id}: the id of a built-in rule; built-in ids: [" in err
    assert "'repo.baseline-size'" in err and "'repo.not-checked'" in err
