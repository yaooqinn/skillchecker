"""skillchecker baseline write: a baseline that hides every finding the run has now."""
import json
import os

import pytest
import yaml

from helpers import skill
from skillchecker.cli import main, run

_TODO_RULE = {"id": "repo.todo", "kinds": ["skill"], "severity": "error", "message": "todo",
              "source": "https://example.test", "check": {"type": "text-absent", "pattern": "TODO"}}
_CONFIG = {"version": 1, "baseline": "lint/baseline.yaml", "rules": [_TODO_RULE]}
# Two unknown keys that show alike, two copies of a TODO line and a line limit.
_SKILL = skill("a", "bravo1: 2", "delta1: 4", body="TODO\nTODO\n" + "x\n" * 500)


def _write(root, capsys, *args) -> tuple[int, str, str]:
    code = main(["baseline", "write", str(root), "--hosts", "spec", *args])
    out, err = capsys.readouterr()
    return code, out, err


def _lint(root, capsys) -> tuple[int, list]:
    code = main(["lint", str(root), "--hosts", "spec", "--format", "json", "--fail-on", "info"])
    return code, json.loads(capsys.readouterr().out)["findings"]


def test_write_hides_every_finding_and_a_second_run_changes_nothing(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": _SKILL,
                 ".skillchecker.yaml": {"version": 1, "rules": [_TODO_RULE]}})
    found = run(root, ["spec"])
    assert len(found) == 5 and main(["lint", str(root), "--hosts", "spec"]) == 1
    capsys.readouterr()
    tree({".skillchecker.yaml": _CONFIG})
    code, out, err = _write(root, capsys, "--reason", "accepted when adopting skillchecker")
    path = root / "lint/baseline.yaml"
    assert (code, out, err) == (0, f"{path.as_posix()}: wrote 5 entries\n", "")
    # One entry per finding, by its v2 fingerprint, the size of a size limit, and notes.
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {"entries": [
        {"fingerprint": f.fingerprint, "reason": "accepted when adopting skillchecker",
         **({"size": f.size} if f.size is not None else {}), "id": f.id, "path": f.path}
        for f in found]}
    assert _lint(root, capsys) == (0, [])
    text = path.read_bytes()
    assert _write(root, capsys, "--reason", "accepted when adopting skillchecker") == (
        0, f"{path.as_posix()}: unchanged, 5 entries\n", "")
    assert path.read_bytes() == text


def test_write_replaces_a_baseline_only_when_asked(tree, capsys):
    old = "entries:\n- fingerprint: 0123456789abcdef-1\n  reason: reviewed\n"
    root = tree({".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG,
                 "lint/baseline.yaml": old})
    code, out, err = _write(root, capsys, "--reason", "r")
    assert (code, out) == (2, "") and "exists; pass --force to replace it" in err
    assert (root / "lint/baseline.yaml").read_text(encoding="utf-8") == old
    assert _write(root, capsys, "--reason", "r", "--force")[0] == 0
    assert _lint(root, capsys) == (0, [])


def test_write_keeps_the_mode_of_a_baseline_it_replaces(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG,
                 "lint/baseline.yaml": "entries: []\n"})
    os.chmod(root / "lint/baseline.yaml", 0o640)
    assert _write(root, capsys, "--reason", "r", "--force")[0] == 0
    if os.name != "nt":
        assert os.stat(root / "lint/baseline.yaml").st_mode & 0o777 == 0o640
    assert sorted(os.listdir(root / "lint")) == ["baseline.yaml"]


def test_a_shared_baseline_gets_the_findings_of_every_root(tree, capsys, monkeypatch):
    base = tree({"one/.agents/skills/a/SKILL.md": skill("a", "alpha: 1"),
                 "two/.agents/skills/b/SKILL.md": skill("b", "bravo: 1"),
                 "ci/cfg.yaml": "version: 1\nbaseline: b.yaml\n"})
    monkeypatch.chdir(base)
    args = ["one", "two", "--config", "ci/cfg.yaml", "--hosts", "spec"]
    assert main(["baseline", "write", *args, "--reason", "r"]) == 0
    assert capsys.readouterr().out == "ci/b.yaml: wrote 2 entries\n"
    assert main(["lint", *args, "--fail-on", "info"]) == 0


@pytest.mark.parametrize("reason, config, error", [
    (" ", _CONFIG, "--reason is blank"),
    ("r", {"version": 1}, "names no baseline; add 'baseline: FILE' to it"),
    ("r", {**_CONFIG, "baseline": "../outside.yaml"}, "outside the lint root"),
])
def test_write_fails_on_bad_input_and_writes_nothing(tree, capsys, reason, config, error):
    root = tree({"r/.agents/skills/a/SKILL.md": _SKILL, "r/.skillchecker.yaml": config}) / "r"
    code, out, err = _write(root, capsys, "--reason", reason)
    assert (code, out) == (2, "") and error in err
    assert sorted(os.listdir(root)) == [".agents", ".skillchecker.yaml"]
    assert sorted(os.listdir(root.parent)) == ["r"]


def test_write_needs_a_reason(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    with pytest.raises(SystemExit) as exited:
        main(["baseline", "write", str(root), "--hosts", "spec"])
    assert exited.value.code == 2
    assert "the following arguments are required: --reason" in capsys.readouterr().err


def test_write_refuses_a_baseline_over_1_mib(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    code, out, err = _write(root, capsys, "--reason", "r" * (1 << 20))
    assert (code, out) == (2, "") and "would be over 1 MiB; nothing written" in err
    assert not (root / "lint").exists()


def test_write_refuses_a_baseline_that_is_itself_linted(tree, capsys):
    config = {**_CONFIG, "baseline": ".agents/skills/a/baseline.md",
              "rules": [{**_TODO_RULE, "kinds": ["skill", "skill-file"]}]}
    root = tree({".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": config,
                 ".agents/skills/a/baseline.md": "TODO\n"})
    code, out, err = _write(root, capsys, "--reason", "r", "--force")
    assert (code, out) == (2, "") and "the baseline is itself linted" in err
