from helpers import skill
from skillchecker.cli import main, run


def _tree_with_baseline(tree, entries_yaml: str):
    return tree({".agents/skills/a/SKILL.md": skill("a", "platforms: [linux]"),
                 ".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"},
                 "baseline.yaml": "entries:\n" + entries_yaml})


def _fingerprint(tree) -> str:
    root = tree({".agents/skills/a/SKILL.md": skill("a", "platforms: [linux]")})
    [finding] = run(root, ["spec"])
    return finding.fingerprint


def test_entry_with_reason_suppresses_the_finding(tree):
    fp = _fingerprint(tree)
    root = _tree_with_baseline(tree, f"  - fingerprint: {fp}\n    reason: Hermes key, reviewed\n")
    assert run(root, ["spec"]) == []
    assert main(["lint", str(root), "--hosts", "spec"]) == 0


def test_entry_without_reason_is_an_error_and_suppresses_nothing(tree, capsys):
    fp = _fingerprint(tree)
    root = _tree_with_baseline(tree, f"  - fingerprint: {fp}\n  - fingerprint: {fp}\n    reason: \"  \"\n")
    got = sorted((f.id, f.path, f.line) for f in run(root, ["spec"]))
    assert got == [("repo.baseline-reason", "baseline.yaml", 2),
                   ("repo.baseline-reason", "baseline.yaml", 3),
                   ("spec.unknown-key", ".agents/skills/a/SKILL.md", 4)]
    assert main(["lint", str(root), "--hosts", "spec"]) == 1


def test_fingerprint_survives_a_line_shift(tree):
    fp = _fingerprint(tree)
    root = tree({".agents/skills/a/SKILL.md": skill("a", "license: MIT", "platforms: [linux]")})
    [finding] = run(root, ["spec"])
    assert finding.line == 5 and finding.fingerprint == fp
