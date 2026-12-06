"""Host rule data checked against its cited sources, one test per behaviour."""
import os

from helpers import skill
from skillchecker.cli import run


def found(findings):
    return sorted((f.id, f.path, f.line) for f in findings)


SKILL_A = ".agents/skills/a/SKILL.md"


# --- spec: the reference parser and validator (agentskills/agentskills skills-ref) ----------

def test_spec_accepts_a_lowercase_unicode_name_and_rejects_an_uppercase_one(tree):
    # Two names that differ in more than case: macOS file systems would make them one directory.
    lower, upper = "caf\u00e9", "\u00c9clair"
    root = tree({f".agents/skills/{lower}/SKILL.md": skill(lower),
                 f".agents/skills/{upper}/SKILL.md": skill(upper)})
    assert found(run(root, ["spec"])) == [("spec.name-format", f".agents/skills/{upper}/SKILL.md", 2)]


def test_spec_rejects_a_blank_description(tree):
    root = tree({SKILL_A: "---\nname: a\ndescription: \"  \"\n---\n# A\n"})
    assert found(run(root, ["spec"])) == [("spec.description-empty", SKILL_A, 3)]


def test_spec_name_length_and_directory_checks_strip_and_nfkc_normalize(tree):
    ligatures = "\ufb03" * 30  # 30 characters, 90 after NFKC ('ffi' each)
    long_skill = f".agents/skills/{ligatures}/SKILL.md"
    root = tree({SKILL_A: skill('" a "'),
                 ".agents/skills/\ufb01/SKILL.md": skill("fi"),  # the directory normalizes to 'fi'
                 long_skill: skill(ligatures)})
    assert found(run(root, ["spec"])) == [("spec.name-max-length", long_skill, 2)]


def test_spec_reads_scalars_as_strings_like_the_reference_parser(tree):
    root = tree({".agents/skills/on/SKILL.md": skill("on", "metadata:", "  version: 1.0", "  1: one")})
    assert run(root, ["spec"]) == []


def test_spec_rejects_the_yaml_strictyaml_rejects(tree):
    cases = {"flow-map": ("{name: a, description: Use when x.}", 2),
             "flow-list": ("name: a\ndescription: Use when x.\nmetadata:\n  tags: [x]", 5),
             "anchor": ("name: &n a\ndescription: Use when x.", 2),
             "tag": ("name: a\ndescription: !!str Use when x.", 3)}
    root = tree({f".agents/skills/{label}/SKILL.md": f"---\n{fm}\n---\n# A\n"
                 for label, (fm, _) in cases.items()})
    assert found(run(root, ["spec"])) == sorted(
        ("spec.frontmatter-yaml", f".agents/skills/{label}/SKILL.md", line)
        for label, (_, line) in cases.items())
    assert [f.id for f in run(root, ["hermes"])] == ["host.hermes.name-matches-dir"] * 4


def test_spec_needs_the_file_to_start_with_the_fence_hermes_allows_a_bom(tree):
    root = tree({SKILL_A: "\ufeff" + skill("a")})
    assert found(run(root, ["spec", "hermes"])) == [("spec.missing-frontmatter", SKILL_A, 1)]


def test_spec_name_type_still_rejects_a_list(tree):
    root = tree({SKILL_A: "---\nname:\n  - a\ndescription: Use when x.\n---\n# A\n"})
    assert found(run(root, ["spec"])) == [("spec.name-type", SKILL_A, 2)]


def test_spec_compatibility_type_and_length_are_separate_rules(tree):
    b = ".agents/skills/b/SKILL.md"
    root = tree({SKILL_A: skill("a", "compatibility:", "  - linux"),
                 b: skill("b", "compatibility: " + "x" * 501)})
    assert found(run(root, ["spec"])) == [("spec.compatibility-length", b, 4),
                                          ("spec.compatibility-type", SKILL_A, 4)]


def test_spec_warns_at_500_lines(tree):
    root = tree({SKILL_A: skill("a", body="x\n" * 495)})  # 4 + 495 = 499 lines
    assert run(root, ["spec"]) == []
    root = tree({SKILL_A: skill("a", body="x\n" * 496)})
    assert found(run(root, ["spec"])) == [("spec.skill-md-max-lines", SKILL_A, 500)]


# --- skill locations -------------------------------------------------------------------------

def test_a_skill_md_is_checked_wherever_it_lives(tree):
    root = tree({"my-skill/SKILL.md": "no frontmatter\n"})
    assert found(run(root, ["spec"])) == [("spec.missing-frontmatter", "my-skill/SKILL.md", 1)]
    assert found(run(root / "my-skill", ["spec"])) == [("spec.missing-frontmatter", "SKILL.md", 1)]


def test_a_lint_root_inside_a_skills_folder_keeps_the_skills_location(tree):
    root = tree({".agents/skills/a/SKILL.md": skill("a")})
    for sub in (".agents/skills", ".agents/skills/a"):
        assert run(root / sub, ["spec", "codex", "copilot", "hermes"]) == [], sub


def test_location_matching_stops_at_the_nearest_directory_holding_git(tree):
    base = tree({"repo/.git/HEAD": "ref: refs/heads/main\n",
                 "repo/.agents/skills/a/SKILL.md": skill("a"),
                 # A checkout (a worktree: .git is a file) inside another tree's skills folder.
                 ".agents/skills/checkout/.git": "gitdir: /elsewhere\n",
                 ".agents/skills/checkout/a/SKILL.md": skill("a")})
    assert run(base / "repo/.agents/skills", ["hermes"]) == []
    assert found(run(base / ".agents/skills/checkout", ["hermes"])) == [
        ("host.hermes.not-in-root", "a/SKILL.md", None)]


def test_codex_and_hermes_check_a_skill_in_a_grouping_folder(tree):
    rel = ".agents/skills/group/a/SKILL.md"
    root = tree({rel: "---\nname: a\n---\n# A\n"})
    assert found(run(root, ["codex", "hermes"])) == [
        ("host.codex.description-required", rel, 1), ("host.hermes.required-field", rel, 1)]


def test_codex_does_not_load_a_skill_below_its_scan_depth(tree):
    rel = ".agents/skills/1/2/3/4/5/6/a/SKILL.md"
    root = tree({rel: skill("a")})
    assert found(run(root, ["codex"])) == [("host.codex.not-in-root", rel, None)]


def test_codex_skips_a_linked_skill_md_but_follows_a_linked_folder(tree):
    root = tree({"shared/a.md": skill("a"), "shared/b/SKILL.md": skill("b")})
    (root / ".agents/skills/a").mkdir(parents=True)
    os.symlink("../../../shared/a.md", root / ".agents/skills/a/SKILL.md")
    os.symlink("../../shared/b", root / ".agents/skills/b")
    assert found(run(root, ["codex"])) == [
        ("host.codex.not-in-root", "shared/b/SKILL.md", None),
        ("host.codex.symlink-file", ".agents/skills/a/SKILL.md", None)]


def test_claude_code_loads_nested_project_skills_but_not_grouped_ones(tree):
    root = tree({"pkg/.claude/skills/a/SKILL.md": skill("a"),
                 ".claude/skills/group/b/SKILL.md": skill("b")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.not-in-root", ".claude/skills/group/b/SKILL.md", None)]


def test_claude_code_loads_the_skills_of_a_plugin(tree):
    # Claude Code skips the root SKILL.md of a plugin that has a skills/ folder.
    root = tree({"plugins/p/.claude-plugin/plugin.json": '{"name": "p"}\n',
                 "plugins/p/skills/a/SKILL.md": skill("a"),
                 "plugins/p/SKILL.md": skill("p"),
                 "not-a-plugin/skills/b/SKILL.md": skill("b")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.not-in-root", "not-a-plugin/skills/b/SKILL.md", None),
        ("host.claude-code.not-in-root", "plugins/p/SKILL.md", None)]


def test_claude_code_finds_a_plugin_by_a_manifest_it_does_not_read(tree):
    big = '{"name": "p", "description": "' + "x" * (1 << 20) + '"}\n'  # valid, over 1 MiB
    root = tree({"plugins/p/.claude-plugin/plugin.json": big,
                 "plugins/p/skills/a/SKILL.md": skill("a")})
    assert run(root, ["claude-code"]) == []


def test_claude_code_reads_a_plugin_manifest_only_inside_the_root(tree):
    base = tree({"outside/plugin.json": '{"name": "p"}\n',
                 "root/plugins/p/skills/a/SKILL.md": skill("a")})
    (base / "root/plugins/p/.claude-plugin").mkdir()
    os.symlink(base / "outside/plugin.json", base / "root/plugins/p/.claude-plugin/plugin.json")
    assert found(run(base / "root", ["claude-code"])) == [
        ("host.claude-code.not-in-root", "plugins/p/skills/a/SKILL.md", None)]


def test_copilot_loads_agents_from_a_package_directory(tree):
    root = tree({"pkg/.github/agents/a.agent.md": "---\ndescription: Reviews.\n---\nBody\n",
                 "pkg/.claude/agents/b.agent.md": "---\ndescription: Reviews.\n---\nBody\n"})
    assert run(root, ["copilot"]) == []


def test_copilot_loads_package_skills_and_plain_md_agents(tree):
    root = tree({"pkg/.github/skills/a/SKILL.md": skill("a"),
                 "pkg/.github/agents/team/r.md": "---\ndescription: Reviews.\nsidekick:\n"
                                                 "  triggers:\n    - session.context_changed\n---\nBody\n",
                 "pkg/.github/agents/bad.md": "---\nname: bad\n---\nBody\n"})
    assert found(run(root, ["copilot"])) == [
        ("host.copilot.agent-required-field", "pkg/.github/agents/bad.md", 1)]


def test_copilot_finds_plain_md_agents_when_the_lint_root_is_an_agents_folder(tree):
    bad = "---\nname: bad\n---\nBody\n"
    root = tree({".github/agents/team/bad.md": bad, ".claude/agents/bad.md": bad,
                 "docs/bad.md": bad})
    for sub, rel in ((".github/agents", "team/bad.md"), (".github/agents/team", "bad.md"),
                     (".claude/agents", "bad.md")):
        assert found(run(root / sub, ["copilot"])) == [
            ("host.copilot.agent-required-field", rel, 1)], sub
    assert run(root / "docs", ["copilot"]) == []  # plain Markdown elsewhere is not an agent


# --- copilot agent fields --------------------------------------------------------------------

def test_copilot_agent_fields_follow_the_cli_reference_table(tree):
    rel = ".github/agents/a.agent.md"
    root = tree({rel: "---\ndescription: []\nmodels: [a, b]\nmodelPolicy: required\n"
                      "reasoningEffort: high\n---\nBody\n"})
    assert found(run(root, ["copilot"])) == [("host.copilot.agent-description-type", rel, 2)]


def test_copilot_reports_a_typed_key_at_its_line(tree):
    rel = ".github/agents/a.agent.md"
    root = tree({rel: "---\ndescription: Reviews.\non: yes\n---\nBody\n"})  # YAML 1.1: on is true
    assert found(run(root, ["copilot"])) == [("host.copilot.agent-unknown-key", rel, 3)]


# --- claude-code subagents ------------------------------------------------------------------

def agent(name: str = "a", *extra: str) -> str:
    head = ([f"name: {name}"] if name else []) + ["description: Reviews code."] + list(extra)
    return "---\n" + "\n".join(head) + "\n---\nYou review code.\n"


def test_claude_code_loads_subagents_from_any_agents_folder_and_its_subfolders(tree):
    root = tree({".claude/agents/a.md": agent("a"), ".claude/agents/review/b.md": agent("b"),
                 "pkg/.claude/agents/c.md": agent("c"), ".github/agents/d.agent.md": agent("d")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.agent-not-in-root", ".github/agents/d.agent.md", None)]


def test_claude_code_treats_a_subagent_file_without_a_name_as_documentation(tree):
    # No frontmatter, or an opening '---' below line 1, reads as no frontmatter and no name.
    root = tree({".claude/agents/README.md": "# Our agents\n",
                 ".claude/agents/late.md": "\n" + agent("late"),
                 ".claude/agents/nameless.md": agent("")})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["claude-code"]))
    assert got == [("host.claude-code.agent-name-required", rel, 1, "warning")
                   for rel in (".claude/agents/README.md", ".claude/agents/late.md",
                               ".claude/agents/nameless.md")]


def test_claude_code_skips_a_named_subagent_without_a_description(tree):
    root = tree({".claude/agents/a.md": "---\nname: a\n---\nYou review code.\n"})
    got = [(f.id, f.line, f.severity.value) for f in run(root, ["claude-code"])]
    assert got == [("host.claude-code.agent-description-required", 1, "error")]


def test_claude_code_skips_a_subagent_whose_name_starts_with_a_hyphen_or_holds_a_colon(tree):
    root = tree({".claude/agents/a.md": agent("-a"), ".claude/agents/b.md": agent("p:b"),
                 ".claude/agents/c.md": agent("c-1.v2_x")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.agent-name-format", ".claude/agents/a.md", 2),
        ("host.claude-code.agent-name-format", ".claude/agents/b.md", 2)]


def test_claude_code_skips_a_subagent_name_over_256_characters(tree):
    root = tree({".claude/agents/a.md": agent("a" * 256), ".claude/agents/b.md": agent("b" * 257)})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.agent-name-max-length", ".claude/agents/b.md", 2)]


def test_claude_code_skips_a_subagent_whose_frontmatter_does_not_parse(tree):
    root = tree({".claude/agents/a.md": "---\nname: a\ndescription: [x\n---\nBody\n"})
    assert [f.id for f in run(root, ["claude-code"])] == ["host.claude-code.agent-frontmatter-yaml"]


def test_claude_code_accepts_every_documented_subagent_field(tree):
    root = tree({".claude/agents/a.md": agent(
        "a", "tools: Read, Grep, Bash", "disallowedTools:", "  - Write", "model: sonnet",
        "permissionMode: manual", "maxTurns: 5", "autoCompactWindow: 100000", "skills:",
        "  - review", "mcpServers:", "  - slack", "hooks: {}", "memory: project",
        "background: true", "omitClaudeMd: true", "effort: xhigh", "isolation: worktree",
        "color: cyan", "initialPrompt: Start.", "experimental:", "  cacheTtl: 1h")})
    assert run(root, ["claude-code"]) == []


def test_claude_code_warns_on_a_subagent_field_it_ignores(tree):
    rel = ".claude/agents/a.md"
    root = tree({rel: agent("a", "max-turns: 5", "user-invocable: false")})
    got = sorted((f.id, f.line, f.severity.value) for f in run(root, ["claude-code"]))
    assert got == [("host.claude-code.agent-unknown-key", 4, "warning"),
                   ("host.claude-code.agent-unknown-key", 5, "warning")]


def test_claude_code_warns_on_a_subagent_field_value_outside_the_reference(tree):
    rel = ".claude/agents/a.md"
    values = ["tools: 3", "disallowedTools: {Bash: x}", "model: 4", "permissionMode: ask",
              "autoCompactWindow: 99999", "memory: global", "effort: extreme",
              "isolation: container", "color: black", "experimental: 1h"]
    root = tree({rel: agent("a", *values)})
    got = sorted((f.id, f.line, f.severity.value) for f in run(root, ["claude-code"]))
    assert got == [("host.claude-code.agent-field-value", line, "warning")
                   for line in range(4, 4 + len(values))]


# --- codex: AGENTS.md ------------------------------------------------------------------------

def test_codex_truncates_an_agents_md_over_the_default_32_kib_budget(tree):
    root = tree({"AGENTS.md": "x" * 32767 + "\n", "pkg/AGENTS.md": "x" * 32768 + "\n"})
    got = [(f.id, f.path, f.line, f.severity.value) for f in run(root, ["codex"])]
    assert got == [("host.codex.agents-md-max-bytes", "pkg/AGENTS.md", None, "warning")]


def test_codex_skips_an_empty_or_whitespace_only_agents_md(tree):
    root = tree({"AGENTS.md": "", "a/AGENTS.md": " \n\t\n", "b/AGENTS.md": "# Notes\n",
                 "c/AGENTS.md": "x"})
    (root / "c/AGENTS.md").write_bytes(b"\xff\xfe")  # not UTF-8: text Codex reads lossily
    assert found(run(root, ["codex"])) == [("host.codex.agents-md-empty", "AGENTS.md", None),
                                           ("host.codex.agents-md-empty", "a/AGENTS.md", None)]


def test_codex_reads_agents_override_md_instead_of_agents_md_in_the_same_folder(tree):
    root = tree({"AGENTS.md": "# Root\n", "AGENTS.override.md": "",  # an empty one still wins
                 "a/AGENTS.md": "# A\n", "a/AGENTS.override.md/x": "a folder, not a file\n",
                 "b/AGENTS.md": "# B\n", "AGENTS.override.md.bak": "# Old\n"})
    assert found(run(root, ["codex"])) == [("host.codex.agents-md-overridden", "AGENTS.md", None)]


# --- hermes: the write validator and the advisory linter -------------------------------------

def test_hermes_rejects_on_write_a_description_over_60_and_an_empty_body(tree):
    root = tree({SKILL_A: "---\nname: a\ndescription: " + "x" * 61 + "\n---\n",
                 ".agents/skills/b/SKILL.md": "---\nname: b\ndescription: Use when x.\n---\n \n\n"})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["hermes"]))
    assert got == [("host.hermes.description-over-60", SKILL_A, 3, "error"),
                   ("host.hermes.empty-body", SKILL_A, 4, "error"),
                   ("host.hermes.empty-body", ".agents/skills/b/SKILL.md", 4, "error")]


def test_hermes_measures_str_of_the_description_for_the_write_limit(tree):
    long_list = "[" + ", ".join(["word"] * 300) + "]"
    root = tree({SKILL_A: skill("a").replace("Use when testing. Short.", long_list)})
    assert ("host.hermes.description-max-length", SKILL_A, 3) in found(run(root, ["hermes"]))


def test_hermes_strips_spaces_and_quotes_before_the_60_character_check(tree):
    root = tree({SKILL_A: "---\nname: a\ndescription: \"" + "a" * 60 + " \"\n---\n# A\n"})
    assert run(root, ["hermes"]) == []


def test_hermes_checks_the_format_of_str_of_a_non_string_name(tree):
    root = tree({SKILL_A: skill("[a]")})
    assert ("host.hermes.name-format", SKILL_A, 2) in found(run(root, ["hermes"]))


def test_hermes_skips_the_directory_check_for_an_empty_name(tree):
    root = tree({SKILL_A: "---\nname: \"\"\ndescription: Use when x.\n---\n# A\n"})
    assert run(root, ["hermes"]) == []


def test_dmi_warnings_need_disable_model_invocation_to_be_true(tree):
    root = tree({SKILL_A: skill("a", "disable-model-invocation: false"),
                 ".agents/skills/b/SKILL.md": skill("b", "disable-model-invocation: 'true'")})
    assert found(run(root, ["hermes", "codex"])) == [
        ("host.codex.dmi-ignored", ".agents/skills/b/SKILL.md", 4),
        ("host.hermes.dmi-ignored", ".agents/skills/b/SKILL.md", 4)]


def test_codex_dmi_warning_respects_the_openai_yaml_policy(tree):
    root = tree({SKILL_A: skill("a", "disable-model-invocation: true"),
                 ".agents/skills/a/agents/openai.yaml": "policy:\n  allow_implicit_invocation: false\n"})
    assert run(root, ["codex"]) == []
