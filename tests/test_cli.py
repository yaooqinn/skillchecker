"""The command line: several roots, finding paths, --fail-on and exit codes."""
import json

from helpers import skill
from skillchecker.cli import main


def _two_roots(tree):
    root = tree({"one/.agents/skills/a/SKILL.md": skill("a", "platforms: [linux]"),
                 "two/.agents/skills/b/SKILL.md": skill("b", body="x\n" * 497)})
    return root / "one", root / "two"


def test_each_path_is_a_root_and_paths_are_prefixed_with_it(tree, capsys, monkeypatch):
    one, two = _two_roots(tree)
    monkeypatch.chdir(one.parent)
    assert main(["lint", "one", "two", "--hosts", "spec", "--format", "json"]) == 1
    got = [(f["id"], f["path"]) for f in json.loads(capsys.readouterr().out)["findings"]]
    assert got == [("spec.unknown-key", "one/.agents/skills/a/SKILL.md"),
                   ("spec.skill-md-max-lines", "two/.agents/skills/b/SKILL.md")]


def test_fail_on_sets_the_severity_that_fails(tree, capsys):
    _, two = _two_roots(tree)  # one warning, no error
    assert main(["lint", str(two), "--hosts", "spec"]) == 0
    assert main(["lint", str(two), "--hosts", "spec", "--fail-on", "warning"]) == 1
    assert main(["lint", str(two), "--hosts", "spec", "--fail-on", "never"]) == 0


def test_a_path_that_is_not_a_directory_exits_2(tree, capsys):
    root = tree({"file.txt": "x\n"})
    assert main(["lint", str(root / "file.txt"), "--hosts", "spec"]) == 2
    assert main(["lint", str(root / "missing"), "--hosts", "spec"]) == 2
    assert "not a directory" in capsys.readouterr().err


def test_a_deeply_nested_frontmatter_does_not_stop_the_run(tree, capsys, monkeypatch):
    root = tree({".agents/skills/a/SKILL.md": "---\nname: a\nx: " + "[" * 5000 + "]" * 5000 + "\n---\n",
                 ".agents/skills/b/SKILL.md": skill("c")})
    monkeypatch.chdir(root)
    assert main(["lint", ".", "--hosts", "codex,hermes", "--fail-on", "never",
                 "--format", "json"]) == 0
    got = {(f["id"], f["path"]) for f in json.loads(capsys.readouterr().out)["findings"]}
    assert ("host.hermes.frontmatter-yaml", ".agents/skills/a/SKILL.md") in got
    assert ("host.hermes.name-matches-dir", ".agents/skills/b/SKILL.md") in got
