"""skillchecker baseline write: a baseline that hides every finding the run has now."""
import json
import os

import pytest
import yaml

from helpers import needs_symlinks, skill
from skillchecker import files, writer
from skillchecker.cli import main, run

_TODO_RULE = {"id": "repo.todo", "kinds": ["skill"], "severity": "error", "message": "todo",
              "source": "https://example.test", "check": {"type": "text-absent", "pattern": "TODO"}}
_CONFIG = {"version": 1, "baseline": "baseline.yaml", "rules": [_TODO_RULE]}
# Two unknown keys that show alike, two copies of a TODO line and a line limit.
_SKILL = skill("a", "bravo1: 2", "delta1: 4", body="TODO\nTODO\n" + "x\n" * 500)


def _write(root, capsys, *args) -> tuple[int, str, str]:
    code = main(["baseline", "write", str(root), "--hosts", "spec", *args])
    out, err = capsys.readouterr()
    return code, out, err


def _lint(root, capsys) -> tuple[int, list]:
    code = main(["lint", str(root), "--hosts", "spec", "--format", "json", "--fail-on", "info"])
    return code, json.loads(capsys.readouterr().out)["findings"]


def _files(root) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file()}


def test_write_hides_every_finding_and_a_second_run_changes_nothing(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": _SKILL,
                 ".skillchecker.yaml": {"version": 1, "rules": [_TODO_RULE]}})
    found = run(root, ["spec"])
    assert len(found) == 5 and main(["lint", str(root), "--hosts", "spec"]) == 1
    capsys.readouterr()
    tree({".skillchecker.yaml": _CONFIG})
    code, out, err = _write(root, capsys, "--reason", "accepted when adopting skillchecker")
    path = root / "baseline.yaml"
    assert (code, out, err) == (0, f"{path.as_posix()}: wrote 5 entries\n", "")
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {"entries": [
        {"fingerprint": f.fingerprint, "reason": "accepted when adopting skillchecker",
         **({"size": f.size} if f.size is not None else {}), "id": f.id, "path": f.path}
        for f in found]}
    if os.name != "nt":
        umask = os.umask(0)
        os.umask(umask)
        assert os.stat(path).st_mode & 0o777 == 0o666 & ~umask
    assert _lint(root, capsys) == (0, [])
    text = path.read_bytes()
    assert _write(root, capsys, "--reason", "accepted when adopting skillchecker") == (
        0, f"{path.as_posix()}: unchanged, 5 entries\n", "")
    assert path.read_bytes() == text


def test_write_replaces_a_baseline_only_when_asked(tree, capsys):
    old = "entries:\n- fingerprint: 0123456789abcdef-1\n  reason: reviewed\n"
    root = tree({".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG,
                 "baseline.yaml": old})
    code, out, err = _write(root, capsys, "--reason", "r")
    shown = (root / "baseline.yaml").as_posix()  # as the output names it
    assert (code, out) == (2, "") and f"{shown}: exists; pass --force to replace it" in err
    assert (root / "baseline.yaml").read_text(encoding="utf-8") == old
    assert _write(root, capsys, "--reason", "r", "--force")[0] == 0
    assert _lint(root, capsys) == (0, [])


def test_write_keeps_the_mode_of_a_baseline_it_replaces(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG,
                 "baseline.yaml": "entries: []\n"})
    os.chmod(root / "baseline.yaml", 0o640)
    assert _write(root, capsys, "--reason", "r", "--force")[0] == 0
    if os.name != "nt":
        assert os.stat(root / "baseline.yaml").st_mode & 0o777 == 0o640
    assert sorted(os.listdir(root)) == [".agents", ".skillchecker.yaml", "baseline.yaml"]


def test_a_reason_reads_back_as_given(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    reason = "r\u00e9viewed\u0085with the owner"  # PyYAML folds a NEL it does not escape
    assert _write(root, capsys, "--reason", reason)[0] == 0
    entries = yaml.safe_load((root / "baseline.yaml").read_text(encoding="utf-8"))["entries"]
    assert {e["reason"] for e in entries} == {reason}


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
    # Resolved name by name from the root, on every OS: '..' does not leave the root and come
    # back, and a drive names no file next to the config.
    ("r", {**_CONFIG, "baseline": "../r/baseline.yaml"}, "outside the lint root"),
    ("r", {**_CONFIG, "baseline": "C:baseline.yaml"}, "outside the lint root"),
    # Windows drops a trailing space, so '.. ' after a missing folder is '..' to the OS.
    pytest.param("r", {**_CONFIG, "baseline": "missing/.. /.. /outside.yaml"},
                 "outside the lint root", marks=pytest.mark.skipif(
                     os.name != "nt", reason="'.. ' is '..' only on Windows")),
    ("r", {**_CONFIG, "baseline": "lint/baseline.yaml"}, "its directory does not exist"),
    ("r" * (1 << 20), _CONFIG, "would be over 1 MiB; nothing written"),
], ids=["blank-reason", "no-baseline", "outside", "back-in", "drive", "trailing-space",
        "no-directory", "over-1-mib"])
def test_write_fails_on_bad_input_and_writes_nothing(tree, capsys, monkeypatch, reason, config,
                                                    error):
    root = tree({"r/.agents/skills/a/SKILL.md": _SKILL, "r/.skillchecker.yaml": config}) / "r"
    before, written = _files(root.parent), []
    monkeypatch.setattr(writer, "write", written.append)  # a write put back would leave no trace
    code, out, err = _write(root, capsys, "--reason", reason)
    assert (code, out) == (2, "") and error in err
    assert written == []
    assert _files(root.parent) == before


@needs_symlinks
@pytest.mark.parametrize("path, inside", [
    ("sub/b.yaml", True), ("./sub/b.yaml", True), ("alias/b.yaml", True),
    ("missing/../sub/b.yaml", True), ("sub/new.yaml", True),
    # A folder that is missing, then '..': Windows drops both before it looks the path up, so
    # a link after them is followed.
    ("missing/../out/b.yaml", False), ("sub/../out/b.yaml", False), ("out/b.yaml", False),
    ("sub/b:stream", False), ("a\0b", False), ("../r/sub/b.yaml", False),
])
def test_a_baseline_path_stays_inside_the_root_by_its_names(tmp_path, path, inside):
    (tmp_path / "r/sub").mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    os.symlink(tmp_path / "outside", tmp_path / "r/out", target_is_directory=True)
    os.symlink("sub", tmp_path / "r/alias", target_is_directory=True)
    assert files.stays_inside(os.path.realpath(tmp_path / "r"), path) is inside


def test_write_needs_a_reason(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    with pytest.raises(SystemExit) as exited:
        main(["baseline", "write", str(root), "--hosts", "spec"])
    assert exited.value.code == 2
    assert "the following arguments are required: --reason" in capsys.readouterr().err


_LINKS_RULE = {"id": "repo.links", "kinds": ["skill"], "severity": "error", "message": "link",
               "source": "https://example.test", "check": {"type": "links-exist"}}


@pytest.mark.parametrize("files, error", [
    # The new file is a SKILL.md that lint reads.
    ({".skillchecker.yaml": {"version": 1, "baseline": "SKILL.md"}},
     "lint still reports 1 finding, such as spec."),
    # A skill links to it: the link's finding goes, and its entry is unused.
    ({".skillchecker.yaml": {"version": 1, "baseline": "b.yaml", "rules": [_LINKS_RULE]},
      ".agents/skills/a/SKILL.md": skill("a", body="[b](../../../b.yaml)\n")},
     "lint still reports 1 finding, such as repo.baseline-unused at "),
    # It replaces the config.
    ({".skillchecker.yaml": "version: 1\nbaseline: .skillchecker.yaml\n"},
     "lint fails: "),
    # The OS needs `missing` to open it, though its real path does not.
    pytest.param({".skillchecker.yaml": {"version": 1, "baseline": "missing/../b.yaml"},
                  ".agents/skills/a/SKILL.md": _SKILL}, "lint fails: ",
                 marks=pytest.mark.skipif(os.name == "nt", reason="Windows drops 'missing/..' "
                                          "from a path before it opens it")),
], ids=["linted", "linked", "config", "dot-dot"])
def test_write_puts_back_a_baseline_that_lint_then_reads_differently(tree, capsys, files,
                                                                    error):
    one = tree({"one/.agents/skills/a/SKILL.md": _SKILL, "one/.skillchecker.yaml": _CONFIG})
    two = tree({f"two/{rel}": text for rel, text in files.items()}) / "two"
    before = _files(one.parent)
    code = main(["baseline", "write", str(one / "one"), str(two), "--hosts", "spec", "--reason",
                 "r", "--force"])
    out, err = capsys.readouterr()
    assert (code, out) == (2, "") and error in err and err.rstrip().endswith("nothing written")
    assert _files(one.parent) == before


def _linted_roots(tree, *names):
    """Roots with these names, in this order, each with a baseline that lint then reads as a
    skill, so that lint after the write fails; and the paths of their baselines."""
    files = {".agents/skills/a/SKILL.md": _SKILL,
             ".skillchecker.yaml": {"version": 1, "baseline": ".agents/skills/b/SKILL.md"}}
    roots = [tree({f"{name}/{rel}": text for rel, text in files.items()}) / name
             for name in names]
    for root in roots:
        (root / ".agents/skills/b").mkdir()
    return roots, [root / ".agents/skills/b/SKILL.md" for root in roots]


def _write_both(roots, capsys) -> str:
    code = main(["baseline", "write", *map(str, roots), "--hosts", "spec", "--reason", "r"])
    out, err = capsys.readouterr()
    assert (code, out) == (2, ""), err
    return err.rstrip()


def _undo_fails(monkeypatch, errors: dict):
    """`writer.undo` raises errors[path] for a baseline in `errors`."""
    undo = writer.undo

    def failing(plan):
        for path, error in errors.items():
            if plan.rel == path.as_posix():
                raise error
        undo(plan)
    monkeypatch.setattr(writer, "undo", failing)


def test_write_puts_back_every_baseline_it_can(tree, capsys, monkeypatch):
    roots, (one, two, three) = _linted_roots(tree, "one", "two", "three")
    # Put back last first: three and two fail before one is put back.
    _undo_fails(monkeypatch, {two: PermissionError(13, "Permission denied"),
                              three: OSError(30, "Read-only file system")})
    err = _write_both(roots, capsys)
    assert not one.exists() and two.exists() and three.exists()
    assert "lint still reports" in err
    assert err.endswith(f"and not put back: {three.as_posix()} (Read-only file system), "
                        f"{two.as_posix()} (Permission denied)"), err


def test_write_keeps_a_baseline_edited_after_it_wrote_it(tree, capsys, monkeypatch):
    roots, (one, two) = _linted_roots(tree, "one", "two")
    write = writer.write

    def edited(plan):
        write(plan)
        if plan.rel == two.as_posix():
            two.write_bytes(two.read_bytes() + b"# edit\n")
    monkeypatch.setattr(writer, "write", edited)
    err = _write_both(roots, capsys)
    assert not one.exists() and two.read_bytes().endswith(b"# edit\n")
    assert err.endswith(f"and not put back: {two.as_posix()} (changed since write wrote it)"), \
        err


def test_write_puts_back_a_baseline_when_a_later_step_is_interrupted(tree, capsys,
                                                                     monkeypatch):
    roots, (one, two, three) = _linted_roots(tree, "one", "two", "three")
    write = writer.write

    def interrupted(plan):
        if plan.rel == three.as_posix():
            raise KeyboardInterrupt
        write(plan)
    monkeypatch.setattr(writer, "write", interrupted)
    _undo_fails(monkeypatch, {two: PermissionError(13, "Permission denied")})
    with pytest.raises(KeyboardInterrupt):
        main(["baseline", "write", *map(str, roots), "--hosts", "spec", "--reason", "r"])
    assert not one.exists() and two.exists() and not three.exists()
    assert capsys.readouterr() == (
        "", f"skillchecker: not put back: {two.as_posix()} (Permission denied)\n")


def test_write_does_not_replace_a_file_that_appeared_after_it_looked(tree, capsys, monkeypatch):
    root = tree({".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    planned = writer.plan

    def raced(*args):
        made = planned(*args)
        (root / "baseline.yaml").write_text("entries: []\n", encoding="utf-8")
        return made
    monkeypatch.setattr(writer, "plan", raced)
    code, out, err = _write(root, capsys, "--reason", "r")
    assert (code, out) == (2, "") and "appeared while write ran" in err
    assert (root / "baseline.yaml").read_text(encoding="utf-8") == "entries: []\n"
