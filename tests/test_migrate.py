"""skillchecker baseline migrate: rewrite v1 baseline entries to v2 when that hides the same
findings, and list the rest (#132)."""
import json
import os
import re
import subprocess
import sys

import pytest

from helpers import needs_fifo, skill
from skillchecker import migrate
from skillchecker.cli import main, run

_TODO_RULE = {"id": "repo.todo", "kinds": ["skill"], "severity": "error", "message": "todo",
              "source": "https://example.test", "check": {"type": "text-absent", "pattern": "TODO"}}
_CONFIG = {"version": 1, "baseline": "baseline.yaml", "rules": [_TODO_RULE]}
# Unknown keys of 5, 6, 7, 6 and 6 characters: bravo1, delta1 and echo12 show alike.
_SKILL = skill("a", "alpha: 1", "bravo1: 2", "charlie: 3", "delta1: 4", "echo12: 5",
               body="TODO\nTODO\n" + "x\n" * 500)


def _findings(tree, files: dict, hosts=("spec",)) -> dict:
    """{(rule, line): finding} of a tree linted without a baseline."""
    root = tree({**files, "baseline.yaml": "entries: []\n"})
    return {(f.id, f.line): f for f in run(root, list(hosts)) if f.path != "baseline.yaml"}


def _shown(root, hosts=("spec",)) -> list:
    """The findings a run reports outside the baseline, with what a report prints of them."""
    return [(f.id, f.path, f.line, f.message, f.fingerprint) for f in run(root, list(hosts))
            if not f.path.endswith("baseline.yaml")]


def _migrate(root, capsys, *args) -> tuple[int, list[str]]:
    code = main(["baseline", "migrate", str(root), "--hosts", "spec", *args])
    out, err = capsys.readouterr()
    assert err == "" or code == 2, err
    return code, out.splitlines()


def test_migrate_rewrites_what_it_can_and_lists_the_rest(tree, capsys):
    found = _findings(tree, {".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    alpha, bravo, charlie, delta, echo = (found["spec.unknown-key", n] for n in range(4, 9))
    size = found["spec.skill-md-max-lines", 500]
    todo1, todo2 = found["repo.todo", 10], found["repo.todo", 11]
    assert todo1.v1 == todo2.v1 and todo1.fingerprint != todo2.fingerprint
    entries = [
        "# reviewed in 2026\n",
        f"- fingerprint: {alpha.v1}  # the old key\n  reason: legacy\n",       # 1: rewritten
        f"- fingerprint: '{size.v1}'\n  reason: split later\n  size: 600\n",  # 2: rewritten
        f"- &e\n  fingerprint: {charlie.v1}\n  reason: anchored\n",           # 3: anchor
        "- *e\n",                                                               # 4: alias
        f"- fingerprint: &fp {delta.v1}\n  reason: anchored value\n",         # 5: anchor
        "- fingerprint: *fp\n  reason: scalar alias\n",                       # 6: alias
        f"- <<: *e\n  fingerprint: {echo.v1}\n",                              # 7: merge
        f"- fingerprint: {todo1.v1}\n  reason: two copies\n  id: repo.todo\n",  # 8: copied
        "- fingerprint: 0123456789abcdef\n  reason: file deleted\n",           # 9: unused
        f"- fingerprint: {bravo.fingerprint}\n  reason: already v2\n",         # 10: skipped
        f"- fingerprint: !!str {bravo.v1}\n  reason: tagged\n",               # 11: tag
        f"- {{fingerprint: {bravo.v1}, reason: flow}}\n",                     # 12: flow map
    ]
    text = "entries:\n" + "".join(entries)
    root = tree({".skillchecker.yaml": _CONFIG, "baseline.yaml": text})
    before = _shown(root)
    code, out = _migrate(root, capsys)
    assert code == 1
    todo_entry = entries[8].replace(todo1.v1, todo1.fingerprint)
    expected = text.replace(f"{alpha.v1}  #", f"{alpha.fingerprint}  #") \
        .replace(f"'{size.v1}'", f"'{size.fingerprint}'") \
        .replace(entries[8], todo_entry + todo_entry.replace(todo1.fingerprint,
                                                              todo2.fingerprint))
    assert (root / "baseline.yaml").read_text(encoding="utf-8") == expected
    path = (root / "baseline.yaml").as_posix()
    # Lines and positions in the file as the command leaves it: entry 8 became two.
    assert out == [
        f"{path}:3: entry 1: rewritten as {alpha.fingerprint}",
        f"{path}:5: entry 2: rewritten as {size.fingerprint}",
        f"{path}:8: entry 3: not rewritten: it has an anchor; write {charlie.fingerprint} by hand",
        f"{path}:11: entry 4: not rewritten: an alias; write {charlie.fingerprint} by hand",
        f"{path}:12: entry 5: not rewritten: its fingerprint has an anchor; write "
        f"{delta.fingerprint} by hand",
        f"{path}:14: entry 6: not rewritten: its fingerprint is an alias; write "
        f"{delta.fingerprint} by hand",
        f"{path}:16: entry 7: not rewritten: it has a merge key; write {echo.fingerprint} by hand",
        f"{path}:18: entry 8: rewritten as {todo1.fingerprint}, {todo2.fingerprint}, one entry "
        "each",
        f"{path}:24: entry 10: not rewritten: it matches no finding; delete it",
        f"{path}:28: entry 12: not rewritten: its fingerprint has a tag; write "
        f"{bravo.fingerprint} by hand",
        f"{path}:30: entry 13: not rewritten: a flow mapping; write {bravo.fingerprint} by hand"]
    # No output names an old value: a listed entry is named by its position and line.
    assert not any(f.v1 in line for f in found.values() for line in out)
    assert _shown(root) == before
    # A second run changes nothing and lists the same entries at the same places.
    again = (root / "baseline.yaml").read_bytes()
    code, out_again = _migrate(root, capsys)
    assert code == 1 and (root / "baseline.yaml").read_bytes() == again
    assert out_again == [line for line in out if "rewritten as" not in line]


def test_migrate_leaves_a_flow_sequence_and_exits_1(tree, capsys):
    found = _findings(tree, {".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    alpha = found["spec.unknown-key", 4]
    text = f"entries: [{{fingerprint: {alpha.v1}, reason: r}}]\n"
    root = tree({".skillchecker.yaml": _CONFIG, "baseline.yaml": text})
    code, out = _migrate(root, capsys)
    assert code == 1 and (root / "baseline.yaml").read_text(encoding="utf-8") == text
    assert out == [f"{(root / 'baseline.yaml').as_posix()}:1: entry 1: not rewritten: in a flow "
                   f"sequence; write {alpha.fingerprint} by hand"]


def test_migrate_keeps_line_ends_and_mode_and_exits_0_when_no_v1_entry_is_left(tree, capsys):
    found = _findings(tree, {".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    alpha = found["spec.unknown-key", 4]
    text = f"entries:\r\n  - fingerprint: \"{alpha.v1}\"\r\n    reason: r\r\n"
    root = tree({".skillchecker.yaml": _CONFIG})
    (root / "baseline.yaml").write_bytes(text.encode())
    os.chmod(root / "baseline.yaml", 0o640)
    assert _migrate(root, capsys)[0] == 0
    assert (root / "baseline.yaml").read_bytes() == text.replace(alpha.v1,
                                                                 alpha.fingerprint).encode()
    if os.name != "nt":
        assert os.stat(root / "baseline.yaml").st_mode & 0o777 == 0o640
    assert _migrate(root, capsys) == (0, [])


def test_migrate_lists_an_entry_whose_new_value_would_hide_a_lookalike_in_another_root(
        tree, capsys, monkeypatch):
    # alpha and bravo show alike ('***' (5 characters)) at one path in two roots; charlie is the
    # same line in both, so its old value already hides both.
    base = tree({"one/.agents/skills/a/SKILL.md": skill("a", "alpha: 1", "charlie: 3"),
                 "two/.agents/skills/a/SKILL.md": skill("a", "bravo: 1", "charlie: 3"),
                 "ci/cfg.yaml": "version: 1\nbaseline: b.yaml\n", "ci/b.yaml": "entries: []\n"})
    one = {f.line: f for f in run(base / "one", ["spec"])}
    two = {f.line: f for f in run(base / "two", ["spec"])}
    assert one[4].fingerprint == two[4].fingerprint and one[4].v1 != two[4].v1
    assert one[5].v1 == two[5].v1
    text = (f"entries:\n- fingerprint: {one[4].v1}\n  reason: r\n"
            f"- fingerprint: {one[5].v1}\n  reason: r\n")
    (base / "ci/b.yaml").write_text(text, encoding="utf-8")
    monkeypatch.chdir(base)
    args = ["baseline", "migrate", "one", "two", "--config", "ci/cfg.yaml", "--hosts", "spec"]
    assert main(args) == 1
    out = capsys.readouterr().out.splitlines()
    assert out == [
        f"ci/b.yaml:2: entry 1: not rewritten: {one[4].fingerprint} would also hide 1 finding "
        "it does not hide now: two/.agents/skills/a/SKILL.md:4 spec.unknown-key; review it",
        f"ci/b.yaml:4: entry 2: rewritten as {one[5].fingerprint}"]
    assert (base / "ci/b.yaml").read_text(encoding="utf-8") == text.replace(
        one[5].v1, one[5].fingerprint)


def test_a_rewrite_over_1_mib_leaves_the_baseline_as_it_was(tree, capsys, monkeypatch):
    found = _findings(tree, {".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    todo = found["repo.todo", 10]
    entry = f"- fingerprint: {todo.v1}\n  reason: r\n"
    padding = "#" * (1024 * 1024 - len("entries:\n") - len(entry) - 1) + "\n"
    text = "entries:\n" + entry + padding
    assert len(text.encode()) == 1024 * 1024
    root = tree({".skillchecker.yaml": _CONFIG, "baseline.yaml": text})

    def built(*_):  # the copies of a rewrite plainly over the limit are never made
        raise AssertionError("rewrite built")
    monkeypatch.setattr(migrate, "_rewrite", built)
    code = main(["baseline", "migrate", str(root), "--hosts", "spec"])
    err = capsys.readouterr().err
    assert code == 2 and "over 1 MiB" in err
    assert (root / "baseline.yaml").read_text(encoding="utf-8") == text
    assert sorted(os.listdir(root)) == [".agents", ".skillchecker.yaml", "baseline.yaml"]


def test_a_rewrite_that_grows_past_1_mib_by_its_values_is_refused(tree, capsys):
    # No copies, so only the exact size of the new text, two bytes longer, is over.
    found = _findings(tree, {".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    entry = f"- fingerprint: {found['spec.unknown-key', 4].v1}\n  reason: r\n"
    text = "entries:\n" + entry + "#" * (1024 * 1024 - len("entries:\n") - len(entry) - 1) + "\n"
    root = tree({".skillchecker.yaml": _CONFIG, "baseline.yaml": text})
    assert main(["baseline", "migrate", str(root), "--hosts", "spec"]) == 2
    assert "over 1 MiB" in capsys.readouterr().err
    assert (root / "baseline.yaml").read_text(encoding="utf-8") == text


def test_migrate_takes_the_lint_arguments_and_fails_on_bad_input(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": skill("a")})
    assert main(["baseline", "migrate", str(root), "--hosts", "nope"]) == 2
    assert "unknown hosts" in capsys.readouterr().err
    assert main(["baseline", "migrate", str(root), "--hosts", "spec"]) == 0  # no baseline
    assert capsys.readouterr().out == ""
    with pytest.raises(SystemExit) as exited:
        main(["baseline"])
    assert exited.value.code == 2
    capsys.readouterr()


def test_migrate_copies_an_entry_on_the_last_line_without_a_line_break(tree, capsys):
    found = _findings(tree, {".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    todo1, todo2 = found["repo.todo", 10], found["repo.todo", 11]
    root = tree({".skillchecker.yaml": _CONFIG,
                 "baseline.yaml": f"entries:\n- fingerprint: {todo1.v1}\n  reason: r"})
    assert _migrate(root, capsys)[0] == 0
    assert (root / "baseline.yaml").read_text(encoding="utf-8") == (
        f"entries:\n- fingerprint: {todo1.fingerprint}\n  reason: r\n"
        f"- fingerprint: {todo2.fingerprint}\n  reason: r")


def test_migrate_copies_comments_after_an_entry_dash_and_its_last_field(tree, capsys):
    found = _findings(tree, {".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    todo1, todo2, alpha = found["repo.todo", 10], found["repo.todo", 11], found[
        "spec.unknown-key", 4]
    # Comments indented under the entry belong to it, blank lines between them too; one at the
    # dash's column heads the next.
    entry = (f"  - # two copies\n    # of one line\n    fingerprint: {todo1.v1}\n    reason: r\n"
             "    # reviewed with the owner\n\n    # in 2026\n")
    rest = f"\n  # the next entry\n  - fingerprint: {alpha.v1}\n    reason: r\n"
    root = tree({".skillchecker.yaml": _CONFIG, "baseline.yaml": "entries:\n" + entry + rest})
    assert _migrate(root, capsys)[0] == 0
    assert (root / "baseline.yaml").read_text(encoding="utf-8") == (
        "entries:\n" + entry.replace(todo1.v1, todo1.fingerprint)
        + entry.replace(todo1.v1, todo2.fingerprint) + rest.replace(alpha.v1, alpha.fingerprint))


@pytest.mark.parametrize("broken, error", [
    (lambda text: re.sub(r"  reason: r\r?\n", "", text, count=1), "would hide other findings"),
    (lambda text: re.sub(r"-1(\r?\n)", r"-01\1", text, count=1), "does not meet pattern"),
], ids=["hides-other-findings", "not-a-baseline"])
def test_migrate_writes_nothing_unless_the_new_text_reads_and_hides_the_same(
        tree, capsys, monkeypatch, broken, error):
    found = _findings(tree, {".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    alpha = found["spec.unknown-key", 4]
    text = f"entries:\n- fingerprint: {alpha.v1}\n  reason: r\n"
    root = tree({".skillchecker.yaml": _CONFIG, "baseline.yaml": text})
    real = migrate._rewrite
    monkeypatch.setattr(migrate, "_rewrite", lambda text, edits: broken(real(text, edits)))
    assert main(["baseline", "migrate", str(root), "--hosts", "spec"]) == 2
    assert error in capsys.readouterr().err
    assert (root / "baseline.yaml").read_text(encoding="utf-8") == text


def test_the_migrated_baseline_hides_the_same_findings(tree, capsys, monkeypatch):
    found = _findings(tree, {".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    text = "entries:\n" + "".join(
        f"- fingerprint: {f.v1}\n  reason: r\n" + (f"  size: {f.size}\n" if f.size else "")
        for f in found.values())
    root = tree({".skillchecker.yaml": _CONFIG, "baseline.yaml": text})
    monkeypatch.chdir(root)
    main(["lint", ".", "--hosts", "spec", "--format", "json", "--fail-on", "never"])
    before = json.loads(capsys.readouterr().out)["findings"]
    assert {f["id"] for f in before} == {"repo.baseline-old-fingerprint"}
    assert main(["baseline", "migrate", ".", "--hosts", "spec"]) == 0
    capsys.readouterr()
    assert main(["lint", ".", "--hosts", "spec", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["findings"] == []


def _agents_md_root(tree, name: str):
    """A root whose baseline Codex lints as an AGENTS.md, with no finding at exactly 32 KiB and
    one v1 entry, whose rewrite makes it longer; and the baseline's bytes."""
    config = {"version": 1, "hosts": ["spec", "codex"], "baseline": "AGENTS.md"}
    files = {".git/HEAD": "", ".agents/skills/a/SKILL.md": skill("a", "a: 1"),
             ".skillchecker.yaml": config, "AGENTS.md": "entries: []\n"}
    root = tree({f"{name}/{rel}": text for rel, text in files.items()}) / name
    [alpha] = [f for f in run(root) if f.id == "spec.unknown-key"]
    head = f"entries:\n- fingerprint: {alpha.v1}\n  reason: r\n# ".encode("utf-8")
    data = head + b"x" * (32768 - len(head) - 1) + b"\n"
    (root / "AGENTS.md").write_bytes(data)  # bytes: Windows would write CRLF for a text
    assert [f.id for f in run(root)] == ["repo.baseline-old-fingerprint"]
    return root, data


def test_migrate_puts_back_a_baseline_that_lint_then_reads_differently(tree, capsys):
    root, data = _agents_md_root(tree, "r")
    assert main(["baseline", "migrate", str(root)]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "lint reports other findings: now host.codex.agents-md-max-bytes " \
        f"at {root.as_posix()}/AGENTS.md;" in err, err
    assert err.rstrip().endswith("left as it was")
    assert (root / "AGENTS.md").read_bytes() == data
    assert [f.id for f in run(root)] == ["repo.baseline-old-fingerprint"]


def test_migrate_puts_back_every_baseline_it_can_and_keeps_an_edit_made_meanwhile(
        tree, capsys, monkeypatch):
    (one, data), (two, _) = _agents_md_root(tree, "one"), _agents_md_root(tree, "two")
    written, edited_bytes = migrate.write, {}

    def edited(plan):
        written(plan)
        if plan.real.parent.name == "two":  # put back first, so the other one is put back after
            plan.real.write_bytes(plan.real.read_bytes() + b"# edit\n")
            edited_bytes["two"] = plan.real.read_bytes()
    monkeypatch.setattr(migrate, "write", edited)
    assert main(["baseline", "migrate", str(one), str(two)]) == 2
    err = capsys.readouterr().err
    assert err.rstrip().endswith(f"and not put back: {two.as_posix()}/AGENTS.md (changed since "
                                 "migrate wrote it)"), err
    assert (one / "AGENTS.md").read_bytes() == data
    assert (two / "AGENTS.md").read_bytes() == edited_bytes["two"]


def test_migrate_names_a_baseline_it_cannot_put_back_when_interrupted(tree, capsys,
                                                                      monkeypatch):
    (one, _), (two, data) = _agents_md_root(tree, "one"), _agents_md_root(tree, "two")
    written = migrate.write

    def interrupted(plan):
        if plan.real.parent.name == "two":
            raise KeyboardInterrupt
        written(plan)

    def denied(plan):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(migrate, "write", interrupted)
    monkeypatch.setattr(migrate, "undo", denied)
    with pytest.raises(KeyboardInterrupt):
        main(["baseline", "migrate", str(one), str(two)])
    assert capsys.readouterr() == (
        "", f"skillchecker: not put back: {one.as_posix()}/AGENTS.md (Permission denied)\n")
    assert (two / "AGENTS.md").read_bytes() == data


_LINKS_CONFIG = {"version": 1, "baseline": "baseline.yaml", "rules": [
    {"id": "repo.links", "kinds": ["skill"], "severity": "error", "message": "link",
     "source": "https://example.test", "check": {"type": "links-exist"}}]}


@pytest.mark.parametrize("body, old, line, text", [
    # 0.8.0 read no reference link, so it numbered '/original.md' link 1 on its line.
    ("[r] [z](/original.md)\n\n[r]: /ref.md\n", "ace194137af3aea2", 5, "'/original.md'"),
    # 0.8.0 read '[r](/first.md)' as an inline link, link 1, and '/second.md' as link 2.
    ("[a][r](/first.md) [b](/second.md)\n\n[r]: ok.md\n", "4fa910086bd3eb02", 5,
     "'/second.md'"),
    # Both links name one missing file, which their findings do not show.
    ("[a](x@y.md) [r]\n\n[r]: x@y.md\n", "dc942c8d369f3198", 5, "link 1 on its line"),
    # A reference link alone on its line, whose text is that of the inline link's line.
    ("[a](\nmissing.md) [r]\n\nmissing.md) [r]\n\n[r]: missing.md\n", "3dd58757a5e89cad", 6,
     "'missing.md'"),
    # 0.8.0 read the definition's line as paragraph text, where '[skip' opens a link.
    ("[r]: [skip\n](/first) [last](/last) [r]\n", "006eb70254a70194", 6, "'/last'"),
    # 0.8.0 read '[r](ok.md)', which keeps the outer brackets from making a link.
    ("[a](\nmissing.md) [s]\n\n[![alt][r](ok.md)](\nmissing.md) [s]\n\n[r]: ok.md\n"
     "[s]: missing.md\n", "ff1cbd63afcc000b", 6, "'missing.md'"),
    # The same, on one line, with a target its findings do not show.
    ("[![a][r](#top)](x@y.md) [b](x@y.md)\n\n[r]: #top\n", "3f22ec081d7fd58c", 5,
     "link 3 on its line"),
], ids=["outside the root", "taken brackets", "missing", "a line alike", "definition line",
        "inner link", "inner link, target not shown"])
def test_a_v1_entry_for_a_link_keeps_hiding_that_link_beside_a_reference_link(
        tree, capsys, body, old, line, text):
    # `old` is what skillchecker 0.8.0 gives the finding at `line` with `text` in this tree.
    root = tree({".skillchecker.yaml": _LINKS_CONFIG, "baseline.yaml": "entries: []\n",
                 ".agents/skills/a/SKILL.md": skill("a", body=body),
                 ".agents/skills/a/ok.md": "# OK\n"})
    found = run(root, ["spec"])
    [entry] = [f for f in found if f.line == line and text in f.message]
    tree({"baseline.yaml": f"entries:\n- fingerprint: {old}\n  reason: r\n"})
    assert [f[2:4] for f in _shown(root)] == [(f.line, f.message) for f in found if f != entry]
    assert _migrate(root, capsys) == (0, [f"{root.as_posix()}/baseline.yaml:2: entry 1: "
                                          f"rewritten as {entry.fingerprint}"])


def _todo_tree(tree, text: str):
    found = _findings(tree, {".agents/skills/a/SKILL.md": _SKILL, ".skillchecker.yaml": _CONFIG})
    return found["repo.todo", 10], tree({".skillchecker.yaml": _CONFIG, "baseline.yaml": text})


@pytest.mark.parametrize("brk", ["\r", "\x85", "\u2028", "\u2029"])
def test_migrate_lists_every_entry_of_a_file_with_a_line_break_other_than_lf(tree, capsys, brk):
    todo, _ = _todo_tree(tree, "entries: []\n")
    # YAML breaks a line at each of them, in a comment too; the rewrite finds only LF.
    text = (f"entries:\n- fingerprint: {todo.v1}{brk}  reason: r\n  # c{brk}"
            "- fingerprint: 0123456789abcdef\n")
    _, root = _todo_tree(tree, "entries: []\n")
    (root / "baseline.yaml").write_bytes(text.encode())  # as written, line breaks included
    code, out = _migrate(root, capsys)
    assert code == 1 and (root / "baseline.yaml").read_bytes() == text.encode()
    assert [line.split(": ", 1)[1] for line in out] == [
        "entry 1: not rewritten: the file has a line break other than LF or CRLF; write "
        f"{todo.fingerprint[:-2]}-1, {todo.fingerprint[:-2]}-2 by hand",
        "entry 2: not rewritten: it matches no finding; delete it"]


def test_migrate_lists_an_entry_to_copy_that_holds_an_anchor(tree, capsys):
    todo, _ = _todo_tree(tree, "entries: []\n")
    text = (f"entries:\n- fingerprint: {todo.v1}\n  reason: &r reviewed\n"
            "- fingerprint: 0123456789abcdef\n  reason: *r\n")
    _, root = _todo_tree(tree, text)
    code, out = _migrate(root, capsys)
    assert code == 1 and (root / "baseline.yaml").read_text(encoding="utf-8") == text
    assert "entry 1: not rewritten: it holds an anchor, an alias or a tag; write" in out[0]


def test_migrate_lists_an_entry_to_copy_whose_last_field_is_an_alias_on_its_own_line(
        tree, capsys):
    # The alias's node is its anchor's, which ends in another entry.
    todo, _ = _todo_tree(tree, "entries: []\n")
    text = (f"entries:\n- fingerprint: 0123456789abcdef\n  reason: &r reviewed\n"
            f"- fingerprint: {todo.v1}\n  reason:\n    *r\n")
    _, root = _todo_tree(tree, text)
    code, out = _migrate(root, capsys)
    assert code == 1 and (root / "baseline.yaml").read_text(encoding="utf-8") == text
    assert "entry 2: not rewritten: it holds an anchor, an alias or a tag; write" in out[1]


def test_migrate_writes_nothing_when_a_copy_would_change_another_field(tree, capsys):
    # A line break after the copied entry ends its block scalar with a newline.
    todo, _ = _todo_tree(tree, "entries: []\n")
    text = f"entries:\n- fingerprint: {todo.v1}\n  reason: |\n    exact"
    _, root = _todo_tree(tree, text)
    assert main(["baseline", "migrate", str(root), "--hosts", "spec"]) == 2
    assert "would change a field other than a fingerprint" in capsys.readouterr().err
    assert (root / "baseline.yaml").read_text(encoding="utf-8") == text


def test_an_entry_without_a_reason_is_rewritten_though_its_value_matches_a_lookalike(
        tree, capsys, monkeypatch):
    # It hides nothing before or after, so a lookalike in another root does not stop it.
    base = tree({"one/.agents/skills/a/SKILL.md": skill("a", "alpha: 1"),
                 "two/.agents/skills/a/SKILL.md": skill("a", "bravo: 1"),
                 "ci/cfg.yaml": "version: 1\nbaseline: b.yaml\n", "ci/b.yaml": "entries: []\n"})
    alpha = next(f for f in run(base / "one", ["spec"]) if f.line == 4)
    (base / "ci/b.yaml").write_text(f"entries:\n- fingerprint: {alpha.v1}\n", encoding="utf-8")
    monkeypatch.chdir(base)
    assert main(["baseline", "migrate", "one", "two", "--config", "ci/cfg.yaml",
                 "--hosts", "spec"]) == 0
    assert capsys.readouterr().out == f"ci/b.yaml:2: entry 1: rewritten as {alpha.fingerprint}\n"


@pytest.mark.parametrize("fail", ["unwritable", "changed"])
def test_migrate_leaves_the_file_when_it_cannot_write_it_or_it_changed(tree, capsys,
                                                                       monkeypatch, fail):
    todo, root = _todo_tree(tree, "entries: []\n")
    path = root / "baseline.yaml"
    text = f"entries:\n- fingerprint: {todo.v1}\n  reason: r\n"
    path.write_text(text, encoding="utf-8")
    if fail == "unwritable":
        def refuse(*_):
            raise PermissionError(13, "Permission denied")
        monkeypatch.setattr(migrate.os, "replace", refuse)
    else:
        planned = migrate.migrate

        def edited(*args):
            result = planned(*args)
            path.write_text(text + "# edited\n", encoding="utf-8")
            return result
        monkeypatch.setattr(migrate, "migrate", edited)
    assert main(["baseline", "migrate", str(root), "--hosts", "spec"]) == 2
    err = capsys.readouterr().err
    assert ("cannot write it (Permission denied)" if fail == "unwritable"
            else "changed while migrate ran") in err
    assert path.read_text(encoding="utf-8") == text + ("# edited\n" if fail == "changed" else "")
    assert sorted(os.listdir(root)) == [".agents", ".skillchecker.yaml", "baseline.yaml"]


@needs_fifo
def test_migrate_refuses_a_linted_baseline_before_it_reads_it(tree):
    # A config named with --config reads its baseline as named: a FIFO would block the read,
    # so the command runs in a process with a deadline.
    base = tree({"c.yaml": {"version": 1, "baseline": "r/.agents/skills/a/SKILL.md"}})
    (base / "r/.agents/skills/a").mkdir(parents=True)
    os.mkfifo(base / "r/.agents/skills/a/SKILL.md")
    proc = subprocess.run([sys.executable, "-m", "skillchecker", "baseline", "migrate",
                           str(base / "r"), "--hosts", "spec", "--config", str(base / "c.yaml")],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 2 and "the baseline is itself linted" in proc.stderr
