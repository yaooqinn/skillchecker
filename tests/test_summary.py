"""The run summary: the line that ends text, github and azure output, and the counts in json
and sarif."""
import json

import pytest

from helpers import skill
from skillchecker.cli import main, run

HUMAN = ["text", "github", "azure"]


def _repo(tree):
    """Two skills and an AGENTS.md, the security pack, and a baseline that accepts b's finding."""
    files = {".agents/skills/a/SKILL.md": skill("a", "platforms: linux"),
             ".agents/skills/b/SKILL.md": skill("b", "platforms: mac"),
             "AGENTS.md": "# Agents\n",
             ".skillchecker.yaml": {"version": 1, "hosts": ["spec"], "rule-packs": ["security"]}}
    root = tree(files)
    [accepted] = [f for f in run(root) if f.path.startswith(".agents/skills/b/")]
    return tree({".skillchecker.yaml": {**files[".skillchecker.yaml"], "baseline": "baseline.yaml"},
                 "baseline.yaml": f"entries:\n  - fingerprint: {accepted.fingerprint}\n"
                                  "    reason: reviewed\n"})


@pytest.mark.parametrize("fmt", HUMAN)
def test_human_formats_end_with_one_summary_line(tree, capsys, fmt):
    assert main(["lint", str(_repo(tree)), "--format", fmt]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2  # a's finding, then the summary
    assert lines[-1] == ("skillchecker: 3 files checked (2 skill, 1 agents-md); hosts: spec; "
                         "rule packs: security; 1 finding, 1 accepted by the baseline")


@pytest.mark.parametrize("fmt", HUMAN)
def test_a_file_of_two_kinds_is_one_file_counted_under_each_kind(tree, capsys, fmt):
    # Claude Code reads it as a subagent file, Codex as an AGENTS.md (#32).
    root = tree({".git/HEAD": "ref: refs/heads/main\n", ".claude/agents/AGENTS.md": "# Agents\n"})
    main(["lint", str(root), "--hosts", "claude-code,codex", "--format", fmt])
    assert capsys.readouterr().out.splitlines()[-1].startswith(
        "skillchecker: 1 file checked (1 agent, 1 agents-md); ")


def test_json_has_a_summary_object(tree, capsys):
    assert main(["lint", str(_repo(tree)), "--format", "json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert len(data["findings"]) == 1
    assert data["summary"] == {
        "files": {"skill": 2, "agent": 0, "agents-md": 1, "skill-file": 0, "instructions": 0,
                  "plugin-agent": 0, "plugin-manifest": 0, "codex-plugin-manifest": 0,
                  "claude-plugin-manifest": 0, "claude-plugin-marketplace": 0,
                  "plugin-marketplace": 0, "mcp-config": 0},
        "hosts": ["spec"], "packs": ["security"], "findings": 1, "accepted": 1}


def test_sarif_has_the_counts_in_the_run_properties(tree, capsys):
    assert main(["lint", str(_repo(tree)), "--format", "sarif"]) == 1
    [sarif_run] = json.loads(capsys.readouterr().out)["runs"]
    assert len(sarif_run["results"]) == 1
    assert sarif_run["properties"] == {
        "files": {"skill": 2, "agent": 0, "agents-md": 1, "skill-file": 0, "instructions": 0,
                  "plugin-agent": 0, "plugin-manifest": 0, "codex-plugin-manifest": 0,
                  "claude-plugin-manifest": 0, "claude-plugin-marketplace": 0,
                  "plugin-marketplace": 0, "mcp-config": 0},
        "hosts": ["spec"], "packs": ["security"], "findings": 1, "accepted": 1}


@pytest.mark.parametrize("fmt", ["json", "sarif", "text"])
def test_the_summary_counts_the_manifest_codex_reads_for_a_plugin(tree, capsys, fmt):
    # Copilot CLI reads it too, as the legacy manifest of the folder .codex-plugin: one file.
    root = tree({"p/.codex-plugin/plugin.json": '{"name": "p", "skills": "./skills/"}\n',
                 "p/skills/a/SKILL.md": skill("a")})
    main(["lint", str(root), "--hosts", "codex,copilot", "--format", fmt])
    out = capsys.readouterr().out
    if fmt == "text":
        assert out.splitlines()[-1].startswith(
            "skillchecker: 2 files checked (1 skill, 1 plugin-manifest, 1 codex-plugin-manifest); ")
    else:
        data = json.loads(out)
        summary = data["summary"] if fmt == "json" else data["runs"][0]["properties"]
        assert summary["files"]["codex-plugin-manifest"] == 1


@pytest.mark.parametrize("fmt", ["json", "sarif", "text"])
def test_the_summary_counts_a_claude_code_manifest_once_under_each_kind_it_is(tree, capsys, fmt):
    # Copilot CLI reads it too, as the only manifest of its folder.
    root = tree({"p/.claude-plugin/plugin.json": '{"name": "p"}\n',
                 "p/skills/a/SKILL.md": skill("a")})
    main(["lint", str(root), "--hosts", "claude-code,copilot", "--format", fmt])
    out = capsys.readouterr().out
    if fmt == "text":
        assert out.splitlines()[-1].startswith(
            "skillchecker: 2 files checked (1 skill, 1 plugin-manifest, 1 claude-plugin-manifest); ")
    else:
        data = json.loads(out)
        summary = data["summary"] if fmt == "json" else data["runs"][0]["properties"]
        assert summary["files"]["claude-plugin-manifest"] == 1


@pytest.mark.parametrize("fmt", HUMAN)
def test_a_run_that_checks_no_file_says_so(tree, capsys, fmt):
    # spec has no rule for an agent file, so the one agent file is not checked.
    root = tree({"README.md": "# Readme\n", ".github/agents/x.agent.md": "# Agent\n"})
    assert main(["lint", str(root), "--hosts", "spec", "--format", fmt, "--fail-on", "info"]) == 0
    assert capsys.readouterr().out == ("skillchecker: 0 files checked; hosts: spec; "
                                       "rule packs: none; 0 findings, 0 accepted by the baseline\n")


def test_the_summary_adds_up_every_root(tree, capsys):
    root = tree({"one/.agents/skills/a/SKILL.md": skill("a", "platforms: linux"),
                 "two/.agents/skills/b/SKILL.md": skill("b"),
                 "two/.skillchecker.yaml": {"version": 1, "hosts": ["claude-code", "spec"]},
                 "one/.skillchecker.yaml": {"version": 1, "hosts": ["spec"]}})
    found = len(run(root / "one")) + len(run(root / "two"))
    assert main(["lint", str(root / "one"), str(root / "two"), "--format", "text"]) == 1
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"skillchecker: 2 files checked (2 skill); hosts: spec, claude-code; "
        f"rule packs: none; {found} findings, 0 accepted by the baseline")


@pytest.mark.parametrize("fmt", HUMAN)
def test_the_summary_line_cannot_carry_a_runner_command(tree, capsys, fmt):
    # A kind name comes from the checkout's config: on its own line it would run as a command.
    evil = "x\n::error::pwn ##[warning]y ##vso[task.complete]z"
    rule = {"id": "repo.todo", "kinds": [evil], "severity": "info", "message": "todo",
            "source": "https://example.test", "check": {"type": "text-absent", "pattern": "TODO"}}
    root = tree({"AGENTS.md": "# Agents\n",
                 ".skillchecker.yaml": {"version": 1, "rules": [rule],
                                        "kinds": {"skill": ["**/SKILL.md"],
                                                  evil: ["**/AGENTS.md"]}}})
    assert main(["lint", str(root), "--hosts", "spec", "--format", fmt]) == 0
    [line] = capsys.readouterr().out.splitlines()
    assert line.startswith("skillchecker: 1 file checked (1 x\\n::error::pwn #\\x23[warning]")
    assert "##[" not in line and "##vso[" not in line


@pytest.mark.parametrize("fmt", ["json", "sarif", "text"])
def test_a_kind_name_yaml_reads_as_a_date_or_a_number_is_shown_as_text(tree, capsys, fmt):
    # JSON object keys are text; json.dumps cannot write a date key.
    root = tree({"README.md": "# Readme\n",
                 ".skillchecker.yaml": "version: 1\nhosts: [spec]\n"
                                       "kinds:\n  2026-01-15: ['**/*.md']\n  7: ['x/**']\n"})
    assert main(["lint", str(root), "--format", fmt]) == 0
    out = capsys.readouterr().out
    if fmt == "text":
        assert out.startswith("skillchecker: 0 files checked; ")
    else:
        data = json.loads(out)
        summary = data["summary"] if fmt == "json" else data["runs"][0]["properties"]
        assert summary["files"] == {"2026-01-15": 0, "7": 0}


def test_a_file_that_no_rule_checks_is_not_counted(tree, capsys):
    root = tree({"hosts/acme/profile.yaml": "host: acme\ntitle: Acme\nkinds:\n  skill:\n"
                                            "    rules: []\n",
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"], "hosts": ["acme"]},
                 ".agents/skills/a/SKILL.md": skill("a")})
    assert main(["lint", str(root)]) == 0
    assert capsys.readouterr().out.startswith("skillchecker: 0 files checked; hosts: acme; ")
