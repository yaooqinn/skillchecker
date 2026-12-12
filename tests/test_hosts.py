"""Host rule data checked against its cited sources, one test per behaviour."""
import json
import os
import sys
from collections import Counter

import pytest

from helpers import TOO_LONG, link_chain, needs_symlinks, skill, v2
from skillchecker import engine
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
             "tag": ("name: a\ndescription: !!str Use when x.", 3),
             "indent": ("name: a\ndescription: Use when x.\nmetadata:\n  x:\n    y: z\n  w:\n      y: z", 8)}
    root = tree({f".agents/skills/{label}/SKILL.md": f"---\n{fm}\n---\n# A\n"
                 for label, (fm, _) in cases.items()})
    assert found(run(root, ["spec"])) == sorted(
        ("spec.frontmatter-yaml", f".agents/skills/{label}/SKILL.md", line)
        for label, (_, line) in cases.items())
    assert [f.id for f in run(root, ["hermes"])] == ["host.hermes.name-matches-dir"] * len(cases)


def test_spec_checks_what_a_merge_key_below_the_root_merges(tree):
    # strictyaml loads metadata as {'tags': ['x']}: a list is not a string.
    root = tree({SKILL_A: skill("a", "metadata:", "  <<:", "    tags:", "      - x")})
    assert found(run(root, ["spec"])) == [("spec.metadata-string-map", SKILL_A, 6)]


def test_spec_reads_a_plain_merge_value_as_no_string(tree):
    # strictyaml builds a plain '<<' value as a TaggedScalar; a quoted one is a string.
    b = ".agents/skills/b/SKILL.md"
    root = tree({SKILL_A: "---\nname: a\ndescription: <<\n---\n# A\n",
                 b: "---\nname: b\ndescription: '<<'\n---\n# B\n"})
    assert found(run(root, ["spec"])) == [("spec.description-type", SKILL_A, 3)]


def test_spec_rejects_a_second_field_after_a_unicode_line_separator(tree):
    # strictyaml reads 'separator\u2028description' as one scalar, then fails at the ':'.
    rel = ".agents/skills/separator/SKILL.md"
    root = tree({rel: "---\nname: separator\u2028description: Use when testing.\n---\n# A\n"})
    assert found(run(root, ["spec"])) == [("spec.frontmatter-yaml", rel, 2)]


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


def test_a_host_root_in_the_config_is_where_only_that_host_loads_skills_from(tree):
    skills = {f".copilot/skills/s{i:02}/SKILL.md": skill(f"s{i:02}") for i in range(22)}
    skills[".copilot/skills/group/s/SKILL.md"] = skill("s")  # not one level below the root
    skills[".copilot/agents/x.agent.md"] = "---\nname: x\n---\nBody\n"  # no description
    root = tree(skills)
    before = run(root, ["copilot", "claude-code"])
    assert Counter(f.id for f in before if f.host == "copilot") == {
        "host.copilot.not-in-root": 23, "host.copilot.agent-not-in-root": 1}
    assert Counter(f.id for f in before)["host.claude-code.not-in-root"] == 23
    roots = [".copilot/skills/*/SKILL.md", ".copilot/agents/*.agent.md"]
    tree({".skillchecker.yaml": {"version": 1, "host-roots": {"copilot": roots}}})
    after = run(root, ["copilot", "claude-code"])
    # Copilot's location findings go and its other rules run, and a finding that stays is the
    # same finding, fingerprint included, so baselines still match it.
    assert {f for f in after if f.id != "host.copilot.agent-required-field"} == {
        f for f in before
        if f.host == "claude-code" or f.path == ".copilot/skills/group/s/SKILL.md"}
    assert found(f for f in after if f.id == "host.copilot.agent-required-field") == [
        ("host.copilot.agent-required-field", ".copilot/agents/x.agent.md", 1)]


def test_a_host_reports_only_its_location_for_a_file_it_does_not_load(tree):
    long_desc, mismatch = ".github/skills/long-desc/SKILL.md", ".github/skills/mismatch/SKILL.md"
    root = tree({long_desc: skill("long-desc").replace("Use when testing. Short.", "x" * 61),
                 mismatch: skill("other-name")})
    assert found(run(root, ["spec", "copilot", "hermes"])) == [
        ("host.hermes.not-in-root", long_desc, None),
        ("host.hermes.not-in-root", mismatch, None),
        ("spec.name-matches-dir", mismatch, 2)]
    tree({".skillchecker.yaml": {"version": 1,
                                  "host-roots": {"hermes": [".github/skills/*/SKILL.md"]}}})
    assert found(run(root, ["spec", "copilot", "hermes"])) == [
        ("host.hermes.description-over-60", long_desc, 3),
        ("host.hermes.name-matches-dir", mismatch, 2),
        ("spec.name-matches-dir", mismatch, 2)]


def test_hermes_skips_a_skill_md_in_a_support_folder_of_another_skill(tree):
    nested = {f".hermes/skills/a/{folder}/n/SKILL.md": skill("n")
              for folder in ("references", "templates", "scripts", "assets")}
    direct, agents = ".hermes/skills/a/scripts/SKILL.md", ".agents/skills/x/assets/deep/y/SKILL.md"
    root = tree({".hermes/skills/a/SKILL.md": skill("a"), **nested, direct: skill("scripts"),
                 ".agents/skills/x/SKILL.md": skill("x"), agents: skill("y"),
                 # A support folder name counts only directly inside a folder with a SKILL.md.
                 ".hermes/skills/tools/scripts/c/SKILL.md": skill("c"),
                 ".hermes/skills/a/b/templates/t/SKILL.md": skill("t"),
                 ".hermes/skills/k/SKILL.md/notes.txt": "a folder named SKILL.md is no skill\n",
                 ".hermes/skills/k/references/r/SKILL.md": skill("r"),
                 # Hermes compares the name, so on a file system that ignores case too.
                 ".hermes/skills/m/skill.md": "notes\n",
                 ".hermes/skills/m/scripts/s/SKILL.md": skill("s")})
    findings = run(root, ["hermes"])
    assert found(findings) == sorted(
        ("host.hermes.not-in-root", rel, None) for rel in [*nested, direct, agents])
    assert [f.message for f in findings if f.path == agents] == [
        "Hermes does not load a project skill outside .hermes/skills or .agents/skills, or in a "
        "folder it skips there: it skips the folder .agents/skills/x/assets, a support folder of "
        "the skill .agents/skills/x"]
    # Linting the skill folder itself still finds the SKILL.md next to its support folders.
    assert found(run(root / ".hermes/skills/a", ["hermes"])) == sorted(
        ("host.hermes.not-in-root", rel.removeprefix(".hermes/skills/a/"), None)
        for rel in [*nested, direct])


def test_hermes_skips_a_skill_in_an_excluded_folder(tree):
    skipped = [".hermes/skills/node_modules/p/SKILL.md", ".hermes/skills/g/.archive/z/SKILL.md",
               ".agents/skills/venv/v/SKILL.md", ".agents/skills/.hub/h/SKILL.md"]
    root = tree({**{rel: skill(rel.split("/")[-2]) for rel in skipped},
                 ".hermes/skills/.drafts/d/SKILL.md": skill("d")})  # hidden, but not excluded
    findings = run(root, ["hermes"])
    assert found(findings) == sorted(("host.hermes.not-in-root", rel, None) for rel in skipped)
    assert [f.message.rpartition(": ")[2] for f in findings if f.path == skipped[0]] == [
        "it skips the folder .hermes/skills/node_modules"]


def test_hermes_location_rule_loads_the_skills_its_index_model_finds(tree):
    # The trigger eval's model of Hermes's scan (llm/hermes_index.py) and the location rule
    # read the same source lines, so they must agree on every SKILL.md below the root.
    from skillchecker.llm.hermes_index import skill_files
    rels = ["a/SKILL.md", "a/references/n/SKILL.md", "a/b/scripts/c/SKILL.md", "a/b/SKILL.md",
            "a/b/assets/SKILL.md", "node_modules/p/SKILL.md", "g/.archive/z/SKILL.md",
            "g/.drafts/d/SKILL.md", "tools/templates/t/SKILL.md", "venv/SKILL.md",
            "SKILL.md", "scripts/s/SKILL.md"]
    root = tree({f".hermes/skills/{rel}": skill(rel.split("/")[-2] if "/" in rel else "skills")
                 for rel in rels})
    flagged = {f.path.removeprefix(".hermes/skills/") for f in run(root, ["hermes"])
               if f.id == "host.hermes.not-in-root"}
    assert sorted(set(rels) - flagged) == skill_files(root / ".hermes/skills")


def test_a_host_that_does_not_load_a_file_is_not_named_for_its_parse_error(tree):
    # Codex has no rule for an unclosed frontmatter, so its schema checks are reported as not run
    # only where Codex loads the file.
    unclosed = "---\nname: a\ndescription: Use when testing.\n# A\n"
    root = tree({SKILL_A: unclosed, "elsewhere/a/SKILL.md": unclosed})
    assert found(run(root, ["codex"])) == [
        ("host.codex.not-in-root", "elsewhere/a/SKILL.md", None),
        ("repo.frontmatter-unchecked", SKILL_A, 1)]
    # The hosts that load the file are named in the order of the hosts; one that does not load
    # it is left out, though it has a rule for the error.
    agent = ".github/agents/a.agent.md"
    tree({agent: "---\nname: a\n"})
    unchecked = "frontmatter does not parse, so these checks did not run: frontmatter has no " \
                "closing '---'"
    findings = [f for f in run(root, ["vscode", "claude-code", "codex"])
                if f.path in (SKILL_A, agent)]
    assert found(findings) == [("host.claude-code.agent-not-in-root", agent, None),
                               ("host.claude-code.not-in-root", SKILL_A, None),
                               ("repo.frontmatter-unchecked", SKILL_A, 1),
                               ("repo.frontmatter-unchecked", agent, 1)]
    assert sorted(f.message for f in findings if f.id == "repo.frontmatter-unchecked") == [
        f"{unchecked} (vscode)", f"{unchecked} (vscode, codex)"]


def test_host_roots_for_a_profile_named_repo_leave_repository_rules_alone(tree):
    rule = {"id": "repo.location", "kinds": ["skill"], "severity": "warning", "message": "m",
            "source": "https://example.test",
            "check": {"type": "in-root", "roots": ["approved/**"]}}
    root = tree({"profiles/repo/profile.yaml": "host: repo\ntitle: Repo\nkinds: {}\n",
                 "staged/a/SKILL.md": skill("a"),
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["profiles"], "rules": [rule],
                                        "host-roots": {"repo": ["staged/**"]}}})
    assert found(run(root, ["spec"])) == [("repo.location", "staged/a/SKILL.md", None)]


def test_location_matching_stops_at_the_nearest_directory_holding_git(tree):
    base = tree({"repo/.git/HEAD": "ref: refs/heads/main\n",
                 "repo/.agents/skills/a/SKILL.md": skill("a"),
                 # A checkout (a worktree: .git is a file) inside another tree's skills folder.
                 ".agents/skills/checkout/.git": "gitdir: /elsewhere\n",
                 ".agents/skills/checkout/a/SKILL.md": skill("a")})
    assert run(base / "repo/.agents/skills", ["hermes"]) == []
    assert found(run(base / ".agents/skills/checkout", ["hermes"])) == [
        ("host.hermes.not-in-root", "a/SKILL.md", None)]


@needs_symlinks
def test_a_dangling_git_link_does_not_stop_location_matching(tree):
    root = tree({".github/agents/team/bad.md": "---\nname: x\n---\nBody\n"}) / ".github/agents/team"
    os.symlink(root / "nowhere", root / ".git")
    assert found(run(root, ["copilot"])) == [("host.copilot.agent-required-field", "bad.md", 1)]


def test_codex_and_hermes_check_a_skill_in_a_grouping_folder(tree):
    rel = ".agents/skills/group/a/SKILL.md"
    root = tree({rel: "---\nname: a\n---\n# A\n"})
    assert found(run(root, ["codex", "hermes"])) == [
        ("host.codex.description-required", rel, 1), ("host.hermes.required-field", rel, 1)]


def test_codex_and_hermes_load_a_skill_md_directly_in_their_root(tree):
    # Both scans walk the root itself, so its own SKILL.md is a skill too.
    agents, codex, hermes = (".agents/skills/SKILL.md", ".codex/skills/SKILL.md",
                             ".hermes/skills/SKILL.md")
    root = tree({agents: skill("skills"), codex: skill("skills"), hermes: skill("skills")})
    assert found(run(root, ["codex", "hermes"])) == [("host.codex.not-in-root", hermes, None),
                                                     ("host.hermes.not-in-root", codex, None)]
    # Linting the root itself keeps its place.
    assert run(root / ".agents/skills", ["codex", "hermes"]) == []


def test_codex_does_not_load_a_skill_below_its_scan_depth(tree):
    rel = ".agents/skills/1/2/3/4/5/6/a/SKILL.md"
    root = tree({rel: skill("a")})
    assert found(run(root, ["codex"])) == [("host.codex.not-in-root", rel, None)]


def test_codex_skips_a_skill_in_a_hidden_folder_below_its_root(tree):
    # The roots themselves are hidden folders; only a folder below a root counts.
    hidden, grouped, codex = (".agents/skills/.drafts/a/SKILL.md", ".agents/skills/group/.b/SKILL.md",
                              ".codex/skills/.c/SKILL.md")
    root = tree({hidden: skill("a"), grouped: skill("b"), codex: skill("c"),
                 ".agents/skills/d/SKILL.md": skill("d"), ".codex/skills/e.x/SKILL.md": skill("e.x")})
    findings = run(root, ["codex"])
    assert found(findings) == [("host.codex.not-in-root", hidden, None),
                               ("host.codex.not-in-root", grouped, None),
                               ("host.codex.not-in-root", codex, None)]
    assert [f.message for f in findings if f.path == hidden] == [
        "Codex does not load a project skill outside .agents/skills or .codex/skills, or in a "
        "hidden folder there: it skips the folder .agents/skills/.drafts"]
    # Linting the hidden folder itself keeps its place below the root.
    assert found(run(root / ".agents/skills/.drafts", ["codex"])) == [
        ("host.codex.not-in-root", "a/SKILL.md", None)]


def test_skip_dirs_apply_below_where_a_host_root_starts(tree):
    # A config root's scan starts at the folders before its first wildcard, so it may name a
    # hidden folder itself; one that a wildcard matches is skipped.
    staged, hidden = "stage/.drafts/a/SKILL.md", "other/.drafts/b/SKILL.md"
    root = tree({staged: skill("a"), hidden: skill("b"),
                 ".skillchecker.yaml": {"version": 1, "host-roots": {
                     "codex": ["stage/.drafts/*/SKILL.md", "other/*/*/SKILL.md"]}}})
    findings = run(root, ["codex"])
    assert [(f.id, f.path, f.message.rpartition(": ")[2]) for f in findings] == [
        ("host.codex.not-in-root", hidden, "it skips the folder other/.drafts")]


@pytest.mark.parametrize("glob", ["**/SKILL.md", "*/**/SKILL.md"])
def test_a_root_glob_that_matches_from_any_folder_is_judged_from_the_git_root(tree, glob):
    # Judged from below the Git root, such a glob would leave a skipped folder above the lint
    # root off the path: linting a folder must find what linting the checkout finds.
    hidden, plain = ".agents/skills/.drafts/a/SKILL.md", "pkg/b/SKILL.md"
    root = tree({".git/HEAD": "ref: refs/heads/main\n", hidden: skill("a"), plain: skill("b"),
                 "lint.yaml": {"version": 1, "host-roots": {"codex": [glob]}},
                 "pkg/team-a/SKILL.md": skill("team-a"),
                 "team.yaml": {"version": 1, "host-roots": {"codex": ["team-*/SKILL.md"]}}})
    for folder in (".agents/skills/.drafts", ".agents/skills", ""):
        findings = run(root / folder, ["codex"], root / "lint.yaml")
        assert [(f.path, f.message.rpartition(": ")[2]) for f in findings] == [
            (hidden.removeprefix(f"{folder}/"), "it skips the folder .agents/skills/.drafts")]
    assert run(root / "pkg", ["codex"], root / "lint.yaml") == []
    # A glob that matches from one folder only, as this one from pkg, is judged there.
    assert [f.path for f in run(root / "pkg", ["codex"], root / "team.yaml")] == ["b/SKILL.md"]


def test_a_root_glob_that_matches_from_any_folder_ignores_folders_above_a_tree_without_git(tree):
    # Without a Git root, the folders up to the file system root are not the tree's own.
    config = {"version": 1, "host-roots": {"codex": ["**/SKILL.md"]}}
    base = tree({".outside/proj/pkg/b/SKILL.md": skill("b"), ".outside/proj/lint.yaml": config})
    if any(os.path.exists(folder / ".git") for folder in base.parents):
        pytest.skip("the test folder is inside a Git checkout")
    proj = base / ".outside/proj"
    assert run(proj, ["codex"], proj / "lint.yaml") == []
    assert run(proj / "pkg", ["codex"], proj / "lint.yaml") == []


@needs_symlinks
def test_hermes_finds_the_skill_md_of_a_support_folder_above_the_lint_root(tree):
    # os.walk lists a dangling link among the files, so Hermes prunes scripts/ below it.
    root = tree({".hermes/skills/a/scripts/n/SKILL.md": skill("n")})
    below = root / ".hermes/skills/a/scripts/n"
    assert found(run(below, ["hermes"])) == []
    os.symlink("missing.md", root / ".hermes/skills/a/SKILL.md")
    assert found(run(below, ["hermes"])) == [("host.hermes.not-in-root", "SKILL.md", None)]


@needs_symlinks
def test_codex_skips_a_linked_skill_md_but_follows_a_linked_folder(tree):
    root = tree({"shared/a.md": skill("a"), "shared/b/SKILL.md": skill("b")})
    (root / ".agents/skills/a").mkdir(parents=True)
    # normpath: Windows follows a relative link only with its own separators.
    os.symlink(os.path.normpath("../../../shared/a.md"), root / ".agents/skills/a/SKILL.md")
    os.symlink(os.path.normpath("../../shared/b"), root / ".agents/skills/b",
               target_is_directory=True)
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


def test_claude_code_loads_a_skill_md_at_the_root_of_a_plugin_without_skills(tree):
    root = tree({"solo/.claude-plugin/plugin.json": '{"name": "solo"}\n',
                 "solo/SKILL.md": skill("solo"),
                 "keyed/.claude-plugin/plugin.json": '{"name": "keyed", "skills": "./more"}\n',
                 "keyed/SKILL.md": skill("keyed"),
                 "broken/.claude-plugin/plugin.json": '{"name": "broken"\n',
                 "broken/SKILL.md": skill("broken")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.not-in-root", "broken/SKILL.md", None),
        ("host.claude-code.not-in-root", "keyed/SKILL.md", None)]


def test_claude_code_loads_the_skill_folders_a_plugin_manifest_lists(tree):
    root = tree({"p/.claude-plugin/plugin.json": '{"name": "p", "skills": ["./extra/", "."]}\n',
                 "p/extra/a/SKILL.md": skill("a"),
                 "p/extra/group/b/SKILL.md": skill("b"),
                 "p/skills/c/SKILL.md": skill("c"),
                 "p/SKILL.md": skill("p"),
                 "o/.claude-plugin/plugin.json": '{"name": "o", "skills": ["./one"]}\n',
                 "o/one/SKILL.md": skill("one"),
                 "s/.claude-plugin/plugin.json": '{"name": "s", "skills": "./extra"}\n',
                 "s/extra/d/SKILL.md": skill("d")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.not-in-root", "p/extra/group/b/SKILL.md", None)]


def test_claude_code_ignores_skill_folders_a_plugin_manifest_does_not_load(tree):
    # One bad entry fails the whole manifest, so its good entries load nothing either.
    root = tree({"p/.claude-plugin/plugin.json": '{"name": "p", "skills": ["extra"]}\n',
                 "p/extra/a/SKILL.md": skill("a"),
                 "q/.claude-plugin/plugin.json": '{"name": "q", "skills": {"./extra": {}}}\n',
                 "q/extra/b/SKILL.md": skill("b"),
                 "r/.claude-plugin/plugin.json": '{"name": "r", "skills": ["./extra", 7]}\n',
                 "r/extra/c/SKILL.md": skill("c"),
                 "m/.claude-plugin/plugin.json": '{"name": "m", "skills": ["./extra", "bad"]}\n',
                 "m/extra/e/SKILL.md": skill("e")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.not-in-root", "m/extra/e/SKILL.md", None),
        ("host.claude-code.not-in-root", "p/extra/a/SKILL.md", None),
        ("host.claude-code.not-in-root", "q/extra/b/SKILL.md", None),
        ("host.claude-code.not-in-root", "r/extra/c/SKILL.md", None)]


def test_claude_code_loads_no_skill_from_a_plugin_manifest_that_fails_validation(tree):
    # A manifest needs a string `name`, and NaN is not JSON: Claude Code does not install either.
    manifests = {"empty": "{}", "number": '{"name": 42}', "blank": '{"name": ""}',
                 "nan": '{"name": "nan", "metadata": {"x": NaN}}'}
    files = {f"{p}/.claude-plugin/plugin.json": text + "\n" for p, text in manifests.items()}
    files.update({f"{p}/SKILL.md": skill(p) for p in manifests})
    files.update({"listed/.claude-plugin/plugin.json": '{"skills": "./extra"}\n',
                  "listed/extra/a/SKILL.md": skill("a")})
    assert found(run(tree(files), ["claude-code"])) == [
        ("host.claude-code.not-in-root", path, None)
        for path in ["blank/SKILL.md", "empty/SKILL.md", "listed/extra/a/SKILL.md",
                     "nan/SKILL.md", "number/SKILL.md"]]


@needs_symlinks
def test_claude_code_loads_no_listed_skill_folder_that_resolves_outside_the_plugin(tree):
    manifest = '{"name": "linked", "skills": ["./extra", "./in"]}\n'
    root = tree({"shared/a/SKILL.md": skill("a"), "linked/.claude-plugin/plugin.json": manifest,
                 "linked/real/b/SKILL.md": skill("b")})
    os.symlink(os.path.normpath("../shared"), root / "linked/extra", target_is_directory=True)
    os.symlink("real", root / "linked/in", target_is_directory=True)
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.not-in-root", "linked/extra/a/SKILL.md", None),
        ("host.claude-code.not-in-root", "linked/real/b/SKILL.md", None),
        ("host.claude-code.not-in-root", "shared/a/SKILL.md", None)]


def test_claude_code_reads_a_plugin_manifest_once_per_run(tree, monkeypatch):
    manifest = "p/.claude-plugin/plugin.json"
    files = {manifest: '{"name": "p", "skills": "./extra"}\n'}
    files.update({f"p/extra/s{i}/SKILL.md": skill(f"s{i}") for i in range(12)})
    root = tree(files)
    reads = []
    real = engine.read
    monkeypatch.setattr(engine, "read", lambda path, at: reads.append(path) or real(path, at))
    assert run(root, ["claude-code"]) == []
    assert reads.count(root / manifest) == 1


def test_claude_code_loads_only_a_skill_md_from_a_listed_plugin_folder(tree):
    root = tree({".skillchecker.yaml": {"version": 1, "kinds": {"skill": ["**/*.md"]}},
                 "p/.claude-plugin/plugin.json": '{"name": "p", "skills": ["./extra"]}\n',
                 "p/extra/a/SKILL.md": skill("a"),
                 "p/extra/a/notes.md": skill("a")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.not-in-root", "p/extra/a/notes.md", None)]


def test_claude_code_finds_a_plugin_by_a_manifest_it_does_not_read(tree, monkeypatch):
    # Only the skill kind: the plugin-agent kind reads a manifest to learn its subagents.
    big = '{"name": "p", "description": "' + "x" * (1 << 20) + '"}\n'  # valid, over 1 MiB
    root = tree({"plugins/p/.claude-plugin/plugin.json": big,
                 "plugins/p/skills/a/SKILL.md": skill("a"),
                 ".skillchecker.yaml": {"version": 1, "kinds": {"skill": ["**/SKILL.md"]}}})
    reads = []
    real = engine.read
    monkeypatch.setattr(engine, "read", lambda path, at: reads.append(path) or real(path, at))
    assert run(root, ["claude-code"]) == []
    assert root / "plugins/p/.claude-plugin/plugin.json" not in reads


@needs_symlinks
def test_claude_code_reads_a_plugin_manifest_only_inside_the_root(tree):
    base = tree({"outside/plugin.json": '{"name": "p"}\n',
                 "root/plugins/p/skills/a/SKILL.md": skill("a")})
    (base / "root/plugins/p/.claude-plugin").mkdir()
    os.symlink(base / "outside/plugin.json", base / "root/plugins/p/.claude-plugin/plugin.json")
    # The walk reports the link: whether it leads to a file cannot be told inside the root.
    assert found(run(base / "root", ["claude-code"])) == [
        ("host.claude-code.not-in-root", "plugins/p/skills/a/SKILL.md", None),
        ("repo.not-checked", "plugins/p/.claude-plugin/plugin.json", None)]


@needs_symlinks
@pytest.mark.skipif(os.name == "nt", reason="checks POSIX path lookup, where a missing directory "
                                            "before '..' fails")
def test_claude_code_does_not_count_a_manifest_link_through_a_missing_directory(tree):
    root = tree({"plugins/p/.claude-plugin/valid.json": '{"name": "p"}\n',
                 "plugins/p/skills/a/SKILL.md": skill("a")})
    os.symlink("missing/../valid.json", root / "plugins/p/.claude-plugin/plugin.json")
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.not-in-root", "plugins/p/skills/a/SKILL.md", None)]


@needs_symlinks
def test_claude_code_does_not_count_a_manifest_link_the_os_cannot_follow(tree):
    root = tree({"plugins/p/.claude-plugin/valid.json": '{"name": "p"}\n',
                 "plugins/p/skills/a/SKILL.md": skill("a")})
    link_chain(root / "plugins/p/.claude-plugin/plugin.json", "valid.json")
    assert found(run(root, ["claude-code"])) == [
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


def test_claude_code_needs_a_name_and_description_that_are_non_empty_strings(tree):
    cases = {"null": ("name:", 2), "empty": ('name: ""', 2), "blank": ('name: "  "', 2),
             "list": ("name: [a]", 2), "int": ("name: 1", 2)}
    files = {f".claude/agents/{label}.md": f"---\n{line}\ndescription: Reviews code.\n---\nBody\n"
             for label, (line, _) in cases.items()}
    descriptions = {"d-null": "description:", "d-empty": 'description: ""',
                    "d-blank": 'description: "\\t"', "d-int": "description: 5"}
    files |= {f".claude/agents/{label}.md": f"---\nname: a\n{line}\n---\nBody\n"
              for label, line in descriptions.items()}
    # Without a usable name the file is documentation, so its description is not checked.
    files[".claude/agents/both.md"] = "---\nname:\ndescription:\n---\nBody\n"
    got = found(run(tree(files), ["claude-code"]))
    assert got == sorted(
        [("host.claude-code.agent-name-required", f".claude/agents/{label}.md", line)
         for label, (_, line) in cases.items()]
        + [("host.claude-code.agent-description-required", f".claude/agents/{label}.md", 3)
           for label in descriptions]
        + [("host.claude-code.agent-name-required", ".claude/agents/both.md", 2)])


def test_claude_code_leaves_subagents_in_a_plugin_agents_folder_unchecked(tree):
    # A plugin subagent without a name, or whose YAML does not parse, loads under its filename.
    files = {"agents/nameless.agent.md": "---\ndescription: Reviews code.\n---\nBody\n",
             "agents/review/bad.agent.md": "---\nname: [x\n---\nBody\n"}
    plugin = tree({**{f"plug/{rel}": text for rel, text in files.items()},
                   "plug/.claude-plugin/plugin.json": "{}\n",
                   **{f"loose/.claude/{rel}": text for rel, text in files.items()}})
    assert found(run(plugin, ["claude-code"])) == [
        ("host.claude-code.agent-frontmatter-yaml", "loose/.claude/agents/review/bad.agent.md", 2),
        ("host.claude-code.agent-name-required", "loose/.claude/agents/nameless.agent.md", 1)]


PLUGIN = {"plug/.claude-plugin/plugin.json": '{"name": "plug"}\n'}


def test_claude_code_checks_every_markdown_file_in_a_plugin_agents_folder(tree):
    # Outside a plugin, a plain *.md in an agents/ folder is no kind; no other host reads it.
    root = tree({**PLUGIN, "plug/agents/a.md": agent("a", "modle: x"),
                 "plug/agents/review/b.md": agent("b", "modle: x"),
                 "loose/agents/c.md": agent("c", "modle: x")})
    assert found(run(root, ["claude-code", "copilot", "vscode"])) == [
        ("host.claude-code.plugin-agent-unknown-key", "plug/agents/a.md", 4),
        ("host.claude-code.plugin-agent-unknown-key", "plug/agents/review/b.md", 4)]


def test_claude_code_loads_a_plugin_subagent_without_a_name_or_whose_yaml_does_not_parse(tree):
    root = tree({**PLUGIN, "plug/agents/nameless.md": agent(""),
                 "plug/agents/README.md": "# Our agents\n",
                 "plug/agents/bad.md": "---\nname: [x\n---\nBody\n",
                 "plug/agents/open.md": "---\nname: a\ndescription: Reviews code.\nBody\n"})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["claude-code"]))
    assert got == [
        ("host.claude-code.plugin-agent-frontmatter-closed", "plug/agents/open.md", 1, "warning"),
        ("host.claude-code.plugin-agent-frontmatter-yaml", "plug/agents/bad.md", 2, "warning")]


def test_claude_code_ignores_some_fields_and_a_long_name_in_a_plugin_subagent(tree):
    root = tree({**PLUGIN, "plug/agents/a.md": agent("a", "permissionMode: plan", "hooks: {}",
                                                     "mcpServers:", "  - slack",
                                                     "initialPrompt: Start."),
                 "plug/agents/b.md": agent("b" * 257), "plug/agents/c.md": agent("c" * 256)})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["claude-code"]))
    assert got == sorted(
        [("host.claude-code.plugin-agent-ignored-key", "plug/agents/a.md", line, "warning")
         for line in (4, 5, 6, 8)]
        + [("host.claude-code.plugin-agent-name-max-length", "plug/agents/b.md", 2, "warning")])


def test_claude_code_checks_the_values_of_plugin_subagent_fields(tree):
    root = tree({**PLUGIN, "plug/agents/a.md": agent(
        "a", "tools: Read, Grep", "disallowedTools:", "  - Write", "model: sonnet", "maxTurns: 5",
        "autoCompactWindow: 100000", "skills:", "  - review", "memory: project",
        "background: true", "omitClaudeMd: true", "effort: xhigh", "isolation: worktree",
        "color: cyan", "experimental:", "  cacheTtl: 1h"),
        "plug/agents/b.md": agent("b", "isolation: container", "color: black", "experimental:",
                                  "  cacheTtl: 2h", "tools: 5", "disallowedTools: [Read, 3]",
                                  "model: 7", "autoCompactWindow: 99999", "memory: team",
                                  "background: maybe", "omitClaudeMd: 1", "effort: extreme")})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["claude-code"]))
    assert got == [("host.claude-code.plugin-agent-field-value", "plug/agents/b.md", line, "warning")
                   for line in (4, 5, 7, 8, 9, 10, 11, 12, 13, 14, 15)]


def test_claude_code_reports_an_unknown_experimental_key_in_a_plugin_subagent(tree):
    root = tree({**PLUGIN, "plug/agents/a.md": agent("a", "experimental:", "  cacheTTL: 1h")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.plugin-agent-unknown-key", "plug/agents/a.md", 5)]


def test_claude_code_reports_a_colon_in_a_plugin_subagent_name(tree):
    root = tree({**PLUGIN, "plug/agents/a.md": agent('"review:dev"'),
                 "plug/agents/review/b.md": agent("b")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.plugin-agent-name-format", "plug/agents/a.md", 2)]


def test_claude_code_does_not_quote_frontmatter_values_when_plugin_yaml_does_not_parse(tree):
    root = tree({**PLUGIN, "plug/agents/a.md": agent("a", "initialPrompt: !!int SECRETMARKER")})
    [finding] = run(root, ["claude-code"])
    assert (finding.id, finding.line) == ("host.claude-code.plugin-agent-frontmatter-yaml", 4)
    assert "SECRETMARKER" not in finding.message


def test_plugin_subagents_keep_the_findings_other_hosts_and_packs_have(tree):
    # A file of another kind keeps that kind's findings, and also gets the plugin subagent rules.
    root = tree({**PLUGIN, ".skillchecker.yaml": {"version": 1, "rule-packs": ["security"]},
                 "plug/agents/AGENTS.md": "",
                 "plug/agents/skills/helper/guide.md": "Read\u200bme.\n"})
    assert found(run(root, ["claude-code", "codex"])) == [
        ("host.codex.agents-md-empty", "plug/agents/AGENTS.md", None),
        ("security.invisible-unicode", "plug/agents/skills/helper/guide.md", 1)]


def test_claude_code_checks_the_subagents_a_plugin_manifest_lists_instead_of_agents(tree):
    ignored = "hooks: {}"
    root = tree({"plug/.claude-plugin/plugin.json":
                 '{"name": "plug", "agents": ["./custom/real.md"]}\n',
                 "plug/custom/real.md": agent("real", ignored),
                 "plug/custom/other.md": agent("other", ignored),
                 "plug/agents/control.md": agent("control", ignored)})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.plugin-agent-ignored-key", "plug/custom/real.md", 4)]


@needs_symlinks
def test_claude_code_checks_no_listed_subagent_that_resolves_outside_the_plugin(tree):
    root = tree({"plug/.claude-plugin/plugin.json":
                 '{"name": "plug", "agents": ["./linked/a.md", "./in/b.md"]}\n',
                 "shared/a.md": agent("a", "hooks: {}"), "plug/real/b.md": agent("b", "hooks: {}")})
    os.symlink(os.path.normpath("../shared"), root / "plug/linked", target_is_directory=True)
    os.symlink("real", root / "plug/in", target_is_directory=True)
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.plugin-agent-ignored-key", "plug/in/b.md", 4)]


@needs_symlinks
def test_claude_code_checks_a_listed_subagent_link_that_cannot_be_followed(tree):
    # Where a dangling link leads cannot be told, so it is loaded, and read reports it.
    root = tree({"plug/.claude-plugin/plugin.json":
                 '{"name": "plug", "agents": ["./a.md", "./b.md"]}\n'})
    os.symlink("missing.md", root / "plug/a.md")
    os.symlink(os.path.normpath("../missing.md"), root / "plug/b.md")
    assert found(run(root, ["claude-code"])) == [("repo.not-checked", "plug/a.md", None),
                                                 ("repo.not-checked", "plug/b.md", None)]


def test_claude_code_checks_no_subagent_of_a_plugin_manifest_that_fails_validation(tree):
    root = tree({"plug/.claude-plugin/plugin.json": '{"agents": "./custom/a.md"}\n',
                 "plug/custom/a.md": agent("a", "hooks: {}"),
                 "plug/agents/b.md": agent("b", "hooks: {}")})
    assert run(root, ["claude-code"]) == []


@pytest.mark.parametrize("name", TOO_LONG)
def test_claude_code_drops_a_listed_plugin_path_too_long_to_look_up(tree, name):
    manifest = {"name": "plug", "skills": ["./extra", f"./{name}"],
                "agents": ["./custom/a.md", f"./{name}/b.md"]}
    root = tree({"plug/.claude-plugin/plugin.json": json.dumps(manifest) + "\n",
                 "plug/extra/s/SKILL.md": skill("s"),
                 "plug/custom/a.md": agent("a", "hooks: {}")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.plugin-agent-ignored-key", "plug/custom/a.md", 4)]


@pytest.mark.skipif(os.name == "nt", reason="a file name on Windows cannot hold ':'")
def test_a_kind_glob_that_starts_with_plugin_is_a_literal_glob(tree):
    rules = [{"id": "repo.note", "kinds": ["note"], "severity": "warning", "message": "note",
              "source": "https://example.test", "check": {"type": "text-present"}}]
    root = tree({".skillchecker.yaml": {"version": 1, "kinds": {"note": ["plugin:*.md"]},
                                        "rules": rules},
                 "plugin:review.md": "", **PLUGIN, "plug/review.md": ""})
    assert found(run(root, ["spec"])) == [("repo.note", "plugin:review.md", None)]


def test_kind_discovery_looks_for_a_plugin_manifest_once_per_directory(tree, monkeypatch):
    looked = []
    real = engine.file_state
    monkeypatch.setattr(engine, "file_state",
                        lambda path, at: looked.append(path) or real(path, at))
    root = tree({f"a/b/c/note{i}.md": "x\n" for i in range(10)})
    run(root, ["spec"])
    assert sorted(looked) == [root.joinpath(*d, ".claude-plugin/plugin.json")
                              for d in ([], ["a"], ["a", "b"], ["a", "b", "c"])]


def test_claude_code_reads_a_plugin_manifest_once_for_all_its_subagents(tree, monkeypatch):
    reads = []
    real = engine.read
    monkeypatch.setattr(engine, "read", lambda path, at: reads.append(path) or real(path, at))
    root = tree({**PLUGIN, **{f"plug/agents/a{i}.md": agent(f"a{i}") for i in range(10)}})
    assert run(root, ["claude-code"]) == []
    assert reads.count(root / "plug/.claude-plugin/plugin.json") == 1


def test_kind_discovery_work_grows_linearly_with_path_depth(tree, monkeypatch):
    matched = []
    real = engine.matches
    monkeypatch.setattr(engine, "matches",
                        lambda path, globs: matched.append(len(path)) or real(path, globs))
    counted = []
    for depth in (32, 128):
        matched.clear()
        root = tree({f"t{depth}/" + "d/" * depth + "notes.md": "x\n"}) / f"t{depth}"
        run(root, ["spec"])
        counted.append(sum(matched))
    # Four times the depth, at most four times the characters matched: not every suffix.
    assert 0 < counted[1] <= 4 * counted[0], counted


def test_every_markdown_file_under_claude_agents_is_a_subagent(tree):
    # Named like another kind's file, or under a 'skills' folder, it still loads as a subagent.
    root = tree({".claude/agents/AGENTS.md": agent("-a"),
                 ".claude/agents/skills/review/sub.md": agent("-b")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.agent-name-format", ".claude/agents/AGENTS.md", 2),
        ("host.claude-code.agent-name-format", ".claude/agents/skills/review/sub.md", 2)]


def test_codex_reads_an_agents_md_inside_a_skill_folder(tree):
    root = tree({"pkg/skills/demo/AGENTS.md": "", "pkg/skills/demo/SKILL.md": skill("demo")})
    assert found(run(root, ["codex"])) == [
        ("host.codex.agents-md-empty", "pkg/skills/demo/AGENTS.md", None),
        ("host.codex.not-in-root", "pkg/skills/demo/SKILL.md", None)]


def test_claude_code_reports_subagent_frontmatter_without_a_closing_fence(tree):
    root = tree({".claude/agents/a.md": "---\nname: a\ndescription: Reviews code.\nBody\n"})
    for hosts in (["claude-code"], ["claude-code", "copilot"]):
        got = [(f.id, f.line, f.severity.value) for f in run(root, hosts) if f.id.startswith("host.claude")]
        assert got == [("host.claude-code.agent-frontmatter-closed", 1, "warning")]
    assert [f.id for f in run(root, ["claude-code"])] == ["host.claude-code.agent-frontmatter-closed"]


def test_claude_code_warns_on_a_documented_field_of_the_wrong_type(tree):
    rel = ".claude/agents/a.md"
    values = ["background: maybe", "omitClaudeMd: 42", "initialPrompt: [1]",
              "hooks: PreToolUse", "mcpServers: github", "experimental:", "  cacheTtl: 2h"]
    root = tree({rel: agent("a", *values)})
    got = sorted((f.id, f.line) for f in run(root, ["claude-code"]))
    assert got == [("host.claude-code.agent-field-value", line) for line in [4, 5, 6, 7, 8, 10]]


def test_claude_code_checks_no_value_the_reference_does_not_type(tree):
    # The field table gives maxTurns no type, and shows skills as a list without saying a
    # string is wrong, so neither gets a value check.
    root = tree({".claude/agents/a.md": agent("a", "maxTurns: five", "skills: review")})
    assert [f.id for f in run(root, ["claude-code"])] == []


def test_claude_code_warns_on_an_mcp_server_entry_that_is_not_a_name_or_one_inline_server(tree):
    rel = ".claude/agents/a.md"
    root = tree({rel: agent("a", "mcpServers:", "  - github", "  - pw: {type: stdio, command: npx}",
                            "  - 5", "  - {a: {}, b: {}}", "  - c: x")})
    got = sorted((f.id, f.line) for f in run(root, ["claude-code"]))
    assert got == [("host.claude-code.agent-field-value", line) for line in (7, 8, 9)]


# --- codex: AGENTS.md ------------------------------------------------------------------------

def test_codex_truncates_an_agents_md_over_the_default_32_kib_budget(tree):
    # No line breaks: the fixture writes text, and Windows would turn "\n" into two bytes.
    root = tree({"AGENTS.md": "x" * 32768, "pkg/AGENTS.md": "x" * 32769})
    got = [(f.id, f.path, f.line, f.severity.value) for f in run(root, ["codex"])]
    assert got == [("host.codex.agents-md-max-bytes", "pkg/AGENTS.md", None, "warning")]


COMBINED = "host.codex.agents-md-combined-max-bytes"


def test_codex_cuts_an_agents_md_once_the_files_from_the_project_root_pass_the_budget(tree):
    # Codex reads the AGENTS.md of each folder from the Git root down to its working folder, so
    # a file is cut when the ones above it leave too little of the 32 KiB budget.
    root = tree({".git/HEAD": "ref: refs/heads/main\n", "AGENTS.md": "x" * 20000,
                 "pkg/AGENTS.md": "x" * 20000, "pkg/deep/AGENTS.md": "x",
                 "other/AGENTS.md": "x" * 12000,  # 32,000 bytes on its own chain
                 "fits/AGENTS.md": " \n", "fits/b/AGENTS.md": "x" * 12768})  # blank: not counted
    findings = run(root, ["codex"])
    got = [(f.id, f.path, f.severity.value, f.message) for f in findings]
    message = ("Codex truncates or skips this AGENTS.md: with the AGENTS.md or AGENTS.override.md "
               "files from the project root to it, the text passes project_doc_max_bytes, 32 KiB "
               "by default")
    assert got == [("host.codex.agents-md-empty", "fits/AGENTS.md", "warning",
                     "Codex skips an AGENTS.md that is empty or only whitespace: empty or "
                     "whitespace only"),
                   (COMBINED, "pkg/AGENTS.md", "warning",
                    f"{message}: 40,000 bytes from the project root, limit 32,768"),
                   (COMBINED, "pkg/deep/AGENTS.md", "warning",
                    f"{message}: 40,001 bytes from the project root, limit 32,768")]
    # The size moves with every edit, so the fingerprint leaves it out, as for one file.
    assert {f.path: f.fingerprint for f in findings if f.id == COMBINED} == {
        path: v2(COMBINED, path, "codex", "") for path in ("pkg/AGENTS.md", "pkg/deep/AGENTS.md")}


def test_codex_combined_budget_counts_the_file_codex_reads_in_each_folder(tree):
    # An AGENTS.override.md replaces the AGENTS.md next to it, in the sum too; a nested Git
    # checkout starts its own chain; a file over the budget alone keeps its own finding only.
    root = tree({".git/HEAD": "ref: refs/heads/main\n", "AGENTS.md": "x" * 20000,
                 "a/AGENTS.override.md": "x", "a/AGENTS.md": "x" * 30000,
                 "a/b/AGENTS.md": "x" * 12000,
                 "sub/.git": "gitdir: ../.git/worktrees/sub\n", "sub/AGENTS.md": "x" * 20000,
                 "big/AGENTS.md": "x" * 32769})
    findings = run(root, ["codex"])
    assert [(f.id, f.path) for f in findings] == [
        ("host.codex.agents-md-overridden", "a/AGENTS.md"),
        ("host.codex.agents-md-max-bytes", "big/AGENTS.md")]
    assert findings[1].fingerprint == v2("host.codex.agents-md-max-bytes", "big/AGENTS.md",
                                         "codex", "")


def test_codex_reads_only_the_working_folder_outside_a_git_checkout(tree):
    # With no .git at or above the folder, Codex finds no project root and reads one file.
    root = tree({"AGENTS.md": "x" * 20000, "pkg/AGENTS.md": "x" * 20000})
    if any(os.path.exists(folder / ".git") for folder in root.parents):
        pytest.skip("the test folder is inside a Git checkout")
    assert run(root, ["codex"]) == []


def test_codex_combined_budget_starts_at_the_lint_root_below_a_git_root(tree):
    # The files between a Git root above the lint root and the lint root are not read.
    base = tree({".git/HEAD": "ref: refs/heads/main\n", "AGENTS.md": "x" * 30000,
                 "sub/AGENTS.md": "x" * 20000, "sub/p/AGENTS.md": "x" * 20000})
    got = [(f.id, f.path, f.size) for f in run(base / "sub", ["codex"])]
    assert got == [(COMBINED, "p/AGENTS.md", 40000)]


def test_codex_combined_budget_follows_what_codex_keeps_of_each_file(tree):
    # Codex loads a cut file only when the text it keeps is not blank, and once nothing is
    # left it skips the next files without reading them.
    git = {".git/HEAD": "ref: refs/heads/main\n"}
    lead = {**git, "AGENTS.md": "x" * 32767}
    cases = {
        # A kept space is blank: the byte left stays for the file below.
        "space": {**lead, "a/AGENTS.md": " " + "x" * 10, "a/b/AGENTS.md": "x"},
        # A cut U+00A0 keeps U+FFFD, which is not blank: it spends the last byte.
        "nbsp": {**lead, "a/AGENTS.md": "\u00a0", "a/b/AGENTS.md": "x"},
        # An override over the budget alone is skipped unread once nothing is left.
        "spent": {**git, "AGENTS.md": "x" * 32768, "p/AGENTS.override.md": "x" * (1 << 20 | 1),
                  "p/AGENTS.md": "x", "p/q/AGENTS.md": "x"},
        # An override counts in the sum.
        "override": {**git, "AGENTS.md": "x" * 20000, "p/AGENTS.override.md": "x" * 13000,
                     "p/AGENTS.md": "x", "p/q/AGENTS.md": "x"},
    }
    base = tree({f"{name}/{rel}": text for name, files in cases.items()
                 for rel, text in files.items()})
    got = {name: [(f.path, f.size) for f in run(base / name, ["codex"]) if f.id == COMBINED]
           for name in cases}
    assert got == {"space": [("a/AGENTS.md", 32778)],
                   "nbsp": [("a/AGENTS.md", 32769), ("a/b/AGENTS.md", 32770)],
                   "spent": [("p/q/AGENTS.md", 32769)], "override": [("p/q/AGENTS.md", 33001)]}


@needs_symlinks
def test_codex_combined_budget_reports_a_file_above_it_that_it_cannot_read(tree):
    # The AGENTS.md above links out of the root: it is reported once, as the linter reports it
    # for its own checks, and the file below gets no budget finding it cannot back.
    base = tree({"shared.md": "x" * 20000, "repo/.git/HEAD": "ref: refs/heads/main\n",
                 "repo/pkg/AGENTS.md": "x" * 20000})
    os.symlink(os.path.normpath("../shared.md"), base / "repo/AGENTS.md")
    got = [(f.id, f.path, f.message) for f in run(base / "repo", ["codex"])]
    assert got == [("repo.not-checked", "AGENTS.md",
                    "not checked: symlink to a path outside the lint root")]


@needs_symlinks
def test_codex_combined_budget_reports_an_override_it_cannot_look_up_once(tree):
    base = tree({"shared.md": "x", "repo/.git/HEAD": "ref: refs/heads/main\n",
                 "repo/p/AGENTS.md": "x", "repo/p/q/AGENTS.md": "x"})
    os.symlink(os.path.normpath("../../shared.md"), base / "repo/p/AGENTS.override.md")
    got = [(f.id, f.path) for f in run(base / "repo", ["codex"]) if f.id == "repo.not-checked"]
    assert got == [("repo.not-checked", "p/AGENTS.override.md")]


def test_codex_skips_an_empty_or_whitespace_only_agents_md(tree):
    root = tree({"AGENTS.md": "", "a/AGENTS.md": " \n\t\n", "b/AGENTS.md": "# Notes\n",
                 "c/AGENTS.md": "x"})
    (root / "c/AGENTS.md").write_bytes(b"\xff\xfe")  # not UTF-8: text Codex reads lossily
    assert found(run(root, ["codex"])) == [("host.codex.agents-md-empty", "AGENTS.md", None),
                                           ("host.codex.agents-md-empty", "a/AGENTS.md", None)]


def test_codex_loads_a_blank_agents_md_that_its_budget_cuts_inside_a_character(tree):
    # One byte is left after the root's 32,767: Codex keeps C2 of U+00A0 (C2 A0) and decodes it
    # as U+FFFD, which is not whitespace, so it loads a/AGENTS.md cut. b/AGENTS.md is cut after
    # its space, so the text it keeps is blank and Codex skips it.
    root = tree({".git/HEAD": "ref: refs/heads/main\n", "AGENTS.md": "x" * 32767,
                 "a/AGENTS.md": "\xa0", "b/AGENTS.md": " \xa0", "c/AGENTS.md": "\xa0" * 16385})
    # c/AGENTS.md is over the budget alone, so its cut is the single-file rule's finding.
    assert found(run(root, ["codex"])) == [
        ("host.codex.agents-md-combined-max-bytes", "a/AGENTS.md", None),
        ("host.codex.agents-md-empty", "b/AGENTS.md", None),
        ("host.codex.agents-md-max-bytes", "c/AGENTS.md", None)]


def test_codex_counts_no_budget_for_a_blank_agents_md_that_an_override_replaces(tree):
    # Codex reads the override next to it, so a file above that cannot be read does not count.
    root = tree({".git/HEAD": "ref: refs/heads/main\n", "AGENTS.override.md": "x" * (1 << 20 | 1),
                 "a/AGENTS.override.md": "", "a/AGENTS.md": "\xa0"})
    assert found(run(root, ["codex"])) == [("host.codex.agents-md-overridden", "a/AGENTS.md", None)]


def test_text_present_budget_counts_only_for_the_file_the_host_reads(tree):
    # Without unless-sibling, the override next to AGENTS.md is the file the budget would cut:
    # AGENTS.md is never read, so a cut of its U+00A0 does not make it load.
    rule = {"id": "repo.blank", "kinds": ["agents-md"], "severity": "warning", "message": "m",
            "source": "https://example.test",
            "check": {"type": "text-present", "budget": {
                "max": 1, "names": ["AGENTS.override.md", "AGENTS.md"], "markers": [".git"]}}}
    root = tree({".git/HEAD": "ref: refs/heads/main\n", "AGENTS.override.md": "# Override\n",
                 "AGENTS.md": "\xa0", ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    assert found(run(root, ["spec"])) == [("repo.blank", "AGENTS.md", None)]


def test_codex_reads_agents_override_md_instead_of_agents_md_in_the_same_folder(tree):
    root = tree({"AGENTS.md": "# Root\n", "AGENTS.override.md": "",  # an empty one still wins
                 "a/AGENTS.md": "# A\n", "a/AGENTS.override.md/x": "a folder, not a file\n",
                 "b/AGENTS.md": "# B\n", "AGENTS.override.md.bak": "# Old\n"})
    assert found(run(root, ["codex"])) == [("host.codex.agents-md-overridden", "AGENTS.md", None)]


@needs_symlinks
def test_codex_override_link_outside_the_root_is_not_checked_rather_than_absent(tree):
    # Codex follows the link and reads the override; the linter must not leave the root, so it
    # reports the override as not checked and skips the AGENTS.md checks the override decides.
    # A dangling link is absent to Codex (its metadata is NotFound), so b/AGENTS.md is checked.
    base = tree({"shared.md": "# Shared\n", "pkg/AGENTS.md": "", "pkg/b/AGENTS.md": ""})
    os.symlink(os.path.normpath("../shared.md"), base / "pkg/AGENTS.override.md")
    os.symlink("missing.md", base / "pkg/b/AGENTS.override.md")
    got = [(f.id, f.path, f.line, f.message) for f in run(base / "pkg", ["codex"])]
    assert got == [("repo.not-checked", "AGENTS.override.md", None,
                    "not checked: symlink to a path outside the lint root"),
                   ("host.codex.agents-md-empty", "b/AGENTS.md", None, "Codex skips an AGENTS.md "
                    "that is empty or only whitespace: empty or whitespace only")]


@needs_symlinks
def test_codex_override_link_the_os_cannot_follow_is_not_checked(tree):
    # Codex reports a metadata error other than NotFound, so the override is not absent.
    root = tree({"AGENTS.md": "", "real.md": "# Override\n"})
    link_chain(root / "AGENTS.override.md", "real.md")
    assert found(run(root, ["codex"])) == [("repo.not-checked", "AGENTS.override.md", None)]


@needs_symlinks
def test_codex_override_link_to_a_directory_outside_the_root_is_not_checked(tree):
    # Codex skips a candidate that is not a file and reads AGENTS.md, but whether the link leads
    # to a folder cannot be told without a lookup outside the root: it is reported once, by the
    # walk and as the override, and the AGENTS.md checks it decides are skipped.
    base = tree({"pkg/AGENTS.md": ""})
    os.symlink("..", base / "pkg/AGENTS.override.md", target_is_directory=True)
    assert found(run(base / "pkg", ["codex"])) == [("repo.not-checked", "AGENTS.override.md", None)]


def test_codex_does_not_read_an_overridden_agents_md_so_its_size_and_text_do_not_matter(tree):
    root = tree({"AGENTS.md": "x" * 33000, "a/AGENTS.md": " \n",
                 "AGENTS.override.md": "# Root\n", "a/AGENTS.override.md": "# A\n"})
    assert found(run(root, ["codex"])) == [("host.codex.agents-md-overridden", "AGENTS.md", None),
                                           ("host.codex.agents-md-overridden", "a/AGENTS.md", None)]


def test_codex_trims_agents_md_with_the_unicode_white_space_of_rust_str_trim(tree):
    # Rust's trim() strips Unicode White_Space: not U+001C-U+001F, which Python's strip() does,
    # and not a BOM, which Codex keeps (it decodes the bytes with from_utf8_lossy).
    root = tree({"a/AGENTS.md": "\x1c\x1d\x1e\x1f", "b/AGENTS.md": "\ufeff", "c/AGENTS.md": "\ufeff \n",
                 "d/AGENTS.md": "\x85\xa0\u1680\u2000\u200a\u2028\u2029\u202f\u205f\u3000\t\v\f\r\n "})
    assert found(run(root, ["codex"])) == [("host.codex.agents-md-empty", "d/AGENTS.md", None)]


# --- vscode: GitHub Copilot in VS Code ------------------------------------------------------

def test_vscode_loads_skills_from_the_github_claude_and_agents_skill_folders(tree):
    root = tree({".github/skills/a/SKILL.md": skill("a"), ".claude/skills/b/SKILL.md": skill("b"),
                 ".agents/skills/c/SKILL.md": skill("c"), "pkg/.github/skills/d/SKILL.md": skill("d"),
                 "misc/skills/e/SKILL.md": skill("e"), ".github/skills/group/f/SKILL.md": skill("f")})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.not-in-root", ".github/skills/group/f/SKILL.md", None, "warning"),
                   ("host.vscode.not-in-root", "misc/skills/e/SKILL.md", None, "warning")]


def test_vscode_needs_a_skill_name_and_description(tree):
    root = tree({".github/skills/a/SKILL.md": "---\nname: a\n---\n# A\n",
                 ".github/skills/b/SKILL.md": "---\ndescription: Use when x.\n---\n# B\n"})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.required-field", ".github/skills/a/SKILL.md", 1, "error"),
                   ("host.vscode.required-field", ".github/skills/b/SKILL.md", 1, "error")]


def test_vscode_skill_name_and_description_are_non_empty_strings(tree):
    # A key with a null, empty or non-string value is no name or description.
    root = tree({".github/skills/a/SKILL.md": "---\nname: [a]\ndescription:\n---\n# A\n",
                 ".github/skills/b/SKILL.md": "---\nname: b\ndescription: 123\n---\n# B\n",
                 ".github/skills/c/SKILL.md": "---\nname: c\ndescription: ''\n---\n# C\n",
                 ".github/skills/d/SKILL.md": "---\nname: on\ndescription: Use when x.\n---\n# D\n"})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.required-field", ".github/skills/a/SKILL.md", 2, "error"),
                   ("host.vscode.required-field", ".github/skills/a/SKILL.md", 3, "error"),
                   ("host.vscode.required-field", ".github/skills/b/SKILL.md", 3, "error"),
                   ("host.vscode.required-field", ".github/skills/c/SKILL.md", 3, "error"),
                   ("host.vscode.required-field", ".github/skills/d/SKILL.md", 2, "error")]


def test_vscode_skill_location_finding_names_the_ways_to_add_a_location(tree):
    root = tree({"misc/skills/e/SKILL.md": skill("e")})
    [finding] = run(root, ["vscode"])
    assert "default" in finding.message
    assert "chat.agentSkillsLocations" in finding.message and "chatSkills" in finding.message


def test_vscode_skill_name_holds_only_lowercase_letters_digits_and_hyphens(tree):
    # Each directory has the skill's name, so only the character rule can fire.
    names = ["web-test-2", "Web-Test", "web.test", "web_test", "web test"]
    root = tree({f".github/skills/{n}/SKILL.md": skill(f"'{n}'") for n in names})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"]))
    assert got == sorted(("host.vscode.name-format", f".github/skills/{n}/SKILL.md", 2, "error")
                         for n in names[1:])


def test_vscode_skill_name_is_at_most_64_characters(tree):
    ok, long = "a" * 64, "b" * 65
    root = tree({f".github/skills/{ok}/SKILL.md": skill(ok),
                 f".github/skills/{long}/SKILL.md": skill(long)})
    got = [(f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.name-max-length", f".github/skills/{long}/SKILL.md", 2, "error")]


def test_vscode_skill_name_matches_its_directory(tree):
    root = tree({".github/skills/a/SKILL.md": skill("b")})
    got = [(f.id, f.line, f.severity.value) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.name-matches-dir", 2, "error")]


def test_vscode_skill_description_is_at_most_1024_characters(tree):
    root = tree({".github/skills/a/SKILL.md": "---\nname: a\ndescription: " + "x" * 1024 + "\n---\n# A\n",
                 ".github/skills/b/SKILL.md": "---\nname: b\ndescription: " + "x" * 1025 + "\n---\n# B\n"})
    got = [(f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.description-max-length", ".github/skills/b/SKILL.md", 3, "error")]


def test_vscode_accepts_every_documented_skill_field(tree):
    root = tree({".github/skills/a/SKILL.md": skill(
        "a", "argument-hint: '[test file] [options]'", "user-invocable: false",
        "disable-model-invocation: true", "context: fork")})
    assert run(root, ["vscode"]) == []


def chat_skills(*paths, **manifest) -> str:
    """A VS Code extension manifest (package.json) that contributes `paths` with chatSkills;
    `manifest` replaces or adds top-level keys."""
    return json.dumps({"name": "ext", "version": "1.0.0", "engines": {"vscode": "^1.100.0"},
                       "contributes": {"chatSkills": [{"path": p} for p in paths]}, **manifest})


def test_vscode_loads_a_skill_that_an_extension_lists_in_chat_skills(tree):
    root = tree({"package.json": chat_skills("./skills/a/SKILL.md"),
                 "skills/a/SKILL.md": skill("a"), "skills/b/SKILL.md": skill("b")})
    got = [(f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.not-in-root", "skills/b/SKILL.md", None, "warning")]


def test_vscode_still_checks_the_fields_of_a_skill_listed_in_chat_skills(tree):
    root = tree({"package.json": chat_skills("skills/a/SKILL.md"),
                 "skills/a/SKILL.md": skill("other"), "skills/b/SKILL.md": skill("b")})
    assert found(run(root, ["vscode"])) == [("host.vscode.name-matches-dir", "skills/a/SKILL.md", 2),
                                            ("host.vscode.not-in-root", "skills/b/SKILL.md", None)]


def test_vscode_resolves_chat_skills_paths_from_an_extension_in_a_subfolder(tree):
    root = tree({"ext/package.json": chat_skills("skills/a/SKILL.md", "./skills/x/../b/SKILL.md",
                                                 "../ext/skills/c/SKILL.md"),
                 "ext/skills/a/SKILL.md": skill("a"), "ext/skills/b/SKILL.md": skill("b"),
                 "ext/skills/c/SKILL.md": skill("c")})
    assert run(root, ["vscode"]) == []


def test_vscode_chat_skills_findings_do_not_depend_on_the_lint_root(tree):
    # VS Code joins a path to the extension folder as path.posix.join does, so a leading '/'
    # does not make it absolute.
    root = tree({"ext/package.json": chat_skills("../ext/skills/a/SKILL.md", "/skills/b/SKILL.md"),
                 "ext/skills/a/SKILL.md": skill("a"), "ext/skills/b/SKILL.md": skill("b"),
                 "ext/skills/c/SKILL.md": skill("c")})
    from_parent = [(f.id, f.path) for f in run(root, ["vscode"])]
    from_extension = [(f.id, "ext/" + f.path) for f in run(root / "ext", ["vscode"])]
    assert from_parent == from_extension == [("host.vscode.not-in-root", "ext/skills/c/SKILL.md")]


def test_vscode_does_not_load_a_chat_skills_path_outside_the_extension(tree):
    root = tree({"ext/package.json": chat_skills("../skills/a/SKILL.md"),
                 "skills/a/SKILL.md": skill("a")})
    got = [(f.id, f.path) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.not-in-root", "skills/a/SKILL.md")]


@needs_symlinks
def test_vscode_checks_a_chat_skills_path_inside_the_extension_without_resolving_links(tree):
    # VS Code tests the joined path, not the file a link leads to (isEqualOrParent).
    root = tree({"ext/package.json": chat_skills("skills/a/SKILL.md"),
                 "shared/a/SKILL.md": skill("a")})
    os.symlink("../shared", root / "ext" / "skills")
    got = [(f.id, f.path) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.not-in-root", "shared/a/SKILL.md")]


def test_vscode_does_not_load_a_chat_skills_entry_whose_when_is_false(tree):
    root = tree({"package.json": json.dumps({
        "name": "ext", "version": "1.0.0", "engines": {"vscode": "^1.100.0"},
        "contributes": {"chatSkills": [{"path": "skills/a/SKILL.md", "when": " false "},
                                       {"path": "skills/b/SKILL.md", "when": "isWeb"}]}}),
                 "skills/a/SKILL.md": skill("a"), "skills/b/SKILL.md": skill("b")})
    got = [(f.id, f.path) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.not-in-root", "skills/a/SKILL.md")]


def test_vscode_treats_a_manifest_without_usable_chat_skills_as_no_extension(tree):
    listed = {"path": "skills/{n}/SKILL.md"}
    entries = {"a": "{not json", "b": json.dumps([1]), "c": json.dumps({"contributes": []}),
               "d": chat_skills(contributes={"chatSkills": listed}),
               "e": chat_skills(contributes={"chatSkills": [1, {}, {"path": 5}]}),
               "f": chat_skills(contributes={"chatSkills": 5}),
               # VS Code does not load an extension without a string engines.vscode.
               "g": chat_skills("skills/g/SKILL.md", engines=None),
               "h": chat_skills("skills/h/SKILL.md", engines={"vscode": 1}),
               "i": json.dumps({"contributes": {"chatSkills": [{"path": "skills/i/SKILL.md"}]}}),
               # NaN is not JSON.
               "j": chat_skills("skills/j/SKILL.md", other=float("nan"))}
    files = {f"{n}/package.json": text.replace("{n}", n) for n, text in entries.items()}
    files.update({f"{n}/skills/{n}/SKILL.md": skill(n) for n in entries})
    got = sorted((f.id, f.path) for f in run(tree(files), ["vscode"]))
    assert got == [("host.vscode.not-in-root", f"{n}/skills/{n}/SKILL.md") for n in sorted(entries)]


def test_vscode_reads_each_extension_manifest_once_per_run(tree, monkeypatch):
    reads = []
    real = engine.read
    monkeypatch.setattr(engine, "read", lambda path, root: reads.append(path) or real(path, root))
    files = {f"skills/s{i}/SKILL.md": skill(f"s{i}") for i in range(10)}
    root = tree({"package.json": chat_skills(*(f"skills/x{i}/SKILL.md" for i in range(10))),
                 **files})
    assert len(run(root, ["vscode"])) == 10
    manifests = [p for p in reads if p.name == "package.json"]
    assert root / "package.json" in manifests and len(manifests) == len(set(manifests)), manifests


def vsc_agent(*lines: str) -> str:
    return "---\n" + "\n".join(lines) + "\n---\nReview the changes.\n"


def test_vscode_loads_agents_from_the_github_and_claude_agents_folders(tree):
    body = vsc_agent("description: Reviews.")
    root = tree({".github/agents/a.agent.md": body, ".github/agents/b.md": body,
                 ".claude/agents/c.md": vsc_agent("name: c", "description: Reviews."),
                 "pkg/.github/agents/d.agent.md": body,
                 "misc/e.agent.md": body})
    got = [(f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.agent-not-in-root", "misc/e.agent.md", None, "warning")]


def test_vscode_agent_location_finding_names_the_setting_that_adds_a_location(tree):
    root = tree({"misc/e.agent.md": vsc_agent("description: Reviews.")})
    [finding] = run(root, ["vscode"])
    assert "default" in finding.message and "chat.agentFilesLocations" in finding.message


def test_vscode_agent_description_is_required_by_an_explicit_copilot_target(tree):
    # Without target the selected harness picks the schema, and Local does not require a
    # description; only the info finding says that Copilot does.
    root = tree({".github/agents/a.agent.md": vsc_agent("name: A"),
                 ".github/agents/b.agent.md": vsc_agent("name: B", "target: github-copilot"),
                 ".github/agents/c.agent.md": vsc_agent("name: C", "target: vscode")})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.agent-description-harness", ".github/agents/a.agent.md", 1, "info"),
                   ("host.vscode.agent-description-required", ".github/agents/b.agent.md", 1, "warning")]


def test_vscode_claude_agent_format_requires_a_name_and_a_description(tree):
    root = tree({".claude/agents/a.md": vsc_agent("description: Reviews."),
                 ".claude/agents/b.md": vsc_agent("name: b"),
                 ".claude/agents/c.md": vsc_agent("name: c", "description: 5")})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.claude-agent-field-value", ".claude/agents/c.md", 3, "warning"),
                   ("host.vscode.claude-agent-required-field", ".claude/agents/a.md", 1, "warning"),
                   ("host.vscode.claude-agent-required-field", ".claude/agents/b.md", 1, "warning")]


def test_vscode_claude_agent_name_and_description_are_not_blank(tree):
    root = tree({".claude/agents/blank.md": vsc_agent('name: ""', 'description: "  "')})
    got = sorted((f.id, f.line) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.claude-agent-field-value", 2),
                   ("host.vscode.claude-agent-field-value", 3)]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows file names cannot hold a newline")
def test_vscode_reads_a_claude_agent_whose_file_name_holds_a_newline_in_the_claude_format(tree):
    root = tree({".claude/agents/two\nwords.md": vsc_agent("description: Reviews.", "memory: project")})
    assert [f.id for f in run(root, ["vscode"])] == ["host.vscode.claude-agent-required-field"]


def test_vscode_claude_agent_model_memory_and_permission_mode_are_strings(tree):
    root = tree({".claude/agents/a.md": vsc_agent("name: a", "description: Reviews.", "model: [sonnet]",
                                                  "memory: 17", "permissionMode: []")})
    got = sorted((f.id, f.line) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.claude-agent-field-value", line) for line in (4, 5, 6)]


def test_vscode_accepts_every_documented_agent_field(tree):
    # Every header field but the deprecated infer, which has a test of its own; then each
    # target with the fields it accepts; then the Claude agent format in .claude/agents.
    every = vsc_agent(
        "name: Reviewer", "description: Reviews changes.", "argument-hint: A change to review",
        "advancedOptions: {}", "tools: ['read', 'search', 'github/*']", "agents: ['*']",
        "model: ['model-a', 'model-b']", "model-policy: required", "reasoning-effort: high",
        "skills: ['review']", "deferred-tool-loading: true", "strict-tools-list: false",
        "include-custom-instructions: true", "github: {toolsets: [repos], permissions: {}}",
        "user-invocable: false", "disable-model-invocation: false", "mcp-servers:",
        "handoffs:", "  - label: Implement", "    agent: agent", "    prompt: Implement the plan.",
        "    send: false", "    model: Model A (copilot)", "  - {label: Plan, agent: plan, prompt: Plan.}",
        "hooks: {}")
    root = tree({".github/agents/every.agent.md": every,
                 ".github/agents/one.agent.md": vsc_agent("description: Reviews.", "tools: read",
                                                          "model: model-a", "model-policy: preferred",
                                                          "mcp-servers: {}"),
                 ".github/agents/copilot.agent.md": vsc_agent(
                     "description: Reviews.", "target: github-copilot", "skills: [review]",
                     "mcp-servers: {}"),
                 ".github/agents/local.agent.md": vsc_agent(
                     "target: vscode", "handoffs: []", "agents: []", "argument-hint: A change",
                     "advancedOptions: {}"),
                 ".claude/agents/claude.md": vsc_agent(
                     "name: code-reviewer", "description: Reviews code.", "tools: Read, Grep, Glob, Bash",
                     "disallowedTools: Write, Edit", "model: sonnet", "permissionMode: plan",
                     "skills: review", "mcpServers: [github]", "hooks: {}", "memory: project")})
    assert run(root, ["vscode"]) == []


def test_vscode_warns_on_a_documented_agent_field_of_the_wrong_type(tree):
    values = ["name: [A]", "description: 5", "argument-hint: {a: 1}", "advancedOptions: [x]",
              "tools: 3", "agents: '*'", "model: [1]", "model-policy: strict",
              "reasoning-effort: 2", "deferred-tool-loading: 'true'", "strict-tools-list: 1",
              "include-custom-instructions: maybe", "github: repos", "user-invocable: 'no'",
              "disable-model-invocation: 0", "target: copilot", "mcp-servers: [a]",
              "handoffs: {label: x}", "hooks: [a]"]
    root = tree({".github/agents/a.agent.md": vsc_agent(*values)})
    got = sorted((f.id, f.line, f.severity.value) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.agent-field-value", line, "warning")
                   for line in range(2, 2 + len(values))]


def test_vscode_checks_each_handoff_entry(tree):
    root = tree({".github/agents/a.agent.md": vsc_agent(
        "description: Plans.", "target: vscode", "handoffs:",
        "  - {label: Go, agent: agent, prompt: Go.}",
        "  - {label: Go, agent: agent}",
        "  - {label: Go, agent: agent, prompt: Go., send: later}",
        "  - {label: Go, agent: agent, prompt: Go., model: 5}",
        "  - Go")})
    got = sorted((f.id, f.line) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.agent-field-value", line) for line in (6, 7, 8, 9)]


def test_vscode_checks_the_github_toolsets_array_and_permissions_map(tree):
    root = tree({".github/agents/a.agent.md": vsc_agent(
        "description: Reviews.", "github:", "  toolsets: false", "  permissions: []"),
                 ".github/agents/b.agent.md": vsc_agent(
        "description: Reviews.", "github:", "  toolsets: [repos]", "  permissions: {}")})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.agent-field-value", ".github/agents/a.agent.md", line, "warning")
                   for line in (4, 5)]


def test_vscode_checks_each_mcp_server_of_an_explicit_copilot_target(tree):
    # One server per line: each finding names the line of the constraint it breaks.
    root = tree({".github/agents/a.agent.md": vsc_agent(
        "description: Reviews.", "target: github-copilot", "mcp-servers:",
        "  local: {type: local, command: npx, args: [s], tools: ['*'], env: {A: v, B: off, C: 8080, D: }, timeout: 30}",
        "  stdio: {type: stdio, command: npx, args: [s], tools: [a, 1]}",
        "  remote: {type: http, url: 'https://example.com/mcp', tools: [a], headers: {X-Key: v}}",
        "  sse: {type: sse, url: 'HTTPS:example.com', tools: [a]}",
        "  bare: npx server",
        "  kind: {type: remote, command: x, args: [], tools: [a]}",
        "  tools: {command: x, args: [], tools: '*'}",
        "  tool: {command: x, args: [], tools: [[a]]}",
        "  arg: {command: x, args: [{a: 1}], tools: [a]}",
        "  url: {type: http, url: 'ws://example.com/mcp', tools: [a]}",
        "  host: {type: http, url: 'https://', tools: [a]}",
        "  timeout: {command: x, args: [], tools: [a], timeout: 0}",
        "  fraction: {command: x, args: [], tools: [a], timeout: 2.0}",
        "  command: {command: [x], args: [], tools: [a]}",
        "  env: {command: x, args: [], tools: [a], env: {A: [1]}}",
        "  header: {type: http, url: 'https://example.com', tools: [a], headers: {A: {b: 1}}}",
        "  headers: {type: http, url: 'https://example.com', tools: [a], headers: []}",
        "  no-url: {type: http, tools: [a]}",
        "  no-tools: {command: x, args: []}",
        "  no-args: {command: x, tools: [a]}",
        "  no-type: {url: 'https://example.com', tools: [a]}")})
    got = sorted((f.id, f.line) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.agent-mcp-server", line) for line in range(9, 26)]


def test_vscode_checks_mcp_servers_only_for_an_explicit_copilot_target(tree):
    # VS Code validates the servers only under the Copilot schema; Local does not accept the
    # field at all, and without target the selected harness decides.
    server = "mcp-servers: {s: {type: ftp, url: 'ftp://example.com', tools: 1}}"
    root = tree({".github/agents/a.agent.md": vsc_agent("description: Reviews.", "target: vscode", server),
                 ".github/agents/b.agent.md": vsc_agent("description: Reviews.", server)})
    got = sorted((f.id, f.path, f.line) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.agent-target-unsupported", ".github/agents/a.agent.md", 4)]


def test_vscode_checks_the_hook_actions_of_an_explicit_copilot_target(tree):
    root = tree({".github/agents/a.agent.md": vsc_agent(
        "description: Formats.", "target: github-copilot", "hooks:", "  postToolUse:",
        "    - {type: command, command: ./format.sh, timeoutSec: 10}",
        "    - {type: http, url: 'https://example.com/hook', timeout: 2.5, allowedEnvVars: [KEY]}",
        "    - {type: http, url: 'http://example.com/hook'}",
        "    - ./format.sh",
        "    - {command: ./format.sh, timeoutSec: 0}",
        "    - {command: ./format.sh, timeout: -1}",
        "    - {command: ./format.sh, timeout: .nan}",
        "    - {command: ./format.sh, timeout: '5'}",
        "    - {type: http, url: 'ftp://example.com/hook'}",
        "    - {type: http, url: 'https://'}",
        "    - {type: http}",
        "    - {type: http, url: 'http://example.com/hook', allowedEnvVars: [KEY]}",
        "  sessionStart: {type: command, command: ./start.sh}")})
    got = sorted((f.id, f.line) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.agent-hook", line) for line in range(9, 19)]


def test_vscode_checks_local_hook_commands_without_a_copilot_target(tree):
    # Local takes any numeric timeout, has no url field, and runs the commands of a matcher
    # group; a file without target gets the Local checks, as in the editor.
    hooks = ["hooks:", "  PostToolUse:",
             "    - {type: command, command: fmt, timeout: 0, timeoutSec: '5'}",
             "    - {type: command, command: fmt, url: 'ftp://example.com/hook'}",
             "    - {matcher: Edit, hooks: [{type: command, command: fmt, timeout: -1}]}",
             "    - {matcher: Edit, hooks: [{type: command, command: fmt, timeout: []}]}",
             "    - {matcher: Edit, hooks: [fmt]}",
             "    - {type: command, command: fmt, timeoutSec: .inf}",
             "    - {type: command, command: fmt, timeout: true}",
             "    - fmt"]
    root = tree({".github/agents/a.agent.md": vsc_agent("description: Formats.", "target: vscode", *hooks),
                 ".github/agents/b.agent.md": vsc_agent("description: Formats.", "name: B", *hooks)})
    got = sorted((f.id, f.path, f.line) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.agent-hook", path, line) for path in (".github/agents/a.agent.md",
                                                                       ".github/agents/b.agent.md")
                   for line in (9, 10, 11, 12, 13)]


def test_vscode_warns_that_infer_is_deprecated(tree):
    root = tree({".github/agents/a.agent.md": vsc_agent("description: Reviews.", "infer: false")})
    got = [(f.id, f.line, f.severity.value) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.agent-infer-deprecated", 3, "warning")]


def test_vscode_warns_on_a_field_the_explicit_target_does_not_accept(tree):
    # Both schemas accept github and hooks.
    root = tree({".github/agents/a.agent.md": vsc_agent(
        "description: Reviews.", "target: github-copilot", "handoffs: []", "agents: []",
        "argument-hint: A change", "advancedOptions: {}", "skills: [review]", "github: {}",
        "hooks: {}", "deferred-tool-loading: true", "strict-tools-list: true",
        "include-custom-instructions: true"),
                 ".github/agents/b.agent.md": vsc_agent(
        "description: Reviews.", "target: vscode", "skills: [review]", "mcp-servers: {}",
        "deferred-tool-loading: true", "strict-tools-list: true",
        "include-custom-instructions: true", "handoffs: []", "github: {}", "hooks: {}")})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"]))
    assert got == sorted(
        [("host.vscode.agent-target-unsupported", ".github/agents/a.agent.md", line, "warning")
         for line in (4, 5, 6, 7)]
        + [("host.vscode.agent-target-unsupported", ".github/agents/b.agent.md", line, "warning")
           for line in (4, 5, 6, 7, 8)])


def test_vscode_reports_an_agent_key_in_neither_field_table_as_info(tree):
    root = tree({".github/agents/a.agent.md": vsc_agent("description: Reviews.", "mode: agent")})
    got = [(f.id, f.line, f.severity.value) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.agent-unknown-key", 3, "info")]


def test_vscode_types_skills_in_the_vscode_agent_format_only(tree):
    root = tree({".github/agents/a.agent.md": vsc_agent("description: Reviews.", "skills: 17"),
                 ".github/agents/b.agent.md": vsc_agent("description: Reviews.", "skills: [review, 2]"),
                 ".claude/agents/c.md": vsc_agent("name: c", "description: Reviews.", "skills: review")})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.agent-field-value", ".github/agents/a.agent.md", 3, "warning"),
                   ("host.vscode.agent-field-value", ".github/agents/b.agent.md", 3, "warning")]


def test_vscode_limits_each_agent_format_to_its_own_keys(tree):
    claude_only = ["disallowedTools: Write", "permissionMode: plan", "mcpServers: [github]",
                   "memory: project"]
    vscode_only = ["argument-hint: A change", "target: vscode", "mcp-servers: {}", "handoffs: []"]
    root = tree({".github/agents/a.agent.md": vsc_agent("description: Reviews.", *claude_only),
                 ".claude/agents/b.md": vsc_agent("name: b", "description: Reviews.", *vscode_only)})
    got = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"]))
    assert got == ([("host.vscode.agent-unknown-key", ".github/agents/a.agent.md", line, "info")
                    for line in (3, 4, 5, 6)]
                   + [("host.vscode.claude-agent-unknown-key", ".claude/agents/b.md", line, "info")
                      for line in (4, 5, 6, 7)])


def test_vscode_loads_instructions_from_the_github_instructions_folder_and_its_subfolders(tree):
    # Each file in the default location has a wrong field type, so a file the kind skips
    # loses its finding.
    bad = vsc_agent("applyTo: [x]")
    root = tree({".github/instructions/a.instructions.md": bad,
                 ".github/instructions/python/b.instructions.md": bad,
                 "pkg/.github/instructions/c.instructions.md": bad,
                 "misc/d.instructions.md": "Reuse the test fixtures.\n"})
    got = [(f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"])]
    assert got == [
        ("host.vscode.instructions-field-value", ".github/instructions/a.instructions.md", 2, "warning"),
        ("host.vscode.instructions-field-value", ".github/instructions/python/b.instructions.md", 2,
         "warning"),
        ("host.vscode.instructions-not-in-root", "misc/d.instructions.md", None, "warning"),
        ("host.vscode.instructions-field-value", "pkg/.github/instructions/c.instructions.md", 2,
         "warning")]


def test_vscode_instructions_location_finding_names_the_ways_to_add_a_location(tree):
    root = tree({"misc/d.instructions.md": "Reuse the test fixtures.\n"})
    [finding] = run(root, ["vscode"])
    assert "default workspace" in finding.message and "~/.copilot/instructions" in finding.message
    assert "chat.instructionsFilesLocations" in finding.message
    assert "chatInstructions" in finding.message and "plugin" in finding.message


def test_vscode_accepts_every_documented_instructions_field_and_no_header(tree):
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        "name: 'Python tests'", "description: 'Use when creating or updating Python tests.'",
        "applyTo: '**/*.ts, **/*.tsx'", "excludeAgent: code-review"),
                 ".github/instructions/b.instructions.md": "Reuse the test fixtures.\n"})
    assert run(root, ["vscode"]) == []


def test_vscode_reads_every_instructions_scalar_as_its_text(tree):
    # VS Code's YAML parser keeps a scalar's text, so none of these is another type.
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        "name: on", "description: 2026-12-08", "applyTo: 5")})
    assert run(root, ["vscode"]) == []


def test_vscode_does_not_quote_an_instructions_value_a_yaml_tag_cannot_build(tree):
    root = tree({".github/instructions/a.instructions.md": vsc_agent("name: !!int SECRET-VALUE")})
    assert run(root, ["vscode"]) == []


def test_vscode_warns_on_a_documented_instructions_field_of_the_wrong_type(tree):
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        "name: [Python tests]", "description: {text: Python tests}",
        "applyTo: ['**/*.ts', '**/*.tsx']")})
    got = sorted((f.id, f.line, f.severity.value) for f in run(root, ["vscode"]))
    assert got == [("host.vscode.instructions-field-value", line, "warning") for line in (2, 3, 4)]


def test_vscode_reports_an_instructions_key_outside_the_field_table_as_info(tree):
    root = tree({".github/instructions/a.instructions.md": vsc_agent("applyto: '**'")})
    got = [(f.id, f.line, f.severity.value) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.instructions-unknown-key", 2, "info")]


def test_an_instructions_file_in_a_skill_folder_is_a_skill_file_vscode_does_not_load(tree):
    # It has both kinds (#32): the skill-file rules run, and VS Code's rules for instructions
    # say only that it does not load the file from there, as for one in any other folder.
    rule = {"id": "repo.skill-file", "kinds": ["skill-file"], "severity": "info",
            "message": "skill file", "source": "https://example.test",
            "check": {"type": "text-absent", "pattern": "applyTo"}}
    root = tree({".github/skills/a/SKILL.md": skill("a"),
                 ".github/skills/a/python.instructions.md": vsc_agent("applyTo: [x]"),
                 ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    assert found(run(root, ["vscode"])) == [
        ("host.vscode.instructions-not-in-root", ".github/skills/a/python.instructions.md", None),
        ("repo.skill-file", ".github/skills/a/python.instructions.md", 2)]


def test_vscode_reads_a_skills_folder_inside_the_instructions_folder_as_instructions(tree):
    root = tree({".github/instructions/skills/a/nested.instructions.md": vsc_agent("applyTo: [x]")})
    assert found(run(root, ["vscode"])) == [
        ("host.vscode.instructions-field-value", ".github/instructions/skills/a/nested.instructions.md", 2)]


def test_vscode_does_not_read_claude_rules_as_instructions_files(tree):
    # VS Code reads every .md under .claude/rules in the Claude rules format, which has paths.
    root = tree({".claude/rules/policy.instructions.md": vsc_agent("paths: ['src/**']"),
                 "pkg/.claude/rules/python/style.instructions.md": vsc_agent("paths: ['src/**']")})
    assert run(root, ["vscode"]) == []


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


@pytest.mark.parametrize("escape", ["\\U00110000", "\\UFFFFFFFF"])
def test_codex_dmi_warning_stands_when_the_openai_yaml_does_not_parse(tree, escape):
    root = tree({SKILL_A: skill("a", "disable-model-invocation: true"),
                 ".agents/skills/a/agents/openai.yaml": f'policy: "{escape}"\n'})
    assert found(run(root, ["codex"])) == [("host.codex.dmi-ignored", SKILL_A, 4)]
