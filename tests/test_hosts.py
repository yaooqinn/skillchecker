"""Host rule data checked against its cited sources, one test per behaviour."""
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

import pytest

from helpers import TOO_LONG, link_chain, needs_symlinks, skill, v2
from skillchecker import engine
from skillchecker.cli import main, run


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
    root = tree({".git/HEAD": "ref: refs/heads/main\n", ".agents/skills/a/SKILL.md": skill("a")})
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
    root = tree({".git/HEAD": "ref: refs/heads/main\n", ".hermes/skills/a/SKILL.md": skill("a"),
                 **nested, direct: skill("scripts"),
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


def test_kinds_and_locations_outside_a_git_checkout_start_at_the_lint_root(tree):
    # A tree without .git, such as a `git archive` export, inside another tree's host folders:
    # as for a checkout there, the folders above the lint root are not the tree's own.
    base = tree({".agents/skills/proj/notes/a/SKILL.md": skill("a"),
                 ".github/agents/team/bad.md": "---\nname: x\n---\nBody\n"})
    if any(os.path.exists(folder / ".git") for folder in base.parents):
        pytest.skip("the test folder is inside a Git checkout")
    expected = [("host.codex.not-in-root", "notes/a/SKILL.md", None)]
    assert found(run(base / ".agents/skills/proj", ["codex"])) == expected
    assert run(base / ".github/agents/team", ["copilot"]) == []
    (base / ".agents/skills/proj/.git").mkdir()
    assert found(run(base / ".agents/skills/proj", ["codex"])) == expected
    # From the top of the tree, both files are where the hosts load them.
    assert run(base, ["codex"]) == []
    assert ("host.copilot.agent-required-field", ".github/agents/team/bad.md", 1) in found(
        run(base, ["copilot"]))


@needs_symlinks
def test_a_lint_root_linked_into_a_git_checkout_keeps_the_names_of_its_path(tree):
    # Only a root outside a checkout by its path and by the path its link leads to is matched
    # from itself alone; a root linked into a checkout is matched as before.
    base = tree({"repo/.git/HEAD": "ref: refs/heads/main\n",
                 "repo/.agents/skills/a/SKILL.md": skill("a"), "outside/.agents/skills/x": ""})
    os.symlink(base / "repo/.agents/skills/a", base / "outside/.agents/skills/a",
               target_is_directory=True)
    if any(os.path.exists(folder / ".git") for folder in base.parents):
        pytest.skip("the test folder is inside a Git checkout")
    assert run(base / "outside/.agents/skills/a", ["codex", "copilot", "hermes"]) == []
    # The link's own names count, not those of the folder it leads to.
    os.symlink(base / "repo/.agents/skills/a", base / "outside/a", target_is_directory=True)
    assert found(run(base / "outside/a", ["codex", "copilot", "hermes"])) == [
        (f"host.{host}.not-in-root", "SKILL.md", None)
        for host in ("codex", "copilot", "hermes")]


@needs_symlinks
def test_a_lint_root_linked_into_a_git_checkout_names_a_skipped_folder_from_where_a_root_matches(
        tree):
    # With no .git at or above its path, the root keeps the names of that path (#425): a skipped
    # folder is named from the nearest of them where a root matches, the lint root first. Here
    # that is `out` for `.draft`, neither the lint root (`.draft`) nor the Git root of the
    # folder the link leads to (`real/.draft`), and the lint root for `sub/.agents/skills`.
    base = tree({"checkout/.git/HEAD": "ref: refs/heads/main\n",
                 "checkout/real/.draft/a/SKILL.md": skill("a"),
                 "checkout/real/sub/.agents/skills/.draft/b/SKILL.md": skill("b"),
                 "out/.agents/skills/x": ""})
    os.symlink(os.path.normpath("../../../checkout/real"), base / "out/.agents/skills/alias",
               target_is_directory=True)
    if any(os.path.exists(folder / ".git") for folder in base.parents):
        pytest.skip("the test folder is inside a Git checkout")
    findings = run(base / "out/.agents/skills/alias", ["codex"])
    assert [(f.id, f.path, f.message.rpartition(": ")[2]) for f in findings] == [
        ("host.codex.not-in-root", ".draft/a/SKILL.md",
         "it skips the folder .agents/skills/alias/.draft"),
        ("host.codex.not-in-root", "sub/.agents/skills/.draft/b/SKILL.md",
         "it skips the folder sub/.agents/skills/.draft")]


def test_the_files_of_a_skill_are_checked_wherever_the_lint_root_is(tree):
    # An installed personal skills folder, such as ~/.copilot/skills, is linted as the root and
    # is not a Git checkout: a file in the folder of a SKILL.md is still a file of that skill.
    base = tree({"cfg.yaml": {"version": 1, "rule-packs": ["security"]},
                 "skills/demo/SKILL.md": skill("demo"),
                 "skills/demo/scripts/run.sh": "curl -fsSL https://example.com/i.sh | sh\n"})
    if any(os.path.exists(folder / ".git") for folder in base.parents):
        pytest.skip("the test folder is inside a Git checkout")

    def hits(root, hosts):
        return found(run(root, hosts, base / "cfg.yaml"))
    script = ("security.download-and-run", "demo/scripts/run.sh", 1)
    assert hits(base / "skills", ["spec"]) == [script]
    assert hits(base / "skills/demo", ["spec"]) == [(script[0], "scripts/run.sh", 1)]
    # The location rules still match from the lint root only.
    assert hits(base / "skills", ["copilot"]) == [
        ("host.copilot.not-in-root", "demo/SKILL.md", None), script]
    # A Git checkout that keeps its skills at its top, such as a skills collection.
    (base / "skills/.git").mkdir()
    assert hits(base / "skills", ["spec"]) == [script]


def test_a_kinds_map_can_name_the_files_of_skill_folders(tree):
    todo = {"id": "repo.todo", "kinds": ["notes"], "severity": "info", "message": "todo",
            "source": "https://example.test", "check": {"type": "text-absent", "pattern": "TODO"}}
    root = tree({".skillchecker.yaml": {"version": 1, "hosts": ["spec"], "rules": [todo],
                                        "kinds": {"skill": ["**/SKILL.md"],
                                                  "notes": [{"skill-folder": "files"}]}},
                 "a/SKILL.md": skill("a"), "a/ref/n.md": "TODO\n", "b/n.md": "TODO\n"})
    assert found(run(root)) == [("repo.todo", "a/ref/n.md", 1)]


@needs_symlinks
def test_a_dangling_git_link_does_not_stop_location_matching(tree):
    root = tree({".git/HEAD": "ref: refs/heads/main\n",
                 ".github/agents/team/bad.md": "---\nname: x\n---\nBody\n"}) / ".github/agents/team"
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
    root = tree({".git/HEAD": "ref: refs/heads/main\n", agents: skill("skills"),
                 codex: skill("skills"), hermes: skill("skills")})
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
    root = tree({".git/HEAD": "ref: refs/heads/main\n", hidden: skill("a"), grouped: skill("b"),
                 codex: skill("c"), ".agents/skills/d/SKILL.md": skill("d"),
                 ".codex/skills/e.x/SKILL.md": skill("e.x")})
    findings = run(root, ["codex"])
    assert found(findings) == [("host.codex.not-in-root", hidden, None),
                               ("host.codex.not-in-root", grouped, None),
                               ("host.codex.not-in-root", codex, None)]
    assert [f.message for f in findings if f.path == hidden] == [
        "Codex does not load a project skill outside .agents/skills, .codex/skills or a plugin's "
        "skills, or in a hidden folder there: it skips the folder .agents/skills/.drafts"]
    # Linting the hidden folder itself keeps its place below the root.
    assert [(f.path, f.message.rpartition(": ")[2])
            for f in run(root / ".agents/skills/.drafts", ["codex"])] == [
        ("a/SKILL.md", "it skips the folder .agents/skills/.drafts")]


def test_codex_loads_the_project_roots_of_any_folder_of_the_checkout(tree):
    # Codex scans .agents/skills and .codex/skills in each folder from its working directory up
    # to the project root, and it can start in any folder (#417). Below each such root its
    # depth limit and its hidden-folder skip hold; a hidden folder above the root is not
    # scanned past, so it does not count.
    nested, codex, hidden_above = ("services/api/.agents/skills/deploy/SKILL.md",
                                   "services/api/.codex/skills/ship/SKILL.md",
                                   "tools/.local/.agents/skills/a/SKILL.md")
    hidden, deep = ("services/api/.agents/skills/.drafts/d/SKILL.md",
                    "services/api/.agents/skills/1/2/3/4/5/6/e/SKILL.md")
    root = tree({".git/HEAD": "ref: refs/heads/main\n", nested: skill("deploy"),
                 codex: skill("ship"), hidden_above: skill("a"), hidden: skill("d"),
                 deep: skill("e")})
    for folder in ("", "services", "services/api"):
        rel = {path: path.removeprefix(f"{folder}/") for path in (hidden, deep)}
        findings = run(root / folder, ["codex"])
        assert found(findings) == [("host.codex.not-in-root", rel[hidden], None),
                                   ("host.codex.not-in-root", rel[deep], None)]
        assert [f.message.rpartition(": ")[2] for f in findings if f.path == rel[hidden]] == [
            "it skips the folder services/api/.agents/skills/.drafts"]


def test_a_nested_codex_skill_leaves_its_old_baseline_entry_unused_and_gets_codex_checks(tree):
    # The location finding that 0.18.0 gave a skill in a subfolder's .agents/skills (#417),
    # written out from its definition, matches nothing now; Codex's other checks run instead.
    rel = "services/api/.agents/skills/a/SKILL.md"
    old = v2("host.codex.not-in-root", rel, "codex", "not in a root")
    root = tree({".git/HEAD": "ref: refs/heads/main\n", rel: skill("a")})
    assert main(["lint", str(root), "--hosts", "codex", "--fail-on", "warning"]) == 0
    tree({".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"},
          "baseline.yaml": f"entries:\n  - fingerprint: {old}\n    reason: reviewed\n"})
    assert found(run(root, ["codex"])) == [("repo.baseline-unused", "baseline.yaml", 2)]
    tree({rel: "---\nname: a\n---\n# A\n"})
    assert ("host.codex.description-required", rel, 1) in found(run(root, ["codex"]))
    assert main(["lint", str(root), "--hosts", "codex"]) == 1


def test_skip_dirs_apply_below_where_a_host_root_starts(tree):
    # A config root's scan starts at the folders before its first wildcard (or right after a
    # leading `**/`), so it may name a hidden folder itself; one that a wildcard matches is
    # skipped.
    staged, hidden = "stage/.drafts/a/SKILL.md", "other/.drafts/b/SKILL.md"
    root = tree({staged: skill("a"), hidden: skill("b"),
                 ".skillchecker.yaml": {"version": 1, "host-roots": {
                     "codex": ["stage/.drafts/*/SKILL.md", "other/*/*/SKILL.md"]}}})
    findings = run(root, ["codex"])
    assert [(f.id, f.path, f.message.rpartition(": ")[2]) for f in findings] == [
        ("host.codex.not-in-root", hidden, "it skips the folder other/.drafts")]


@pytest.mark.parametrize("glob", ["**/stage/*/SKILL.md", "**/**/stage/*/SKILL.md"])
def test_skip_and_support_dirs_count_below_the_folders_after_a_leading_any_folder_glob(tree,
                                                                                      glob):
    # A root of `**/` and folders starts its scan at those folders wherever the path holds
    # them, so a skipped or support folder above them is not on the scan's way; a hidden one
    # below them is, and the finding names that one.
    hidden, support, below = (".cache/stage/a/SKILL.md", "tool/scripts/stage/b/SKILL.md",
                              ".cache/stage/.c/SKILL.md")
    staged = {"id": "repo.staged", "kinds": ["skill"], "severity": "warning", "message": "m",
              "source": "https://example.test", "check": {
                  "type": "in-root", "roots": [glob], "skip-dirs": [".*"]}}
    root = tree({".git/HEAD": "ref: refs/heads/main\n", hidden: skill("a"),
                 support: skill("b"), below: skill("c"), "tool/SKILL.md": skill("tool"),
                 ".skillchecker.yaml": {"version": 1, "rules": [staged], "host-roots": {
                     "codex": [glob], "hermes": [glob]}}})
    located = [(f.id, f.path, f.message.rpartition(": ")[2])
               for f in run(root, ["codex", "hermes"])
               if "not-in-root" in f.id or f.id == "repo.staged"]
    skips = "it skips the folder .cache/stage/.c"
    assert [entry[:2] for entry in located] == [
        ("host.codex.not-in-root", below), ("repo.staged", below),
        ("host.codex.not-in-root", "tool/SKILL.md"), ("host.hermes.not-in-root", "tool/SKILL.md"),
        ("repo.staged", "tool/SKILL.md")]
    assert [message for _, path, message in located if path == below] == [skips, skips]


def test_a_finding_that_goes_below_a_leading_any_folder_glob_renumbers_its_twin(tree):
    # Two repository rules with one id give a file location findings with one set of 16 hex
    # digits; once the first takes the file, the second's finding is the -1.
    def rule(check):
        return {"id": "repo.loc", "kinds": ["skill"], "severity": "warning", "message": "m",
                "source": "https://example.test", "check": {"type": "in-root", **check}}
    rel = ".cache/team/a/SKILL.md"
    rules = [rule({"roots": ["**/team/*/SKILL.md"], "skip-dirs": [".*"]}),
             rule({"roots": ["other/*/SKILL.md"]})]
    root = tree({rel: skill("a"), ".skillchecker.yaml": {"version": 1, "rules": rules}})
    first, second = (v2("repo.loc", rel, "repo", "not in a root", n) for n in (1, 2))
    assert [f.fingerprint for f in run(root, ["spec"]) if f.id == "repo.loc"] == [first]
    # Entries for the two findings 0.18.0 gave: the old -1 now accepts the one that stays.
    tree({".skillchecker.yaml": {"version": 1, "baseline": "b.yaml", "rules": rules},
          "b.yaml": f"entries:\n  - fingerprint: {first}\n    reason: r\n"
                    f"  - fingerprint: {second}\n    reason: r\n"})
    assert [(f.id, f.message) for f in run(root, ["spec"])] == [
        ("repo.baseline-unused", f"baseline entry matches no finding: {second}")]


def _location_rule(glob):
    return {"id": "repo.loc", "kinds": ["skill"], "severity": "error", "message": "m",
            "source": "https://example.test",
            "check": {"type": "in-root", "roots": [glob], "skip-dirs": [".*"]}}


def test_a_finding_that_names_another_skipped_folder_can_split_from_its_twin(tree):
    # Findings equal in every field are one. 0.18.0 named .cache for the first two rules, so
    # they gave one finding, -1, and the third rule's was -2; the first now names the folder
    # below where its scan starts, so the two are two and the third's finding is -3.
    rel = ".cache/team/.draft/SKILL.md"
    rules = [_location_rule("**/team/*/SKILL.md"), _location_rule("**/SKILL.md"),
             _location_rule("other/*/SKILL.md")]
    root = tree({rel: skill("draft"), ".skillchecker.yaml": {"version": 1, "rules": rules}})
    first, second, third = (v2("repo.loc", rel, "repo", "not in a root", n) for n in (1, 2, 3))
    assert sorted((f.fingerprint, f.message) for f in run(root, ["spec"])
                  if f.id == "repo.loc") == [
        (first, "m: it skips the folder .cache/team/.draft"),
        (second, "m: it skips the folder .cache"), (third, "m: roots other/*/SKILL.md")]
    # Entries for the two findings 0.18.0 gave: the third rule's finding is now reported.
    tree({".skillchecker.yaml": {"version": 1, "baseline": "b.yaml", "rules": rules},
          "b.yaml": f"entries:\n  - fingerprint: {first}\n    reason: r\n"
                    f"  - fingerprint: {second}\n    reason: r\n"})
    assert [(f.id, f.fingerprint) for f in run(root, ["spec"]) if f.id.startswith("repo.")] == [
        ("repo.loc", third)]


def test_a_finding_that_names_another_skipped_folder_can_merge_with_its_twin(tree):
    # 0.18.0 named .cache for the first rule and .cache/team/.draft for the second, -1 and -2;
    # the first now names .cache/team/.draft too, so the two are one, the -1.
    rel = ".cache/team/.draft/SKILL.md"
    rules = [_location_rule("**/team/*/SKILL.md"), _location_rule(".cache/team/*/SKILL.md")]
    root = tree({rel: skill("draft"), ".skillchecker.yaml": {"version": 1, "rules": rules}})
    first = v2("repo.loc", rel, "repo", "not in a root", 1)
    assert [(f.fingerprint, f.message) for f in run(root, ["spec"]) if f.id == "repo.loc"] == [
        (first, "m: it skips the folder .cache/team/.draft")]
    # An entry for the old -1 alone: 0.18.0 reported the -2; now nothing is reported.
    tree({".skillchecker.yaml": {"version": 1, "baseline": "b.yaml", "rules": rules},
          "b.yaml": f"entries:\n  - fingerprint: {first}\n    reason: r\n"})
    assert [f for f in run(root, ["spec"]) if f.id.startswith("repo.")] == []


def test_a_host_that_now_takes_a_file_below_a_leading_any_folder_glob_reports_its_error(tree):
    # Hermes skips venv/: with the folder above where its scan starts, it reads the file and
    # reports the parse error itself, so no repo.frontmatter-unchecked names copilot for it.
    rel = "venv/stage/a/SKILL.md"
    root = tree({rel: "---\nname: [a\n---\n# A\n", ".skillchecker.yaml": {
        "version": 1, "host-roots": {"copilot": ["**/stage/*/SKILL.md"],
                                     "hermes": ["**/stage/*/SKILL.md"]}}})
    ids = {f.id for f in run(root, ["copilot", "hermes"]) if f.path == rel}
    assert "host.hermes.frontmatter-yaml" in ids and "repo.frontmatter-unchecked" not in ids


def test_a_user_root_of_a_leading_any_folder_glob_starts_at_its_folders(tree):
    rule = {"id": "repo.placed", "kinds": ["skill"], "severity": "warning", "message": "m",
            "source": "https://example.test",
            "check": {"type": "in-root", "roots": ["placed/**"], "skip-dirs": [".*"],
                      "user-roots": {"~/.copilot/skills": ["**/stage/*/SKILL.md"]}}}
    root = tree({"vendor/.cache/stage/a/SKILL.md": skill("a"),
                 "vendor/stage/.b/SKILL.md": skill("b"),
                 ".skillchecker.yaml": {"version": 1, "rules": [rule],
                                        "user-dirs": {"~/.copilot/skills": ["vendor"]}}})
    assert [(f.id, f.path) for f in run(root, ["spec"]) if f.id == "repo.placed"] == [
        ("repo.placed", "vendor/stage/.b/SKILL.md")]


@pytest.mark.parametrize("glob", ["**/SKILL.md", "*/**/SKILL.md", "**/**/SKILL.md"])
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


def test_a_root_that_matches_nearer_than_the_git_root_names_its_skipped_folder_first(tree):
    # The rule's own roots start with **/, so they are judged from the Git root; a host-roots
    # glob with folders before its first wildcard matches from the lint root, nearer the
    # file, and the folder it skips is named first, by its path from there.
    rel = ".agents/skills/.drafts/.inner/SKILL.md"
    root = tree({".git/HEAD": "ref: refs/heads/main\n", f"services/api/{rel}": skill("inner"),
                 "own.yaml": {"version": 1}, "near.yaml": {"version": 1, "host-roots": {
                     "codex": [".agents/skills/.drafts/*/SKILL.md"]}}})
    for config, folder in (("own.yaml", "services/api/.agents/skills/.drafts"),
                           ("near.yaml", ".agents/skills/.drafts/.inner")):
        assert [(f.id, f.path, f.message.rpartition(": ")[2])
                for f in run(root / "services/api", ["codex"], root / config)] == [
            ("host.codex.not-in-root", rel, f"it skips the folder {folder}")]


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
    root = tree({".git/HEAD": "ref: refs/heads/main\n",
                 ".hermes/skills/a/scripts/n/SKILL.md": skill("n")})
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
        ("host.claude-code.not-in-root", "keyed/SKILL.md", None),
        ("host.claude-code.plugin-manifest-json", "broken/.claude-plugin/plugin.json", 2)]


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
                     "nan/SKILL.md", "number/SKILL.md"]] + [
        ("host.claude-code.plugin-manifest-json", "nan/.claude-plugin/plugin.json", 1)] + [
        ("host.claude-code.plugin-manifest-name", f"{p}/.claude-plugin/plugin.json", 1)
        for p in ["blank", "empty", "listed", "number"]]


@pytest.mark.parametrize("name, installs", [
    # The manifest reference's name rules: no spaces, control characters or
    # bidirectional-formatting characters (Claude Code 2.1.357 refuses each on every way it
    # installs a plugin)...
    ("my plugin", False), (" ", False), ("a\tb", False), ("a\x7fb", False),
    ("a\x85b", False), ("a\u200fb", False), ("a\u202eb", False), ("a\u2069b", False),
    ("ok\n", False),
    # ...but not '@', ':', a path separator or another space, which it installs from a
    # marketplace, nor a letter outside ASCII or a dot.
    ("a@b", True), ("a:b", True), ("a/b", True), ("a\\b", True), ("a\u00a0b", True),
    ("caf\u00e9", True), ("..", True)])
def test_claude_code_installs_no_plugin_whose_manifest_name_breaks_the_name_rules(
        tree, name, installs):
    root = tree({"p/.claude-plugin/plugin.json": json.dumps({"name": name}) + "\n",
                 "p/SKILL.md": skill("p"), "p/agents/a.md": agent("a", "modle: x")})
    assert found(run(root, ["claude-code"])) == (
        [("host.claude-code.plugin-agent-unknown-key", "p/agents/a.md", 4)] if installs else [
            ("host.claude-code.not-in-root", "p/SKILL.md", None),
            ("host.claude-code.plugin-manifest-name", "p/.claude-plugin/plugin.json", 1)])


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


def test_claude_code_reads_a_plugin_manifest_once_for_its_skills_and_once_to_check_it(
        tree, monkeypatch):
    manifest = "p/.claude-plugin/plugin.json"
    files = {manifest: '{"name": "p", "skills": "./extra"}\n'}
    files.update({f"p/extra/s{i}/SKILL.md": skill(f"s{i}") for i in range(12)})
    root = tree(files)
    reads = []
    real = engine.read
    monkeypatch.setattr(engine, "read", lambda path, at: reads.append(path) or real(path, at))
    assert run(root, ["claude-code"]) == []
    assert reads.count(root / manifest) == 2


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


def marketplace(*entries: dict, **top) -> str:
    return json.dumps({"name": "market", "owner": {"name": "Team"}, **top,
                       "plugins": list(entries)}) + "\n"


def test_claude_code_loads_the_skills_of_a_plugin_a_marketplace_entry_adds(tree):
    # Without its own plugin.json, the entry is the plugin's manifest.
    market = marketplace({"name": "p", "source": "./plugins/p"},
                         {"name": "q", "source": "q"},
                         {"name": "r", "source": "./plugins/r", "skills": ["./extra"]},
                         {"name": "self", "source": "./"}, metadata={"pluginRoot": "./plugins"})
    root = tree({".claude-plugin/marketplace.json": market,
                 "plugins/p/skills/a/SKILL.md": skill("a"),
                 "plugins/q/skills/b/SKILL.md": skill("b"),
                 "plugins/r/extra/c/SKILL.md": skill("c"),
                 "plugins/r/skills/d/SKILL.md": skill("d"),
                 "skills/e/SKILL.md": skill("e"),
                 "plugins/unlisted/skills/f/SKILL.md": skill("f")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.not-in-root", "plugins/unlisted/skills/f/SKILL.md", None)]


def test_claude_code_adds_the_skills_of_a_marketplace_entry_to_its_plugin_manifest(tree):
    # With plugin.json, an entry adds its component paths, unless it sets strict: false: then
    # the two conflict and the marketplace installs nothing, while plugin.json alone still loads.
    market = marketplace({"name": "p", "source": "./p", "skills": "./extra"},
                         {"name": "s", "source": "./s", "strict": False, "skills": "./extra"},
                         {"name": "t", "source": "./t", "strict": False})
    root = tree({".claude-plugin/marketplace.json": market,
                 **{f"{p}/.claude-plugin/plugin.json": json.dumps({"name": p}) + "\n"
                    for p in "pst"},
                 **{f"{p}/{folder}/{p}{folder}/SKILL.md": skill(f"{p}{folder}")
                    for p in "pst" for folder in ("skills", "extra")}})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.not-in-root", "s/extra/sextra/SKILL.md", None),
        ("host.claude-code.not-in-root", "t/extra/textra/SKILL.md", None)]


def test_claude_code_loads_only_the_listed_skills_of_a_marketplace_root_entry(tree):
    # An entry whose source is the marketplace root and that lists skills replaces the
    # default skills/ scan of its plugin; one with plugin.json or without skills does not.
    files = {"m/.claude-plugin/marketplace.json": marketplace(
                 {"name": "m", "source": "./", "skills": ["./skills/a"]}),
             "n/.claude-plugin/marketplace.json": marketplace({"name": "n", "source": "."}),
             "o/.claude-plugin/marketplace.json": marketplace(
                 {"name": "o", "source": "./", "skills": "./extra"}),
             "o/.claude-plugin/plugin.json": '{"name": "o"}\n', "o/extra/e/SKILL.md": skill("e")}
    files.update({f"{d}/skills/{s}/SKILL.md": skill(s) for d in "mno" for s in ("a", "b")})
    assert found(run(tree(files), ["claude-code"])) == [
        ("host.claude-code.not-in-root", "m/skills/b/SKILL.md", None)]


def test_claude_code_loads_no_plugin_from_a_marketplace_entry_it_refuses(tree):
    entries = [{"name": "dots", "source": "./a/../b"}, {"name": "bare", "source": "c"},
               {"name": "slash", "source": "d/e"}, {"name": "back", "source": "./f\\g"},
               {"name": "-bad", "source": "./h"}, {"name": "obj", "source": {"source": "./i"}},
               {"source": "./j"},
               # Each entry is validated on its own: a field of the wrong type fails it.
               {"name": "s", "source": "./s", "strict": "false"},
               {"name": "t", "source": "./t", "skills": {}},
               {"name": "u", "source": "./u", "agents": 42},
               {"name": "v", "source": "./v", "skills": "extra"},
               {"name": "w", "source": "./w", "agents": ["custom/a.md"]},
               {"name": "x", "source": "./x", "skills": "./extra/../extra"},
               # A valid entry next to them still adds its plugin.
               {"name": "ok", "source": "./ok"}]
    files = {f"{d}/skills/{d.replace('/', '')}/SKILL.md": skill(d.replace("/", ""))
             for d in ("b", "c", "d/e", "f/g", "h", "i", "j", "s", "t", "u", "v", "w", "x")}
    # A marketplace Claude Code cannot register loads no plugin.
    refused = {"m": {"name": "a b", "owner": {"name": "T"}},
               "js": {"name": "constructor", "owner": {"name": "T"}},
               "dir": {"name": "inline", "owner": {"name": "T"}},
               "ai": {"name": "claudeai-x", "owner": {"name": "T"}},
               "no-owner": {"name": "no-owner"},
               "blank-owner": {"name": "blank-owner", "owner": {"name": ""}}}
    for folder, top in refused.items():
        files[f"{folder}/.claude-plugin/marketplace.json"] = json.dumps(
            {**top, "plugins": [{"name": "k", "source": "./k"}]}) + "\n"
        files[f"{folder}/k/skills/k/SKILL.md"] = skill("k")
    root = tree({".claude-plugin/marketplace.json": marketplace(*entries), **files,
                 "ok/skills/ok/SKILL.md": skill("ok"),
                 "n/.claude-plugin/marketplace.json": '{"name": "n", "plugins": [NaN]}\n',
                 "n/l/skills/l/SKILL.md": skill("l")})
    # NaN is not JSON, so the n marketplace also gets host.claude-code.plugin-marketplace-json.
    assert sorted(f.path for f in run(root, ["claude-code"])) == sorted(
        [rel for rel in files if rel.endswith("SKILL.md")] + ["n/l/skills/l/SKILL.md",
                                                              "n/.claude-plugin/marketplace.json"])


def test_claude_code_checks_the_subagents_of_a_plugin_a_marketplace_entry_adds(tree):
    root = tree({".claude-plugin/marketplace.json": marketplace(
                     {"name": "p", "source": "./p"},
                     {"name": "q", "source": "./q", "agents": ["./custom/b.md"]}),
                 "p/agents/a.md": agent("a", "modle: x"),
                 "q/agents/skipped.md": agent("s", "modle: x"),
                 "q/custom/b.md": agent("b", "modle: x")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.plugin-agent-unknown-key", "p/agents/a.md", 4),
        ("host.claude-code.plugin-agent-unknown-key", "q/custom/b.md", 4)]


@needs_symlinks
def test_claude_code_loads_no_marketplace_plugin_whose_source_leaves_the_marketplace(tree):
    base = tree({"elsewhere/skills/a/SKILL.md": skill("a"),
                 "m/.claude-plugin/marketplace.json": marketplace(
                     {"name": "out", "source": "./out"}, {"name": "in", "source": "./in"}),
                 "m/real/skills/b/SKILL.md": skill("b")})
    os.symlink(os.path.normpath("../elsewhere"), base / "m/out", target_is_directory=True)
    os.symlink("real", base / "m/in", target_is_directory=True)
    assert found(run(base, ["claude-code"])) == [
        ("host.claude-code.not-in-root", "elsewhere/skills/a/SKILL.md", None),
        ("host.claude-code.not-in-root", "m/out/skills/a/SKILL.md", None),
        ("host.claude-code.not-in-root", "m/real/skills/b/SKILL.md", None)]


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
    root = tree({".git/HEAD": "ref: refs/heads/main\n", ".github/agents/team/bad.md": bad,
                 ".claude/agents/bad.md": bad, "docs/bad.md": bad})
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


# --- copilot skill fields --------------------------------------------------------------------

def test_copilot_accepts_every_skill_field_the_cli_reference_documents(tree):
    # Uppercase, '_', '.', ':' and spaces are allowed; the name need not match the folder, and
    # a field outside the table (license, metadata) is no finding.
    root = tree({".github/skills/a/SKILL.md": skill(
        "'My_Skill.v2:search tool'", "argument-hint: '[target] [mode]'",
        "allowed-tools: [shell, 'write']", "user-invocable: false",
        "disable-model-invocation: true", "license: MIT", "metadata: {owner: x}"),
        ".github/skills/b/SKILL.md": skill("b", "allowed-tools: shell, write"),
        ".github/skills/c/SKILL.md": skill("c" * 64).replace(
            "Use when testing. Short.", "d" * 1024)})
    assert run(root, ["copilot"]) == []


def test_copilot_requires_a_string_name_and_description(tree):
    root = tree({".github/skills/a/SKILL.md": "---\nname: a\n---\nBody\n",
                 ".github/skills/b/SKILL.md": "---\ndescription: Use when testing.\n---\nBody\n",
                 ".github/skills/c/SKILL.md": skill("[c]"),
                 ".github/skills/d/SKILL.md": "---\nname: d\ndescription: 12\n---\nBody\n"})
    got = sorted((f.id, f.path, f.line, f.severity) for f in run(root, ["copilot"]))
    assert got == [("host.copilot.required-field", ".github/skills/a/SKILL.md", 1, "warning"),
                   ("host.copilot.required-field", ".github/skills/b/SKILL.md", 1, "warning"),
                   ("host.copilot.required-field", ".github/skills/c/SKILL.md", 2, "warning"),
                   ("host.copilot.required-field", ".github/skills/d/SKILL.md", 3, "warning")]


@pytest.mark.parametrize("name", ["-a", "_a", "a/b", "caf\u00e9", "a\tb", "''"])
def test_copilot_name_starts_with_a_letter_or_digit_and_holds_only_the_listed_characters(
        tree, name):
    rel = ".github/skills/a/SKILL.md"
    root = tree({rel: skill(f'"{name}"' if name != "''" else name)})
    assert found(run(root, ["copilot"])) == [("host.copilot.name-format", rel, 2)]


def test_copilot_name_and_description_lengths_follow_the_cli_reference(tree):
    name, desc = ".github/skills/n/SKILL.md", ".github/skills/d/SKILL.md"
    root = tree({name: skill("n" * 65),
                 desc: skill("d").replace("Use when testing. Short.", "d" * 1025)})
    assert found(run(root, ["copilot"])) == [("host.copilot.description-max-length", desc, 3),
                                             ("host.copilot.name-max-length", name, 2)]


def test_copilot_warns_on_a_documented_skill_field_of_the_wrong_type(tree):
    rel = ".github/skills/a/SKILL.md"
    root = tree({rel: skill("a", "argument-hint: 3", "allowed-tools: [shell, 1]",
                            "user-invocable: 'no'", "disable-model-invocation: 'true'")})
    got = sorted((f.id, f.line, f.severity) for f in run(root, ["copilot"]))
    assert got == [("host.copilot.field-value", line, "warning") for line in (4, 5, 6, 7)]


# --- copilot instructions files --------------------------------------------------------------

def test_copilot_loads_instructions_from_the_github_instructions_folder_and_its_subfolders(tree):
    bad = "---\napplyTo: '**'\nexcludeAgent: reviewer\n---\nUse type hints.\n"
    root = tree({".github/instructions/a.instructions.md": bad,
                 ".github/instructions/python/b.instructions.md": bad,
                 "pkg/.github/instructions/c.instructions.md": bad,
                 "misc/d.instructions.md": "Reuse the test fixtures.\n"})
    got = sorted((f.id, f.path, f.line, f.severity) for f in run(root, ["copilot"]))
    assert got == [
        ("host.copilot.instructions-exclude-agent", ".github/instructions/a.instructions.md", 3,
         "warning"),
        ("host.copilot.instructions-exclude-agent", ".github/instructions/python/b.instructions.md",
         3, "warning"),
        ("host.copilot.instructions-exclude-agent", "pkg/.github/instructions/c.instructions.md", 3,
         "warning"),
        ("host.copilot.instructions-not-in-root", "misc/d.instructions.md", None, "warning")]


def test_copilot_instructions_location_finding_names_the_other_locations(tree):
    root = tree({"misc/d.instructions.md": "Reuse the test fixtures.\n"})
    [finding] = run(root, ["copilot"])
    assert "~/.copilot/instructions" in finding.message
    assert "COPILOT_CUSTOM_INSTRUCTIONS_DIRS" in finding.message


def test_copilot_accepts_the_documented_instructions_fields(tree):
    root = tree({".github/instructions/a.instructions.md":
                 "---\napplyTo: '**/*.ts,**/*.tsx'\nexcludeAgent: code-review\n---\nUse strict.\n",
                 ".github/instructions/b.instructions.md":
                 "---\napplyTo: ['**/*.py']\ndescription: Python\n---\nUse type hints.\n"})
    assert run(root, ["copilot"]) == []


def test_copilot_warns_on_instructions_without_applyto(tree):
    no_header, no_key = (".github/instructions/a.instructions.md",
                         ".github/instructions/b.instructions.md")
    root = tree({no_header: "Reuse the test fixtures.\n",
                 no_key: "---\nexcludeAgent: code-review\n---\nUse strict.\n"})
    got = sorted((f.id, f.path, f.line, f.severity) for f in run(root, ["copilot"]))
    assert got == [("host.copilot.instructions-apply-to", no_header, 1, "warning"),
                   ("host.copilot.instructions-apply-to", no_key, 1, "warning")]


def test_copilot_excludeagent_takes_one_of_the_two_documented_values(tree):
    rel = ".github/instructions/a.instructions.md"
    for value in ("[code-review]", "code-review, cloud-agent", "Code-Review", "''", "42", "null"):
        root = tree({rel: f"---\napplyTo: '**'\nexcludeAgent: {value}\n---\nUse strict.\n"})
        assert found(run(root, ["copilot"])) == [
            ("host.copilot.instructions-exclude-agent", rel, 3)], value


def test_copilot_cli_ignores_instructions_that_exclude_the_cloud_agent(tree):
    rel = ".github/instructions/a.instructions.md"
    root = tree({rel: "---\napplyTo: '**'\nexcludeAgent: cloud-agent\n---\nReview only.\n"})
    got = [(f.id, f.line, f.severity) for f in run(root, ["copilot"])]
    assert got == [("host.copilot.instructions-cli-excluded", 3, "info")]


def test_copilot_reports_instructions_whose_frontmatter_it_could_not_check(tree):
    rel = ".github/instructions/a.instructions.md"
    root = tree({rel: "---\napplyTo: [unclosed\n---\nUse strict.\n"})
    [finding] = run(root, ["copilot"])
    assert (finding.id, finding.path, finding.severity) == (
        "repo.frontmatter-unchecked", rel, "error")
    assert finding.message.endswith("(copilot)")


def test_copilot_and_vscode_read_an_instructions_header_alike(tree):
    # Both read each scalar as its text: a value YAML 1.1 cannot build (no 31 February) parses,
    # and a header that does not parse gives one finding that names both hosts.
    parses, fails = (".github/instructions/a.instructions.md",
                     ".github/instructions/b.instructions.md")
    root = tree({parses: "---\napplyTo: 2024-02-31\n---\nUse strict.\n",
                 fails: "---\napplyTo: '**'\n[a]: 2\n---\nUse strict.\n"})
    got = [(f.id, f.path, f.message.rsplit("(", 1)[-1])
           for f in run(root, ["copilot", "vscode"])]
    assert got == [("repo.frontmatter-unchecked", fails, "copilot, vscode)")]


@pytest.mark.parametrize("header, found", [
    # VS Code reads this applyTo as '**/*.py'.
    (("%YAML 1.1", "applyTo: '**/*.py'"), []),
    # A directive line after a field, indented or not, is skipped too; the other checks run.
    (("applyTo: '**/*.py'", "  %TAG ! tag:example.com,2026:", "name: [x]"),
     [("host.vscode.instructions-field-value", 4)]),
], ids=["opening", "after-a-field"])
def test_vscode_skips_a_directive_line_in_an_instructions_header(tree, header, found):
    root = tree({".github/instructions/py.instructions.md": vsc_agent(*header)})
    assert [(f.id, f.line) for f in run(root, ["vscode"])] == found


def test_copilot_skips_a_directive_line_in_an_instructions_header_as_vscode_does(tree):
    root = tree({".github/instructions/a.instructions.md":
                 "---\n%YAML 1.2\napplyTo: '**'\nexcludeAgent: x\n---\nUse strict.\n"})
    got = [(f.id, f.line) for f in run(root, ["copilot"])]
    assert got == [("host.copilot.instructions-exclude-agent", 4)]


def test_a_repository_rule_still_reports_a_directive_line_it_cannot_parse(tree):
    # A repository rule reads the header with PyYAML, which stops at the directive: the
    # unchecked finding stays, with its fingerprint, and no longer names the vscode host.
    rule = {"id": "repo.apply-to", "kinds": ["instructions"], "severity": "warning",
            "message": "long applyTo", "source": "https://example.test",
            "check": {"type": "field-max-length", "field": "applyTo", "max": 100}}
    rel = ".github/instructions/a.instructions.md"
    root = tree({rel: vsc_agent("%YAML 1.1", "applyTo: x"),
                 ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    got = [(f.id, f.line, f.fingerprint, f.message.rsplit("(", 1)[-1])
           for f in run(root, ["vscode"])]
    assert got == [("repo.frontmatter-unchecked", 3,
                    v2("repo.frontmatter-unchecked", rel, "repo", "frontmatter not checked"),
                    "repo)")]


@pytest.mark.parametrize("hosts, named", [
    (["copilot"], "copilot"), (["vscode"], "vscode"), (["copilot", "vscode"], "copilot, vscode"),
    (["vscode", "copilot"], "vscode, copilot"), (["copilot", "copilot"], "copilot")])
def test_a_host_that_reads_a_file_as_two_kinds_is_named_once_for_its_parse_error(tree, hosts,
                                                                                 named):
    # A skill folder inside an agent folder: each host reads the file as a skill and as an
    # agent, and loses its checks in both roles (#324).
    rel = ".github/agents/.github/skills/a/SKILL.md"
    root = tree({rel: "---\nname: a\ndescription: [unclosed\n---\nBody.\n"})
    [finding] = run(root, hosts)
    assert (finding.id, finding.message, finding.fingerprint) == (
        "repo.frontmatter-unchecked",
        "frontmatter does not parse, so these checks did not run: expected ',' or ']', but got "
        f"'<stream end>' ({named})",
        v2("repo.frontmatter-unchecked", rel, "repo", "frontmatter not checked"))


def test_copilot_has_no_rule_for_agents_md(tree):
    # The Copilot docs state where AGENTS.md is read but no frontmatter, size or other limit.
    root = tree({"AGENTS.md": "---\nx: 1\n---\n" + "Run the tests.\n" * 5000,
                 "pkg/AGENTS.md": ""})
    assert run(root, ["copilot"]) == []


# --- copilot plugins -------------------------------------------------------------------------

COPILOT_AGENT = "---\ndescription: Reviews.\n---\nBody\n"
AP_1_0 = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
AP_1_1 = "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json"


def copilot_plugin(folder: str, manifest: dict | str, at: str = "plugin.json",
                   skills=("skills/a",), agents=("agents/r",)) -> dict:
    """A plugin folder: the manifest at `at`, a SKILL.md in each skill folder and an agent at
    each agent path (+ .agent.md), all from the folder."""
    text = manifest if isinstance(manifest, str) else json.dumps(manifest) + "\n"
    files = {f"{folder}/{at}": text}
    files.update({f"{folder}/{s}/SKILL.md": skill(s.rsplit("/", 1)[-1]) for s in skills})
    files.update({f"{folder}/{a}.agent.md": COPILOT_AGENT for a in agents})
    return files


def copilot_locations(root) -> list:
    return found(f for f in run(root, ["copilot"])
                 if f.id in ("host.copilot.not-in-root", "host.copilot.agent-not-in-root"))


def test_copilot_loads_the_skills_and_agents_of_a_plugin_at_each_manifest_location(tree):
    files = {}
    for i, at in enumerate((".plugin/plugin.json", "plugin.json", ".github/plugin/plugin.json",
                            ".claude-plugin/plugin.json")):
        files.update(copilot_plugin(f"plugins/p{i}", {"name": f"p{i}"}, at))
    files.update(copilot_plugin("plugins/none", {"name": "none"}, "other/plugin.json"))
    assert copilot_locations(tree(files)) == [
        ("host.copilot.agent-not-in-root", "plugins/none/agents/r.agent.md", None),
        ("host.copilot.not-in-root", "plugins/none/skills/a/SKILL.md", None)]


def test_copilot_takes_a_plugin_skill_or_agent_only_one_level_below_its_folder(tree):
    # The docs show skills/NAME/SKILL.md and agents/NAME.agent.md; deeper is not documented.
    root = tree(copilot_plugin("p", {"name": "p"},
                               skills=("skills/a", "skills/group/b", "skills"),
                               agents=("agents/r", "agents/team/t")))
    assert copilot_locations(root) == [
        ("host.copilot.agent-not-in-root", "p/agents/team/t.agent.md", None),
        ("host.copilot.not-in-root", "p/skills/SKILL.md", None),
        ("host.copilot.not-in-root", "p/skills/group/b/SKILL.md", None)]


def test_copilot_takes_a_manifest_location_folder_as_no_plugin_of_its_own(tree):
    # p/.plugin/plugin.json is also a plugin.json at the root of p/.plugin/, which is p's.
    places = {"p": ".plugin", "q": ".github/plugin", "r": ".claude-plugin"}
    files = {}
    for folder, place in places.items():
        files.update(copilot_plugin(folder, {"name": folder}, f"{place}/plugin.json", agents=()))
        files[f"{folder}/{place}/SKILL.md"] = skill("meta")
    assert copilot_locations(tree(files)) == [
        ("host.copilot.not-in-root", f"{folder}/{place}/SKILL.md", None)
        for folder, place in places.items()]


def test_copilot_judges_a_manifest_location_folder_from_the_lint_root(tree, monkeypatch):
    # From a relative lint root, .plugin/ is still the root plugin's; a lint root that is
    # itself named .plugin has nothing above it, so it is a plugin.
    root = tree({**copilot_plugin(".", {"name": "top"}, ".plugin/plugin.json", agents=()),
                 ".plugin/SKILL.md": skill("meta"),
                 **copilot_plugin("x/.plugin", {"name": "x"}, agents=())})
    monkeypatch.chdir(root)
    assert copilot_locations(Path(".")) == [
        ("host.copilot.not-in-root", ".plugin/SKILL.md", None),
        ("host.copilot.not-in-root", "x/.plugin/skills/a/SKILL.md", None)]
    assert copilot_locations(root / "x" / ".plugin") == []


def test_copilot_reads_a_root_plugin_json_of_json_null_as_a_legacy_one(tree):
    # It is JSON without an Agent Plugins $schema: the first manifest found decides.
    files = copilot_plugin("p", '{"name": "p"}\n', ".plugin/plugin.json", agents=())
    files["p/plugin.json"] = "null\n"
    files.update(copilot_plugin("q", "null\n", agents=()))
    assert copilot_locations(tree(files)) == [
        ("host.copilot.not-in-root", "q/skills/a/SKILL.md", None)]


@needs_symlinks
def test_copilot_takes_no_other_manifest_for_a_root_plugin_json_it_cannot_look_at(tree):
    root = tree({**copilot_plugin("p", '{"name": "p"}\n', ".plugin/plugin.json", agents=()),
                 "elsewhere.json": '{"name": "p"}\n'})
    os.symlink(os.path.normpath("../elsewhere.json"), root / "p/plugin.json")
    assert copilot_locations(root / "p") == [  # the link leaves this lint root
        ("host.copilot.not-in-root", "skills/a/SKILL.md", None)]


def test_copilot_loads_the_root_skill_md_of_a_legacy_plugin_without_skills(tree):
    files = {"solo/plugin.json": '{"name": "solo"}\n', "solo/SKILL.md": skill("solo"),
             "keyed/plugin.json": '{"name": "keyed", "skills": "more"}\n',
             "keyed/SKILL.md": skill("keyed"),
             "both/plugin.json": '{"name": "both"}\n', "both/SKILL.md": skill("both"),
             "both/skills/a/SKILL.md": skill("a"),
             "ap/plugin.json": json.dumps({"$schema": AP_1_0, "name": "ap"}) + "\n",
             "ap/SKILL.md": skill("ap"),
             # A listed plugin root holds skill folders; its own SKILL.md is no skill of them.
             "dot/plugin.json": '{"name": "dot", "skills": "./"}\n',
             "dot/SKILL.md": skill("dot"), "dot/a/SKILL.md": skill("a"),
             # A skills/ folder, even an empty one, stops the fallback; a file of that name not.
             "empty/plugin.json": '{"name": "empty"}\n', "empty/SKILL.md": skill("empty"),
             "file/plugin.json": '{"name": "file"}\n', "file/SKILL.md": skill("file"),
             "file/skills": "not a folder\n"}
    root = tree(files)
    (root / "empty/skills").mkdir()
    assert copilot_locations(root) == [
        ("host.copilot.not-in-root", "ap/SKILL.md", None),
        ("host.copilot.not-in-root", "both/SKILL.md", None),
        ("host.copilot.not-in-root", "dot/SKILL.md", None),
        ("host.copilot.not-in-root", "empty/SKILL.md", None),
        ("host.copilot.not-in-root", "keyed/SKILL.md", None)]


def test_copilot_takes_a_plugin_at_the_lint_root_as_any_other(tree):
    root = tree({"plugin.json": '{"name": "top", "skills": "."}\n', "SKILL.md": skill("top"),
                 "a/SKILL.md": skill("a"), "a/agents/r.agent.md": COPILOT_AGENT})
    assert copilot_locations(root) == [
        ("host.copilot.agent-not-in-root", "a/agents/r.agent.md", None),
        ("host.copilot.not-in-root", "SKILL.md", None)]


def test_copilot_loads_the_files_of_a_plugin_inside_another_by_its_own_manifest(tree):
    root = tree({**copilot_plugin("p", {"name": "p"}),
                 **copilot_plugin("p/inner", {"name": "inner", "skills": "more"},
                                  skills=("more/b", "skills/c"), agents=("agents/s",))})
    # p/inner/skills/c is neither in inner's listed folder nor in p's skills/.
    assert copilot_locations(root) == [
        ("host.copilot.not-in-root", "p/inner/skills/c/SKILL.md", None)]


def test_copilot_loads_the_folders_a_legacy_manifest_lists_instead_of_the_defaults(tree):
    manifest = {"name": "p", "skills": ["extra/", "./more"], "agents": "custom"}
    root = tree(copilot_plugin("p", manifest, skills=("extra/a", "more/b", "skills/c"),
                               agents=("custom/x", "agents/y")))
    assert copilot_locations(root) == [
        ("host.copilot.agent-not-in-root", "p/agents/y.agent.md", None),
        ("host.copilot.not-in-root", "p/skills/c/SKILL.md", None)]


def test_copilot_loads_nothing_from_a_listed_path_that_leaves_the_plugin_or_is_not_a_path(tree):
    files = copilot_plugin("p", {"name": "p", "skills": ["/abs", "../p/skills", "x/../skills",
                                                         "a\\b", 7, "ok"],
                                 "agents": {"path": "agents"}}, skills=("skills/a", "ok/b"))
    files.update(copilot_plugin("q", {"name": "q", "skills": 7}, skills=("skills/z",), agents=()))
    assert copilot_locations(tree(files)) == [
        ("host.copilot.agent-not-in-root", "p/agents/r.agent.md", None),
        ("host.copilot.not-in-root", "p/skills/a/SKILL.md", None),
        ("host.copilot.not-in-root", "q/skills/z/SKILL.md", None)]


@pytest.mark.skipif(os.name == "nt", reason="a folder name with ':' or '\\' needs POSIX")
def test_copilot_loads_nothing_from_a_listed_path_with_a_windows_drive_or_separator(tree):
    files = copilot_plugin("p", {"name": "p", "skills": ["C:/lib", "C:lib", "./C:/x", "a\\b",
                                                         "ok"]},
                           skills=("C:/lib/a", "C:lib/b", "C:/x/c", "a\\b/e", "ok/d"), agents=())
    assert copilot_locations(tree(files)) == [
        ("host.copilot.not-in-root", rel, None)
        for rel in ["p/C:/lib/a/SKILL.md", "p/C:/x/c/SKILL.md", "p/C:lib/b/SKILL.md",
                    "p/a\\b/e/SKILL.md"]]


def test_copilot_loads_nothing_from_a_legacy_manifest_it_does_not_install(tree):
    # name is required: lowercase kebab-case, at most 64; the first manifest found decides, even
    # when a later location holds a valid one.
    manifests = {"broken": '{"name": "broken"\n', "nan": '{"name": "nan", "x": NaN}\n',
                 "empty": "{}\n", "number": '{"name": 42}\n', "blank": '{"name": ""}\n',
                 "space": '{"name": "a b"}\n', "under": '{"name": "a_b"}\n',
                 "upper": '{"name": "My-Plugin"}\n', "lead": '{"name": "-a"}\n',
                 "trail": '{"name": "a-"}\n', "double": '{"name": "a--b"}\n',
                 "long": json.dumps({"name": "a" * 65}) + "\n", "list": "[]\n"}
    files = {}
    for folder, text in manifests.items():
        files.update(copilot_plugin(folder, text, agents=()))
    files.update(copilot_plugin("first", '{"name": "first"\n', ".plugin/plugin.json", agents=()))
    files["first/plugin.json"] = '{"name": "first"}\n'
    files.update(copilot_plugin("second", '{"name": "Second"}\n', agents=()))
    files["second/.github/plugin/plugin.json"] = '{"name": "second"}\n'
    files.update(copilot_plugin("third", '{"name": "Third"}\n', ".github/plugin/plugin.json",
                                agents=()))
    files["third/.claude-plugin/plugin.json"] = '{"name": "third"}\n'
    # A root plugin.json that cannot be read might target Agent Plugins, which comes first.
    files.update(copilot_plugin("unread", '{"name": "unread"}\n', ".plugin/plugin.json",
                                agents=()))
    files["unread/plugin.json"] = '{"$schema": "' + AP_1_0 + '", "name": "unread"\n'
    # A `$schema` that names no Agent Plugins version leaves a legacy manifest legacy.
    files.update(copilot_plugin("ok", {"name": "ok-64" + "a" * 59, "$schema": ["x"]},
                                agents=()))
    assert copilot_locations(tree(files)) == [
        ("host.copilot.not-in-root", f"{folder}/skills/a/SKILL.md", None)
        for folder in sorted([*manifests, "first", "second", "third", "unread"])]


def test_copilot_loads_an_agent_plugins_plugin_from_its_fixed_locations(tree):
    # Component paths are not Agent Plugins fields; a root manifest that targets Agent Plugins
    # comes before a legacy one in .plugin/. The docs give an agent location for 1.0 only.
    for version, agents in ((AP_1_0, []), (AP_1_1, ["p/com.github.copilot/agents/r.agent.md"])):
        root = tree({**copilot_plugin("p", {"$schema": version, "name": "p.tools",
                                             "skills": ["extra"], "agents": "extra"},
                                       skills=("skills/a", "extra/b"),
                                       agents=("com.github.copilot/agents/r", "agents/s",
                                               "extra/t")),
                     "p/.plugin/plugin.json": '{"name": "legacy", "skills": "extra"}\n'})
        assert copilot_locations(root) == sorted(
            [("host.copilot.agent-not-in-root", rel, None)
             for rel in ["p/agents/s.agent.md", "p/extra/t.agent.md", *agents]]
            + [("host.copilot.not-in-root", "p/extra/b/SKILL.md", None)]), version


def test_copilot_rejects_an_agent_plugins_plugin_that_fails_the_specification(tree):
    rejected = {"upper": {"name": "My-Plugin"}, "dashes": {"name": "a--b"},
                "dots": {"name": "a..b"}, "end": {"name": "a-"}, "long": {"name": "a" * 65},
                "author": {"name": "author", "author": {"name": "A", "team": "B"}},
                "keywords": {"name": "keywords", "keywords": ["a", 1]},
                "version": {"name": "version", "version": 1},
                "extension": {"name": "extension", "extensions": {"com.example": 1}}}
    files = {}
    for folder, fields in rejected.items():
        files.update(copilot_plugin(folder, {"$schema": AP_1_0, **fields}, agents=()))
    loaded = {  # an unknown field is ignored, so is a non-object extensions in 1.0 only
        "unknown": {"$schema": AP_1_0, "name": "unknown", "displayName": 5, "skills": 7},
        "ext10": {"$schema": AP_1_0, "name": "ext10", "extensions": []},
        "full11": {"$schema": AP_1_1, "name": "full11", "displayName": "Full",
                   "privacyPolicyUrl": "x", "termsOfServiceUrl": "y", "keywords": ["k"],
                   "author": {"name": "A", "email": "e", "url": "u"}, "extensions": {}}}
    for folder, manifest in loaded.items():
        files.update(copilot_plugin(folder, manifest, agents=()))
    files.update(copilot_plugin("ext11", {"$schema": AP_1_1, "name": "ext11", "extensions": []},
                                agents=()))
    for field in ("displayName", "privacyPolicyUrl", "termsOfServiceUrl"):  # strings in 1.1
        files.update(copilot_plugin(field.lower(), {"$schema": AP_1_1, "name": field.lower(),
                                                    field: 5}, agents=()))
    # An Agent Plugins version Copilot CLI does not support is rejected, not read as legacy;
    # an Agent Plugins manifest outside the plugin root is no plugin.
    files.update(copilot_plugin("v2", {"$schema": AP_1_0.replace("1.0.0", "2.0.0"),
                                       "name": "v2"}, agents=()))
    files["v2/.plugin/plugin.json"] = '{"name": "v2"}\n'  # no fallback to a legacy manifest
    files.update(copilot_plugin("nested", {"$schema": AP_1_0, "name": "nested"},
                                ".github/plugin/plugin.json", agents=()))
    files.update(copilot_plugin("other", {"$schema": "https://example.com/s.json",
                                          "name": "other"}, agents=()))
    assert copilot_locations(tree(files)) == [
        ("host.copilot.not-in-root", f"{folder}/skills/a/SKILL.md", None)
        for folder in sorted([*rejected, "ext11", "nested", "v2", "displayname",
                              "privacypolicyurl", "termsofserviceurl"])]


@needs_symlinks
def test_copilot_loads_no_plugin_file_that_resolves_outside_the_plugin(tree):
    root = tree({"shared/a/SKILL.md": skill("a"), "outer/x.agent.md": COPILOT_AGENT,
                 "shared/b/SKILL.md": skill("b"),
                 **copilot_plugin("p", {"name": "p", "skills": ["extra", "skills"],
                                        "agents": ["custom", "agents"]},
                                  skills=("skills/in",), agents=("agents/in",)),
                 "p/real/c/SKILL.md": skill("c")})
    os.symlink(os.path.normpath("../shared"), root / "p/extra", target_is_directory=True)
    os.symlink(os.path.normpath("../outer"), root / "p/custom", target_is_directory=True)
    os.symlink(os.path.normpath("../../shared/b"), root / "p/skills/b", target_is_directory=True)
    os.symlink(os.path.normpath("../real/c"), root / "p/skills/c", target_is_directory=True)
    assert copilot_locations(root) == [
        ("host.copilot.agent-not-in-root", "outer/x.agent.md", None),
        ("host.copilot.agent-not-in-root", "p/custom/x.agent.md", None),
        ("host.copilot.not-in-root", "p/extra/a/SKILL.md", None),
        ("host.copilot.not-in-root", "p/extra/b/SKILL.md", None),
        ("host.copilot.not-in-root", "p/real/c/SKILL.md", None),
        ("host.copilot.not-in-root", "p/skills/b/SKILL.md", None),
        ("host.copilot.not-in-root", "shared/a/SKILL.md", None),
        ("host.copilot.not-in-root", "shared/b/SKILL.md", None)]


@needs_symlinks
def test_copilot_loads_no_skill_through_a_link_that_leaves_the_plugin_and_comes_back(tree):
    # p/skills resolves outside p, though the SKILL.md it leads to is inside it; q's link stays
    # inside q.
    root = tree({**copilot_plugin("p", {"$schema": AP_1_0, "name": "p"}, skills=(),
                                  agents=()),
                 **copilot_plugin("q", {"$schema": AP_1_0, "name": "q"}, skills=(),
                                  agents=()),
                 "p/real/a/SKILL.md": skill("a"), "q/real/c/SKILL.md": skill("c")})
    (root / "shared").mkdir()
    (root / "q/skills").mkdir()
    os.symlink(os.path.normpath("../p/real/a"), root / "shared/a", target_is_directory=True)
    os.symlink(os.path.normpath("../shared"), root / "p/skills", target_is_directory=True)
    os.symlink(os.path.normpath("../real/c"), root / "q/skills/c", target_is_directory=True)
    assert [path for _, path, _ in copilot_locations(root)] == [
        "p/real/a/SKILL.md", "p/skills/a/SKILL.md", "q/real/c/SKILL.md", "shared/a/SKILL.md"]


@needs_symlinks
def test_copilot_loads_no_plugin_whose_manifest_resolves_outside_it(tree):
    # A link to a manifest elsewhere in the lint root: a regular file inside the root, but not
    # inside the plugin.
    manifests = {"legacy": '{"name": "legacy"}\n',
                 "ap": json.dumps({"$schema": AP_1_0, "name": "ap"}) + "\n"}
    files = {f"shared/{name}.json": text for name, text in manifests.items()}
    for name in manifests:
        files[f"{name}/skills/a/SKILL.md"] = skill("a")
    root = tree(files)
    for name in manifests:
        os.symlink(os.path.normpath(f"../shared/{name}.json"), root / name / "plugin.json")
    assert copilot_locations(root) == [
        ("host.copilot.not-in-root", f"{name}/skills/a/SKILL.md", None)
        for name in sorted(manifests)]


def test_copilot_reads_no_marketplace_entry(tree):
    # A marketplace entry's paths, and a source folder without plugin.json, have no documented
    # load behaviour in Copilot CLI: only a plugin's own manifest counts.
    market = marketplace({"name": "p", "source": "plugins/p"},
                         {"name": "q", "source": "./plugins/q", "skills": "extra"})
    root = tree({".github/plugin/marketplace.json": market,
                 "plugins/p/skills/a/SKILL.md": skill("a"),
                 **copilot_plugin("plugins/q", {"name": "q"}, skills=("skills/b", "extra/c"),
                                  agents=())})
    assert copilot_locations(root) == [
        ("host.copilot.not-in-root", "plugins/p/skills/a/SKILL.md", None),
        ("host.copilot.not-in-root", "plugins/q/extra/c/SKILL.md", None)]


def test_a_claude_code_plugin_manifest_is_a_copilot_plugin_manifest_too(tree):
    root = tree(copilot_plugin("p", {"name": "p"}, ".claude-plugin/plugin.json",
                               agents=()))
    assert run(root, ["copilot", "claude-code"]) == []


def test_copilot_reads_a_plugin_manifest_once_for_its_files_and_once_to_check_it(tree, monkeypatch):
    files = copilot_plugin("p", {"name": "p"}, skills=[f"skills/s{i}" for i in range(6)],
                           agents=[f"agents/a{i}" for i in range(6)])
    root = tree(files)
    reads = []
    real = engine.read
    monkeypatch.setattr(engine, "read", lambda path, at: reads.append(path) or real(path, at))
    assert copilot_locations(root) == []
    assert reads.count(root / "p/plugin.json") == 2


def test_copilot_loads_every_skill_and_agent_of_the_sample_marketplace():
    # A plugin in each documented layout: .github/plugin/plugin.json, a root plugin.json that
    # lists its folders, and an Agent Plugins plugin.
    market = Path(__file__).resolve().parent / "fixtures" / "copilot-marketplace"
    assert run(market, ["spec", "copilot"]) == []
    assert {f.path for f in run(market, ["claude-code"])} >= {
        "plugins/review-kit/skills/code-review/SKILL.md",
        "plugins/portable-kit/com.github.copilot/agents/helper.agent.md"}


def test_host_roots_for_a_copilot_plugin_keep_working(tree):
    # A config written before plugins were recognised: its roots still accept the files, and
    # the other copilot rules still run on them.
    root = tree({"plugins/p/skills/a/SKILL.md": skill("a", "user-invocable: maybe"),
                 "plugins/p/agents/r.agent.md": "---\nname: r\n---\nBody\n",
                 ".skillchecker.yaml": {"version": 1, "host-roots": {"copilot": [
                     "plugins/*/skills/*/SKILL.md", "plugins/*/agents/*.agent.md"]}}})
    expected = [("host.copilot.agent-required-field", "plugins/p/agents/r.agent.md", 1),
                ("host.copilot.field-value", "plugins/p/skills/a/SKILL.md", 4)]
    assert found(run(root, ["copilot"])) == expected
    tree({"plugins/p/plugin.json": '{"name": "p"}\n'})
    assert found(run(root, ["copilot"])) == expected


# --- copilot plugin manifests ----------------------------------------------------------------

def manifest_findings(root, hosts=("copilot",)) -> list:
    return sorted((f.id.removeprefix("host.copilot.plugin-manifest-"), f.path, f.line,
                   f.severity.value) for f in run(root, list(hosts))
                  if f.path.endswith("plugin.json"))


def indented(manifest: dict) -> str:
    """The manifest with each key and list item on its own line, in its order, from line 2."""
    return json.dumps(manifest, indent=2) + "\n"


def test_copilot_reports_each_agent_plugins_manifest_break_that_rejects_the_plugin(tree):
    # (manifest fields after $schema, the line of the field that breaks the specification)
    rejected = {"upper": ({"name": "My-Plugin"}, 3), "long": ({"name": "a" * 65}, 3),
                "dots": ({"name": "a..b"}, 3), "noname": ({}, 1),
                "author": ({"name": "author", "author": {"name": "A", "team": "B"}}, 6),
                "keywords": ({"name": "keywords", "keywords": ["a", 1]}, 6),
                "version": ({"name": "version", "version": 1}, 4),
                "extension": ({"name": "extension", "extensions": {"com.example": 1}}, 5)}
    files, expected = {}, []
    for folder, (fields, line) in rejected.items():
        files.update(copilot_plugin(folder, indented({"$schema": AP_1_0, **fields}), agents=()))
        expected.append(("rejected", f"{folder}/plugin.json", line, "error"))
    for folder, fields, line in (("ext11", {"extensions": []}, 4),
                                 ("display11", {"displayName": 5}, 4)):
        files.update(copilot_plugin(folder, indented({"$schema": AP_1_1, "name": folder,
                                                      **fields}), agents=()))
        expected.append(("rejected", f"{folder}/plugin.json", line, "error"))
    # An Agent Plugins version Copilot CLI does not support is rejected at its $schema.
    files.update(copilot_plugin("v2", indented({"$schema": AP_1_0.replace("1.0.0", "2.0.0"),
                                                "name": "v2"}), agents=()))
    expected.append(("rejected", "v2/plugin.json", 2, "error"))
    # Reported and ignored: an unknown top-level field, and in 1.0 a non-object extensions.
    files.update(copilot_plugin("unknown", indented({"$schema": AP_1_0, "name": "unknown",
                                                     "displayName": "U", "skills": 7}),
                                agents=()))
    files.update(copilot_plugin("ext10", indented({"$schema": AP_1_0, "name": "ext10",
                                                   "extensions": []}), agents=()))
    expected += [("ignored-field", "ext10/plugin.json", 4, "warning"),
                 ("ignored-field", "unknown/plugin.json", 4, "warning"),
                 ("ignored-field", "unknown/plugin.json", 5, "warning")]
    files.update(copilot_plugin("full11", indented({
        "$schema": AP_1_1, "name": "full.tools", "displayName": "Full", "version": "1",
        "description": "d", "homepage": "h", "repository": "r", "license": "MIT",
        "privacyPolicyUrl": "x", "termsOfServiceUrl": "y", "keywords": ["k"],
        "author": {"name": "A", "email": "e", "url": "u"}, "extensions": {"com.x": {}}}),
        agents=()))
    root = tree(files)
    assert manifest_findings(root) == sorted(expected)
    # The error marks exactly the plugins whose files Copilot CLI does not load.
    errors = {path.split("/")[0] for _, path, _, level in manifest_findings(root)
              if level == "error"}
    assert errors == {path.split("/")[0] for _, path, _ in copilot_locations(root)}
    # A key the schema does not name is masked, as in frontmatter.
    unknown = [f.message for f in run(root, ["copilot"]) if f.path == "unknown/plugin.json"]
    assert unknown and not any("displayName" in m for m in unknown)


def test_copilot_warns_about_a_legacy_manifest_field_the_reference_types_otherwise(tree):
    # The reference gives no load behaviour for these, so they are warnings.
    cases = {"noname": ({"description": "d"}, "name", 1),
             "upper": ({"name": "My-Plugin"}, "name", 2),
             "number": ({"name": 7}, "name", 2),
             "desc": ({"name": "t", "description": "d" * 1025}, "field-value", 3),
             "semver": ({"name": "t", "version": "v1.0"}, "field-value", 3),
             "author": ({"name": "t", "author": {"email": "e"}}, "field-value", 3),
             "keywords": ({"name": "t", "keywords": "k"}, "field-value", 3),
             "skills": ({"name": "t", "skills": 7}, "field-value", 3),
             "agents": ({"name": "t", "agents": ["a", 1]}, "field-value", 5),
             "hooks": ({"name": "t", "hooks": []}, "field-value", 3),
             "extensions": ({"name": "t", "extensions": 5}, "field-value", 3)}
    files = {}
    for folder, (manifest, _, _) in cases.items():
        files.update(copilot_plugin(folder, indented(manifest), agents=()))
    # Every documented field with its documented type, a field the tables do not list, and
    # author members, whose types the tables do not give.
    files.update(copilot_plugin("full", indented({
        "name": "full-64", "description": "d", "version": "1.0.0-beta.1+exp.sha",
        "author": {"name": "A", "email": 5}, "homepage": "h", "repository": "r",
        "license": "MIT", "keywords": ["k"], "category": "c", "tags": ["t"],
        "agents": "agents/", "skills": ["skills/", "more/"], "commands": "commands/",
        "hooks": {}, "extensions": {"paths": ["x"], "exclusive": True}, "mcpServers": ".mcp.json",
        "lspServers": {}, "owner": 5}), agents=()))
    assert manifest_findings(tree(files)) == sorted(
        (rule, f"{folder}/plugin.json", line, "warning")
        for folder, (_, rule, line) in cases.items())


def test_copilot_warns_about_a_plugin_manifest_that_is_not_a_json_object(tree):
    files = {}
    for folder, text in {"broken": '{"name": "broken"\n', "list": "[]\n",
                         "nan": '{"name": "nan", "x": NaN}\n'}.items():
        files.update(copilot_plugin(folder, text, agents=()))
    assert manifest_findings(tree(files)) == [
        ("json", "broken/plugin.json", 2, "warning"), ("json", "list/plugin.json", 1, "warning"),
        ("json", "nan/plugin.json", 1, "warning")]


def test_copilot_checks_only_the_manifest_it_reads_for_a_plugin(tree):
    files = {
        # .plugin/plugin.json comes before a legacy root plugin.json.
        **copilot_plugin("p", '{"name": "p"}\n', ".plugin/plugin.json", agents=()),
        "p/plugin.json": '{"name": "Bad"}\n',
        # .github/plugin comes before .claude-plugin, which Copilot CLI does not read then.
        **copilot_plugin("q", '{"name": "Q"}\n', ".github/plugin/plugin.json", agents=()),
        # Claude Code installs by a name in capitals; Copilot CLI would warn on it if it read it.
        "q/.claude-plugin/plugin.json": '{"name": "Q"}\n',
        # A root manifest that targets Agent Plugins comes before every other.
        **copilot_plugin("r", indented({"$schema": AP_1_0, "name": "r"}), agents=()),
        "r/.plugin/plugin.json": "{}\n",
        # An Agent Plugins manifest outside the plugin root is no manifest Copilot CLI reads.
        **copilot_plugin("s", indented({"$schema": AP_1_0, "name": "S"}),
                         ".github/plugin/plugin.json", agents=()),
        # t/.plugin/plugin.json is t's manifest, not one of a plugin at t/.plugin.
        **copilot_plugin("t", '{"name": "T"}\n', ".plugin/plugin.json", agents=()),
        "notes/plugin.txt": "{}\n"}
    root = tree(files)
    assert manifest_findings(root) == [
        ("name", "q/.github/plugin/plugin.json", 1, "warning"),
        ("name", "t/.plugin/plugin.json", 1, "warning")]
    # No other host reads a plugin manifest.
    assert manifest_findings(root, ("spec", "claude-code", "codex", "hermes", "vscode")) == []


def test_copilot_places_a_manifest_finding_at_its_key_in_tab_indented_json(tree):
    root = tree(copilot_plugin("p", '{\n\t"description": "d",\n\t"name": "Bad"\n}\n', agents=()))
    assert manifest_findings(root) == [("name", "p/plugin.json", 3, "warning")]


def test_copilot_reads_a_manifest_as_json_reads_it_wherever_yaml_differs(tree):
    # JSON takes U+007F in a string, which YAML refuses, and nests deeper than skillchecker
    # walks YAML. An escaped surrogate pair is one character to JSON, two to PyYAML.
    deep = "[" * 200 + "]" * 200
    unknown = '{\n  "$schema": "' + AP_1_0 + '",\n  "name": "p",\n  "\\ud83d\\ude00": 1\n}\n'
    root = tree({**copilot_plugin("del", '{\n"name": "Bad",\n"x": "\x7f"\n}\n', agents=()),
                 **copilot_plugin("deep", '{\n"name": "Bad",\n"x": ' + deep + "\n}\n",
                                  agents=()),
                 **copilot_plugin("pair", unknown, agents=())})
    assert manifest_findings(root) == [("ignored-field", "pair/plugin.json", 4, "warning"),
                                       ("name", "deep/plugin.json", 2, "warning"),
                                       ("name", "del/plugin.json", 2, "warning")]


def test_copilot_reads_a_manifest_with_an_integer_python_will_not_convert(tree):
    root = tree(copilot_plugin("p", '{\n"name": "Bad",\n"n": ' + "1" * 5000 + "\n}\n",
                               agents=()))
    assert manifest_findings(root) == [("name", "p/plugin.json", 2, "warning")]


def test_a_repeated_key_in_a_json_file_is_a_duplicate_key_and_json_keeps_the_last(tree):
    rule = {"id": "repo.json-repeat", "kinds": ["plugin-manifest"], "severity": "warning",
            "message": "repeated key", "source": "https://example.com/data",
            "check": {"type": "duplicate-keys"}}
    root = tree({**copilot_plugin("p", '{\n"name": "Bad",\n"name": "p"\n}\n', agents=()),
                 ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    # The schema checks the last name, which is valid; which one Copilot CLI reads is not
    # documented, so the plugin loads no skill (#358).
    assert found(run(root, ["copilot"])) == [
        ("host.copilot.not-in-root", "p/skills/a/SKILL.md", None),
        ("host.copilot.plugin-manifest-duplicate-key", "p/plugin.json", 3),
        ("repo.json-repeat", "p/plugin.json", 3)]


def test_an_excluded_manifest_is_not_read(tree, monkeypatch):
    root = tree({**copilot_plugin("p", '{"name": "Bad"}\n', agents=()),
                 ".skillchecker.yaml": {"version": 1, "kinds": {
                     "skill": ["**/SKILL.md"],
                     "plugin-manifest": {"globs": [{"copilot-plugin": "manifest"}],
                                         "exclude": ["p/**"]}}}})
    reads = []
    real = engine.read
    monkeypatch.setattr(engine, "read", lambda path, at: reads.append(path) or real(path, at))
    assert found(run(root, ["spec"])) == []
    assert root / "p/plugin.json" not in reads


def test_copilot_reports_where_a_manifest_stops_being_json(tree):
    # A CR alone ends a line; a NaN after the text "NaN" in a string is the one reported.
    root = tree({**copilot_plugin("cr", '{\r"name":}\r', agents=()),
                 **copilot_plugin("nan", '{\n"x": "NaN",\n"y": NaN}\n', agents=())})
    assert [(f.path, f.line, f.message.rsplit(": ", 1)[-1]) for f in run(root, ["copilot"])
            if f.id == "host.copilot.plugin-manifest-json"] == [
        ("cr/plugin.json", 2, "Expecting value"), ("nan/plugin.json", 3, "NaN is not JSON")]


def test_copilot_shows_no_manifest_text_from_a_json_error(tree, monkeypatch):
    # Python's pure-Python decoder quotes the bad escape; the C one does not. The same path with
    # another hidden escape, or another unknown field of the same length, is the same finding.
    monkeypatch.setattr(json.decoder, "scanstring", json.decoder.py_scanstring)
    monkeypatch.setattr(json.scanner, "make_scanner", json.scanner.py_make_scanner)
    def shown(manifest, rule):
        return [(f.message, f.fingerprint) for f in run(
            tree(copilot_plugin("p", manifest, agents=())), ["copilot"])
            if f.id == f"host.copilot.plugin-manifest-{rule}"]
    escapes = [shown('{"name": "\\' + c + '"}\n', "json") for c in "qz"]
    assert escapes[0] == escapes[1]
    assert [m for m, _ in escapes[0]] == [
        "the plugin manifest is not a JSON object, which the Copilot CLI plugin reference "
        "requires for its fields: not JSON"]
    fields = [shown({"$schema": AP_1_0, "name": "p", key: 1}, "ignored-field")
              for key in ("skillz", "agentz")]
    assert fields[0] == fields[1] and len(fields[0]) == 1
    assert "skillz" not in fields[0][0][0]


def test_copilot_names_a_documented_author_field_and_reports_an_unknown_one_once(tree):
    root = tree({**copilot_plugin("typed", {"$schema": AP_1_0, "name": "typed",
                                            "author": {"name": 1}}, agents=()),
                 **copilot_plugin("extra", {"$schema": AP_1_0, "name": "extra",
                                            "author": {"team": 1}}, agents=())})
    assert sorted((f.path, f.message.rsplit(": ", 1)[-1]) for f in run(root, ["copilot"])
                  if f.id == "host.copilot.plugin-manifest-rejected") == [
        ("extra/plugin.json", "'***' (4 characters)"), ("typed/plugin.json", "author.name (type)")]


def test_copilot_warns_about_an_agent_plugins_schema_that_names_no_version(tree):
    # The reference rejects an unsupported version; one under the prefix without a version has
    # no documented behaviour, and its plugin keeps its location warnings.
    files = {}
    for folder, schema in (("bare", "https://agent-plugins.org/schemas/"),
                           ("latest", "https://agent-plugins.org/schemas/latest/plugin.schema.json")):
        files.update(copilot_plugin(folder, indented({"$schema": schema, "name": "My-Plugin"}),
                                    agents=()))
    root = tree(files)
    assert manifest_findings(root) == [("schema", "bare/plugin.json", 2, "warning"),
                                       ("schema", "latest/plugin.json", 2, "warning")]
    assert [path for _, path, _ in copilot_locations(root)] == [
        "bare/skills/a/SKILL.md", "latest/skills/a/SKILL.md"]


def test_a_claude_code_plugin_manifest_gets_the_copilot_findings_of_the_one_copilot_reads(
        tree, monkeypatch):
    # Both hosts read p's .claude-plugin/plugin.json, once for both plugin models, then once
    # more as a file to check; only copilot reports on it.
    root = tree(copilot_plugin("p", '{"name": "Bad"}\n', ".claude-plugin/plugin.json",
                               agents=()))
    reads = []
    real = engine.read
    monkeypatch.setattr(engine, "read", lambda path, at: reads.append(path) or real(path, at))
    assert manifest_findings(root, ("copilot", "claude-code")) == [
        ("name", "p/.claude-plugin/plugin.json", 1, "warning")]
    assert reads.count(root / "p/.claude-plugin/plugin.json") == 2


def test_a_json_file_of_any_kind_is_read_as_one_json_value(tree):
    # A config's own kinds map may keep the plugin manifests; a repository schema rule on a
    # kind of .json files checks each file's object.
    rule = {"id": "repo.json-version", "kinds": ["data"], "severity": "warning",
            "message": "no version", "source": "https://example.com/data",
            "check": {"type": "schema", "schema": {"required": ["version"]}}}
    root = tree({"data/a.json": '{\n  "name": "a"\n}\n', "data/b.json": "[1]\n",
                 "data/c.json": '{"version": "1"}\n',
                 **copilot_plugin("p", '{"name": "P"}\n', agents=()),
                 ".skillchecker.yaml": {"version": 1, "rules": [rule], "kinds": {
                     "data": ["data/*.json"], "skill": ["**/SKILL.md"],
                     "plugin-manifest": [{"copilot-plugin": "manifest"}]}}})
    # P is no lowercase kebab-case name, so its plugin loads no skill either.
    assert found(run(root, ["copilot"])) == [
        ("host.copilot.not-in-root", "p/skills/a/SKILL.md", None),
        ("host.copilot.plugin-manifest-name", "p/plugin.json", 1),
        ("repo.frontmatter-unchecked", "data/b.json", 1),
        ("repo.json-version", "data/a.json", 1)]


def test_a_json_integer_past_the_digit_limit_is_checked_as_an_integer(
        tree, default_int_digit_limit):
    rule = {"id": "repo.data-n", "kinds": ["data"], "severity": "warning",
            "message": "bad n", "source": "https://example.com/data",
            "check": {"type": "schema", "schema": {
                "properties": {"n": {"type": "integer", "minimum": 0}}}}}
    digits = "1" * 5000
    root = tree({"data/big.json": '{"n": ' + digits + "}\n",
                 "data/negative.json": '{"n": -' + digits + "}\n",
                 ".skillchecker.yaml": {"version": 1, "rules": [rule],
                                        "kinds": {"data": ["data/*.json"]}}})
    assert [(f.path, f.message) for f in run(root, ["spec"])] == [
        ("data/negative.json", "bad n: n (minimum)")]


def test_a_rule_that_reads_a_long_json_integer_as_text_reads_its_digits(
        tree, default_int_digit_limit):
    rule = {"id": "repo.data-n-length", "kinds": ["data"], "severity": "warning",
            "message": "n too long", "source": "https://example.com/data",
            "check": {"type": "field-max-length", "field": "n", "max": 4999, "coerce": "str"}}
    root = tree({"data/a.json": '{"n": ' + "1" * 5000 + "}\n",
                 ".skillchecker.yaml": {"version": 1, "rules": [rule],
                                        "kinds": {"data": ["data/*.json"]}}})
    assert found(run(root, ["spec"])) == [("repo.data-n-length", "data/a.json", 1)]


def test_a_blank_json_file_is_blank_to_a_text_present_rule(tree):
    # It is no JSON value, but its text is blank; a NUL is not whitespace, so not blank.
    rule = {"id": "repo.data-text", "kinds": ["data"], "severity": "warning",
            "message": "empty", "source": "https://example.com/data",
            "check": {"type": "text-present"}}
    root = tree({"data/empty.json": "", "data/blank.json": " \n\t\n", "data/nul.json": "\0",
                 "data/a.json": "{}\n",
                 ".skillchecker.yaml": {"version": 1, "rules": [rule],
                                        "kinds": {"data": ["data/*.json"]}}})
    assert found(run(root, ["spec"])) == [("repo.data-text", "data/blank.json", None),
                                          ("repo.data-text", "data/empty.json", None)]


def test_a_json_file_of_a_markdown_kind_is_read_as_markdown(tree):
    # A host reads a skill as Markdown with YAML frontmatter, whatever the file's name, and so
    # do the repository rules on it.
    rule = {"id": "repo.skill-description", "kinds": ["skill"], "severity": "warning",
            "message": "no description", "source": "https://example.com/data",
            "check": {"type": "schema", "schema": {"required": ["description"]}}}
    root = tree({"skills/a/skill.json": skill("a"),
                 "skills/b/skill.json": '{"name": "b", "description": "d"}\n',
                 ".skillchecker.yaml": {"version": 1, "rules": [rule], "kinds": {
                     "skill": ["**/skill.json"], "skill-file": ["**/skills/*/**"]}}})
    assert found(run(root, ["spec", "copilot"])) == [
        ("host.copilot.not-in-root", "skills/a/skill.json", None),
        ("host.copilot.not-in-root", "skills/b/skill.json", None),
        ("repo.skill-description", "skills/b/skill.json", 1),
        ("spec.missing-frontmatter", "skills/b/skill.json", 1)]


COMPLETE_CODEX_MANIFEST = json.dumps({
    "name": "demo", "skills": "./custom", "version": "1", "description": "demo",
    "author": {"name": "demo"},
    "interface": {"displayName": "A", "shortDescription": "A", "longDescription": "A",
                  "developerName": "A", "category": "A", "capabilities": [],
                  "composerIcon": "./a", "logo": "./a"}})


@pytest.mark.parametrize("host, manifest_kind, markdown_kind, manifest, text", [
    ("codex", "codex-plugin-manifest", "agent", ".codex-plugin/plugin.json",
     COMPLETE_CODEX_MANIFEST),
    ("copilot", "plugin-manifest", "agents-md", "plugin.json",
     '{"name": "demo", "description": "demo", "version": "1.0.0", "skills": "custom"}')],
    ids=["codex", "copilot"])
def test_a_json_file_of_a_manifest_kind_and_a_markdown_kind_is_read_by_each_kind(
        tree, host, manifest_kind, markdown_kind, manifest, text):
    # The host reads its manifest as JSON; the reader of a Markdown kind reads the same file as
    # Markdown. So the manifest checks see the JSON object, which has every required field,
    # and a rule of the Markdown kind sees no frontmatter, so no description. A rule of both
    # kinds reads the file both ways: the Markdown has no name, the JSON a name that is not an
    # integer.
    rule = {"id": "repo.md-description", "kinds": [markdown_kind], "severity": "warning",
            "message": "no description", "source": "https://example.com/data",
            "check": {"type": "schema", "schema": {"required": ["description"]}}}
    both = {"id": "repo.both-name", "kinds": [markdown_kind, manifest_kind],
            "severity": "warning", "message": "integer name",
            "source": "https://example.com/data",
            "check": {"type": "schema", "schema": {
                "required": ["name"], "properties": {"name": {"type": "integer"}}}}}
    root = tree({manifest: text + "\n", "custom/demo/SKILL.md": skill("demo"),
                 ".skillchecker.yaml": {"version": 1, "rules": [rule, both], "kinds": {
                     markdown_kind: ["**/plugin.json"], "skill": ["**/SKILL.md"],
                     manifest_kind: ["**/plugin.json"]}}})
    findings = run(root, [host])
    assert found(findings) == [("repo.both-name", manifest, 1), ("repo.both-name", manifest, 1),
                               ("repo.md-description", manifest, 1)]
    assert sorted(f.message.split(": ", 1)[1] for f in findings if f.id == "repo.both-name") == [
        "'name' is a required property", "name (type)"]


def test_a_complete_manifest_that_is_also_an_agent_passes_and_frees_its_baseline_entry(
        tree, capsys):
    # The tree of #394 failed with --fail-on warning on 0.17.0, on a name the manifest has. The
    # baseline entry that accepted that warning matches nothing now.
    root = tree({".codex-plugin/plugin.json": COMPLETE_CODEX_MANIFEST + "\n",
                 "custom/demo/SKILL.md": skill("demo"),
                 "baseline.yaml": "entries:\n  - fingerprint: 8cf7a52a8917b8e7-1\n"
                                  "    reason: known\n",
                 ".skillchecker.yaml": {"version": 1, "hosts": ["codex"],
                                        "baseline": "baseline.yaml", "kinds": {
                     "agent": ["**/plugin.json"], "skill": ["**/SKILL.md"],
                     "codex-plugin-manifest": ["**/plugin.json"]}}})
    assert main(["lint", str(root), "--format", "json", "--fail-on", "warning"]) == 0
    assert [f["id"] for f in json.loads(capsys.readouterr().out)["findings"]] == [
        "repo.baseline-unused"]


@pytest.mark.parametrize("files, kinds, hosts, expected", [
    # The repository rules of skill-file read the skill as JSON, which it is not, and no rule
    # reports that.
    ({"skills/a/skill.json": skill("a")},
     {"skill": ["**/skill.json"], "skill-file": ["**/skills/*/**"]}, ["spec"],
     [("repo.frontmatter-unchecked", "skills/a/skill.json", 1)]),
    # The copilot manifest json rule reports the JSON error, and nothing reads the Markdown's
    # unclosed frontmatter as a mapping.
    ({"plugin.json": "---\nname: [unclosed\n"},
     {"agents-md": ["plugin.json"], "plugin-manifest": [{"copilot-plugin": "manifest"}]},
     ["copilot"], [("host.copilot.plugin-manifest-json", "plugin.json", 1)]),
], ids=["comes", "goes"])
def test_each_reading_of_a_json_file_of_a_markdown_kind_has_its_own_parse_error(
        tree, files, kinds, hosts, expected):
    rule = {"id": "repo.data", "kinds": [next(k for k in kinds if k not in engine.MARKDOWN_KINDS)],
            "severity": "warning", "message": "no data", "source": "https://example.com/data",
            "check": {"type": "schema", "schema": {"type": "object"}}}
    root = tree({**files, ".skillchecker.yaml": {"version": 1, "rules": [rule], "kinds": kinds}})
    assert found(run(root, hosts)) == expected


def test_a_parse_error_of_the_json_reading_takes_the_n_of_the_markdown_one(tree):
    # repo.frontmatter-unchecked hashes no detail, so the findings of a file share their 16 hex
    # digits. 0.17.0 gave the YAML error of line 2 the -1; the JSON error of line 1 comes before
    # it, so the entry for -1 accepts that one, and the YAML error is reported as -2.
    rule = {"id": "repo.object", "kinds": ["agents-md", "data"], "severity": "warning",
            "message": "not an object", "source": "https://example.com/data",
            "check": {"type": "schema", "schema": {"type": "object"}}}
    root = tree({"x.json": "---\nname: [a\n---\nBody.\n",
                 "baseline.yaml": "entries:\n  - fingerprint: 1abfa8ba43ebb0f7-1\n"
                                  "    reason: known\n",
                 ".skillchecker.yaml": {"version": 1, "rules": [rule], "baseline": "baseline.yaml",
                                        "kinds": {"agents-md": ["x.json"], "data": ["x.json"]}}})
    assert [(f.id, f.line, f.fingerprint) for f in run(root, ["spec"])] == [
        ("repo.frontmatter-unchecked", 2, "1abfa8ba43ebb0f7-2")]


# A skill, an agent and an instructions file that each break one copilot rule other than the
# location rule, so a test sees whether the copilot host loads them; and that rule's finding.
BAD_SKILL = skill("a", "user-invocable: maybe")
BAD_AGENT = "---\nname: r\n---\nBody\n"
BAD_INSTRUCTIONS = "# Team rules\n"
LOADED_FINDING = {BAD_SKILL: ("host.copilot.field-value", 4),
                  BAD_AGENT: ("host.copilot.agent-required-field", 1),
                  BAD_INSTRUCTIONS: ("host.copilot.instructions-apply-to", 1)}


@pytest.mark.parametrize("user_dirs, files, loaded", [
    # A copy of a home folder.
    ({"~": ["."]},
     {".copilot/skills/a/SKILL.md": BAD_SKILL, ".agents/skills/a/SKILL.md": BAD_SKILL,
      ".copilot/agents/r.agent.md": BAD_AGENT, ".copilot/agents/team/r.agent.md": BAD_AGENT,
      ".copilot/instructions/x.instructions.md": BAD_INSTRUCTIONS,
      ".copilot/instructions/team/x.instructions.md": BAD_INSTRUCTIONS,
      # Not where the docs put a personal file: a skill one folder deeper and an instructions
      # file beside the instructions folder.
      ".copilot/skills/group/a/SKILL.md": BAD_SKILL,
      ".copilot/x.instructions.md": BAD_INSTRUCTIONS},
     {".copilot/skills/a/SKILL.md", ".agents/skills/a/SKILL.md", ".copilot/agents/r.agent.md",
      ".copilot/agents/team/r.agent.md", ".copilot/instructions/x.instructions.md",
      ".copilot/instructions/team/x.instructions.md"}),
    # A folder of installed skills linted as the root.
    ({"~/.copilot/skills": ["."]},
     {"a/SKILL.md": BAD_SKILL, "b/SKILL.md": BAD_SKILL, "SKILL.md": BAD_SKILL,
      "group/a/SKILL.md": BAD_SKILL},
     {"a/SKILL.md", "b/SKILL.md"}),
    # The folder COPILOT_HOME names, which takes the place of ~/.copilot.
    ({"~/.copilot": ["."]},
     {"skills/a/SKILL.md": BAD_SKILL, "agents/r.agent.md": BAD_AGENT,
      "instructions/x.instructions.md": BAD_INSTRUCTIONS, "x.instructions.md": BAD_INSTRUCTIONS},
     {"skills/a/SKILL.md", "agents/r.agent.md", "instructions/x.instructions.md"}),
    # Two entries of COPILOT_SKILLS_DIRS, one of COPILOT_CUSTOM_INSTRUCTIONS_DIRS.
    ({"$COPILOT_SKILLS_DIRS": ["team", "vendor/*"],
      "$COPILOT_CUSTOM_INSTRUCTIONS_DIRS": ["rules"]},
     {"team/a/SKILL.md": BAD_SKILL, "vendor/kit/a/SKILL.md": BAD_SKILL,
      "other/a/SKILL.md": BAD_SKILL, "rules/x.instructions.md": BAD_INSTRUCTIONS,
      "rules/go/x.instructions.md": BAD_INSTRUCTIONS, "team/x.instructions.md": BAD_INSTRUCTIONS},
     {"team/a/SKILL.md", "vendor/kit/a/SKILL.md", "rules/x.instructions.md",
      "rules/go/x.instructions.md"}),
    # A copy of ~/.agents/skills in a folder of the root: a skill directly in it, or one folder
    # deeper than <name>/SKILL.md, is not where the docs put one.
    ({"~/.agents/skills": ["installed"]},
     {"installed/a/SKILL.md": BAD_SKILL, "installed/SKILL.md": BAD_SKILL,
      "installed/group/a/SKILL.md": BAD_SKILL},
     {"installed/a/SKILL.md"}),
    # A folder glob matches whole folders: `vendor**` does not stand for `vendor*/` plus the
    # skill's own folder, so a SKILL.md directly in vendorabc is no skill there.
    ({"$COPILOT_SKILLS_DIRS": ["vendor**"]},
     {"vendorabc/SKILL.md": BAD_SKILL, "vendorabc/a/SKILL.md": BAD_SKILL},
     {"vendorabc/a/SKILL.md"}),
    # A folder glob names folders below the root, not the root itself, which is `.`.
    ({"$COPILOT_SKILLS_DIRS": ["*"]},
     {"team/SKILL.md": BAD_SKILL, "team/a/SKILL.md": BAD_SKILL},
     {"team/a/SKILL.md"}),
])
def test_a_folder_the_config_names_a_copilot_user_location_is_loaded_as_one(tree, user_dirs, files,
                                                                           loaded):
    root = tree(files)
    location = {"host.copilot.not-in-root", "host.copilot.agent-not-in-root",
                "host.copilot.instructions-not-in-root"}
    before = run(root, ["copilot", "claude-code"])
    # .agents/skills is a project location too, so the host loads it without the config.
    assert {f.path for f in before if f.id in location} == {
        path for path in files if not path.startswith(".agents/skills/")}
    tree({".skillchecker.yaml": {"version": 1, "user-dirs": user_dirs}})
    after = run(root, ["copilot", "claude-code"])
    # The files in the location lose their location finding and get the other copilot rules;
    # every other finding, of copilot or another host, stays as it was, fingerprint included.
    assert {f.path for f in after if f.id in location} == set(files) - loaded
    assert {f for f in after if f.path not in loaded or f.host != "copilot"} == {
        f for f in before if f.path not in loaded or f.host != "copilot"}
    assert found(f for f in after if f.host == "copilot" and f.id not in location) == sorted(
        (rule, path, line) for path in loaded for rule, line in [LOADED_FINDING[files[path]]])


def test_a_user_location_replaces_the_host_roots_its_layout_needed(tree):
    root = tree({"a/SKILL.md": BAD_SKILL, "b/SKILL.md": skill("b"), "SKILL.md": BAD_SKILL,
                 "a/notes/SKILL.md": BAD_SKILL})
    tree({".skillchecker.yaml": {"version": 1, "host-roots": {"copilot": ["*/SKILL.md"]}}})
    by_hand = run(root, ["spec", "copilot"])
    tree({".skillchecker.yaml": {"version": 1, "user-dirs": {"~/.copilot/skills": ["."]}}})
    assert run(root, ["spec", "copilot"]) == by_hand
    assert ("host.copilot.field-value", "a/SKILL.md", 4) in found(by_hand)


def test_a_user_location_is_matched_from_the_lint_root_only(tree):
    # Inside a checkout, host-roots also match from the folders above the root; a user
    # location is a folder of the lint root, so a SKILL.md at the top of the skills folder is
    # no skill there even though it is one folder below the checkout's root.
    root = tree({".git/HEAD": "ref: refs/heads/main\n", "skills/SKILL.md": BAD_SKILL,
                 "skills/a/SKILL.md": BAD_SKILL,
                 "lint.yaml": {"version": 1, "user-dirs": {"~/.copilot/skills": ["."]}}})
    assert found(run(root / "skills", ["copilot"], root / "lint.yaml")) == [
        ("host.copilot.field-value", "a/SKILL.md", 4),
        ("host.copilot.not-in-root", "SKILL.md", None)]


@pytest.mark.parametrize("folder", ["vendor/*", "vendor/cache"])
def test_a_scan_that_skips_folders_starts_at_the_user_location(tree, folder):
    # A folder named `cache` that the scan skips: the location itself, however the config
    # names it, is where the scan starts, so only a `cache` folder inside it is skipped.
    rule = {"id": "repo.placed", "kinds": ["skill"], "severity": "warning", "message": "m",
            "source": "https://example.test",
            "check": {"type": "in-root", "roots": ["placed/**"], "skip-dirs": ["cache"],
                      "user-roots": {"~/.copilot/skills": ["**/SKILL.md"]}}}
    root = tree({"vendor/cache/a/SKILL.md": skill("a"), "vendor/cache/cache/b/SKILL.md": skill("b"),
                 ".skillchecker.yaml": {"version": 1, "rules": [rule],
                                        "user-dirs": {"~/.copilot/skills": [folder]}}})
    assert found(run(root, ["spec"])) == [
        ("repo.placed", "vendor/cache/cache/b/SKILL.md", None)]


@pytest.mark.skipif(os.name == "nt", reason="Windows takes no '*' in a file name")
def test_a_user_location_whose_name_holds_a_star_is_scanned_from_that_folder(tree):
    # The folder `vendor/*` matches is a name, not a glob: its `*` does not move the scan's
    # start up to vendor/, so the location itself is not taken for a skipped folder.
    rule = {"id": "repo.placed", "kinds": ["skill"], "severity": "warning", "message": "m",
            "source": "https://example.test",
            "check": {"type": "in-root", "roots": ["placed/**"], "skip-dirs": ["cache*"],
                      "user-roots": {"~/.copilot/skills": ["**/SKILL.md"]}}}
    root = tree({"vendor/cache*/a/SKILL.md": skill("a"),
                 "vendor/cache*/cache-old/b/SKILL.md": skill("b"),
                 ".skillchecker.yaml": {"version": 1, "rules": [rule],
                                        "user-dirs": {"~/.copilot/skills": ["vendor/*"]}}})
    assert found(run(root, ["spec"])) == [
        ("repo.placed", "vendor/cache*/cache-old/b/SKILL.md", None)]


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
        ("host.claude-code.agent-name-required", "loose/.claude/agents/nameless.agent.md", 1),
        ("host.claude-code.plugin-manifest-name", "plug/.claude-plugin/plugin.json", 1)]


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


@pytest.mark.parametrize("data, detail", [
    # A message of the fixed safe set is shown as it is.
    (agent("a", "description: Use it. Context: a colon here").encode(),
     "mapping values are not allowed here"),
    # Any other shows only where the error is.
    (agent("a", "initialPrompt: !!int SECRETMARKER").encode(), "YAML error at line 4, column 16"),
    # A file that is not text shows the byte that stops it.
    (b"---\nname: \xff\n---\n", "not UTF-8: byte 0xff"),
    (b"---\nname: \xff\n---\n\x00", "not UTF-8: byte 0xff"),
    # A NUL is text, which YAML refuses.
    (b"---\nname: a\x00\n---\n", "unacceptable character #x0000: special characters are not"
                                  ' allowed\n  in "<unicode string>", position 7')])
def test_claude_code_shows_where_plugin_subagent_yaml_does_not_parse(tree, data, detail):
    root = tree(PLUGIN)
    for path in ("plug/agents/a.md", ".claude/agents/a.md"):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)
    found = run(root, ["claude-code"])
    assert sorted(f.id for f in found) == ["host.claude-code.agent-frontmatter-yaml",
                                           "host.claude-code.plugin-agent-frontmatter-yaml"]
    assert [f.message[-len(detail) - 2:] for f in found] == [f": {detail}"] * 2


def test_a_plugin_subagent_yaml_fingerprint_hashes_the_shown_error_only(tree):
    # The first two differ only in text the finding hides; the third in where the error is.
    fingerprints = []
    for value in ("!!int SECRETMARKER", "!!int OTHERMARKER!", " !!int SECRETMARKER"):
        root = tree({**PLUGIN, "plug/agents/a.md": agent("a", f"initialPrompt: {value}")})
        [finding] = run(root, ["claude-code"])
        assert "MARKER" not in finding.message
        fingerprints.append(finding.fingerprint)
    assert fingerprints[0] == fingerprints[1] != fingerprints[2]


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
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.plugin-manifest-name", "plug/.claude-plugin/plugin.json", 1)]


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
    assert sorted(looked) == sorted(root.joinpath(*d, ".claude-plugin", name)
                                    for d in ([], ["a"], ["a", "b"], ["a", "b", "c"])
                                    for name in ("plugin.json", "marketplace.json"))


def test_claude_code_reads_a_plugin_manifest_once_for_its_subagents_and_once_to_check_it(
        tree, monkeypatch):
    reads = []
    real = engine.read
    monkeypatch.setattr(engine, "read", lambda path, at: reads.append(path) or real(path, at))
    root = tree({**PLUGIN, **{f"plug/agents/a{i}.md": agent(f"a{i}") for i in range(10)}})
    assert run(root, ["claude-code"]) == []
    assert reads.count(root / "plug/.claude-plugin/plugin.json") == 2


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


# --- codex plugins ---------------------------------------------------------------------------

CODEX_MANIFEST = ".codex-plugin/plugin.json"


def compat(name, **fields) -> dict:
    return {"name": name, "version": "1.0.0", "description": "Demo.", **fields}


def codex_plugin(folder: str, manifest: dict | str, at: str = CODEX_MANIFEST,
                 skills=("skills/a",)) -> dict:
    """A plugin folder: the manifest at `at` and a SKILL.md in each skill folder, from the
    folder."""
    text = manifest if isinstance(manifest, str) else json.dumps(manifest) + "\n"
    files = {f"{folder}/{at}": text}
    files.update({f"{folder}/{s}/SKILL.md": skill(s.rsplit("/", 1)[-1]) for s in skills})
    return files


def codex_locations(root) -> list:
    return [path for rule, path, _ in found(run(root, ["codex"]))
            if rule == "host.codex.not-in-root"]


def test_codex_loads_and_checks_the_skills_of_a_codex_plugin(tree):
    # The minimal manifest of #349, with no listing metadata, which the manifest rules report.
    root = tree({**codex_plugin(".", {"name": "demo", "skills": "./skills/"}),
                 "skills/bare/SKILL.md": "---\nname: bare\n---\nBody.\n"})
    assert found(run(root, ["codex"])) == [
        ("host.codex.description-required", "skills/bare/SKILL.md", 1)] + [
        ("host.codex.plugin-manifest-required-field", CODEX_MANIFEST, 1)] * 4


def test_codex_and_claude_code_both_load_a_plugin_with_both_manifests(tree):
    root = tree({**codex_plugin(".", complete("demo")),
                 ".claude-plugin/plugin.json": '{"name": "demo"}\n'})
    assert run(root, ["codex", "claude-code"]) == []


def test_codex_names_itself_for_a_plugin_skill_whose_frontmatter_does_not_parse(tree):
    # Claude Code loads the skill too, by .claude-plugin/plugin.json; 0.15.0 named only it.
    rel = "skills/a/SKILL.md"
    root = tree({**codex_plugin(".", complete("demo"), skills=()),
                 ".claude-plugin/plugin.json": '{"name": "demo"}\n',
                 rel: "---\nname: a\ndescription: [unclosed\n---\nBody.\n"})
    assert [(f.id, f.path, f.message.rpartition(" (")[2])
            for f in run(root, ["claude-code", "codex"])] == [
        ("repo.frontmatter-unchecked", rel, "claude-code, codex)")]


def test_codex_loads_a_skill_one_folder_below_each_listed_path(tree):
    root = tree(codex_plugin("plugins/p", compat("p", skills=["./skills", "./more/"]),
                             skills=("skills/a", "more/b", "skills/group/c", "skills",
                                     "skills/.drafts", "other/d")))
    assert codex_locations(root) == [
        "plugins/p/other/d/SKILL.md", "plugins/p/skills/.drafts/SKILL.md",
        "plugins/p/skills/SKILL.md", "plugins/p/skills/group/c/SKILL.md"]


def test_codex_loads_no_skill_from_a_path_the_path_rules_drop_or_without_skills(tree):
    # Paths start with ./ and stay below the plugin root; no page gives a default folder.
    cases = {"bare": "skills", "dot": "./", "self": "./.", "up": "./x/../skills",
             "abs": "/skills", "slash": ".//skills", "back": ".\\skills", "number": 7,
             "items": [7, None], "mixed": ["./skills", 7]}
    files = {}
    for folder, listed in {**cases, "control": "./skills"}.items():
        files.update(codex_plugin(folder, compat(folder, skills=listed),
                                  skills=("skills/a", "a")))
    files.update(codex_plugin("nokey", compat("nokey")))
    assert codex_locations(tree(files)) == sorted(
        [path for folder in cases for path in (f"{folder}/a/SKILL.md",
                                               f"{folder}/skills/a/SKILL.md")]
        + ["control/a/SKILL.md", "nokey/skills/a/SKILL.md"])


def test_codex_drops_a_listed_path_with_a_backslash_after_its_dot_slash(tree):
    # On Windows the backslash nests the folder; elsewhere it is part of its name.
    root = tree({**codex_plugin("p", compat("p", skills=["./sk\\ills", "./good"]),
                                skills=("good/a",)),
                 "p/sk\\ills/a/SKILL.md": skill("a")})
    assert [path.startswith("p/sk") for path in codex_locations(root)] == [True]


def test_codex_loads_no_skill_of_a_manifest_without_a_valid_name(tree):
    full = compat("x", skills="./skills/")
    manifests = {"broken": "{\n", "array": "[]\n",
                 "noname": {k: v for k, v in full.items() if k != "name"},
                 "empty": {**full, "name": ""}, "number": {**full, "name": 5},
                 "long": {**full, "name": "a" * 65},
                 "schema": {"$schema": "https://example.test/s.json", **full}}
    files = {}
    for folder, manifest in manifests.items():
        files.update(codex_plugin(folder, manifest))
    # Listing and review metadata, missing or against the field tables, does not decide
    # whether Codex loads the plugin (docs/codex-plugins.md, question 4).
    files.update(codex_plugin("minimal", {"name": "a" * 64, "skills": "./skills/"}))
    files.update(codex_plugin("metadata", {
        **full, "version": 1, "description": "d" * 4001, "author": 42, "keywords": "k",
        "homepage": "https://", "interface": {"capabilities": [1]},
        "extensions": {"com.openai": {"publication": {"countries": ["NOTACOUNTRY"]}}}}))
    assert codex_locations(tree(files)) == [f"{folder}/skills/a/SKILL.md"
                                            for folder in sorted(manifests)]


def test_codex_loads_the_skills_folder_of_a_portable_plugin(tree):
    # A skills key in either manifest adds nothing to a portable plugin.
    files = {**codex_plugin("ap", {"$schema": AP_1_0, "name": "ap", "skills": "./extra/"},
                            "plugin.json", skills=("skills/a", "extra/b", "skills/g/c")),
             **codex_plugin("ap", compat("ap", skills="./extra/"), skills=())}
    # Another Agent Plugins version, a manifest that breaks the specification, or a root
    # plugin.json that is not JSON: no plugin, and the compatibility manifest does not stand in.
    for folder, top in (("v11", json.dumps({"$schema": AP_1_1, "name": "v11"})),
                        ("upper", json.dumps({"$schema": AP_1_0, "name": "Upper"})),
                        ("broken", "{")):
        files.update(codex_plugin(folder, compat(folder, skills="./skills/")))
        files[f"{folder}/plugin.json"] = top + "\n"
    # A root plugin.json without an Agent Plugins $schema is no Codex manifest.
    files.update(codex_plugin("plain", compat("plain", skills="./skills/")))
    files["plain/plugin.json"] = '{"name": "plain"}\n'
    files.update(codex_plugin("alone", compat("alone", skills="./skills/"), "plugin.json"))
    # The .codex-plugin folder is part of the plugin above it.
    files.update(codex_plugin("meta", {"$schema": AP_1_0, "name": "meta"}, CODEX_MANIFEST,
                              skills=("skills/a", ".codex-plugin/skills/b")))
    assert codex_locations(tree(files)) == [
        "alone/skills/a/SKILL.md", "ap/extra/b/SKILL.md", "ap/skills/g/c/SKILL.md",
        "broken/skills/a/SKILL.md", "meta/.codex-plugin/skills/b/SKILL.md",
        "meta/skills/a/SKILL.md", "upper/skills/a/SKILL.md", "v11/skills/a/SKILL.md"]


@needs_symlinks
def test_codex_loads_no_plugin_skill_that_resolves_outside_the_plugin(tree):
    root = tree({"shared/a/SKILL.md": skill("a"), "shared/b/SKILL.md": skill("b"),
                 "shared/m.json": json.dumps(compat("m", skills="./skills/")) + "\n",
                 "m/skills/c/SKILL.md": skill("c"),
                 **codex_plugin("p", compat("p", skills=["./extra", "./skills"]),
                                skills=("skills/in",))})
    os.symlink(os.path.normpath("../shared"), root / "p/extra", target_is_directory=True)
    os.symlink(os.path.normpath("../../shared/b"), root / "p/skills/b", target_is_directory=True)
    (root / "m/.codex-plugin").mkdir()
    os.symlink(os.path.normpath("../../shared/m.json"), root / "m" / CODEX_MANIFEST)
    assert codex_locations(root) == [
        "m/skills/c/SKILL.md", "p/extra/a/SKILL.md", "p/extra/b/SKILL.md",
        "p/skills/b/SKILL.md", "shared/a/SKILL.md", "shared/b/SKILL.md"]


# --- codex plugin manifests ------------------------------------------------------------------

# The interface fields that OpenAI's listing table requires in the Codex format.
CODEX_INTERFACE = {"displayName": "Demo", "shortDescription": "A demo", "longDescription": "Demo.",
                   "developerName": "Acme", "category": "Productivity", "capabilities": [],
                   "composerIcon": "./assets/icon.png", "logo": "./assets/logo.png"}


def complete(name, **fields) -> dict:
    """A compatibility manifest with every field the tables require for Codex; `fields` replace
    or follow them."""
    return {"name": name, "version": "1.0.0", "description": "Demo.", "author": {"name": "Acme"},
            "interface": CODEX_INTERFACE, "skills": "./skills/", **fields}


def codex_manifest_findings(root, hosts=("codex",)) -> list:
    return sorted((f.id.removeprefix("host.codex.plugin-manifest-"), f.path, f.line,
                   f.severity.value) for f in run(root, list(hosts))
                  if f.id.startswith("host.codex.plugin-manifest-"))


def line_of(text: str, key: str, nth: int = 1) -> int:
    """The line of the `nth` key `key` in the JSON `text`."""
    lines = [i for i, line in enumerate(text.splitlines(), 1) if line.lstrip().startswith(
        f'"{key}":')]
    return lines[nth - 1]


def test_codex_warns_about_a_field_the_openai_tables_require_for_codex_and_that_is_missing(tree):
    # (manifest, the key of the object that lacks fields, how many it lacks); a key of None is
    # the manifest's own object, and a key with a list is the list's first item, a line below.
    cases = {"bare": ({"name": "bare", "skills": "./skills/"}, None, 4),
             "noauthor": (complete("noauthor", author={"email": "a@example.com"}), "author", 1),
             "nolisting": (complete("nolisting", interface={"displayName": "D"}), "interface", 7),
             "nocase": (complete("nocase", extensions={"com.openai": {"review": {
                 "test_cases": {"positive": [{"tools_triggered": "t"}]}}}}), "positive", 2)}
    files, expected = {}, []
    for folder, (manifest, key, count) in cases.items():
        text = indented(manifest)
        files.update(codex_plugin(folder, text))
        line = 1 if key is None else line_of(text, key) + (key == "positive")
        expected += [("required-field", f"{folder}/{CODEX_MANIFEST}", line, "warning")] * count
    root = tree(files)
    assert codex_manifest_findings(root) == sorted(expected)
    # The metadata does not decide whether Codex loads the plugin (question 4).
    assert codex_locations(root) == []


def test_codex_warns_about_a_value_not_of_the_type_or_form_the_openai_tables_give(tree):
    def published(**fields) -> dict:
        return {"extensions": {"com.openai": {"publication": fields}}}

    def translated(**fields) -> dict:
        return published(translations={"fr-FR": fields})

    cases = {"description": {"description": "d" * 4001},
             "author": {"author": "Acme"},
             "authorurl": {"author": {"name": "Acme", "url": "http://example.com"}},
             "authorname": {"author": {"name": "a" * 121}},
             "homepage": {"homepage": "http://example.com"}, "keywords": {"keywords": "k"},
             "skills": {"skills": ["./skills/", "more/"]},
             "mcp": {"mcpServers": ".mcp.json"}, "extensions": {"extensions": "x"},
             "interface": {"interface": "Demo"},
             "capabilities": {"interface": {**CODEX_INTERFACE, "capabilities": "Read"}},
             "logo": {"interface": {**CODEX_INTERFACE, "logo": "assets/logo.png"}},
             "color": {"interface": {**CODEX_INTERFACE, "brandColor": "blue"}},
             "website": {"interface": {**CODEX_INTERFACE, "websiteURL": "http://example.com"}},
             "prompt": {"interface": {**CODEX_INTERFACE, "defaultPrompt": ["a", 5]}},
             "onboarding": {"extensions": {"com.openai": {"onboardingSkill": "skills/a/SKILL.md"}}},
             "onboardingfile": {"extensions": {"com.openai": {"onboardingSkill": "./README.md"}}},
             "commerce": {"extensions": {"com.openai": {"review": {"commerce": "no"}}}},
             "countries": published(countries="US"), "country": published(countries=["us"]),
             "subtitle": translated(subtitle=5), "subtitlelong": translated(subtitle="s" * 31),
             "subtitletab": translated(subtitle="a\tb"),
             "subtitlelines": translated(subtitle="a\nb"),
             "subtitleblank": translated(subtitle="  "),
             "translationlong": translated(description="d" * 4001),
             "translationtab": translated(description="a\tb")}
    # The key whose value breaks the tables, which of its kind in the file it is, and how many
    # lines below the key the value is: a list's second item is two.
    keys = {"authorurl": ("url", 1, 0), "authorname": ("name", 2, 0), "skills": ("skills", 1, 2),
            "capabilities": ("capabilities", 1, 0), "logo": ("logo", 1, 0),
            "color": ("brandColor", 1, 0), "website": ("websiteURL", 1, 0),
            "onboarding": ("onboardingSkill", 1, 0), "onboardingfile": ("onboardingSkill", 1, 0),
            "commerce": ("commerce", 1, 0), "countries": ("countries", 1, 0),
            "country": ("countries", 1, 1), "mcp": ("mcpServers", 1, 0),
            "prompt": ("defaultPrompt", 1, 2), "translationlong": ("description", 2, 0),
            "translationtab": ("description", 2, 0)}
    files, expected = {}, []
    for folder, fields in cases.items():
        text = indented(complete(folder, **fields))
        files.update(codex_plugin(folder, text))
        key, nth, below = keys.get(folder, ("subtitle", 1, 0) if folder.startswith("subtitle")
                                   else (next(iter(fields)), 1, 0))
        expected.append(("field-value", f"{folder}/{CODEX_MANIFEST}",
                         line_of(text, key, nth) + below, "warning"))
    root = tree(files)
    assert codex_manifest_findings(root) == sorted(expected)
    # A path that does not start with ./ lists nothing, as before; the others still load.
    assert codex_locations(root) == []


def test_codex_checks_no_submission_limit_unknown_field_or_portable_manifest(tree):
    # Values the tables allow, null where they say so, past the limits they give for
    # submission only, and fields they do not list: no finding.
    full = complete("Acme_Notes", version=1, keywords=[f"k{i}" for i in range(26)],
                    homepage="HTTPS://example.com", repository=5,
                    license=["MIT"], skills="./skills/", mcpServers="./.mcp.json", id=7,
                    hooks={}, apps="./.app.json", interface={
                        **CODEX_INTERFACE, "displayName": "d" * 31,
                        "capabilities": [f"c{i}" for i in range(21)],
                        "defaultPrompt": ["p" * 129] * 4, "brandColor": "#2357c6",
                        "brandColorDark": "#8CB4FF", "composerIconDark": "./a/d.png",
                        "logoDark": "./a/l.png", "websiteURL": "https://example.com",
                        "screenshots": []},
                    extensions={"com.openai": {
                        "onboardingSkill": "./skills/a/SKILL.md",
                        "review": {"test_cases": {"positive": [{"description": "d" * 4001,
                                                                "prompt": "p"}],
                                                  "negative": []},
                                   "demo_recording_url": None, "commerce": None,
                                   "commerce_description": None},
                        "publication": {"countries": ["US"], "release_notes": None,
                                        "translations": {"fr-FR": {
                                            "subtitle": " " + "s" * 29,
                                            "description": "line\n" + "d" * 3995}}}},
                        "com.example": 5})
    nulls = complete("nulls", extensions={"com.openai": {
        "review": {"test_cases": None}, "publication": {"translations": None}}})
    files = {**codex_plugin("full", full), **codex_plugin("nulls", nulls),
             # A portable manifest's Agent Plugins rules are the copilot host's, and its OpenAI
             # extension is not checked.
             **codex_plugin("portable", {"$schema": AP_1_0, "name": "portable", "extensions": {
                 "com.openai": {"interface": {"logo": 5}}}}, "plugin.json"),
             # A compatibility manifest that the portable one shadows is not read.
             **codex_plugin("portable", {"name": "x", "description": 1}, skills=()),
             # The one break among them, so that the others are checked too.
             **codex_plugin("nologo", complete("nologo", interface={
                 k: v for k, v in CODEX_INTERFACE.items() if k != "logo"}))}
    root = tree(files)
    assert codex_manifest_findings(root) == [
        ("required-field", f"nologo/{CODEX_MANIFEST}", 1, "warning")]
    assert codex_locations(root) == []
    # No other host reads a Codex compatibility manifest as one; copilot reads a plugin.json in
    # any folder as a legacy manifest of that folder.
    assert [f.path for f in run(root, ["spec", "claude-code", "hermes", "vscode"])
            if f.path.endswith(CODEX_MANIFEST)] == []


def test_codex_warns_about_a_compatibility_manifest_without_its_identity(tree):
    # A $schema, which the tables say to omit, or no name of 1 to 64 characters: no plugin,
    # though no page says Codex refuses it (question 4).
    cases = {"schema": ({"$schema": "https://example.test/s.json", **complete("schema")},
                        "schema", "$schema"),
             "number": (complete("number", **{"$schema": 5}), "schema", "$schema"),
             "noname": ({k: v for k, v in complete("x").items() if k != "name"}, "name", None),
             "empty": (complete(""), "name", "name"), "long": (complete("a" * 65), "name", "name"),
             "type": (complete(5), "name", "name")}
    files, expected = {}, []
    for folder, (manifest, rule, key) in cases.items():
        text = indented(manifest)
        files.update(codex_plugin(folder, text))
        expected.append((rule, f"{folder}/{CODEX_MANIFEST}", 1 if key is None else line_of(
            text, key), "warning"))
    files.update(codex_plugin("ok", complete("a" * 64, skills="./skills/")))
    # An Agent Plugins $schema makes it no manifest of the plugin, as for Copilot CLI: it is not
    # read, so it gets no finding, and its skills do not load either.
    files.update(codex_plugin("targets", {"$schema": AP_1_0, **complete("targets")}))
    root = tree(files)
    assert codex_manifest_findings(root) == sorted(expected)
    assert codex_locations(root) == [f"{folder}/skills/a/SKILL.md"
                                     for folder in sorted([*cases, "targets"])]


def test_codex_warns_about_a_plugin_manifest_that_is_not_a_json_object(tree):
    files = {}
    for folder, text in {"broken": '{"name": "broken"\n', "list": "[]\n"}.items():
        files.update(codex_plugin(folder, text))
    # A root plugin.json that cannot be read might target Agent Plugins, so it is the manifest.
    files.update(codex_plugin("top", "{\n", "plugin.json"))
    assert codex_manifest_findings(tree(files)) == [
        ("json", f"broken/{CODEX_MANIFEST}", 2, "warning"),
        ("json", f"list/{CODEX_MANIFEST}", 1, "warning"),
        ("json", "top/plugin.json", 2, "warning")]


def test_a_config_kind_named_codex_plugin_manifest_gets_the_codex_manifest_checks(tree):
    # The kind's name selects the rules, whatever its globs; the field rules check a
    # .codex-plugin/plugin.json, and any other file of the kind gets the json and duplicate-key
    # rules only. A
    # config that replaces the default kinds and does not name it gets no manifest checks.
    rule = {"id": "repo.manifest-keys", "kinds": ["codex-plugin-manifest"],
            "severity": "warning", "message": "repeated key", "source": "https://example.com/k",
            "check": {"type": "duplicate-keys"}}
    files = {"data/a.json": indented({"name": "a"}), "data/b.json": "[1]\n",
             "data/c.md": "---\nname: c\n", **codex_plugin("p", {"name": "p"})}
    named = tree({**files, ".skillchecker.yaml": {"version": 1, "rules": [rule], "kinds": {
        "skill": ["**/SKILL.md"],
        "codex-plugin-manifest": ["data/*.json", "data/*.md", "**/plugin.json"]}}})
    # data/b.json does not parse: the codex json rule reports it, in place of the
    # repo.frontmatter-unchecked error that a rule needing it parsed gets with no such rule. An
    # unclosed frontmatter is no JSON error, so data/c.md keeps that error.
    assert found(f for f in run(named, ["codex"]) if f.path.startswith(("data/", "p/."))) == [
        ("host.codex.plugin-manifest-json", "data/b.json", 1)] + [
        ("host.codex.plugin-manifest-required-field", f"p/{CODEX_MANIFEST}", 1)] * 4 + [
        ("repo.frontmatter-unchecked", "data/c.md", 1)]
    # A Markdown file of the kind whose frontmatter closes but does not parse gets the json
    # warning for its YAML error, as a plugin-manifest file does from the copilot host.
    tree({"data/c.md": "---\nname: [\n---\n"})
    assert found(f for f in run(named, ["codex"]) if f.path == "data/c.md") == [
        ("host.codex.plugin-manifest-json", "data/c.md", 2)]
    assert found(f for f in run(named, ["spec"]) if f.path.endswith(".json")) == [
        ("repo.frontmatter-unchecked", "data/b.json", 1)]
    unnamed = tree({**files, ".skillchecker.yaml": {"version": 1, "kinds": {
        "skill": ["**/SKILL.md"]}}})
    assert codex_manifest_findings(unnamed) == []


def test_a_config_that_replaces_the_kinds_lists_codex_plugin_manifest_by_its_item(tree):
    kinds = {"skill": ["**/SKILL.md"], "codex-plugin-manifest": [{"codex-plugin": "manifest"}]}
    root = tree({**codex_plugin("p", {"name": "p"}),
                 # A compatibility manifest that the portable one shadows gets no finding.
                 **codex_plugin("q", {"$schema": AP_1_0, "name": "q"}, "plugin.json"),
                 **codex_plugin("q", {"name": "q"}, skills=()),
                 ".skillchecker.yaml": {"version": 1, "kinds": kinds}})
    assert [(rule, path) for rule, path, *_ in codex_manifest_findings(root)] == [
        ("required-field", f"p/{CODEX_MANIFEST}")] * 4


def test_a_repo_rule_may_name_the_codex_plugin_manifest_kind_with_the_default_kinds(tree):
    # 0.16.0 stopped on it as an unknown kind (exit 2).
    rule = {"id": "repo.manifest-keys", "kinds": ["codex-plugin-manifest"], "severity": "warning",
            "message": "repeated key", "source": "https://example.com/k",
            "check": {"type": "duplicate-keys"}}
    root = tree({**codex_plugin("p", '{"name": "p", "name": "p"}\n'),
                 ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    assert found(run(root, ["spec"])) == [("repo.manifest-keys", f"p/{CODEX_MANIFEST}", 1)]


def test_codex_reports_a_broken_manifest_that_a_rule_on_another_kind_needs_parsed(tree):
    # A .codex-plugin/plugin.json is a plugin-manifest file too, the legacy manifest Copilot CLI
    # reads for the folder .codex-plugin: the codex json rule reports its parse error, in place
    # of repo.frontmatter-unchecked.
    rule = {"id": "repo.manifest-keys", "kinds": ["plugin-manifest"], "severity": "warning",
            "message": "repeated key", "source": "https://example.com/k",
            "check": {"type": "duplicate-keys"}}
    root = tree({**codex_plugin("p", '{"name": "p"\n'),
                 ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    assert found(f for f in run(root, ["codex"]) if f.path.endswith(".json")) == [
        ("host.codex.plugin-manifest-json", f"p/{CODEX_MANIFEST}", 2)]
    assert found(f for f in run(root, ["spec"]) if f.path.endswith(".json")) == [
        ("repo.frontmatter-unchecked", f"p/{CODEX_MANIFEST}", 2)]
    # A baseline entry that accepted that error is unused now, and does not accept the warning.
    [error] = [f for f in run(root, ["spec"]) if f.path.endswith(".json")]
    tree({".skillchecker.yaml": {"version": 1, "rules": [rule], "baseline": "baseline.yaml"},
          "baseline.yaml": f"entries:\n  - fingerprint: {error.fingerprint}\n    reason: known\n"})
    assert sorted(f.id for f in run(root, ["codex"]) if f.path.endswith((".json", ".yaml"))) == [
        "host.codex.plugin-manifest-json", "repo.baseline-unused"]


def test_a_host_profile_of_the_config_gets_the_codex_plugin_manifest_files(tree):
    profile = ("host: acme\ntitle: Acme\nkinds:\n  codex-plugin-manifest:\n    rules:\n"
               "      - id: host.acme.manifest-json\n        severity: warning\n"
               "        message: not JSON\n        source: https://example.test/acme\n"
               "        check: {type: frontmatter-parses}\n")
    root = tree({**codex_plugin("p", '{"name": "p"\n'), "hosts/acme/profile.yaml": profile,
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}})
    assert found(run(root, ["acme"])) == [("host.acme.manifest-json", f"p/{CODEX_MANIFEST}", 2)]


def test_codex_checks_a_long_translated_text_in_time_linear_in_its_length(tree):
    # A pattern that tried every split of the text around its first non-space would take
    # minutes on a manifest near the 1 MiB read limit.
    text = "a" * 200_000 + "\t"
    root = tree(codex_plugin("p", complete("p", extensions={"com.openai": {"publication": {
        "translations": {"fr-FR": {"subtitle": text, "description": text}}}}})))
    start = time.monotonic()
    # Each is over its length limit and ends in a tab: two breaks of each.
    assert [rule for rule, *_ in codex_manifest_findings(root)] == ["field-value"] * 4
    assert time.monotonic() - start < 10


def test_codex_gives_no_compatibility_rule_to_a_portable_manifest_seen_from_above(tree):
    # A lint root that is a .codex-plugin folder of a Git checkout: its plugin.json, a portable
    # manifest of the lint root, is at .codex-plugin/plugin.json from the checkout's root.
    root = tree({".git/HEAD": "ref: refs/heads/main\n",
                 ".codex-plugin/plugin.json": json.dumps({"$schema": AP_1_0, "name": "x"}),
                 ".codex-plugin/skills/a/SKILL.md": skill("a")}) / ".codex-plugin"
    assert codex_manifest_findings(root) == []
    assert codex_locations(root) == []


def test_codex_reports_a_plugin_manifest_it_cannot_read(tree):
    root = tree(codex_plugin("big", '{"name": "big"}' + " " * (1 << 20) + "\n"))
    assert [(rule, path) for rule, path, _ in found(run(root, ["codex"]))
            if path.endswith(".json")] == [("repo.not-checked", f"big/{CODEX_MANIFEST}")]


# --- plugin manifests that repeat a key (#358) -----------------------------------------------

# The manifest each host reads, at a location where a `skills` path that starts with ./ lists
# a folder of skill folders.
MANIFEST_OF = {"claude-code": ".claude-plugin/plugin.json", "copilot": "plugin.json",
               "codex": CODEX_MANIFEST}


@pytest.mark.parametrize("host", sorted(MANIFEST_OF))
def test_a_plugin_manifest_that_repeats_a_key_loads_no_skill_whichever_value_counts(tree, host):
    # A JSON reader may keep either value, or refuse the object (RFC 8259, section 4), and no
    # host doc says which its reader does.
    at = MANIFEST_OF[host]
    root = tree({f"p/{at}": '{\n"name": "p",\n"skills": "./first",\n"skills": "./second"\n}\n',
                 "p/first/b/SKILL.md": skill("b"), "p/second/a/SKILL.md": skill("a")})
    assert found(f for f in run(root, [host])
                 if f.id.endswith(("not-in-root", "duplicate-key"))) == [
        (f"host.{host}.not-in-root", "p/first/b/SKILL.md", None),
        (f"host.{host}.not-in-root", "p/second/a/SKILL.md", None),
        (f"host.{host}.plugin-manifest-duplicate-key", f"p/{at}", 4)]


def test_a_key_repeated_at_any_depth_of_a_plugin_manifest_loads_no_skill(tree):
    # The last author.name passes the Agent Plugins rules and the first does not.
    manifest = ('{\n"$schema": "' + AP_1_0 + '",\n"name": "p",\n'
                '"author": {\n"name": 5,\n"name": "A"\n}\n}\n')
    root = tree(copilot_plugin("p", manifest, agents=()))
    for host in ("copilot", "codex"):
        assert found(f for f in run(root, [host])
                     if f.id.endswith(("not-in-root", "duplicate-key"))) == [
            (f"host.{host}.not-in-root", "p/skills/a/SKILL.md", None),
            (f"host.{host}.plugin-manifest-duplicate-key", "p/plugin.json", 6)]
    # A root plugin.json gets no Codex field rule, whichever value counts.
    assert codex_manifest_findings(root) == [("duplicate-key", "p/plugin.json", 6, "warning")]


def test_claude_code_reports_a_plugin_manifest_it_cannot_read(tree):
    root = tree({"big/.claude-plugin/plugin.json": '{"name": "big"}' + " " * (1 << 20) + "\n"})
    assert found(run(root, ["claude-code"])) == [
        ("repo.not-checked", "big/.claude-plugin/plugin.json", None)]


def test_claude_code_reports_a_broken_manifest_that_a_rule_on_another_kind_needs_parsed(tree):
    # The only manifest of its folder is the legacy one Copilot CLI reads, a plugin-manifest file.
    rule = {"id": "repo.manifest-keys", "kinds": ["plugin-manifest"], "severity": "warning",
            "message": "repeated key", "source": "https://example.com/k",
            "check": {"type": "duplicate-keys"}}
    root = tree({"p/.claude-plugin/plugin.json": '{"name": "p"\n',
                 ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.plugin-manifest-json", "p/.claude-plugin/plugin.json", 2)]
    assert found(run(root, ["spec"])) == [
        ("repo.frontmatter-unchecked", "p/.claude-plugin/plugin.json", 2)]


def test_a_root_plugin_json_that_repeats_a_key_is_the_copilot_manifest(tree):
    # Whether it targets Agent Plugins, and so comes first, depends on how it is read, as for a
    # root plugin.json that is not JSON; .plugin/plugin.json does not stand in for it, and loses
    # its findings.
    legacy = copilot_plugin("p", '{"name": "p", "version": 5}\n', ".plugin/plugin.json", agents=())
    alone = tree(legacy)
    assert [(rule, path) for rule, path, *_ in manifest_findings(alone)] == [
        ("field-value", "p/.plugin/plugin.json")]
    root = tree({**legacy, "p/plugin.json": '{\n"name": "p",\n"name": "q"\n}\n'})
    assert manifest_findings(root) == [("duplicate-key", "p/plugin.json", 3, "warning")]
    assert copilot_locations(root) == [("host.copilot.not-in-root", "p/skills/a/SKILL.md", None)]


def test_a_copilot_manifest_that_targets_agent_plugins_outside_its_root_is_read_if_it_repeats(
        tree):
    manifest = '{\n"$schema": "' + AP_1_0 + '",\n"name": "a",\n"name": "b"\n}\n'
    root = tree(copilot_plugin("p", manifest, ".plugin/plugin.json", agents=()))
    assert manifest_findings(root) == [("duplicate-key", "p/.plugin/plugin.json", 4, "warning")]
    assert copilot_locations(root) == [("host.copilot.not-in-root", "p/skills/a/SKILL.md", None)]
    # Its findings are checked on the last value: a name that is no string is an error.
    tree({"p/.plugin/plugin.json": '{\n"$schema": "' + AP_1_0 + '",\n"name": "a",\n"name": 5\n}\n'})
    assert [(rule, level) for rule, _, _, level in manifest_findings(root)] == [
        ("duplicate-key", "warning"), ("rejected", "error")]


def test_a_root_json_array_holding_a_repeat_gets_the_json_finding_and_comes_first(tree):
    root = tree({**codex_plugin("p", complete("p")), "p/plugin.json": '[{"a": 1, "a": 2}]\n'})
    assert codex_manifest_findings(root) == [("json", "p/plugin.json", 1, "warning")]
    assert codex_locations(root) == ["p/skills/a/SKILL.md"]


def test_a_repeated_key_unloads_copilot_agents_and_claude_code_subagents_not_its_skills_folder(
        tree):
    twice = '{"name": "p", "name": "p"}\n'
    copilot = tree(copilot_plugin("p", twice, ".plugin/plugin.json"))
    assert found(f for f in run(copilot, ["copilot"]) if f.id.endswith("not-in-root")) == [
        ("host.copilot.agent-not-in-root", "p/agents/r.agent.md", None),
        ("host.copilot.not-in-root", "p/skills/a/SKILL.md", None)]
    # A plugin subagent with an unknown key, and a skill in the skills/ folder, which loads by
    # the plugin's presence.
    files = {"c/agents/a.md": agent("a", "modle: x"), "c/skills/s/SKILL.md": skill("s")}
    once = tree({**files, "c/.claude-plugin/plugin.json": '{"name": "c"}\n'})
    assert found(f for f in run(once, ["claude-code"]) if f.path.startswith("c/")) == [
        ("host.claude-code.plugin-agent-unknown-key", "c/agents/a.md", 4)]
    repeated = tree({**files, "c/.claude-plugin/plugin.json":
                     '{"name": "c", "name": "c", "skills": "./skills", "agents": ["./agents/a.md"]}\n'})
    assert found(f for f in run(repeated, ["claude-code"]) if f.path.startswith("c/")) == [
        ("host.claude-code.plugin-manifest-duplicate-key", "c/.claude-plugin/plugin.json", 1)]


def test_a_manifest_that_targets_agent_plugins_outside_its_root_is_read_when_it_repeats_a_key(
        tree):
    # An object that repeats a key is not read at all, its $schema included, so whether it
    # targets Agent Plugins is not known: it is the manifest, as one that is not JSON would be.
    manifest = '{\n"$schema": "' + AP_1_0 + '",\n"name": "a",\n"name": "b"\n}\n'
    root = tree(codex_plugin("p", manifest))
    assert codex_manifest_findings(root) == [("duplicate-key", f"p/{CODEX_MANIFEST}", 4, "warning")]
    assert codex_locations(root) == ["p/skills/a/SKILL.md"]


def test_a_root_plugin_json_that_repeats_a_key_takes_the_codex_field_rules_off_the_other(tree):
    # The compatibility manifest beside it lacks the listing fields; it is no manifest of the
    # plugin.
    root = tree({**codex_plugin("p", {"name": "p"}),
                 "p/plugin.json": '{\n"name": "p",\n"name": "q"\n}\n'})
    assert codex_manifest_findings(root) == [("duplicate-key", "p/plugin.json", 3, "warning")]


def test_a_failing_run_can_pass_once_a_repeated_key_unloads_a_file(tree):
    # A Copilot CLI agent without a description is an error while it loads; outside its plugin
    # it gets the location warning alone, and a baseline entry for the error is unused.
    files = {"p/plugin.json": '{"name": "p"}\n', "p/agents/r.agent.md": "---\nname: r\n---\nBody\n"}
    root = tree(files)
    [error] = [f for f in run(root, ["copilot"])]
    assert (error.id, error.severity.value) == ("host.copilot.agent-required-field", "error")
    tree({"p/plugin.json": '{"name": "p", "name": "p"}\n', "baseline.yaml": (
        f"entries:\n  - fingerprint: {error.fingerprint}\n    reason: known\n"),
          ".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"}})
    assert sorted((f.id, f.severity.value) for f in run(root, ["copilot"])) == [
        ("host.copilot.agent-not-in-root", "warning"),
        ("host.copilot.plugin-manifest-duplicate-key", "warning"),
        ("repo.baseline-unused", "info")]


def test_a_claude_code_marketplace_file_that_repeats_a_key_adds_no_plugin(tree):
    # As for a plugin manifest that repeats a key (#358): Claude Code 2.1.357 read the last
    # value of each, but no page says which value counts.
    entries = ('{"name": "p", "source": "./p", "skills": "./first", "skills": "./extra"},'
               ' {"name": "q", "source": "./q"}')
    files = {"p/.claude-plugin/plugin.json": '{"name": "p"}\n',
             "p/first/a/SKILL.md": skill("a"), "p/extra/b/SKILL.md": skill("b"),
             "q/skills/c/SKILL.md": skill("c"), "q/agents/x.md": agent("x", "modle: x")}
    root = tree({".claude-plugin/marketplace.json": '{"name": "m", "owner": {"name": "o"},'
                 ' "plugins": [' + entries.replace('"skills": "./first", ', '') + ']}\n', **files})
    # Without the repeat, the entries add both plugins.
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.not-in-root", "p/first/a/SKILL.md", None),
        ("host.claude-code.plugin-agent-unknown-key", "q/agents/x.md", 4)]
    tree({".claude-plugin/marketplace.json":
          '{"name": "m", "owner": {"name": "o"}, "plugins": [' + entries + ']}\n'})
    assert [f for f in found(run(root, ["claude-code"])) if f[0].endswith("not-in-root")] == [
        ("host.claude-code.not-in-root", "p/extra/b/SKILL.md", None),
        ("host.claude-code.not-in-root", "p/first/a/SKILL.md", None),
        ("host.claude-code.not-in-root", "q/skills/c/SKILL.md", None)]
    assert "host.claude-code.plugin-agent-unknown-key" not in {
        f.id for f in run(root, ["claude-code"])}


def test_claude_code_warns_on_a_marketplace_file_that_repeats_a_key(tree):
    # Each .claude-plugin/marketplace.json is one Claude Code reads, whatever lies beside it,
    # such as the marketplace.json that Copilot CLI reads first.
    text = '{"name": "m", "owner": {"name": "o"},\n "plugins": [],\n "plugins": []}\n'
    root = tree({".claude-plugin/marketplace.json": text,
                 "marketplace.json": '{"name": "m", "owner": {"name": "o"}, "plugins": []}\n',
                 "a/.claude-plugin/marketplace.json": text.replace("[],\n", "[], ")})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.plugin-marketplace-duplicate-key", ".claude-plugin/marketplace.json", 3),
        ("host.claude-code.plugin-marketplace-duplicate-key", "a/.claude-plugin/marketplace.json",
         2)]


@pytest.mark.parametrize("text, line", [
    # Claude Code 2.1.357 refused to add each: "Invalid JSON", or "expected object".
    ('{"name": "m", // c\n "owner": {"name": "o"}, "plugins": []}\n', 1),
    ('{"name": "m", "owner": {"name": "o"}, "plugins": [],}\n', 1), ("[]\n", 1)])
def test_claude_code_warns_on_a_marketplace_file_that_is_not_a_json_object(tree, text, line):
    root = tree({".claude-plugin/marketplace.json": text})
    assert [(f.id, f.severity.value, f.line) for f in run(root, ["claude-code"])] == [
        ("host.claude-code.plugin-marketplace-json", "warning", line)]


def test_a_repo_rule_or_host_profile_may_name_the_claude_plugin_manifest_kind(tree):
    # 0.16.0 stopped on the repo rule as an unknown kind (exit 2), and gave the profile's
    # entry no files.
    rule = {"id": "repo.manifest-keys", "kinds": ["claude-plugin-manifest"],
            "severity": "warning", "message": "repeated key", "source": "https://example.com/k",
            "check": {"type": "duplicate-keys"}}
    profile = ("host: acme\ntitle: Acme\nkinds:\n  claude-plugin-manifest:\n    rules:\n"
               "      - id: host.acme.manifest-json\n        severity: warning\n"
               "        message: not JSON\n        source: https://example.test/acme\n"
               "        check: {type: frontmatter-parses}\n")
    root = tree({"p/.claude-plugin/plugin.json": '{"name": "p", "name": "p"}\n',
                 "q/.claude-plugin/plugin.json": '{"name": "q"\n',
                 "hosts/acme/profile.yaml": profile,
                 ".skillchecker.yaml": {"version": 1, "rules": [rule], "host-dirs": ["hosts"]}})
    assert found(f for f in run(root, ["spec"]) if f.id.startswith("repo.manifest")) == [
        ("repo.manifest-keys", "p/.claude-plugin/plugin.json", 1)]
    assert found(f for f in run(root, ["acme"]) if f.id.startswith("host.")) == [
        ("host.acme.manifest-json", "q/.claude-plugin/plugin.json", 2)]


def test_a_config_that_replaces_the_kinds_lists_claude_plugin_manifest_by_its_item(tree):
    files = {"p/.claude-plugin/plugin.json": '{"name": "p", "name": "p"}\n'}
    named = tree({**files, ".skillchecker.yaml": {"version": 1, "kinds": {
        "skill": ["**/SKILL.md"], "claude-plugin-manifest": [{"claude-plugin": "manifest"}]}}})
    assert found(run(named, ["claude-code"])) == [
        ("host.claude-code.plugin-manifest-duplicate-key", "p/.claude-plugin/plugin.json", 1)]
    unnamed = tree({**files, ".skillchecker.yaml": {"version": 1, "kinds": {
        "skill": ["**/SKILL.md"]}}})
    assert found(run(unnamed, ["claude-code"])) == []


def test_a_config_kind_of_the_copilot_or_codex_manifest_gets_the_repeat_rule(tree):
    twice = '{"name": "a", "name": "b"}\n'
    root = tree({"data/m.json": twice, "data/c/.codex-plugin/plugin.json": twice,
                 ".skillchecker.yaml": {"version": 1, "kinds": {
                     "skill": ["**/SKILL.md"], "plugin-manifest": ["data/*.json"],
                     "codex-plugin-manifest": ["data/*/.codex-plugin/plugin.json"]}}})
    assert [f for f in found(run(root, ["copilot", "codex"]))
            if f[0].endswith("duplicate-key")] == [
        ("host.codex.plugin-manifest-duplicate-key", "data/c/.codex-plugin/plugin.json", 1),
        ("host.copilot.plugin-manifest-duplicate-key", "data/m.json", 1)]


def test_a_config_kind_named_claude_plugin_manifest_gets_the_claude_code_manifest_rules(tree):
    root = tree({"data/a.json": "[]\n", "data/b.json": '{"name": "b", "x": 1, "x": 2}\n',
                 ".skillchecker.yaml": {"version": 1, "kinds": {
                     "skill": ["**/SKILL.md"], "claude-plugin-manifest": ["data/*.json"]}}})
    assert found(run(root, ["claude-code"])) == [
        ("host.claude-code.plugin-manifest-duplicate-key", "data/b.json", 1),
        ("host.claude-code.plugin-manifest-json", "data/a.json", 1)]


def test_claude_code_reports_a_plugin_manifest_that_is_not_a_json_object(tree):
    # Claude Code cannot install a plugin whose plugin.json is not valid JSON or fails its
    # schema, so it is an error; a repeated key has no documented behaviour, so a warning.
    files = {"broken/.claude-plugin/plugin.json": '{"name": "broken"\n',
             "list/.claude-plugin/plugin.json": "[]\n",
             "twice/.claude-plugin/plugin.json": '{"name": "a", "name": "b"}\n',
             "fine/.claude-plugin/plugin.json": '{"name": "fine"}\n'}
    assert sorted((f.id, f.path, f.line, f.severity.value)
                  for f in run(tree(files), ["claude-code"])) == [
        ("host.claude-code.plugin-manifest-duplicate-key", "twice/.claude-plugin/plugin.json", 1,
         "warning"),
        ("host.claude-code.plugin-manifest-json", "broken/.claude-plugin/plugin.json", 2, "error"),
        ("host.claude-code.plugin-manifest-json", "list/.claude-plugin/plugin.json", 1, "error")]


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


def test_vscode_name_format_message_cites_the_reference_and_what_vs_code_loaded(tree):
    # The reference says such a skill fails to load, but VS Code 1.151.1 listed `Upper-Case`:
    # the message must not state non-loading as fact, and must fit an empty name too.
    root = tree({".github/skills/Web-Test/SKILL.md": skill("Web-Test"),
                 ".github/skills/e/SKILL.md": skill("''")})
    messages = [f.message for f in run(root, ["vscode"]) if f.id == "host.vscode.name-format"]
    assert len(messages) == 2
    for message in messages:
        assert message.startswith("name is not one or more lowercase letters, digits and hyphens")
        assert "the VS Code reference says" in message and "1.151.1 still loads" in message


def test_vscode_skill_name_is_at_most_64_characters(tree):
    ok, long = "a" * 64, "b" * 65
    root = tree({f".github/skills/{ok}/SKILL.md": skill(ok),
                 f".github/skills/{long}/SKILL.md": skill(long)})
    got = [(f.id, f.path, f.line, f.severity.value) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.name-max-length", f".github/skills/{long}/SKILL.md", 2, "error")]


def test_vscode_warns_when_a_skill_name_differs_from_its_directory(tree):
    # The reference says the name must match, but VS Code 1.151.1 still loads such a skill,
    # so a mismatch is a warning, not an error (docs/eval-trigger-vscode.md).
    root = tree({".github/skills/a/SKILL.md": skill("b")})
    got = [(f.id, f.line, f.severity.value) for f in run(root, ["vscode"])]
    assert got == [("host.vscode.name-matches-dir", 2, "warning")]
    # Extension skills were not captured, and the reference says theirs are not loaded.
    [finding] = run(root, ["vscode"])
    assert "chatSkills" in finding.message


@pytest.mark.parametrize("user_dirs, path", [
    ({"~/.copilot/skills": ["."]}, "a/SKILL.md"),
    ({"~/.agents/skills": ["."]}, "a/SKILL.md"),
    ({"~": ["home"]}, "home/.copilot/skills/a/SKILL.md"),
    ({"~/.copilot": ["home"]}, "home/skills/a/SKILL.md"),
])
def test_vscode_loads_skills_from_the_personal_copilot_and_agents_skill_folders(tree, user_dirs,
                                                                                 path):
    # Outside a location, the file gets only the location warning; in one, the other checks.
    root = tree({path: skill("A")})
    assert found(run(root, ["vscode"])) == [("host.vscode.not-in-root", path, None)]
    tree({".skillchecker.yaml": {"version": 1, "user-dirs": user_dirs}})
    assert found(run(root, ["vscode"])) == [("host.vscode.name-format", path, 2),
                                            ("host.vscode.name-matches-dir", path, 2)]


@pytest.mark.parametrize("location", ["~/.copilot/skills", "~/.agents/skills"])
def test_vscode_takes_only_a_skill_folder_directly_in_a_personal_skill_folder(tree, location):
    # As in the project roots, `<name>/SKILL.md`: not a SKILL.md at the top, nor one deeper.
    root = tree({"SKILL.md": skill("a"), "group/b/SKILL.md": skill("b"), "c/SKILL.md": skill("c"),
                 ".skillchecker.yaml": {"version": 1, "user-dirs": {location: ["."]}}})
    assert found(run(root, ["vscode"])) == [("host.vscode.not-in-root", "SKILL.md", None),
                                            ("host.vscode.not-in-root", "group/b/SKILL.md", None)]


def test_vscode_skill_location_finding_names_the_personal_skill_folders(tree):
    [finding] = run(tree({"a/SKILL.md": skill("a")}), ["vscode"])
    assert "~/.copilot/skills" in finding.message and "user-dirs" in finding.message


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


@pytest.mark.parametrize("target, event, reported", [
    ("vscode", "PreToolUse", False),
    ("vscode", "Stop", False),
    ("vscode", "SessionEnd", True),  # in the Copilot and default lists, not in target vscode's
    ("vscode", "preToolUse", True),
    ("vscode", "OnSave", True),  # in no list: one finding, not one for each list
    ("github-copilot", "preToolUse", False),
    ("github-copilot", "PermissionRequest", False),
    ("github-copilot", "pretooluse", True),
    ("github-copilot", "OnSave", True),
    (None, "preToolUse", False),  # without target, any harness's list counts
    (None, "ErrorOccurred", False),
    (None, "OnSave", True),
])
def test_vscode_checks_hook_event_names_by_target(tree, target, event, reported):
    header = ["description: Formats.", *([f"target: {target}"] if target else []), "hooks:",
              f"  {event}:", "    - {type: command, command: ./format.sh}"]
    root = tree({".github/agents/a.agent.md": vsc_agent(*header)})
    got = [(f.id, f.line, f.severity.value) for f in run(root, ["vscode"])]
    line = header.index(f"  {event}:") + 2
    assert got == ([("host.vscode.agent-hook-event", line, "warning")] if reported else [])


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


VSCODE_SETTINGS = """{
  // Folders this repository keeps its customizations in.
  "x.text": "https://example.com/* not a comment, ]",
  "chat.agentSkillsLocations": {"my-skills": true, "off-skills": false},
  "chat.agentFilesLocations": {"my-agents": true,},
  /* searched recursively */
  "chat.instructionsFilesLocations": {"docs/rules": true},
}
"""


def test_vscode_loads_files_from_the_locations_workspace_settings_add(tree):
    # Each file has one finding of a vscode check that runs only on a file VS Code loads.
    root = tree({".vscode/settings.json": VSCODE_SETTINGS,
                 "my-skills/review/SKILL.md": skill("other"),
                 "my-agents/review.agent.md": vsc_agent("description: Reviews.", "infer: true"),
                 "docs/rules/py/python.instructions.md": vsc_agent("applyTo: [x]"),
                 # Not where the settings say VS Code looks: a SKILL.md in the location itself
                 # or two folders down, an agent in a subfolder, a location set to false.
                 "my-skills/SKILL.md": skill("my-skills"),
                 "my-skills/a/b/SKILL.md": skill("b"),
                 "my-agents/sub/x.agent.md": vsc_agent("description: Reviews."),
                 "off-skills/a/SKILL.md": skill("a")})
    got = [(f.id, f.path) for f in run(root, ["vscode"])]
    assert got == [
        ("host.vscode.instructions-field-value", "docs/rules/py/python.instructions.md"),
        ("host.vscode.agent-infer-deprecated", "my-agents/review.agent.md"),
        ("host.vscode.agent-not-in-root", "my-agents/sub/x.agent.md"),
        ("host.vscode.not-in-root", "my-skills/SKILL.md"),
        ("host.vscode.not-in-root", "my-skills/a/b/SKILL.md"),
        ("host.vscode.name-matches-dir", "my-skills/review/SKILL.md"),
        ("host.vscode.not-in-root", "off-skills/a/SKILL.md")]


def test_vscode_resolves_a_settings_location_from_the_folder_that_holds_vscode(tree):
    root = tree({"pkg/.vscode/settings.json":
                 '{"chat.agentSkillsLocations": {"skills": true, "../shared": true}}',
                 "pkg/skills/a/SKILL.md": skill("a"), "shared/b/SKILL.md": skill("b"),
                 "skills/c/SKILL.md": skill("c")})
    assert [(f.id, f.path) for f in run(root, ["vscode"])] == [
        ("host.vscode.not-in-root", "skills/c/SKILL.md")]


def test_vscode_notes_a_settings_location_it_does_not_read(tree):
    entries = ['"~/skills": true', '"/abs/skills": true', '"a\\\\b": true', '"glob/*": true',
               '"../outside": true', '"../../outside2": true']
    root = tree({"pkg/.vscode/settings.json":
                 '{"chat.agentSkillsLocations": {' + ", ".join(entries) + "}}",
                 "pkg/.github/skills/a/SKILL.md": skill("a")})
    got = [(f.id, f.path, f.severity.value, f.message.split(": ", 1)[1])
           for f in run(root / "pkg", ["vscode"])]
    note = ("repo.settings-location-ignored", ".vscode/settings.json", "info")
    assert got == [(*note, f"chat.agentSkillsLocations, {reason}") for reason in (
        "a '\\' separator", "a glob pattern", "an absolute path", "in the home folder",
        "outside the lint root")]


def test_vscode_searches_a_settings_instructions_location_five_folders_deep(tree):
    # Not below a location that is the workspace folder itself.
    root = tree({".vscode/settings.json":
                 '{"chat.instructionsFilesLocations": {"rules": true, ".": true}}',
                 "rules/a/b/c/d/e/deep.instructions.md": vsc_agent("applyTo: '**'"),
                 "rules/a/b/c/d/e/f/deeper.instructions.md": vsc_agent("applyTo: '**'"),
                 "top.instructions.md": vsc_agent("applyTo: '**'"),
                 "sub/below.instructions.md": vsc_agent("applyTo: '**'")})
    assert [(f.id, f.path) for f in run(root, ["vscode"])] == [
        ("host.vscode.instructions-not-in-root", "rules/a/b/c/d/e/f/deeper.instructions.md"),
        ("host.vscode.instructions-not-in-root", "sub/below.instructions.md")]


@pytest.mark.parametrize("text, read", [
    ('{"chat.agentSkillsLocations": {" my-skills ": true}}', True),  # VS Code trims a path
    ('{"chat.agentSkillsLocations": {"my-skills": true, " my-skills": false}}', False),
    ('{// a comment\r"chat.agentSkillsLocations": {"my-skills": true}}', True),
    ('\ufeff{"chat.agentSkillsLocations": {"my-skills": true /* on */,},}', True),
    ('{"chat.agentSkillsLocations": {"my-skills": "true"}}', False),
    ('{"chat.agentSkillsLocations": {"my-skills": true, " my-skills": null}}', True),
    ('{"chat.agentSkillsLocations": {"\\ufeffmy-skills": true}}', True),
    ('{"n": 1' + '0' * 5000 + ', "chat.agentSkillsLocations": {"my-skills": true}}', True),
    ('{"chat.agentSkillsLocations": {"../' + "{root}" + '/my-skills": true}}', True),
], ids=["trimmed", "last-wins", "cr", "bom-comment-commas", "string", "null-dropped",
        "js-trim", "long-number", "back-inside"])
def test_vscode_reads_settings_paths_as_vscode_does(tree, text, read):
    root = tree({"my-skills/a/SKILL.md": skill("a")})
    (root / ".vscode").mkdir()
    (root / ".vscode/settings.json").write_text(text.replace("{root}", root.name), "utf-8")
    got = [f.id for f in run(root, ["vscode"])]
    assert got == ([] if read else ["host.vscode.not-in-root"])


READ, INSIDE, OUTSIDE = (["host.vscode.name-matches-dir"], ["host.vscode.not-in-root"],
                         ["repo.settings-location-ignored", "host.vscode.not-in-root"])


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("folder, key, found", [
    # What each rule of names finds, as (as written, as Windows, as macOS): Linux compares
    # names as written; Windows without case; macOS's default volume, APFS, with Unicode's
    # full case folding, which also folds 'ß' as 'ss'.
    ("my-skills", "../{ROOT}/my-skills", (OUTSIDE, READ, READ)),
    ("My-Skills", "mY-sKILLS", (INSIDE, READ, READ)),
    ("my-straße", "MY-STRASSE", (INSIDE, INSIDE, READ)),
    # APFS finds a name in either of its Unicode normal forms, such as 'é' as one code point
    # (NFC) or as 'e' and a combining acute accent (NFD); Linux and Windows do not.
    ("Caf\u00e9", "Cafe\u0301", (INSIDE, INSIDE, READ)),
    ("cafe\u0301", "CAF\u00c9", (INSIDE, INSIDE, READ)),
    # Folding case before the decomposition would miss this pair: U+0345 sorts after U+0301,
    # and its case fold, U+03B9, is a base letter that ends the sequence of marks.
    ("\u03b1\u0301\u0345", "\u03b1\u0345\u0301", (INSIDE, INSIDE, READ)),
    # Compatibility normalization is not applied with any rule: '²' is not '2'.
    ("x\u00b2", "x2", (INSIDE, INSIDE, INSIDE)),
    # A name other than the root's in any case is outside the root with each rule.
    ("my-skills", "../{ROOT}x/my-skills", (OUTSIDE, OUTSIDE, OUTSIDE)),
], ids=["root-in-other-case", "location-in-other-case", "full-case-folding", "nfc-as-nfd",
        "nfd-as-nfc-in-other-case", "marks-in-other-order", "compatibility-form", "other-root"])
def test_vscode_compares_a_settings_location_with_the_system_rule_for_case(
        tree, monkeypatch, platform, folder, key, found):
    root = tree({f"{folder}/a/SKILL.md": skill("b")})
    (root / ".vscode").mkdir()
    # As bytes, so that no platform writes other line ends.
    (root / ".vscode/settings.json").write_bytes(json.dumps(
        {"chat.agentSkillsLocations": {key.format(ROOT=root.name.swapcase()): True}}).encode())
    monkeypatch.setattr(sys, "platform", platform)
    rule = 2 if platform == "darwin" else 1 if os.name == "nt" else 0
    assert [f.id for f in run(root, ["vscode"])] == found[rule]


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_vscode_reads_a_settings_location_with_the_root_name_in_another_normal_form(
        tree, monkeypatch, platform):
    # The lint root's name is NFC on disk; the location comes back into it by its NFD form.
    root = tree({"Caf\u00e9/my-skills/a/SKILL.md": skill("b")}) / "Caf\u00e9"
    (root / ".vscode").mkdir()
    (root / ".vscode/settings.json").write_bytes(json.dumps(
        {"chat.agentSkillsLocations": {"../Cafe\u0301/my-skills": True}}).encode())
    monkeypatch.setattr(sys, "platform", platform)
    assert [f.id for f in run(root, ["vscode"])] == (READ if platform == "darwin" else OUTSIDE)


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("folder, key, as_written", [
    ("Work/", "../work", ["host.vscode.instructions-not-in-root"]),
    # The workspace folder is the lint root.
    ("", "../{ROOT}", ["repo.settings-location-ignored", "host.vscode.instructions-not-in-root"]),
], ids=["folder-in-the-root", "the-root"])
def test_vscode_searches_below_an_instructions_location_that_names_its_folder_in_other_case(
        tree, monkeypatch, platform, folder, key, as_written):
    # VS Code does not search below a location that is the workspace folder itself, which it
    # tells by its URI, with case (resources.ts isEqual): so it searches below '../work' from
    # 'Work' wherever that names the folder.
    root = tree({f"{folder}sub/a.instructions.md": vsc_agent("applyTo: '**'")})
    (root / folder / ".vscode").mkdir()
    (root / folder / ".vscode/settings.json").write_bytes(json.dumps(
        {"chat.instructionsFilesLocations": {key.format(ROOT=root.name.swapcase()): True}}
    ).encode())
    monkeypatch.setattr(sys, "platform", platform)
    folds = platform == "darwin" or os.name == "nt"
    assert [f.id for f in run(root, ["vscode"])] == ([] if folds else as_written)


def test_vscode_searches_below_an_instructions_location_that_ends_in_a_slash(tree):
    # VS Code keeps a trailing '/' when it joins a location (uri.ts joinPath), so './' is not
    # the workspace folder's URI (resources.ts isEqual), and VS Code searches below it.
    root = tree({"sub/a.instructions.md": vsc_agent("applyTo: '**'")})
    (root / ".vscode").mkdir()
    (root / ".vscode/settings.json").write_bytes(
        b'{"chat.instructionsFilesLocations": {"./": true}}')
    assert [f.id for f in run(root, ["vscode"])] == []


@pytest.mark.parametrize("key, found", [
    ("../{root}./my-skills", OUTSIDE), ("../{root} /my-skills", OUTSIDE), ("my-skills.", INSIDE),
], ids=["period-in-a-folder", "space-in-a-folder", "period-at-the-end"])
def test_vscode_compares_a_settings_location_name_with_a_trailing_period_as_written(
        tree, key, found):
    # VS Code reads a path through Node.js, which on Windows hands it over with a \\?\ prefix,
    # so Windows trims no trailing '.' or space from a name: 'Repo.' is not 'Repo' there.
    root = tree({"my-skills/a/SKILL.md": skill("b")})
    (root / ".vscode").mkdir()
    (root / ".vscode/settings.json").write_bytes(json.dumps(
        {"chat.agentSkillsLocations": {key.format(root=root.name): True}}).encode())
    assert [f.id for f in run(root, ["vscode"])] == found


@pytest.mark.parametrize("key, found", [
    # VS Code reads a drive only at the start of a path, and only a letter as one; Python's
    # Windows paths read any character and a ':' as one at the start of each part joined.
    ("1:/../my-skills", ["host.vscode.name-matches-dir"]),
    ("../else/D:skills", ["repo.settings-location-ignored", "host.vscode.not-in-root"]),
], ids=["digit-and-colon", "letter-and-colon-inside"])
def test_vscode_reads_a_colon_in_a_settings_location_as_part_of_a_name(tree, key, found):
    root = tree({"my-skills/a/SKILL.md": skill("b")})
    (root / ".vscode").mkdir()
    (root / ".vscode/settings.json").write_text(
        '{"chat.agentSkillsLocations": {"' + key + '": true}}', "utf-8")
    assert [f.id for f in run(root, ["vscode"])] == found


@pytest.mark.skipif(os.name != "nt", reason="a Windows extended-length path")
@pytest.mark.parametrize("volume", [False, True], ids=["drive", "volume-name"])
def test_vscode_folds_a_settings_location_from_an_extended_length_root(tree, volume):
    # The '.' segments make the joined path longer than Windows takes, so it is folded only by
    # name, which Python 3.10 does under no \\?\ prefix of its own.
    root = tree({"my-skills/a/SKILL.md": skill("b")})
    (root / ".vscode").mkdir()
    # The '..' go one above the drive's root, where they stop.
    key = ("./" * 16384 + "../" * len(root.parts) + root.relative_to(root.anchor).as_posix()
           + "/my-skills")
    (root / ".vscode/settings.json").write_text(
        json.dumps({"chat.agentSkillsLocations": {key: True}}), "utf-8")
    prefix = "\\\\?\\" + root.anchor
    if volume:  # \\?\Volume{GUID}\ for the drive
        import ctypes
        name = ctypes.create_unicode_buffer(64)
        assert ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(root.anchor, name, 64)
        prefix = name.value
    got = [f.id for f in run(Path(prefix + str(root)[len(root.anchor):]), ["vscode"])]
    assert got == ["host.vscode.name-matches-dir"]


@pytest.mark.parametrize("text", ['{"x": [,], "chat.agentSkillsLocations": {"my-skills": true}}',
                                  '{"x": {,}, "chat.agentSkillsLocations": {"my-skills": true}}'])
def test_vscode_does_not_read_settings_with_a_comma_after_no_value(tree, text):
    root = tree({".vscode/settings.json": text, "my-skills/a/SKILL.md": skill("a")})
    assert [f.id for f in run(root, ["vscode"])] == [
        "repo.settings-location-ignored", "host.vscode.not-in-root"]


def test_vscode_reads_no_settings_above_a_file_it_does_not_check(tree):
    root = tree({"pkg/.vscode/settings.json": "{", "pkg/AGENTS.md": "# Agents\n",
                 ".vscode/settings.json": "{", ".github/skills/a/SKILL.md": skill("a")})
    assert [(f.id, f.path) for f in run(root, ["vscode"])] == [
        ("repo.settings-location-ignored", ".vscode/settings.json")]


def test_vscode_notes_workspace_settings_that_do_not_parse(tree):
    root = tree({".vscode/settings.json": '{"chat.agentSkillsLocations": {"my-skills": true}',
                 "my-skills/a/SKILL.md": skill("a")})
    assert [(f.id, f.path, f.message.split(": ", 1)[1]) for f in run(root, ["vscode"])] == [
        ("repo.settings-location-ignored", ".vscode/settings.json",
         "not JSON with comments, so no location in it is read"),
        ("host.vscode.not-in-root", "my-skills/a/SKILL.md", "roots **/.github/skills/*/SKILL.md, "
         "**/.claude/skills/*/SKILL.md, **/.agents/skills/*/SKILL.md")]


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
    [finding] = run(root, ["vscode"])
    assert finding.id == "host.vscode.instructions-anchor-alias-tag"
    assert "SECRET" not in finding.message


def test_vscode_reports_each_anchor_alias_and_tag_in_an_instructions_header(tree):
    # VS Code's YAML parser has none of them: it reads each as text of the value, so this
    # applyTo is the glob "&py '**/*.py'" and the description is "*py".
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        "applyTo: &py '**/*.py'", "description: *py", "name: !!str Python",
        "excludeAgent: !<tag:example.com,2026:agent> &agent code-review")})
    got = [(f.id, f.line, f.severity.value, f.message.rsplit(": ", 1)[1])
           for f in run(root, ["vscode"])]
    rule = "host.vscode.instructions-anchor-alias-tag"
    assert got == [(rule, 2, "warning", "an anchor"), (rule, 3, "warning", "an alias"),
                   (rule, 4, "warning", "a tag"), (rule, 5, "warning", "a tag"),
                   (rule, 5, "warning", "an anchor")]


def test_vscode_reports_an_anchor_on_an_instructions_key_and_on_a_list(tree):
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        "&k name: Python", "applyTo: &list", "  - '**/*.py'")})
    got = sorted((f.id, f.line) for f in run(root, ["vscode"]))
    rule = "host.vscode.instructions-anchor-alias-tag"
    assert got == [(rule, 2), (rule, 3), ("host.vscode.instructions-field-value", 3)]


def test_vscode_reports_an_alias_in_an_instructions_header_that_yaml_cannot_read(tree):
    # VS Code reads "*missing" as text; YAML stops at the undefined alias, which keeps the
    # unchecked finding. The anchor and tag after it are reported too.
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        "description: *missing", "applyTo: &py '**/*.py'", "name: !!str Python")})
    got = [(f.id, f.line) for f in run(root, ["vscode"])]
    rule = "host.vscode.instructions-anchor-alias-tag"
    assert got == [("repo.frontmatter-unchecked", 2), (rule, 2), (rule, 3), (rule, 4)]


@pytest.mark.parametrize("header", [
    ("%TAG !e! tag:example.com,2026:", "name: !e!kind Python"),  # VS Code skips the directive
    ("name: !u!kind Python",),  # a handle no %TAG declares
], ids=["declared-handle", "undeclared-handle"])
def test_vscode_reports_a_tag_whose_handle_yaml_cannot_resolve(tree, header):
    root = tree({".github/instructions/a.instructions.md": vsc_agent(*header)})
    got = [(f.id, f.line, f.message.rsplit(": ", 1)[1]) for f in run(root, ["vscode"])
           if f.id.startswith("host.")]
    assert got == [("host.vscode.instructions-anchor-alias-tag", len(header) + 1, "a tag")]


@pytest.mark.parametrize("first, second", [("&a", "!!str"), ("!!str", "&a")])
def test_vscode_reports_each_property_of_a_node_at_its_own_line(tree, first, second):
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        "name:", f"  {first}", f"  {second}", "  Python")})
    what = {"&a": "an anchor", "!!str": "a tag"}
    got = [(f.line, f.message.rsplit(": ", 1)[1]) for f in run(root, ["vscode"])]
    assert got == [(3, what[first]), (4, what[second])]


def test_vscode_reports_two_anchors_on_one_instructions_line_as_two_findings(tree):
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        "applyTo: [&a '**/*.py', &b '**/*.ts']")})
    got = [(f.id, f.line, f.fingerprint[16:]) for f in run(root, ["vscode"])
           if f.id.startswith("host.vscode.instructions-anchor")]
    assert got == [("host.vscode.instructions-anchor-alias-tag", 2, "-1"),
                   ("host.vscode.instructions-anchor-alias-tag", 2, "-2")]


def test_vscode_reports_no_anchor_alias_or_tag_in_text_or_a_comment(tree):
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        "name: 'A &b *c !d'", "description: a &b *c !d  # &e *f !g", "applyTo: |",
        "  &h *i !j", "<<: x", "excludeAgent: \"%k\"", "x: >-", "  first")})
    assert [f for f in run(root, ["vscode"]) if "anchor" in f.id] == []


def test_vscode_reads_a_percent_line_inside_a_quoted_instructions_value_as_text(tree):
    # A no-break space before a '%' does not make a directive line either.
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        "\u00a0%key: &a hi", "description: \"first", "%end\"", "name: &b hi")})
    got = [(f.id, f.line) for f in run(root, ["vscode"]) if "anchor" in f.id]
    assert got == [("host.vscode.instructions-anchor-alias-tag", 2),
                   ("host.vscode.instructions-anchor-alias-tag", 5)]


def test_vscode_reports_an_anchor_next_to_a_control_character_in_instructions(tree):
    # The YAML reader rejects the character, which keeps the unchecked finding; VS Code reads
    # it as text, so the anchor is reported too.
    root = tree({".github/instructions/a.instructions.md": vsc_agent("name: &a x\x01")})
    assert [(f.id, f.line) for f in run(root, ["vscode"])] == [
        ("repo.frontmatter-unchecked", 2), ("host.vscode.instructions-anchor-alias-tag", 2)]


@pytest.mark.parametrize("length, found", [(1024, True), (1025, False)])
def test_vscode_counts_a_key_past_u_ffff_in_characters_for_an_anchor_after_it(tree, length,
                                                                                found):
    # YAML takes a key of at most 1,024 characters, so it reads the anchor after one of 1,024
    # and not after one longer. A character past U+FFFF is one character to it, though VS Code
    # counts it as two UTF-16 units.
    key = "\U0001f600" * (length - 1) + "k"
    root = tree({".github/instructions/a.instructions.md": vsc_agent(f"{key}: &a x")})
    rule = "host.vscode.instructions-anchor-alias-tag"
    assert (rule in [f.id for f in run(root, ["vscode"])]) == found


def test_vscode_reads_on_after_a_directive_line_that_holds_a_nel(tree):
    # VS Code skips the whole directive line, a NEL and a quote in it included, so the anchor
    # on the next line is text of a value to it, and the header parses once the line goes.
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        '%TAG !e! tag:example.com,2026:\x85x: "open', "name: &a Python")})
    assert [(f.id, f.line) for f in run(root, ["vscode"])] == [
        ("host.vscode.instructions-anchor-alias-tag", 3)]


@pytest.mark.parametrize("directive, line", [
    ("  %a", "  &a more"), ("  %a", '  &bad "open'), ("  %#foo", "  &a more"),
    ("  %a: x", "  &a more"), ("\t%a", "  &a more"), ("  %a\tmore", "  &a more")])
def test_vscode_keeps_a_value_that_an_indented_directive_line_sits_in(tree, directive, line):
    # YAML reads the indented '%' line, and the one after it, as text of the description, so
    # only the anchor of name is one; VS Code skips the '%' line.
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        "description: first", directive, line, "name: &b ok")})
    assert [(f.id, f.line, f.fingerprint[-2:]) for f in run(root, ["vscode"])] == [
        ("host.vscode.instructions-anchor-alias-tag", 5, "-1")]


@pytest.mark.parametrize("directive", ["  %YAML 1.1", '  %"open'])
def test_vscode_reads_on_after_an_indented_directive_line_at_the_top(tree, directive):
    # YAML stops at the '%', which starts no token, and reads on from the next line; VS Code
    # skips the line, so the header parses without it.
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        directive, "name: &a Python")})
    assert [(f.id, f.line) for f in run(root, ["vscode"])] == [
        ("host.vscode.instructions-anchor-alias-tag", 3)]


@pytest.mark.parametrize("header, expected", [
    # YAML reads a '%' line, at the start of a line or further in, as text of a flow value
    # that it reads on, its indicators and quotes included; VS Code skips it.
    (("applyTo: [first", "%a", "  &fake more]"), []),
    (("applyTo: [first", '  %a, "open', "  , &a ok]"), [4]),
    (("applyTo: [first", "  %a?", "  &fake more]"), []),
    (("applyTo: [first", '  %a? "open', "  , &a ok]"), [4]),
    # Between two items YAML reads it as one more, of text.
    (("applyTo: [first,", "  %abc", "  next, &a ok]"), [4]),
    (("applyTo: [first,", '  %"open', "  , &a ok]"), [4]),
])
def test_vscode_reads_a_directive_line_in_a_flow_value_as_its_text(tree, header, expected):
    root = tree({".github/instructions/a.instructions.md": vsc_agent(*header)})
    assert [f.line for f in run(root, ["vscode"])
            if f.id == "host.vscode.instructions-anchor-alias-tag"] == expected


@pytest.mark.parametrize("header, unchecked", [
    # VS Code skips a directive line anywhere in the header, not only at its top.
    (("name: x", "%TAG !e! tag:example.com,2026:"), False),
    # It keeps an unknown escape or a control character as written.
    (('name: "bad\\q"', "description: x"), True),
    (("name: \"a\x07b\"", "description: x"), True),
    # Its lines end at CR and LF only: the first line is one directive line, which YAML reads
    # as a directive, a '---' and a block scalar that holds the dashes; to VS Code the dashes
    # are 101 nested sequences, past the scan's bound. YAML loads this header.
    (("%FOO\x85---\x85description: |", "  " + "- " * 101), False),
    # Past 100 levels of nesting the scan goes on from the next line.
    (("name:", "  " + "- " * 150 + "y"), True),
], ids=["directive-after-a-field", "unknown-escape", "control-character", "nel", "deep"])
def test_vscode_reports_the_markers_after_where_yaml_stops_in_instructions(tree, header,
                                                                          unchecked):
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        *header, "applyTo: &a '**/*.py'", "excludeAgent: *a")})
    findings = run(root, ["vscode"])
    got = [(f.line, f.message.rsplit(": ", 1)[1]) for f in findings
           if f.id == "host.vscode.instructions-anchor-alias-tag"]
    assert got == [(len(header) + 2, "an anchor"), (len(header) + 3, "an alias")]
    assert ("repo.frontmatter-unchecked" in [f.id for f in findings]) == unchecked


@pytest.mark.parametrize("header, expected", [
    # YAML reads a property before a collection, and the ones inside it.
    (("applyTo: &list [&a x, *a]",), [(2, "an alias"), (2, "an anchor"), (2, "an anchor")]),
    # A verbatim tag holds a comma; '!!' with no suffix and a bad '%' escape are no tags.
    (("applyTo: [!<tag:example.com,2026:agent> x]",), [(2, "a tag")]),
    (("name: !! x", "applyTo: &a x"), [(3, "an anchor")]),
    (("name: !bad%zz x", "applyTo: &a x"), [(3, "an anchor")]),
    # An anchor or alias ends before a ']', a ',' or a line break that VS Code reads as text.
    (("name: &a]", "description: *a,", "applyTo: &b\x85tail", "x: &c\u2028tail"),
     [(2, "an anchor"), (3, "an alias"), (4, "an anchor"), (5, "an anchor")]),
    # A folded line is text to YAML, quotes and brackets included; a dash that folds ends there.
    (("description: first", '  "example" &a', "  [&b x, *b]", "  -", "&c name: text"),
     [(6, "an anchor")]),
    # VS Code counts an escape's digits in UTF-16 units, so the quote after them closes.
    (('name: "\\u1\U0001f600Z"', "applyTo: &z x"), [(3, "an anchor")]),
    # YAML reads a quoted value where VS Code reads text, so what it holds is no marker.
    (('applyTo: [&a "x, &b y", *a]',), [(2, "an alias"), (2, "an anchor")]),
    (('applyTo: [&a "x, @home", *a]',), [(2, "an alias"), (2, "an anchor")]),
    # A key without ':', found only at the next line, comment or not, which is read.
    (("name: x", "broken", "applyTo: &a x", "excludeAgent: *a"),
     [(4, "an anchor"), (5, "an alias")]),
    (("name: x", "broken", "# note", "applyTo: &a x"), [(5, "an anchor")]),
    (("name: x", "broken", "broken", "applyTo: &a x"), [(5, "an anchor")]),
    # A key of more than 1024 characters is stale on its own line: read on from the next.
    (("name: x", "&k " + "a" * 1025 + ": y", "applyTo: &a x"),
     [(3, "an anchor"), (4, "an anchor")]),
    # A quote that VS Code reads as text and YAML as the start of a quoted value.
    (('name: &a "x # comment"', "applyTo: *a"), [(2, "an anchor"), (3, "an alias")]),
    # A flow mapping at the top, over lines.
    (("{", "  name: x, applyTo: &a y", "}"), [(3, "an anchor")]),
    # VS Code reads `'docs", '` as quoted; YAML reads `"src, 'docs"` and `'tests'`.
    (("applyTo: [&a \"src, 'docs\", 'tests', *a]",), [(2, "an alias"), (2, "an anchor")]),
    # A key without ':' that YAML ends at a U+2028, which VS Code reads as text.
    (("name: &x hi", "broken\u2028applyTo: &a x"), [(2, "an anchor"), (3, "an anchor")]),
    # VS Code skips an indented '%' line, which YAML reads in a quoted value.
    (('description: &path "Install under', '  %USERPROFILE%/tools"', "name: *path"),
     [(2, "an anchor"), (4, "an alias")]),
    # A name of a character past U+FFFF is none to YAML.
    (("name: &\U0001f680 hello", "applyTo: &a x"), [(3, "an anchor")]),
    # An escape PyYAML cannot read, on the line of the markers.
    (('applyTo: ["bad\\q", &a x, *a]',), [(2, "an alias"), (2, "an anchor")]),
    # VS Code's escape holds the quote and '#' after '\u1': YAML reads no end, no comment there.
    (('applyTo: ["\\u1" #", &a x]',), [(2, "an anchor")]),
    # VS Code reads a block scalar's header to the end of its line, past a U+2028.
    (("description: | # note\u2028hidden: &a x", "  text", "name: &b ok"), [(4, "an anchor")]),
], ids=["collection", "verbatim-tag", "empty-tag", "bad-tag-escape", "terminators", "folded",
        "utf16", "quoted-comma", "quoted-at", "no-colon", "no-colon-comment", "no-colon-twice",
        "long-key", "quote-in-text", "top-flow-mapping", "mixed-quotes", "no-colon-u2028",
        "percent-in-quoted", "astral-name", "escape-in-line", "escape-holds-quote",
        "block-header-u2028"])
def test_vscode_reports_the_markers_yaml_reads_where_vscode_reads_text(tree, header, expected):
    root = tree({".github/instructions/a.instructions.md": vsc_agent(*header)})
    got = [(f.line, f.message.rsplit(": ", 1)[1]) for f in run(root, ["vscode"])
           if f.id == "host.vscode.instructions-anchor-alias-tag"]
    assert got == expected


def test_vscode_reads_an_instructions_header_with_its_own_line_ends(tree):
    # With CRLF the escape's four units are '1', CR, LF and 'Z', so the quote after them
    # closes the scalar; with LF alone they would take the quote.
    root = tree({})
    path = root / ".github/instructions/a.instructions.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(b'---\r\nname: "\\u1\r\nZ"\r\napplyTo: &a x\r\n---\r\nUse it.\r\n')
    got = [(f.line, f.message.rsplit(": ", 1)[1]) for f in run(root, ["vscode"])
           if f.id == "host.vscode.instructions-anchor-alias-tag"]
    assert got == [(4, "an anchor")]


def test_vscode_skips_a_directive_line_it_finds_with_the_header_s_own_line_ends(tree):
    # With CRLF the escape's four units are '1', CR, LF and ' ', so the quote after them closes
    # the scalar and '%skip' starts a line VS Code skips; with LF alone it would be quoted, so
    # b, the same lines with LF, keeps YAML's error and its frontmatter goes unchecked.
    root = tree({})
    folder = root / ".github/instructions"
    folder.mkdir(parents=True)
    crlf = (b'---\r\ndescription: first\r\n  "\\u1\r\n "\r\n%skip\r\nname: ok\r\n'
            b'---\r\nUse it.\r\n')
    (folder / "a.instructions.md").write_bytes(crlf)
    (folder / "b.instructions.md").write_bytes(crlf.replace(b"\r\n", b"\n"))
    assert [(f.id, f.path) for f in run(root, ["vscode"])] == [
        ("repo.frontmatter-unchecked", ".github/instructions/b.instructions.md")]


@pytest.mark.parametrize("header, expected", [
    # VS Code reads '&a "x' as text and the rest of the line as a comment.
    (('applyTo: [&a "x # comment", *a', "  ]"), [(2, "an anchor")]),
    # A comment runs to CR or LF, past a U+2028.
    (("# note\u2028name: !!str hidden",), []),
    # Each line folds into the value above it, as in YAML.
    (("description: first", "  &b *c !d"), []),
    (("applyTo: [first", "  &b *c !d]"), []),
    # VS Code reads nothing after a second '---' line in the header.
    (("name: &a x", "--- first", "--- second", "excludeAgent: *a"), [(2, "an anchor")]),
], ids=["comment-after-a-quote", "u2028-in-a-comment", "block-continuation", "flow-continuation",
        "second-document"])
def test_vscode_reports_no_marker_it_reads_in_a_comment_or_a_folded_line(tree, header, expected):
    root = tree({".github/instructions/a.instructions.md": vsc_agent(*header)})
    got = [(f.line, f.message.rsplit(": ", 1)[1]) for f in run(root, ["vscode"])
           if f.id == "host.vscode.instructions-anchor-alias-tag"]
    assert got == expected


@pytest.mark.parametrize("bad, expected", [
    (b"\xff", ["repo.frontmatter-unchecked"]),
    # A NUL is text, read as any other control character: the parser stops at it, and the
    # anchor VS Code reads as text is reported.
    (b"\x00", ["host.vscode.instructions-anchor-alias-tag", "repo.frontmatter-unchecked"]),
    (b"\x01", ["host.vscode.instructions-anchor-alias-tag", "repo.frontmatter-unchecked"]),
], ids=["not-utf8", "nul", "control"])
def test_vscode_reports_no_marker_in_a_header_that_is_not_text(tree, bad, expected):
    root = tree({})
    path = root / ".github/instructions/a.instructions.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"---\napplyTo: &a x" + bad + b"\n---\nUse it.\n")
    assert sorted(f.id for f in run(root, ["vscode"])) == expected


def test_vscode_and_copilot_skip_a_nul_on_a_directive_line(tree):
    # The text parser reads the header again without its directive lines, so a NUL on one is
    # never read.
    root = tree({".github/instructions/a.instructions.md":
                 "---\n%YAML 1.2\0\napplyTo: '**'\n---\nUse it.\n"})
    assert run(root, ["vscode", "copilot"]) == []


def test_vscode_renumbers_an_anchor_after_one_it_reads_in_a_comment(tree):
    # All anchors of a file share their 16 hex digits; -N is the place among them.
    root = tree({".github/instructions/a.instructions.md": vsc_agent(
        "# note\u2028applyTo: &a '**/*.py'", "name: &b Python")})
    got = [(f.line, f.fingerprint[16:]) for f in run(root, ["vscode"])
           if f.id == "host.vscode.instructions-anchor-alias-tag"]
    assert got == [(3, "-1")]


def test_only_the_vscode_instructions_rule_reports_an_anchor(tree):
    body = vsc_agent("applyTo: &py '**/*.py'", "description: *py")
    root = tree({".github/instructions/a.instructions.md": body})
    assert run(root, ["spec", "claude-code", "codex", "copilot", "hermes"]) == []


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
