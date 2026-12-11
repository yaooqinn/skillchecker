"""Temporary probe: what Windows does with the link targets in the write tests."""
import os

from helpers import needs_symlinks, skill
from skillchecker.cli import main


@needs_symlinks
def test_probe(tmp_path, capsys):
    root = tmp_path / "r"
    (root / ".agents/skills/a").mkdir(parents=True)
    (root / ".agents/skills/a/SKILL.md").write_text(skill("a"), encoding="utf-8")
    (tmp_path / "outside").mkdir()
    out = []
    os.symlink(os.path.join("missing", ".. ", ".. "), root / "link", target_is_directory=True)
    os.symlink(os.path.join("missing", ".. ", ".. ", "f.yaml"), root / "flink")
    for p in [root / "link", root / "flink", root / "missing\\.. \\.. ", root / "missing/.. /.. /x"]:
        rows = [str(p)]
        for name, fn in [("readlink", os.readlink), ("realpath", os.path.realpath),
                         ("realpath-strict", lambda q: os.path.realpath(q, strict=True)),
                         ("isdir", os.path.isdir), ("abspath", os.path.abspath)]:
            try:
                rows.append(f"{name}={fn(p)!r}")
            except (OSError, ValueError) as exc:
                rows.append(f"{name}!{exc!r}")
        out.append(" | ".join(rows))
    for baseline in ["link/outside.yaml", "flink", "missing/.. /.. /outside.yaml"]:
        (root / ".skillchecker.yaml").write_text(f"version: 1\nbaseline: '{baseline}'\n",
                                                 encoding="utf-8")
        code = main(["baseline", "write", str(root), "--hosts", "spec", "--reason", "r"])
        o, e = capsys.readouterr()
        out.append(f"write {baseline}: {code} {o!r} {e!r} parent={sorted(os.listdir(tmp_path))}")
    from skillchecker import writer
    for rel in ["link/outside.yaml", "flink", "missing/.. /.. /outside.yaml"]:
        try:
            plan = writer.plan(rel, root / rel, root, [], "r", False)
            out.append(f"plan {rel}: real={plan.real!r}")
        except ValueError as exc:
            out.append(f"plan {rel}: {exc!r}")
    for rel in ["missing\\.. \\.. \\probe1.txt", "link\\probe2.txt", "flink"]:
        try:
            with open(root / rel, "x") as handle:
                handle.write("x")
            out.append(f"open {rel}: ok; parent={sorted(os.listdir(tmp_path))} "
                       f"root={sorted(os.listdir(root))}")
        except OSError as exc:
            out.append(f"open {rel}: {exc!r}")
    assert os.name != "nt", "\n".join(out)
