"""One test per check kind, run through the public entry point on a temporary tree."""
import builtins
import dataclasses
import hashlib
import io
import os
import re
import time
from pathlib import Path, PurePath

import pytest
import yaml
from jsonschema import Draft202012Validator

from helpers import link_chain, needs_symlinks, skill, v2
from skillchecker import config as config_module
from skillchecker import engine
from skillchecker.cli import main, run
from skillchecker.config import ConfigError, load_config, load_profiles
from skillchecker.frontmatter import parse_bytes
from skillchecker.model import Rule, Severity

KINDS = {"skill": ["**/skills/*/SKILL.md"], "skill-file": ["**/skills/*/**"],
         "agents-md": ["**/AGENTS.md"], "agent": ["**/*.agent.md"]}


def found(findings):
    return sorted((f.id, f.path, f.line) for f in findings)


def test_schema_rule_reports_unknown_key_at_its_line_unless_allowed(tree):
    root = tree({".agents/skills/a/SKILL.md": skill("a", "platforms: linux", "governance: platform-team"),
                 ".skillchecker.yaml": {"version": 1, "allowed-keys": {"skill": ["governance"]}}})
    assert found(run(root, ["spec"])) == [("spec.unknown-key", ".agents/skills/a/SKILL.md", 4)]


def test_schema_rule_reports_nested_type_error_at_the_nested_key(tree):
    root = tree({".agents/skills/a/SKILL.md": skill("a", "metadata:", "  ok: x", "  bad:", "    - 1")})
    assert found(run(root, ["spec"])) == [
        ("spec.metadata-string-map", ".agents/skills/a/SKILL.md", 6)]


def test_in_root_check_has_no_line(tree):
    root = tree({".github/skills/a/SKILL.md": skill("a")})
    assert found(run(root, ["hermes"])) == [("host.hermes.not-in-root", ".github/skills/a/SKILL.md", None)]


def test_max_lines_anchors_at_the_first_line_past_the_limit(tree):
    root = tree({".agents/skills/a/SKILL.md": skill("a", body="x\n" * 497)})  # 501 lines, limit 499
    assert found(run(root, ["spec"])) == [("spec.skill-md-max-lines", ".agents/skills/a/SKILL.md", 500)]


def test_name_matches_dir_spec_skips_non_strings_hermes_compares_str(tree):
    root = tree({".agents/skills/a/SKILL.md": "---\nname:\n  - a\ndescription: Use when x.\n---\n# A\n"})
    assert found(run(root, ["spec", "hermes"])) == [
        ("host.hermes.name-format", ".agents/skills/a/SKILL.md", 2),
        ("host.hermes.name-matches-dir", ".agents/skills/a/SKILL.md", 2),
        ("spec.name-type", ".agents/skills/a/SKILL.md", 2)]


def test_frontmatter_parse_error_is_a_spec_finding(tree):
    root = tree({".agents/skills/a/SKILL.md": "---\nname: a\ndescription: [x\n---\n"})
    assert found(run(root, ["spec"])) == [("spec.frontmatter-yaml", ".agents/skills/a/SKILL.md", 3)]


def test_repo_rules_are_data_text_and_schema_checks(tree):
    rules = [
        {"id": "repo.no-tabs", "kinds": ["agents-md"], "severity": "warning", "message": "tab",
         "source": "https://example.test", "check": {"type": "text-absent", "pattern": "\t"}},
        {"id": "repo.owner", "kinds": ["skill"], "severity": "error", "message": "owner",
         "source": "https://example.test",
         "check": {"type": "schema", "schema": {"required": ["owner"]}}},
    ]
    root = tree({"AGENTS.md": "ok\n\tbad\n", ".agents/skills/a/SKILL.md": skill("a"),
                 ".skillchecker.yaml": {"version": 1, "kinds": KINDS, "rules": rules}})
    assert found(run(root, ["spec"])) == [
        ("repo.no-tabs", "AGENTS.md", 2), ("repo.owner", ".agents/skills/a/SKILL.md", 1)]


TODO_RULE = {"id": "repo.todo", "severity": "warning", "message": "todo",
             "source": "https://example.test", "check": {"type": "text-absent", "pattern": "TODO"}}
NOT_VENDOR = {"version": 1, "kinds": {"note": {"globs": ["**/*.md"], "exclude": ["vendor/**"]}},
              "rules": [{**TODO_RULE, "kinds": ["note"]}]}


def test_a_kinds_exclude_takes_a_file_out_of_it_seen_from_the_root_or_above_it(tree):
    base = tree({"repo/.git/HEAD": "ref: refs/heads/main\n", "repo/.skillchecker.yaml": NOT_VENDOR,
                 "repo/a.md": "TODO\n", "repo/vendor/b.md": "TODO\n",
                 "repo/vendor/.skillchecker.yaml": NOT_VENDOR})
    assert found(run(base / "repo", ["spec"])) == [("repo.todo", "a.md", 1)]
    # Linted on its own, vendor/b.md is b.md from the root and vendor/b.md from the repository.
    assert run(base / "repo/vendor", ["spec"]) == []


@pytest.mark.skipif(os.name == "nt", reason="a file name cannot hold a newline on Windows")
def test_a_kinds_exclude_covers_a_newline_in_a_name(tree):
    root = tree({".git/HEAD": "ref: refs/heads/main\n", ".skillchecker.yaml": NOT_VENDOR,
                 "a.md": "TODO\n", "vendor/a\nb.md": "TODO\n"})
    assert found(run(root, ["spec"])) == [("repo.todo", "a.md", 1)]


def test_a_top_level_exclude_takes_a_file_out_of_every_default_kind(tree):
    # Seen from the root or above it, as a kind's own exclude is.
    bad = "---\nname: Bad\n---\nTODO\n"
    base = tree({"repo/.git/HEAD": "ref: refs/heads/main\n",
                 "repo/.skillchecker.yaml": {"version": 1, "exclude": ["fixtures/**"]},
                 "repo/.agents/skills/bad/SKILL.md": bad,
                 "repo/fixtures/.agents/skills/bad/SKILL.md": bad,
                 "repo/fixtures/.github/agents/bad.agent.md": bad,
                 "repo/fixtures/AGENTS.md": "",
                 "repo/fixtures/.github/instructions/bad.instructions.md": "---\napplyTo: [x]\n---\n",
                 "repo/fixtures/plug/.claude-plugin/plugin.json": '{"name": "plug"}\n',
                 "repo/fixtures/plug/agents/bad.md": "---\nname: bad\n"})
    hosts = ["spec", "copilot", "codex", "vscode", "claude-code"]
    assert {f.path for f in run(base / "repo", hosts)} == {".agents/skills/bad/SKILL.md"}
    assert run(base / "repo/fixtures", hosts, config=base / "repo/.skillchecker.yaml") == []


def test_a_top_level_exclude_joins_the_exclude_of_each_kind_in_the_config(tree):
    # A file the top-level exclude matches gets no kind; a kind's own exclude takes a file out
    # of that kind only.
    rules = [{**TODO_RULE, "id": f"repo.todo-{kind}", "kinds": [kind]} for kind in ("notes", "rest")]
    root = tree({".git/HEAD": "ref: refs/heads/main\n",
                 ".skillchecker.yaml": {"version": 1, "exclude": ["fixtures/**"], "rules": rules,
                                        "kinds": {"notes": {"globs": ["**/*.md"],
                                                            "exclude": ["local/**"]},
                                                  "rest": ["**/*.md"]}},
                 "a.md": "TODO\n", "local/b.md": "TODO\n", "fixtures/c.md": "TODO\n"})
    assert found(run(root, ["spec"])) == [("repo.todo-notes", "a.md", 1),
                                          ("repo.todo-rest", "a.md", 1),
                                          ("repo.todo-rest", "local/b.md", 1)]


def test_a_kind_without_globs_to_include_is_a_config_error(tree):
    root = tree({".skillchecker.yaml": {"version": 1, "kinds": {"note": {"exclude": ["vendor/**"]}}}})
    with pytest.raises(ConfigError, match=r"kinds\.note"):
        run(root, ["spec"])


def test_a_glob_that_starts_with_a_bang_matches_that_name(tree):
    root = tree({".skillchecker.yaml": {"version": 1, "kinds": {"docs": ["!guide.md", "!"]},
                                        "rules": [{**TODO_RULE, "kinds": ["docs"]}]},
                 "!guide.md": "TODO\n", "!": "TODO\n", "guide.md": "TODO\n"})
    assert found(run(root, ["spec"])) == [("repo.todo", "!", 1), ("repo.todo", "!guide.md", 1)]


def test_the_globs_after_the_one_that_matches_a_file_are_not_tried(tree, monkeypatch):
    # Discovery tries the kinds on every file of the checkout, so the work for a file must
    # not grow with the globs that follow the one that matches it.
    tried = []
    real = engine.glob_match
    monkeypatch.setattr(engine, "glob_match",
                        lambda glob, path: tried.append((path, glob)) or real(glob, path))
    globs = ["**/*.md"] + [f"other/{i}.txt" for i in range(1000)]
    root = tree({".git/HEAD": "ref: refs/heads/main\n", "a.md": "x\n", ".skillchecker.yaml": {
        "version": 1, "kinds": {"note": {"globs": globs, "exclude": ["vendor/**"]}}}})
    run(root, ["spec"])
    assert [glob for path, glob in tried if path == "a.md"] == ["**/*.md", "vendor/**"]


# --- a file read in more than one role gets every kind that matches it (#32) ----------------

GIT = {".git/HEAD": "ref: refs/heads/main\n"}


def _repo_rule(rule_id: str, kinds: list[str], check: dict) -> dict:
    return {"id": rule_id, "kinds": kinds, "severity": "warning", "message": rule_id,
            "source": "https://example.test", "check": check}


def test_an_agents_md_among_subagents_gets_the_codex_agents_md_rules_too(tree):
    # Claude Code reads it as a subagent file, Codex as the AGENTS.md of that folder.
    path = ".claude/agents/AGENTS.md"
    root = tree({**GIT, path: "# Subagent format\n" + "x" * 40_535 + "\n"})
    assert (root / path).stat().st_size > 32_768  # Codex's limit
    ids = {f.id for f in run(root, ["claude-code", "codex"]) if f.path == path}
    assert {"host.claude-code.agent-name-required", "host.codex.agents-md-max-bytes"} <= ids


def test_an_agent_file_in_a_skill_folder_is_an_agent_and_a_skill_file(tree):
    path = ".agents/skills/a/helper.agent.md"
    rule = _repo_rule("repo.todo", ["skill-file"], {"type": "text-absent", "pattern": "TODO"})
    root = tree({**GIT, ".agents/skills/a/SKILL.md": skill("a"),
                 path: "---\ndescription: Helper.\n---\nTODO\n",
                 ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    assert found(run(root, ["copilot"])) == [("host.copilot.agent-not-in-root", path, None),
                                             ("repo.todo", path, 4)]


def test_a_skill_file_rule_reads_an_agents_md_of_a_skill_but_not_its_skill_md(tree):
    rule = _repo_rule("repo.skill-file-max-lines", ["skill-file"], {"type": "max-lines", "max": 1000})
    root = tree({**GIT, "skills/x/SKILL.md": skill("x", body="x\n" * 1001),
                 "skills/x/AGENTS.md": "x\n" * 1001,
                 ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    assert [(f.id, f.path) for f in run(root, ["codex"]) if f.id.startswith("repo.")] == [
        ("repo.skill-file-max-lines", "skills/x/AGENTS.md")]


def test_a_rule_that_two_kinds_of_a_file_share_reports_each_hit_once(tree):
    path = "skills/x/AGENTS.md"
    rule = _repo_rule("repo.todo", ["agents-md", "skill-file"],
                      {"type": "text-absent", "pattern": "TODO"})
    root = tree({**GIT, path: "TODO one\nTODO two\n",
                 ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    got = [(f.line, f.fingerprint) for f in run(root, ["spec"])]
    assert got == [(1, v2("repo.todo", path, "repo", "'TODO'", 1)),
                   (2, v2("repo.todo", path, "repo", "'TODO'", 2))]


def test_a_baseline_entry_still_hides_a_finding_on_a_file_that_gains_a_kind(tree):
    path = "skills/x/AGENTS.md"
    one_kind = tree({**GIT, path: " \n",
                     ".skillchecker.yaml": {"version": 1, "kinds": {"agents-md": ["**/AGENTS.md"]}}})
    [empty] = run(one_kind, ["codex"])
    assert empty.id == "host.codex.agents-md-empty"
    rule = _repo_rule("repo.space", ["skill-file"], {"type": "text-absent", "pattern": " "})
    root = tree({**GIT, path: " \n",
                 ".skillchecker.yaml": {"version": 1, "rules": [rule], "baseline": "baseline.yaml"},
                 "baseline.yaml": f"entries:\n  - fingerprint: {empty.fingerprint}\n"
                                  "    reason: reviewed\n"})
    assert found(run(root, ["codex"])) == [("repo.space", path, 1)]


TWO_IDS = """host: acme
title: Acme agent
kinds:
  skill:
    rules:
      - {id: host.acme.todo, severity: warning, message: todo, source: https://example.test,
         check: {type: text-absent, pattern: TODO}}
  agent:
    rules:
      - {id: host.acme.todo, severity: warning, message: todo, source: https://example.test,
         check: {type: text-absent, pattern: TODO}}
"""


def test_two_rules_with_one_id_must_check_the_same_kinds(tree):
    # Else on a file of both kinds the rule of the kind it gained could take the number of a
    # finding it had.
    todo = {"type": "text-absent", "pattern": "TODO"}
    rules = [_repo_rule("repo.todo", ["agents-md"], todo), _repo_rule("repo.todo", ["skill-file"], todo)]
    root = tree({**GIT, ".skillchecker.yaml": {"version": 1, "rules": rules}})
    with pytest.raises(ConfigError, match="rule repo.todo: another rule with this id checks other"):
        run(root, ["spec"])
    root = tree({"hosts/acme/profile.yaml": TWO_IDS,
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}})
    with pytest.raises(ConfigError, match="rule host.acme.todo: another rule with this id"):
        run(root, ["acme"])


def test_an_unchecked_frontmatter_keeps_its_fingerprint_when_its_file_gains_an_owner(tree):
    # A Copilot agent and, from this release, a skill file: the repository rule's schema check
    # is one more check the parse error stops. The finding names it and keeps its 16 digits.
    path = ".github/agents/skills/x/y.agent.md"
    rule = _repo_rule("repo.owner", ["skill-file"], {"type": "schema",
                                                     "schema": {"required": ["owner"]}})
    root = tree({**GIT, path: "---\nname: y\ndescription: [unclosed\n---\nBody\n",
                 ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    [unchecked] = run(root, ["copilot"])
    assert unchecked.fingerprint == v2("repo.frontmatter-unchecked", path, "repo",
                                       "frontmatter not checked")
    assert unchecked.message.endswith("(copilot, repo)")


def test_a_host_that_does_not_load_a_file_in_one_role_still_checks_its_other_role(tree):
    # Claude Code reads a SKILL.md among its subagents as a subagent, not as a skill.
    path = ".claude/agents/x/SKILL.md"
    root = tree({**GIT, path: "---\ndescription: Use when x.\n---\nBody\n"})
    assert {f.id for f in run(root, ["claude-code"])} == {
        "host.claude-code.not-in-root", "host.claude-code.agent-name-required"}


def test_each_role_validates_with_the_allowed_keys_of_its_own_kind(tree):
    path = ".claude/agents/x/SKILL.md"
    root = tree({**GIT, path: "---\nname: x\ndescription: Use when x.\nteam: core\n---\nBody\n",
                 ".skillchecker.yaml": {"version": 1, "allowed-keys": {"agent": ["team"]}}})
    assert {f.id for f in run(root, ["spec", "claude-code"]) if f.id.endswith("unknown-key")} == {
        "spec.unknown-key"}


def test_a_plugin_subagent_of_another_kind_gets_the_plugin_subagent_rules(tree):
    root = tree({**GIT, "p/.claude-plugin/plugin.json": '{"name": "p"}\n',
                 "p/agents/a.agent.md": "---\nname: a\ndescription: A.\npermissionMode: plan\n---\n"})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.plugin-agent-ignored-key", "p/agents/a.agent.md", 4)]


def test_a_new_host_is_data_only(tree):
    profile = """host: acme
title: Acme agent
kinds:
  skill:
    schema: skill.schema.json
    rules:
      - id: host.acme.no-license
        severity: error
        message: license is not supported
        source: https://example.test
"""
    schema = '{"properties": {"license": {"not": {}, "x-rule": "host.acme.no-license"}}}'
    root = tree({"hosts/acme/profile.yaml": profile, "hosts/acme/skill.schema.json": schema,
                 ".agents/skills/a/SKILL.md": skill("a", "license: MIT"),
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}})
    assert found(run(root, ["acme"])) == [("host.acme.no-license", ".agents/skills/a/SKILL.md", 4)]


def test_unknown_host_and_bad_rule_data_fail_fast(tree):
    root = tree({".agents/skills/a/SKILL.md": skill("a")})
    with pytest.raises(ConfigError, match="unknown hosts"):
        run(root, ["nope"])
    no_source = [{"id": "repo.x", "kinds": ["skill"], "severity": "error", "message": "m",
                  "check": {"type": "max-lines", "max": 1}}]
    tree({".skillchecker.yaml": {"version": 1, "rules": no_source}})
    with pytest.raises(ConfigError, match="source"):
        run(root, ["spec"])


def test_schema_rule_ids_must_match_declared_rules(tree):
    profile = """host: acme
title: Acme
kinds:
  skill:
    schema: s.json
    rules: []
"""
    root = tree({"h/acme/profile.yaml": profile, "h/acme/s.json": '{"required": ["x"], "x-rule": "host.acme.r"}',
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["h"]}})
    with pytest.raises(ConfigError, match="x-rule ids"):
        run(root, ["acme"])


def test_missing_frontmatter_is_one_finding_per_host_not_one_per_required_key(tree):
    root = tree({".agents/skills/a/SKILL.md": "# No frontmatter\n"})
    assert found(run(root, ["spec", "hermes"])) == [
        ("host.hermes.missing-frontmatter", ".agents/skills/a/SKILL.md", 1),
        ("spec.missing-frontmatter", ".agents/skills/a/SKILL.md", 1)]


def test_unclosed_frontmatter_is_reported_as_unclosed_not_as_a_yaml_error(tree):
    root = tree({".agents/skills/a/SKILL.md": "---\nname: a\ndescription: Use when x.\n"})
    assert found(run(root, ["spec", "hermes"])) == [
        ("host.hermes.unclosed-frontmatter", ".agents/skills/a/SKILL.md", 1),
        ("spec.unclosed-frontmatter", ".agents/skills/a/SKILL.md", 1)]


def test_a_bom_does_not_hide_the_frontmatter_but_codex_reports_it(tree):
    root = tree({".agents/skills/a/SKILL.md": "\ufeff" + skill("a")})
    assert found(run(root, ["hermes"])) == []
    assert found(run(root, ["codex"])) == [("host.codex.bom", ".agents/skills/a/SKILL.md", 1)]


def test_a_repeated_key_is_reported_at_the_repeat(tree):
    root = tree({".agents/skills/a/SKILL.md": skill("a", "description: Use when twice.")})
    assert found(run(root, ["spec", "codex"])) == [
        ("host.codex.duplicate-key", ".agents/skills/a/SKILL.md", 4),
        ("spec.duplicate-key", ".agents/skills/a/SKILL.md", 4)]


def test_spec_field_constraints_have_their_own_rule_ids(tree):
    long_name = "a" * 65
    root = tree({
        f".agents/skills/{long_name}/SKILL.md": skill(long_name),
        ".agents/skills/b/SKILL.md": "---\nname: b\ndescription: ''\n---\n",
        ".agents/skills/c/SKILL.md": skill("c", "allowed-tools:", "  - read"),
    })
    assert found(run(root, ["spec"])) == [
        ("spec.allowed-tools-type", ".agents/skills/c/SKILL.md", 4),
        ("spec.description-empty", ".agents/skills/b/SKILL.md", 3),
        ("spec.name-max-length", f".agents/skills/{long_name}/SKILL.md", 2)]


def test_hermes_name_format_allows_underscores_but_not_uppercase(tree):
    root = tree({".agents/skills/my_skill/SKILL.md": skill("my_skill"),
                 ".agents/skills/MySkill/SKILL.md": skill("MySkill")})
    assert found(run(root, ["hermes"])) == [
        ("host.hermes.name-format", ".agents/skills/MySkill/SKILL.md", 2)]


def test_links_exist_check_ignores_urls_anchors_and_code_fences(tree):
    rules = [{"id": "repo.links", "kinds": ["skill"], "severity": "error", "message": "broken link",
              "source": "https://example.test", "check": {"type": "links-exist"}}]
    body = ("[ok](references/a.md) [web](https://example.test) [top](#top)\n"
            "```\n[in fence](missing.md)\n```\n[broken](references/missing.md)\n")
    root = tree({".agents/skills/a/SKILL.md": skill("a", body=body),
                 ".agents/skills/a/references/a.md": "# A\n",
                 ".skillchecker.yaml": {"version": 1, "rules": rules}})
    assert found(run(root, ["spec"])) == [("repo.links", ".agents/skills/a/SKILL.md", 9)]


def test_links_exist_reports_each_broken_link_on_a_line(tree):
    rules = [{"id": "repo.links", "kinds": ["skill"], "severity": "error", "message": "broken link",
              "source": "https://example.test", "check": {"type": "links-exist"}}]
    root = tree({".agents/skills/a/SKILL.md": skill(
        "a", body="[a](missing.md) [b](other.md) [c](missing.md)\n"),
                 ".skillchecker.yaml": {"version": 1, "rules": rules}})
    # Two links to one target on one line are one finding: nothing tells them apart.
    assert [f.message for f in run(root, ["spec"])] == [
        "broken link: 'missing.md'", "broken link: 'other.md'"]


LEAVES = "link leaves the lint root and is not checked"


# Every call that names a file system path, including the ones os.path makes without os.stat
# on Windows; builtins.open is io.open, patched under both names.
_SPIED = [(os, "stat"), (os, "lstat"), (os, "readlink"), (os, "open"), (os, "listdir"),
          (os, "scandir"), (io, "open"), (builtins, "open"), (os.path, "realpath"),
          (os.path, "exists"), (os.path, "lexists"), (os.path, "isdir"), (os.path, "isfile"),
          (os.path, "islink")]


@pytest.fixture
def lookups(monkeypatch):
    """(function, path as passed, dir_fd) for each file system call a links-exist check makes,
    recorded before anything normalizes the path. The lint root's real path is found before
    the check runs, so every call here is driven by the links."""
    seen, running = [], []

    def spy(name, real):
        def call(*args, **kwargs):
            if running:
                path = args[0] if args else kwargs.get("path", ".")
                if not isinstance(path, int):
                    path = os.fsdecode(path)
                seen.append((name, path, kwargs.get("dir_fd")))
            return real(*args, **kwargs)
        return call

    for module, name in _SPIED:
        monkeypatch.setattr(module, name, spy(name, getattr(module, name)))
    check = engine.CHECKS["links-exist"]

    def spied(*args):
        running.append(True)
        try:
            yield from check(*args)
        finally:
            running.pop()

    monkeypatch.setitem(engine.CHECKS, "links-exist", spied)
    return seen


def _outside(calls: list[tuple], root: Path) -> list[tuple]:
    """The calls on anything but the root's real path or a path below it, judged by the path's
    parts as passed: a relative path, a file descriptor, a '..' or an ancestor of the root
    is outside."""
    top = PurePath(os.path.realpath(root)).parts

    def below(path) -> bool:
        parts = PurePath(path).parts
        return PurePath(path).is_absolute() and parts[:len(top)] == top and ".." not in parts

    return [c for c in calls if not (isinstance(c[1], str) and c[2] is None and below(c[1]))]


def _skills_root(tree, body: str, rules: int = 1, **more: str) -> tuple[Path, Path]:
    """(lint root, checkout): the root is the checkout's `.agents/skills`, which holds skill `a`
    with `body` and the files `more`. `../../outside.md` from the skill, and the folder
    `../../elsewhere`, are in the checkout, outside the root."""
    rules = [{"id": f"repo.links{i}", "kinds": ["skill"], "severity": "error",
              "message": "broken link", "source": "https://example.test",
              "check": {"type": "links-exist"}}
             for i in range(rules)]
    base = tree({"repo/.agents/outside.md": "x\n", "repo/.agents/elsewhere/outside.md": "x\n",
                 "repo/.agents/skills/a/SKILL.md": skill("a", body=body),
                 "repo/.agents/skills/.skillchecker.yaml": {"version": 1, "rules": rules},
                 **{f"repo/.agents/skills/{rel}": text for rel, text in more.items()}})
    return base / "repo/.agents/skills", base / "repo/.agents"


def _link_findings(findings) -> list[tuple[str, str, str]]:
    return sorted((f.id, f.severity.value, f.message) for f in findings
                  if f.id.startswith(("repo.links", "repo.link-outside-root")))


def _dir_link(target: Path | str, link: Path) -> None:
    """A link to a directory. On Windows, where a symlink needs a privilege, a junction when the
    target is absolute, as a junction's must be."""
    if os.name == "nt" and os.path.isabs(target):
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


@pytest.mark.parametrize("target", [
    "../../outside.md", "%2E%2E/%2E%2E/outside.md", "../a/../../outside.md",
    "../../skills/a/SKILL.md",
    "{checkout}/outside.md", "/outside.md", "%2Foutside.md", "\\outside.md", "%5Coutside.md",
    "C:/outside.md", "c:outside.md", "c%3Aoutside.md", "\\\\server\\share\\outside.md",
    "%5C%5Cserver%5Cshare%5Coutside.md", "//server/share/outside.md", "/@scope/outside.md"])
def test_links_exist_does_not_look_up_a_target_outside_the_lint_root(tree, lookups, target):
    root, checkout = _skills_root(tree, "", rules=2)
    target = target.replace("{checkout}", checkout.as_posix())
    (root / "a/SKILL.md").write_text(skill("a", body=f"[x]({target})\n"), encoding="utf-8")
    findings = _link_findings(run(root, ["spec"]))
    assert _outside(lookups, root) == []
    # Two rules read the link, which is reported once. One that may be an address on another
    # machine, or holds a user part, is not shown.
    hidden = {"\\\\server\\share\\outside.md", "%5C%5Cserver%5Cshare%5Coutside.md",
              "//server/share/outside.md", "/@scope/outside.md"}
    shown = "link 1 on its line (target not shown)" if target in hidden else f"'{target}'"
    if checkout.as_posix() in target:  # whether it is shown depends on the temporary path
        assert [f[:2] for f in findings] == [("repo.link-outside-root", "info")]
    else:
        assert findings == [("repo.link-outside-root", "info", f"{LEAVES}: {shown}")]


def test_links_exist_shows_only_the_path_of_a_target_outside_the_lint_root(tree):
    # A query or a fragment may hold a credential; the path is what the finding is about.
    root, _ = _skills_root(tree, "[x](../../outside.md?token=s3cret#part) [y](/x.md#s3cret)\n")
    assert _link_findings(run(root, ["spec"])) == [
        ("repo.link-outside-root", "info", f"{LEAVES}: '../../outside.md'"),
        ("repo.link-outside-root", "info", f"{LEAVES}: '/x.md'")]


def test_links_exist_numbers_reference_and_inline_links_on_a_line_together(tree):
    # A reference link counts in the number a hidden target shows, as an inline link does.
    root, _ = _skills_root(tree, "[ref] [x](../../a@b.md)\n\n[ref]: ../../c@d.md\n")
    assert _link_findings(run(root, ["spec"])) == [
        ("repo.link-outside-root", "info", f"{LEAVES}: link {n} on its line (target not shown)")
        for n in (1, 2)]


def test_links_exist_reports_each_link_outside_the_lint_root_once(tree):
    # Two rules read each link; the same target twice on a line is two links.
    root, _ = _skills_root(tree, "[x](../../outside.md) [y](../../outside.md)\n", rules=2)
    assert _link_findings(run(root, ["spec"])) == [
        ("repo.link-outside-root", "info", f"{LEAVES}: '../../outside.md'")] * 2


def test_links_exist_hashes_in_time_linear_in_the_links_that_leave_the_root(tree, monkeypatch):
    sizes, sha256 = [], hashlib.sha256
    monkeypatch.setattr(hashlib, "sha256", lambda data=b"": sizes.append(len(data)) or sha256(data))
    totals = []
    for count in range(1, 5):
        root, _ = _skills_root(tree, " ".join(["[x](../../outside.md)"] * count) + "\n")
        sizes.clear()
        assert len(run(root, ["spec"])) == count
        totals.append(sum(sizes))
    # Each link adds as many bytes as the last one did: hashing grows linearly with the links.
    steps = [after - before for before, after in zip(totals, totals[1:])]
    assert steps == [steps[0]] * 3, totals


@pytest.mark.parametrize("links, target", [
    pytest.param({"linked": "{checkout}/elsewhere"}, "linked/outside.md",
                 id="a folder link to an absolute path"),
    pytest.param({"linked": "../../elsewhere"}, "linked/outside.md", marks=needs_symlinks,
                 id="a folder link to a relative path"),
    pytest.param({"link.md": "../../outside.md"}, "link.md", marks=needs_symlinks,
                 id="a file link"),
    pytest.param({"linked": "{checkout}/elsewhere", "hop": "linked/outside.md"}, "hop",
                 marks=needs_symlinks, id="a link to a link")])
def test_links_exist_does_not_follow_a_link_in_the_root_out_of_it(tree, lookups, links, target):
    root, checkout = _skills_root(tree, f"[x]({target})\n")
    for name, to in links.items():
        # Windows follows a relative link only with its own separators.
        to = to.replace("{checkout}", str(checkout)).replace("/", os.sep)
        (_dir_link if name == "linked" else os.symlink)(to, root / "a" / name)
    findings = _link_findings(run(root, ["spec"]))
    assert _outside(lookups, root) == []
    assert findings == [("repo.link-outside-root", "info", f"{LEAVES}: '{target}'")]


def test_links_exist_checks_a_link_inside_the_lint_root_as_before(tree, lookups):
    body = "[a](missing.md) [b](present.md) [c](sub/../missing-2.md) [e](no%20such.md)\n"
    root, _ = _skills_root(tree, body, **{"a/present.md": "x\n"})
    assert _link_findings(run(root, ["spec"])) == [
        ("repo.links0", "error", "broken link: 'missing.md'"),
        ("repo.links0", "error", "broken link: 'no%20such.md'"),
        ("repo.links0", "error", "broken link: 'sub/../missing-2.md'")]
    assert ("lstat", os.path.join(os.path.realpath(root), "a", "missing.md"), None) in lookups
    assert _outside(lookups, root) == []


@pytest.mark.parametrize("relative", [False, pytest.param(True, marks=needs_symlinks)])
def test_links_exist_follows_a_link_that_stays_in_the_lint_root(tree, lookups, relative):
    root, _ = _skills_root(tree, "[ok](linked/present.md) [broken](linked/missing.md)\n",
                           **{"docs/present.md": "x\n"})
    _dir_link(os.path.normpath("../docs") if relative else root / "docs", root / "a/linked")
    assert _link_findings(run(root, ["spec"])) == [
        ("repo.links0", "error", "broken link: 'linked/missing.md'")]
    assert _outside(lookups, root) == []


def test_links_exist_resolves_dot_dot_in_the_folder_resolved_so_far(tree, lookups):
    # As the OS does: '..' after a missing name fails, and after a link it is the parent of
    # the link's target, not of the link.
    root, _ = _skills_root(tree, "[a](absent/../doc.md) [b](section/alias/../doc.md)\n",
                           **{"a/doc.md": "x\n", "a/section/.keep": "", "a/manual/.keep": ""})
    _dir_link(root / "a/manual", root / "a/section/alias")
    assert _link_findings(run(root, ["spec"])) == [
        ("repo.links0", "error", "broken link: 'absent/../doc.md'")]
    assert _outside(lookups, root) == []


@needs_symlinks
@pytest.mark.skipif(os.name == "nt", reason="Windows resolves '..' in an absolute symlink target "
                                            "when it creates the link")
def test_links_exist_resolves_an_absolute_link_target_one_name_at_a_time(tree, lookups):
    root, checkout = _skills_root(tree, "[e](escape) [b](bounce) [v](valid)\n",
                                  **{"a/b/present.md": "x\n", "in_root.md": "x\n",
                                     "docs/.keep": ""})
    real = os.path.realpath(root)
    _dir_link(checkout / "elsewhere", root / "a/ext")
    _dir_link(root / "docs", root / "a/b/linked")
    # Out through a link in the root; out of the root's path and back; '..' after a link.
    os.symlink(os.path.join(real, "a", "ext", "..", "b", "present.md"), root / "a/escape")
    os.symlink(os.path.join(os.path.realpath(checkout), "elsewhere", "..", "skills", "a", "b",
                            "present.md"), root / "a/bounce")
    os.symlink(os.path.join(real, "a", "b", "linked", "..", "in_root.md"), root / "a/valid")
    assert _link_findings(run(root, ["spec"])) == [
        ("repo.link-outside-root", "info", f"{LEAVES}: 'bounce'"),
        ("repo.link-outside-root", "info", f"{LEAVES}: 'escape'")]
    assert _outside(lookups, root) == []


@pytest.mark.parametrize("target, link", [
    ("file.md/", None), ("file.md/.", None), ("file.md/../file.md", None),
    pytest.param("s", "file.md/", marks=needs_symlinks),
    pytest.param("s", "file.md/.", marks=needs_symlinks),
    pytest.param("s", "file.md/../file.md", marks=needs_symlinks),
    pytest.param("s", "missing/../file.md", marks=needs_symlinks)])
def test_links_exist_reports_a_name_after_a_file_as_broken(tree, lookups, target, link):
    root, _ = _skills_root(tree, f"[x]({target})\n", **{"a/file.md": "x\n"})
    if link:
        os.symlink(link, root / "a" / target)
    assert _link_findings(run(root, ["spec"])) == [
        ("repo.links0", "error", f"broken link: '{target}'")]
    assert _outside(lookups, root) == []


# On Windows a backslash separates names, 'd:' names a drive, and a trailing dot or space is
# dropped, so none of these names one entry of the folder; elsewhere each is an ordinary name.
@pytest.mark.parametrize("target, windows_only", [
    ("a%00b.md", False), ("sub/d:x.md", True), ("sub/x%5C..%5C..%5C..%5Coutside.md", True),
    ("sub/..%20/x.md", True), ("sub/x.md.", True)])
def test_links_exist_does_not_look_up_a_name_that_is_not_one_entry(tree, lookups, target,
                                                                    windows_only):
    root, _ = _skills_root(tree, f"[x]({target})\n", **{"a/sub/x.md": "x\n"})
    findings = _link_findings(run(root, ["spec"]))
    assert _outside(lookups, root) == []
    # A NUL, or a ':' past a drive, is not shown: such text may hold a credential.
    shown = ("link 1 on its line (target not shown)" if target in {"a%00b.md", "sub/d:x.md"}
             else f"'{target}'")
    if windows_only and os.name != "nt":
        assert findings == [("repo.links0", "error", f"broken link: {shown}")]
    else:
        assert findings == [("repo.link-outside-root", "info", f"{LEAVES}: {shown}")]


def test_links_exist_compares_an_absolute_link_target_with_case_on_every_os(tree, lookups):
    # Names compare with case on every OS: on Windows a folder can be case-sensitive, where
    # 'skills' and 'SKILLS' are two folders.
    root, _ = _skills_root(tree, "[x](linked/present.md)\n", **{"docs/present.md": "x\n"})
    real = os.path.realpath(root)
    _dir_link(os.path.join(os.path.dirname(real), "SKILLS", "docs"), root / "a/linked")
    findings = _link_findings(run(root, ["spec"]))
    assert _outside(lookups, root) == []
    assert findings == [("repo.link-outside-root", "info", f"{LEAVES}: 'linked/present.md'")]


@needs_symlinks
@pytest.mark.parametrize("make", [
    pytest.param(lambda a: (os.symlink("loop-2", a / "loop"), os.symlink("loop", a / "loop-2")),
                 id="a loop"),
    pytest.param(lambda a: link_chain(a / "loop", "present.md"),
                 id="more links than the OS follows")])
def test_links_exist_reports_a_link_the_os_cannot_resolve_as_broken(tree, make):
    root, _ = _skills_root(tree, "[x](loop)\n", **{"a/present.md": "x\n"})
    make(root / "a")
    assert _link_findings(run(root, ["spec"])) == [("repo.links0", "error", "broken link: 'loop'")]


MALFORMED = "---\nname: a\ndescription: a: b\n---\n# A\n"
UNCLOSED = "---\nname: a\ndescription: Use when x.\n# A\n"


@pytest.mark.parametrize("hosts, rel, text", [
    (["codex"], ".agents/skills/a/SKILL.md", MALFORMED),
    (["codex"], ".agents/skills/a/SKILL.md", UNCLOSED),
    (["claude-code"], ".claude/skills/a/SKILL.md", MALFORMED),
    (["copilot"], ".github/agents/a.agent.md", MALFORMED),
    (["copilot"], ".github/agents/a.agent.md", UNCLOSED),
])
def test_frontmatter_a_host_cannot_check_fails_the_run(tree, capsys, hosts, rel, text):
    root = tree({rel: text})
    assert found(run(root, hosts)) == [("repo.frontmatter-unchecked", rel, 1 if text is UNCLOSED else 3)]
    assert main(["lint", str(root), "--hosts", ",".join(hosts)]) == 1


def test_hermes_rejects_frontmatter_that_is_not_a_mapping(tree):
    root = tree({".agents/skills/a/SKILL.md": "---\njust text\n---\n# A\n",
                 ".agents/skills/b/SKILL.md": MALFORMED.replace("name: a", "name: b")})
    assert found(run(root, ["hermes"])) == [
        ("host.hermes.frontmatter-yaml", ".agents/skills/a/SKILL.md", 2),
        ("host.hermes.frontmatter-yaml", ".agents/skills/b/SKILL.md", 3)]


def test_a_parse_error_is_reported_once_when_a_host_reports_it(tree):
    root = tree({".agents/skills/a/SKILL.md": MALFORMED})
    assert found(run(root, ["spec", "codex", "claude-code"])) == [
        ("host.claude-code.not-in-root", ".agents/skills/a/SKILL.md", None),
        ("spec.frontmatter-yaml", ".agents/skills/a/SKILL.md", 3)]


def test_repo_schema_rules_skip_frontmatter_that_does_not_parse(tree):
    rules = [{"id": "repo.owner", "kinds": ["skill"], "severity": "error", "message": "owner",
              "source": "https://example.test",
              "check": {"type": "schema", "schema": {"required": ["owner"]}}}]
    root = tree({".agents/skills/a/SKILL.md": MALFORMED,
                 ".skillchecker.yaml": {"version": 1, "rules": rules}})
    assert found(run(root, ["spec"])) == [("spec.frontmatter-yaml", ".agents/skills/a/SKILL.md", 3)]
    assert found(run(root, ["copilot"])) == [
        ("repo.frontmatter-unchecked", ".agents/skills/a/SKILL.md", 3)]


def test_repeated_parent_key_reports_only_the_parent(tree):
    text = skill("a", "metadata:", "  author: alice", "metadata:", "  author: bob")
    root = tree({".agents/skills/a/SKILL.md": text})
    assert found(run(root, ["spec"])) == [("spec.duplicate-key", ".agents/skills/a/SKILL.md", 6)]


def test_a_type_error_points_at_the_value_that_counts(tree):
    root = tree({".agents/skills/a/SKILL.md": skill("a", "license: MIT", "license: [MIT]")})
    rules = [{"id": "repo.license", "kinds": ["skill"], "severity": "error", "message": "license",
              "source": "https://example.test",
              "check": {"type": "schema", "schema": {"properties": {"license": {"type": "string"}}}}}]
    tree({".skillchecker.yaml": {"version": 1, "rules": rules}})
    assert ("repo.license", ".agents/skills/a/SKILL.md", 5) in found(run(root, ["spec"]))


def _links_tree(tree, body: str, **files):
    rules = [{"id": "repo.links", "kinds": ["skill"], "severity": "error", "message": "broken link",
              "source": "https://example.test", "check": {"type": "links-exist"}}]
    return tree({".agents/skills/a/SKILL.md": skill("a", body=body),
                 ".skillchecker.yaml": {"version": 1, "rules": rules}, **files})


def test_links_exist_reads_markdown_link_destinations(tree):
    body = ("[ok](a(b).md) [ok](<has space.md>) [ok](a(b).md \"title\")\n"
            "[broken](<missing file.md>)\n")
    root = _links_tree(tree, body, **{".agents/skills/a/a(b).md": "x\n",
                                      ".agents/skills/a/has space.md": "x\n"})
    assert [(f.line, f.message) for f in run(root, ["spec"])] == [
        (6, "broken link: 'missing file.md'")]


def test_links_exist_reads_a_title_in_parentheses_as_commonmark_does(tree):
    # CommonMark 0.31.2, 6.3: a title in parentheses holds a parenthesis only if it is escaped.
    root = _links_tree(tree, "[x](missing-1.md (a(b)))\n[y](missing-2.md (a\\(b))\n")
    assert [(f.line, f.message) for f in run(root, ["spec"])] == [(6, "broken link: 'missing-2.md'")]


# Each would take time in the square of its length if every opener scanned to the end of the
# line, or if a scan restarted at every opener.
@pytest.mark.parametrize("body", [
    pytest.param("[" * 200_000, id="6.3: link texts, none closed"),
    pytest.param("[](a (" * 40_000, id="6.3: titles in parentheses, none closed"),
])
def test_links_exist_scans_unclosed_link_openers_in_linear_time(tree, body):
    root = _links_tree(tree, body + "\n")
    start = time.perf_counter()
    assert [f for f in run(root, ["spec"]) if f.id == "repo.links"] == []
    assert time.perf_counter() - start < 2


# The body starts at line 5.
@pytest.mark.parametrize("body, files, expected", [
    pytest.param("[see [1]](missing.md)\n", {}, [(5, "missing.md")],
                 id="6.3: link text holds a matched pair of brackets"),
    pytest.param("[a \\] b](missing-1.md) [c \\[ d](missing-2.md)\n", {},
                 [(5, "missing-1.md"), (5, "missing-2.md")],
                 id="6.3, 2.4: link text holds a backslash-escaped bracket"),
    pytest.param("[ok](a(b(c)).md) [broken](missing(b(c)).md)\n", {"a(b(c)).md": "x\n"},
                 [(5, "missing(b(c)).md")], id="6.3: a destination nests parentheses three deep"),
    pytest.param("[ok](a\\(b.md) [broken](missing\\).md)\n", {"a(b.md": "x\n"},
                 [(5, "missing\\).md")], id="6.3, 2.4: a destination escapes a parenthesis"),
    pytest.param("`code [in](missing-1.md)\nmore` [after](missing-2.md)\n", {}, [(6, "missing-2.md")],
                 id="6.1: a code span continues onto the next line"),
    pytest.param("> ```\n> [in](missing-1.md)\n> ```\n> [after](missing-2.md)\n> ~~~\n"
                 "> [in](missing-3.md)\n\n[outside](missing-4.md)\n", {},
                 [(8, "missing-2.md"), (12, "missing-4.md")],
                 id="4.5, 5.1: a fence in a block quote ends with its closing fence or the quote"),
    pytest.param("- ```\n  [in](missing-1.md)\n  ```\n- [after](missing-2.md)\n10. Step:\n\n"
                 "    ~~~\n    [in](missing-3.md)\n    ~~~\n", {}, [(8, "missing-2.md")],
                 id="4.5, 5.2: a fence in a list item, on the marker line or indented past it"),
    # Nesting limits, so a line takes time in proportion to its length.
    pytest.param("[a](" + "(" * 32 + "missing" + ")" * 32 + ") [b](" + "(" * 33 + "x" + ")" * 33 + ")\n",
                 {}, [(5, "(" * 32 + "missing" + ")" * 32)],
                 id="6.3: parentheses nested past 32 levels, as cmark and markdown-it limit them"),
    pytest.param(">" * 33 + " ```\n" + ">" * 33 + " [in](missing.md)\n", {}, [(6, "missing.md")],
                 id="5.1: block quotes nested past 32 levels are text"),
    pytest.param("[outer [inner](SKILL.md)](ghost.md)\n", {}, [],
                 id="6.3, example 518: a link holds no link, so the inner one is the link"),
    pytest.param("![outer [inner](SKILL.md)](ghost.png)\n", {}, [(5, "ghost.png")],
                 id="6.4, example 520: an image may hold a link"),
    pytest.param("\\[literal](ghost.md)\n", {}, [], id="2.4, example 14: an escaped bracket opens no link"),
    pytest.param("[a\nb](missing.md)\n", {}, [(6, "missing.md")], id="6.3: link text spans the lines of its paragraph"),
    pytest.param("Use ``\n[x](ghost.md)`\n", {}, [(6, "ghost.md")],
                 id="6.1: a code span opens with a whole backtick string"),
    pytest.param("Use \\`\n[x](ghost.md)`\n", {}, [(6, "ghost.md")],
                 id="2.4, example 14: an escaped backtick opens no code span"),
    pytest.param("[x](a`b.md)\n[y](other.md) literal `\n", {}, [(5, "a`b.md"), (6, "other.md")],
                 id="6.3: a destination is read before a backtick in it can open a code span"),
    pytest.param("# Heading `\n[x](ghost.md)`\n", {}, [(6, "ghost.md")],
                 id="4.2: a heading is a block of its own line"),
    pytest.param("Heading `\n===\n[x](ghost.md)`\n", {}, [(7, "ghost.md")],
                 id="4.3: a setext underline ends its heading"),
    pytest.param("Foo `\n***\n[x](ghost.md)`\n", {}, [(7, "ghost.md")],
                 id="4.1, example 58: a thematic break ends a paragraph"),
    pytest.param("Paragraph\n2. ~~~\n   [x](ghost.md)\n", {}, [(7, "ghost.md")],
                 id="5.2, example 304: an ordered list interrupts a paragraph only at 1"),
    pytest.param("-     sample\n\n  paragraph\n\n     ~~~\n     [x](ghost.md)\n     ~~~\n", {}, [],
                 id="5.2, example 273: an item that starts with indented code is one space wider than its marker"),
    pytest.param("[x](<missing\\>file.md>)\n", {}, [(5, "missing\\>file.md")],
                 id="6.3, example 493: a destination in angle brackets escapes '>'"),
    pytest.param('[x](foo(a(b)).md "a\\"b")\n', {}, [(5, "foo(a(b)).md")],
                 id="6.3, example 506: a title escapes its quote"),
    pytest.param("[x](missing.md (a(b)))\n", {}, [],
                 id="6.3: a title in parentheses holds a parenthesis only escaped"),
])
def test_links_exist_reads_commonmark_link_and_code_forms(tree, body, files, expected):
    root = _links_tree(tree, body, **{f".agents/skills/a/{name}": text for name, text in files.items()})
    assert [(f.line, f.message) for f in run(root, ["spec"])] == [
        (line, f"broken link: '{target}'") for line, target in expected]


# Reference links and link reference definitions, CommonMark 0.31.2 sections 4.7 and 6.3. The
# body starts at line 5; a finding is at the line of the ']' that closes the link text.
@pytest.mark.parametrize("body, expected", [
    pytest.param("[foo][bar]\n\n[bar]: missing.md \"title\"\n", [(5, "missing.md")],
                 id="example 527: a full reference link"),
    pytest.param("[foo][]\n\n[foo]: missing.md\n", [(5, "missing.md")],
                 id="example 553: a collapsed reference link"),
    pytest.param("[foo] bar\n\n[foo]: missing.md\n", [(5, "missing.md")],
                 id="example 562: a shortcut reference link"),
    pytest.param("![moon][ref]\n\n[ref]: moon.jpg\n", [(5, "moon.jpg")],
                 id="6.4: an image takes a reference too"),
    pytest.param("[foo][BaR]\n[\u1e9e]\n[Baz][Foo  bar]\n\n[bar]: missing-1.md\n[SS]: missing-2.md\n"
                 "[Foo\n  bar]: missing-3.md\n",
                 [(5, "missing-1.md"), (6, "missing-2.md"), (7, "missing-3.md")],
                 id="examples 539-541: labels match by Unicode case fold and collapsed whitespace"),
    pytest.param("[bar][foo]\n\n[foo]: missing-1.md\n\n[foo]: missing-2.md\n", [(5, "missing-1.md")],
                 id="example 544: the first definition of a label wins"),
    pytest.param("[foo]\n\n> [foo]: missing.md\n", [(5, "missing.md")],
                 id="example 218: a definition counts anywhere in the document"),
    pytest.param("[foo]: missing.md\n", [], id="example 207: a definition alone is no link"),
    pytest.param("[foo]\n\n- [foo]: missing.md\n", [(5, "missing.md")],
                 id="example 218: a definition in a list item counts too"),
    pytest.param("[foo][bar]\n[baz]\n\n[foo]: missing.md\n", [],
                 id="6.3: a full reference with an undefined label is no link, not even a shortcut"),
    pytest.param("[bar][foo\\!]\n\n[foo!]: missing.md\n", [],
                 id="example 545: labels compare before escapes are read"),
    pytest.param("[foo][bar][baz]\n\n[baz]: missing-1.md\n[bar]: missing-2.md\n",
                 [(5, "missing-1.md"), (5, "missing-2.md")],
                 id="example 570: a reference link after another"),
    pytest.param("[foo] [bar]\n\n[bar]: missing.md\n", [(5, "missing.md")],
                 id="example 542: no space between the text and its label"),
    pytest.param("[foo][ ]\n\n[foo]: missing.md\n", [(5, "missing.md")],
                 id="6.3: a blank '[ ]' is no link label, so [foo] is a shortcut"),
    pytest.param("[foo](other.md)\n[foo](not a link)\n\n[foo]: missing.md\n",
                 [(5, "other.md"), (6, "missing.md")],
                 id="examples 567, 568: an inline link comes first, then a reference"),
    pytest.param("[foo [bar](SKILL.md)][ref]\n\n[ref]: missing.md\n", [(5, "missing.md")],
                 id="example 532: a link holds no link, so [ref] is a shortcut"),
    pytest.param("[link [foo [bar]]][ref]\n\n[ref]: missing.md\n", [(5, "missing.md")],
                 id="example 528: link text holds brackets"),
    pytest.param("[a [b] c]\n\n[a [b] c]: missing.md\n", [],
                 id="example 548: a label holds no unescaped bracket"),
    pytest.param("[foo][ref\\[]\n\n[ref\\[]: missing.md\n", [(5, "missing.md")],
                 id="example 549: a label holds an escaped bracket"),
    pytest.param("   [foo]: \n      missing.md  \n           'the title'  \n\n[foo]\n", [(9, "missing.md")],
                 id="example 193: a definition spans three lines"),
    pytest.param("[Foo*bar\\]]:missing_(url) 'title (with parens)'\n\n[Foo*bar\\]]\n",
                 [(7, "missing_(url)")], id="example 194: a destination with parentheses"),
    pytest.param("[Foo bar]:\n<missing url>\n'title'\n\n[Foo bar]\n", [(9, "missing url")],
                 id="example 195: a destination in angle brackets on its own line"),
    pytest.param("[foo]: missing.md \"title\" ok\n\n[foo]\n", [],
                 id="example 209: text after the title makes no definition"),
    pytest.param("[foo]: missing.md\n\"title\" ok\n\n[foo]\n", [(8, "missing.md")],
                 id="example 210: a title on the next line followed by text is not part of it"),
    pytest.param("[foo]: <missing.md>(baz)\n\n[foo]\n", [],
                 id="example 201: a title needs space before it"),
    pytest.param("Foo\n[bar]: missing.md\n\n[bar]\n", [],
                 id="example 213: a definition cannot interrupt a paragraph"),
    pytest.param("[foo]: missing.md\nbar\n===\n[foo]\n", [(8, "missing.md")],
                 id="example 215: definitions before a setext heading's text"),
    pytest.param("[foo]: missing-1.md \"foo\"\n[bar]: missing-2.md\n  \"bar\"\n[baz]: missing-3.md\n\n"
                 "[foo],\n[bar],\n[baz]\n", [(10, "missing-1.md"), (11, "missing-2.md"), (12, "missing-3.md")],
                 id="example 217: several definitions in a row"),
    pytest.param("```\n[foo]: missing.md\n```\n\n[foo]\n`[bar]`\n\n[bar]: missing.md\n", [],
                 id="example 212, 6.1: no definition in a fence, no link in a code span"),
    pytest.param("    [foo]: missing.md\n\n[foo]\n", [],
                 id="example 211: a line indented 4 spaces starts no definition"),
    pytest.param("\t[foo]: missing.md\n\n[foo]\n", [],
                 id="2.2: a tab indents a line as 4 spaces do"),
    pytest.param("[a]: one.md\n===\n[b]: missing.md\n\n[b]\n", [],
                 id="example 216: '===' after definitions alone is paragraph text, not a heading"),
    pytest.param("word\n\u00a0\n[foo]: missing.md\n\n[foo]\n", [],
                 id="2.1: a line of U+00A0 is not blank, so it ends no paragraph"),
    pytest.param("[t][ab\n" + " " * 1000 + "cd]\n[ab\n" + " " * 1000 + "cd]\n\n[ab cd]: missing.md\n",
                 [(5, "missing.md"), (8, "missing.md")],
                 id="4.8: the indentation of a continuation line is not label text"),
    pytest.param("[foo]: SKILL.md\n\n[foo] and [ok](SKILL.md)\n", [], id="a target that exists"),
    pytest.param("[a](missing.md) [foo]\n\n[foo]: missing.md\n", [(5, "missing.md")],
                 id="an inline and a reference link to one file on a line are one finding"),
])
def test_links_exist_reads_reference_links_as_commonmark_does(tree, body, expected):
    root = _links_tree(tree, body)
    assert [(f.line, f.message) for f in run(root, ["spec"])] == [
        (line, f"broken link: '{target}'") for line, target in expected]


@pytest.mark.parametrize("body", [
    pytest.param("[a][b]" * 50_000 + "\n\n[b]: #top\n", id="full references"),
    pytest.param("[x][" * 50_000 + "\n", id="labels, none closed"),
    pytest.param(("[" + "a" * 998 + "] ") * 300 + "\n\n[" + "a" * 998 + "]: #top\n",
                 id="long shortcut labels"),
    pytest.param("[a]: #top\n" * 30_000 + "\n[a]\n", id="definitions"),
    pytest.param("[a]: #" + "x" * 200_000 + "\n\n" + "[a] " * 40_000 + "\n",
                 id="a long destination used many times"),
])
def test_links_exist_reads_reference_links_in_linear_time(tree, body):
    root = _links_tree(tree, body)
    start = time.perf_counter()
    assert [f for f in run(root, ["spec"]) if f.id == "repo.links"] == []
    assert time.perf_counter() - start < 2


# Each would take time in the square of its length if a scan restarted at every opener.
@pytest.mark.parametrize("body", [
    pytest.param("".join("[" + "`" * k + "a" for k in range(1, 300)),
                 id="6.1: backtick strings of every length, none closed"),
    pytest.param("`a` " * 50_000, id="6.1: code spans, one after another"),
])
def test_links_exist_scans_code_spans_in_linear_time(tree, body):
    root = _links_tree(tree, body + "\n")
    start = time.perf_counter()
    assert [f for f in run(root, ["spec"]) if f.id == "repo.links"] == []
    assert time.perf_counter() - start < 2


def test_links_exist_skips_code_and_frontmatter_but_not_text_after_them(tree):
    body = ("````markdown\n```\n[in fence](missing-1.md)\n```\n````\n"
            "```\n~~~\n[in fence](missing-2.md)\n```\n"
            "```inline``` is not a fence: [broken](missing-3.md)\n"
            "Use `[label](missing-4.md)` to link.\n")
    rules = [{"id": "repo.links", "kinds": ["skill"], "severity": "error", "message": "broken link",
              "source": "https://example.test", "check": {"type": "links-exist"}}]
    root = tree({".agents/skills/a/SKILL.md": skill("a", "license: see [file](missing-0.md)", body=body),
                 ".skillchecker.yaml": {"version": 1, "rules": rules}})
    assert [(f.id, f.line) for f in run(root, ["spec"]) if f.id == "repo.links"] == [
        ("repo.links", 15)]


def test_name_matches_dir_uses_the_root_name_for_a_skill_at_the_root(tree):
    base = tree({"a/SKILL.md": skill("a"),
                 "a/.skillchecker.yaml": {"version": 1, "kinds": {"skill": ["SKILL.md"]}}})
    assert run(base / "a", ["spec"]) == []


def test_codex_bom_is_only_reported_at_the_start_of_the_file(tree):
    root = tree({".agents/skills/a/SKILL.md": skill("a", body="# A\n\ufeffsecond line\n")})
    assert run(root, ["codex"]) == []


def test_text_absent_shows_invisible_characters_escaped(tree):
    rules = [{"id": "repo.zwsp", "kinds": ["skill"], "severity": "warning", "message": "invisible",
              "source": "https://example.test",
              "check": {"type": "text-absent", "pattern": "\u200b"}}]
    root = tree({".agents/skills/a/SKILL.md": skill("a", body="a\u200bb\n"),
                 ".skillchecker.yaml": {"version": 1, "rules": rules}})
    [finding] = run(root, ["spec"])
    assert finding.message == "invisible: '\\u200b'"


def test_a_file_is_parsed_once_per_yaml_parser(tree, monkeypatch):
    parsed = []
    real = engine.parse_bytes
    monkeypatch.setattr(engine, "parse_bytes",
                        lambda data, parser: parsed.append(parser) or real(data, parser))
    rules = [{"id": "repo.links", "kinds": ["skill"], "severity": "error", "message": "broken link",
              "source": "https://example.test", "check": {"type": "links-exist"}}]
    root = tree({".agents/skills/a/SKILL.md": skill("a"),
                 ".skillchecker.yaml": {"version": 1, "rules": rules}})
    # spec follows strictyaml; the other hosts and the repository rules follow PyYAML.
    run(root, ["spec", "claude-code", "codex", "copilot", "hermes", "vscode"])
    assert sorted(parsed) == ["pyyaml", "strictyaml"]


def test_each_schema_rule_validates_its_own_schema(tree):
    rules = [{"id": f"repo.{key}", "kinds": ["skill"], "severity": "error", "message": key,
              "source": "https://example.test",
              "check": {"type": "schema", "schema": {"required": [key]}}}
             for key in ("owner", "team")]
    root = tree({".agents/skills/a/SKILL.md": skill("a", "owner: alice"),
                 ".skillchecker.yaml": {"version": 1, "allowed-keys": {"skill": ["owner"]},
                                        "rules": rules}})
    assert found(run(root, ["spec"])) == [("repo.team", ".agents/skills/a/SKILL.md", 1)]

def _owners_rule(tree, schema: dict, *lines: str):
    rules = [{"id": "repo.owners", "kinds": ["skill"], "severity": "error", "message": "owners",
              "source": "https://example.test",
              "check": {"type": "schema", "schema": {"properties": {"owners": schema}}}}]
    return tree({".agents/skills/a/SKILL.md": skill("a", "owners:", *lines),
                 ".skillchecker.yaml": {"version": 1, "allowed-keys": {"skill": ["owners"]},
                                        "rules": rules}})


UNCHECKED = (None, engine.SCHEMA_UNCHECKED.message)


@pytest.mark.parametrize("schema, found", [
    ({"patternProperties": {"^[0-9]+$": {"type": "string"}}}, [UNCHECKED]),
    # Each keyword that matches the patterns, met first.
    ({"additionalProperties": {"not": {}}, "patternProperties": {"^[a-z]+$": {}}}, [UNCHECKED]),
    ({"unevaluatedProperties": {"not": {}}, "patternProperties": {"^[a-z]+$": {}}}, [UNCHECKED]),
    # A subschema that names the dialect.
    ({"anyOf": [{"$schema": "https://json-schema.org/draft/2020-12/schema",
                 "patternProperties": {"^[a-z]+$": {}}}]}, [UNCHECKED]),
    # An error found before the stop is dropped: what jsonschema finds first can follow set order.
    ({"properties": {"ok": {"type": "integer"}}, "patternProperties": {"^[a-z]+$": {}}},
     [UNCHECKED]),
])
def test_a_key_a_pattern_cannot_match_is_reported_not_a_crash(tree, schema, found):
    root = _owners_rule(tree, schema, "  ok: x", "  1: 2")
    findings = run(root, ["spec"])
    assert [(f.line, f.message) for f in findings] == found
    # The file, not a key, so the fingerprint does not depend on which key jsonschema met first.
    rule = engine.SCHEMA_UNCHECKED
    assert findings[0].fingerprint == v2(rule.id, ".agents/skills/a/SKILL.md", rule.host, "")
    assert findings[0].severity is Severity.ERROR  # a stopped check fails the run
    assert findings[0].message.endswith("so the schema check stopped; quote such keys")


def test_the_stop_is_reported_once_per_file(tree):
    # Three schemas, each stopped by another key.
    rules = [{"id": f"repo.{name}", "kinds": ["skill"], "severity": "error", "message": name,
              "source": "https://example.test",
              "check": {"type": "schema", "schema": {"properties": {name: {
                  "patternProperties": {"^[a-z]+$": {}}}}}}}
             for name in ("one", "two", "three")]
    root = tree({".agents/skills/a/SKILL.md": skill("a", "one: {1: x}", "two: {true: x}",
                                                    "three: {null: x}"),
                 ".agents/skills/b/SKILL.md": skill("b", "one: {1: x}"),
                 ".skillchecker.yaml": {"version": 1, "rules": rules,
                                        "allowed-keys": {"skill": ["one", "two", "three"]}}})
    assert [(f.id, f.path, f.line) for f in run(root, ["claude-code"])
            if f.id.startswith("repo.")] == [
        ("repo.schema-unchecked", ".agents/skills/a/SKILL.md", None),
        ("repo.schema-unchecked", ".agents/skills/b/SKILL.md", None)]


def test_a_host_schema_reports_the_stop_alone_and_with_a_rule(tree):
    files = {".agents/skills/a/SKILL.md": skill("a", "1: x")}
    for host in ("acme", "beta"):
        files[f"hosts/{host}/profile.yaml"] = (f"host: {host}\ntitle: {host}\nkinds:\n  skill:\n"
                                               "    schema: skill.schema.json\n    rules: []\n")
        files[f"hosts/{host}/skill.schema.json"] = '{"patternProperties": {"^[a-z]+$": {}}}'
    root = tree({**files, ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}})
    assert [(f.id, f.line) for f in run(root, ["acme"])] == [("repo.schema-unchecked", None)]
    assert [(f.id, f.line) for f in run(root, ["acme", "beta"])] == [
        ("repo.schema-unchecked", None)]
    rules = [{"id": "repo.keys", "kinds": ["skill"], "severity": "error", "message": "keys",
              "source": "https://example.test",
              "check": {"type": "schema", "schema": {"patternProperties": {"^[a-z]+$": {}}}}}]
    root = tree({".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"], "rules": rules}})
    assert [(f.id, f.line) for f in run(root, ["acme"])] == [("repo.schema-unchecked", None)]


@pytest.mark.parametrize("call", ["raise", "compile", "escape", "search-value", "search-list",
                                  "search-key", "another-instance"])
def test_a_type_error_that_is_not_jsonschema_searching_a_key_is_raised(call):
    # Each call raises in the frame that holds the frontmatter, with keys that are not strings,
    # as `instance`; the value 1 equals the key true.
    class Raising:
        def iter_errors(self, instance):
            if call == "raise":
                raise TypeError("not from a key")
            if call == "compile":
                re.compile(None)
            if call == "escape":
                re.escape(1)
            if call == "search-value":
                re.search("x", instance["number"])
            if call == "search-list":
                re.search("x", instance["list"])
            if call == "search-key":  # not jsonschema
                re.search("x", next(key for key in instance if key is None))
            if call == "another-instance":  # jsonschema, but not on the frontmatter
                Draft202012Validator({"patternProperties": {"x": {}}}).validate({1: "x"})
            yield
    doc = parse_bytes(b"---\nname: a\nnull: x\ntrue: x\nnumber: 1\nlist: []\n---\n", "pyyaml")
    with pytest.raises(TypeError) as raised:
        list(engine._schema_errors(Raising(), doc, frozenset(), "SKILL.md"))
    assert "unhashable" not in str(raised.value)  # the validator's own error


@pytest.mark.parametrize("schema, line, found", [
    # From 0.11.0 the path holds the null key, owners.None, and its line (#283).
    ({"additionalProperties": {"type": "string"}}, "  null: 2",
     [(5, "'***' (11 characters) (type)")]),
    ({"allOf": [{"propertyNames": {"type": "string"}, "additionalProperties": {"type": "string"}}],
      "unevaluatedProperties": {"not": {}}}, "  1: x",
     [(4, "owners (unevaluatedProperties)"), (5, "'***' (1 characters)")]),
])
def test_a_schema_without_patterns_checks_a_key_that_is_not_a_string_as_before(tree, schema, line,
                                                                               found):
    # The findings of 0.7.0, and fingerprints over what each shows.
    findings = run(_owners_rule(tree, schema, line), ["spec"])
    assert [(f.line, f.message) for f in findings] == [
        (n, f"owners: {detail}") for n, detail in found]
    assert [f.fingerprint for f in findings] == _v2_of_shown(findings)


def test_a_schema_finding_through_a_null_key_shows_it_and_its_line(tree):
    # The null key is shown as str() shows each key, so as None (#283).
    findings = run(_owners_rule(tree, {"additionalProperties": {
        "type": "object", "additionalProperties": {"type": "string"}}},
        "  null:", "    x: 0", "  x: 0"), ["spec"])
    assert [(f.line, f.message) for f in findings] == [
        (6, "owners: 'owne***' (13 characters) (type)"), (7, "owners: '***' (8 characters) (type)")]
    assert [f.fingerprint for f in findings] == _v2_of_shown(findings)


def _v2_of_shown(findings) -> list[str]:
    """Each finding's v2, written out from the detail its message shows, numbered in order."""
    seen: dict[str, int] = {}
    prints = []
    for f in findings:
        shown = f.message.split(": ", 1)[1]
        seen[shown] = seen.get(shown, 0) + 1
        prints.append(v2(f.id, f.path, f.host, shown, seen[shown]))
    return prints


def test_a_pattern_that_is_not_a_string_is_a_config_error(tree):
    root = _owners_rule(tree, {"patternProperties": {1: {}}}, "  ok: x")
    with pytest.raises(ConfigError, match="patternProperties: 1 is not a string"):
        run(root, ["spec"])


@pytest.mark.parametrize("schema, lines", [
    ({"dependentSchemas": {None: {"properties": {"propertyNames": {"enum": ["ok"]}}}}},
     ["  null: 1", "  propertyNames: {k: v}"]),
    ({"properties": {None: {"patternProperties": {"patternProperties": {"enum": ["ok"]}}}}},
     ["  null: {private-patternProperties-key: bad}"]),
])
def test_a_null_name_is_a_config_error(tree, schema, lines):
    root = _owners_rule(tree, schema, *lines)
    with pytest.raises(ConfigError, match="a null name is not supported"):
        run(root, ["spec"])


_ALL_F = "0x" + "f" * 300  # 2**1200 - 1, past the float range and a multiple of 3
_HUGE = int(_ALL_F, 16)
_DIALECT = "https://json-schema.org/draft/2020-12/schema"


def _x_rule(tree, schema: dict, value: str):
    rules = [{"id": "repo.x", "kinds": ["skill"], "severity": "error", "message": "x",
              "source": "https://example.test", "check": {"type": "schema", "schema": schema}}]
    return tree({".agents/skills/a/SKILL.md": skill("a", f"x: {value}"),
                 ".skillchecker.yaml": {"version": 1, "allowed-keys": {"skill": ["x"]},
                                        "rules": rules}})


@pytest.mark.parametrize("multiple, value, found", [
    # Values that do not fit a float, which jsonschema's multipleOf converts them to.
    (1.5, _ALL_F, False),
    (1.5, "-" + _ALL_F, False),
    (1.5, _ALL_F[:-1] + "e", True),
    (0.5, _ALL_F, False),
    (_HUGE, "1.5", True),
    (_HUGE, "0.0", False),
    # Not a number, so no multiple of one, as jsonschema finds under an integer multipleOf.
    (1.5, ".inf", True),
    (1.5, "-.inf", True),
    (1.5, ".nan", True),
    (_HUGE, ".inf", True),
    # Values jsonschema checks: its results, float rounding included, are kept.
    (1.5, "6", False),
    (1.5, "7", True),
    (0.1, "0.3", True),
    (0.1, "100000000000000000000", False),
    (3, ".inf", True),
    (_HUGE, _ALL_F, False),
], ids=lambda v: str(v).replace(str(_HUGE), "2**1200-1").replace("f" * 299, "f*299")[:16])
def test_multiple_of_checks_a_number_a_float_cannot_hold(tree, multiple, value, found):
    for schema in ({"properties": {"x": {"multipleOf": multiple}}},
                   # A subschema that names the dialect, which jsonschema would validate by its
                   # own class.
                   {"allOf": [{"$schema": _DIALECT,
                               "properties": {"x": {"multipleOf": multiple}}}]}):
        findings = [(f.id, f.line, f.message) for f in run(_x_rule(tree, schema, value), ["spec"])]
        assert findings == ([("repo.x", 4, "x: x (multipleOf)")] if found else [])


@pytest.mark.parametrize("multiple", [float("inf"), float("nan")])
def test_a_multiple_of_that_is_not_finite_is_a_config_error(tree, multiple):
    root = _x_rule(tree, {"properties": {"x": {"multipleOf": multiple}}}, "1")
    with pytest.raises(ConfigError, match="multipleOf: (inf|nan) is not a finite number"):
        run(root, ["spec"])


@pytest.mark.parametrize("value, found", [
    # More decimal digits than Python prints by default, which the error message must handle.
    ("0x" + "f" * 3899 + "e", [("host.acme.x", 4, "x: x (multipleOf)")]),
    ("0x" + "f" * 3900, []),
])
def test_a_host_schema_checks_multiple_of_on_a_number_a_float_cannot_hold(
        tree, default_int_digit_limit, value, found):
    profile = ("host: acme\ntitle: Acme\nkinds:\n  skill:\n    schema: skill.schema.json\n"
               "    rules:\n      - id: host.acme.x\n        severity: error\n        message: x\n"
               "        source: https://example.test\n")
    schema = ('{"properties": {"x": {"$schema": "%s", "multipleOf": 1.5, '
              '"x-rule": "host.acme.x"}}}' % _DIALECT)
    root = tree({"hosts/acme/profile.yaml": profile, "hosts/acme/skill.schema.json": schema,
                 ".agents/skills/a/SKILL.md": skill("a", f"x: {value}"),
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}})
    assert [(f.id, f.line, f.message) for f in run(root, ["acme"])] == found


def test_a_host_schema_that_is_true_checks_nothing(tree):
    profile = "host: acme\ntitle: Acme\nkinds:\n  skill:\n    schema: s.json\n    rules: []\n"
    root = tree({"hosts/acme/profile.yaml": profile, "hosts/acme/s.json": "true",
                 ".agents/skills/a/SKILL.md": skill("a", "x: 1"),
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}})
    assert run(root, ["acme"]) == []


@pytest.mark.parametrize("value, found", [("{}", True), (f"{{$schema: '{_DIALECT}'}}", False)])
def test_a_literal_that_an_alias_shares_with_a_subschema_keeps_its_dialect(tree, value, found):
    config = ("version: 1\nallowed-keys: {skill: [x, y]}\nrules:\n- id: repo.x\n  kinds: [skill]\n"
              "  severity: error\n  message: x\n  source: https://example.test\n  check:\n"
              "    type: schema\n    schema:\n      properties:\n"
              f"        x: &s {{$schema: '{_DIALECT}'}}\n        y: {{const: *s}}\n")
    root = tree({".agents/skills/a/SKILL.md": skill("a", f"y: {value}"),
                 ".skillchecker.yaml": config})
    assert [(f.id, f.message) for f in run(root, ["spec"]) if f.id == "repo.x"] == (
        [("repo.x", "x: y (const)")] if found else [])


def test_a_subschema_that_aliases_share_is_kept_once(tree):
    # A rule keeps its schema while the config lives: one copy per alias would grow
    # exponentially with nested aliases.
    config = ("version: 1\nrules:\n- id: repo.x\n  kinds: [skill]\n  severity: error\n"
              "  message: x\n  source: https://example.test\n  check:\n    type: schema\n"
              f"    schema:\n      properties:\n        a: &s {{$schema: '{_DIALECT}'}}\n"
              "        b: *s\n")
    (rule,) = {r.id: r for rules in load_config(tree({".skillchecker.yaml": config})).rules.values()
               for r in rules}.values()
    properties = rule.check["schema"]["properties"]
    assert properties["a"] is properties["b"] and "$schema" not in properties["a"]


@pytest.mark.parametrize("where", ["config", "host", "pack"])
def test_a_schema_rule_builds_its_validator_once_per_config(tree, monkeypatch, tmp_path, where):
    schema = {"required": ["owner"]}
    built = []
    real = engine.SchemaValidator.__init__
    monkeypatch.setattr(engine.SchemaValidator, "__init__", lambda self, *args, **kwargs:
                        built.append(args[0] if args else kwargs["schema"])
                        or real(self, *args, **kwargs))
    ids = {"config": "repo.owner", "host": "host.acme.owner", "pack": "pack.owner"}
    rule = {"id": ids[where], "severity": "error", "message": "owner",
            "source": "https://example.test", "check": {"type": "schema", "schema": schema}}
    files = {".agents/skills/a/SKILL.md": skill("a")}
    raw = {"version": 1, "kinds": KINDS, "hosts": ["spec"]}
    if where == "config":
        raw["rules"] = [{**rule, "kinds": ["skill", "agent"]}]
    elif where == "host":
        files["hosts/acme/profile.yaml"] = yaml.safe_dump({
            "host": "acme", "title": "acme", "kinds": {"skill": {"rules": [rule]}}})
        raw.update({"hosts": ["acme"], "host-dirs": ["hosts"]})
    else:
        (tmp_path / "packs").mkdir()
        (tmp_path / "packs" / "pack.yaml").write_text(
            yaml.safe_dump({"rules": [{**rule, "kinds": ["skill", "agent"]}]}), encoding="utf-8")
        monkeypatch.setattr(config_module, "PACKS", tmp_path / "packs")
        raw["rule-packs"] = ["pack"]
    root = tree({**files, ".skillchecker.yaml": raw})
    config = load_config(root)
    profiles = load_profiles([root / "hosts"] if where == "host" else [])
    assert built.count(schema) == 1
    for _ in range(2):
        findings, _, _ = engine.lint(root, config, profiles)
        assert [f.id for f in findings] == [rule["id"]]
    assert built.count(schema) == 1


def test_a_schema_rule_builds_its_own_validator_with_the_formats():
    # A validator built elsewhere could skip the format checker and pass any `format`.
    check = {"type": "schema", "schema": {"properties": {"name": {"format": "agentskills-name"}}}}
    rule = Rule("repo.x", "repo", Severity.ERROR, "https://example.test", "x", check)
    assert [rule.validator.is_valid({"name": name}) for name in ("a-b", "A_B")] == [True, False]
    with pytest.raises(TypeError):
        Rule("repo.x", "repo", Severity.ERROR, "https://example.test", "x", check,
             Draft202012Validator(check["schema"]))
    other = {"type": "schema", "schema": {"required": ["owner"]}}
    replaced = dataclasses.replace(rule, check=other).validator
    assert [replaced.is_valid(doc) for doc in ({}, {"owner": "x"})] == [False, True]
    assert dataclasses.replace(rule, check=None).validator is None


def _schema_rule(schema: dict) -> dict:
    return {"id": "repo.owners", "kinds": ["skill"], "severity": "error", "message": "m",
            "source": "https://example.test", "check": {"type": "schema", "schema": schema}}


_ENUM_OK = {"enum": ["ok"]}


@pytest.mark.parametrize("schema, frontmatter, found", [
    ({"properties": {"propertyNames": _ENUM_OK}}, "propertyNames: skc_FAKE_0123456789abcdefABCDEF",
     [(4, "m: propertyNames (enum)")]),
    ({"properties": {"propertyNames": _ENUM_OK}}, "propertyNames: {k: v}",
     [(4, "m: propertyNames (enum)")]),
    ({"properties": {"propertyNames": _ENUM_OK}}, "propertyNames: [1]",
     [(4, "m: propertyNames (enum)")]),
    ({"dependentSchemas": {"propertyNames": {"required": ["x"]}}}, "propertyNames: 1",
     [(1, "m: 'x' is a required property")]),
    # A field a pattern matches is the file's choice, so it is redacted.
    ({"patternProperties": {"propertyNames": _ENUM_OK}}, "propertyNames: {k: v}",
     [(4, "m: 'prop***' (13 characters) (enum)")]),
    # The keyword still names the key it rejects, below a field of that name too.
    ({"properties": {"propertyNames": {"propertyNames": _ENUM_OK}}}, "propertyNames: {k: v}",
     [(4, "m: '***' (1 characters)")]),
])
def test_a_field_named_property_names_is_not_taken_for_the_keyword(tree, schema, frontmatter,
                                                                   found):
    root = tree({".agents/skills/a/SKILL.md": skill("a", frontmatter),
                 ".skillchecker.yaml": {"version": 1, "rules": [_schema_rule(schema)]}})
    assert [(f.line, f.message) for f in run(root, ["spec"]) if f.id == "repo.owners"] == found


def test_keys_1_and_quoted_1_give_findings_with_two_fingerprints(tree):
    # PyYAML keeps the int key 1 and the string key '1' apart.
    schema = {"properties": {"owners": {"additionalProperties": {
        "properties": {"owner": {"type": "string"}}}}}}
    root = tree({".agents/skills/a/SKILL.md": skill(
                     "a", "owners:", "  1:", "    owner: 2", "  '1':", "    owner: 2", "  2:",
                     "    owner: 2"),
                 ".skillchecker.yaml": {"version": 1, "rules": [_schema_rule(schema)]}})
    found = {f.line: f for f in run(root, ["spec"]) if f.id == "repo.owners"}
    assert found.keys() == {6, 8, 10}
    assert found[6].fingerprint != found[8].fingerprint


def test_keys_1_and_quoted_1_on_one_line_give_two_findings(tree):
    # A string key spelled like the int key's tag gives a finding of its own too.
    schema = {"properties": {"owners": {"propertyNames": {"not": {}}}}}
    frontmatter = "owners: {1: x, '1': x, 2: x, '!!int 1': x}"
    root = tree({".agents/skills/a/SKILL.md": skill("a", frontmatter),
                 ".skillchecker.yaml": {"version": 1, "rules": [_schema_rule(schema)]}})
    found = [f for f in run(root, ["spec"]) if f.id == "repo.owners"]
    assert len(found) == len({f.fingerprint for f in found}) == 4


def test_a_key_under_keys_1_and_quoted_1_that_fails_property_names_gets_two_fingerprints(tree):
    schema = {"properties": {"owners": {"additionalProperties": {"propertyNames": {"not": {}}}}}}
    root = tree({".agents/skills/a/SKILL.md": skill(
                     "a", "owners:", "  1:", "    x: 0", "  '1':", "    x: 0"),
                 ".skillchecker.yaml": {"version": 1, "rules": [_schema_rule(schema)]}})
    found = {f.line: f for f in run(root, ["spec"]) if f.id == "repo.owners"}
    assert found.keys() == {6, 8}
    assert found[6].fingerprint != found[8].fingerprint


_LEAVES = {"properties": {"owners": {"additionalProperties": {
    "additionalProperties": {"type": "string"}}}}}
_NO_KEYS = {"propertyNames": {"not": {}}}


@pytest.mark.parametrize("schema, frontmatter, count", [
    # Under the int key 1, the int key 1 and the string key '!!int 1' are told apart.
    (_LEAVES, "owners: {1: {1: 0, '1': 0, '!!int 1': 0}, '1': {}}", 3),
    # The schema's int key 1 finds the document's key true, whose text is that of 'True'.
    ({"properties": {"owners": {"properties": {1: _NO_KEYS, "True": _NO_KEYS}}}},
     "owners: {true: {x: 0}, 'True': {x: 0}}", 2),
])
def test_findings_under_keys_that_differ_only_in_type_get_distinct_fingerprints(
        tree, schema, frontmatter, count):
    root = tree({".agents/skills/a/SKILL.md": skill("a", frontmatter),
                 ".skillchecker.yaml": {"version": 1, "rules": [_schema_rule(schema)]}})
    found = [f for f in run(root, ["spec"]) if f.id == "repo.owners"]
    assert len(found) == len({f.fingerprint for f in found}) == count


@pytest.mark.parametrize("schema, frontmatter, count", [
    # The null key and the key 'None' show alike, as None.
    ({"properties": {"owners": {"additionalProperties": {
        "properties": {"x": {"type": "string"}}}}}},
     "owners: {null: {x: 0}, 'None': {x: 0}}", 2),
    # The path holds the schema's int key, an object equal to the document's key, not it.
    ({"properties": {"owners": {"properties": {1000: {"type": "string"}}}}},
     "owners: {1000: 12345}", 1),
    # The finding's path, owners > null > 1, leads through the null key's mapping, not key 1's.
    (_LEAVES, "owners: {null: {1: 0}, 1: {}, '1': {}}", 1),
])
def test_a_key_that_is_not_a_string_alone_with_its_text_gets_a_fingerprint_of_what_it_shows(
        tree, schema, frontmatter, count):
    root = tree({".agents/skills/a/SKILL.md": skill("a", frontmatter),
                 ".skillchecker.yaml": {"version": 1, "rules": [_schema_rule(schema)]}})
    found = [f for f in run(root, ["spec"]) if f.id == "repo.owners"]
    assert len(found) == count
    assert [f.fingerprint for f in found] == _v2_of_shown(found)
