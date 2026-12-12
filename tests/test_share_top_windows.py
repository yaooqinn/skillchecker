"""Windows: the top of a share, \\\\localhost\\<share>, is a folder that holds the paths below it,
as a trusted root, an arm root and a lint root. Its real path ends in the share's name, with no
separator after it: Windows takes it as a drive with no root."""
import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from helpers import local_share, skill
from skillchecker.cli import main
from skillchecker.llm import copilot_cli, copilot_index, hermes_index
from test_eval_trigger import BASE, CAND, NONE, SHOULD, World, rows, write_tree
from test_hermes_index import _fake_hermes, _scanner, needs_git

KEY = "share-test-key-0123456789abcdef"
needs_shares = pytest.mark.skipif(os.name != "nt", reason="shares a folder (Windows)")


@pytest.fixture
def share(tmp_path) -> Iterator[tuple[Path, str]]:
    """A new folder and \\\\localhost\\<share>, its share."""
    folder = tmp_path / "shared"
    folder.mkdir()
    with local_share(folder, f"sc{uuid.uuid4().hex[:8]}") as unc:
        yield folder, unc


@needs_shares
def test_security_judge_takes_the_top_of_a_share_as_the_trusted_root(share, tmp_path, capsys,
                                                                     monkeypatch):
    folder, unc = share
    write_tree(folder / "skills", {"good/SKILL.md": skill("good")})
    monkeypatch.setenv("JUDGE_KEY", KEY)
    code = main(["security", "--judge", "local:m", "--endpoint",
                 "local=openai-chat,http://127.0.0.1:9,key=JUDGE_KEY,cap=max_tokens",
                 "--trusted-root", unc, "--out", str(tmp_path / "run"), "--dry-run",
                 unc + "\\skills"])
    err = capsys.readouterr().err
    assert code == 0, err[-500:]
    assert "127.0.0.1: 1 calls planned" in err


@needs_shares
@needs_git
def test_eval_trigger_takes_the_top_of_a_share_as_the_trusted_root(share, tmp_path, capsys,
                                                                   monkeypatch):
    folder, unc = share
    write_tree(folder / "base" / "skills", BASE)
    write_tree(folder / "pr" / "skills", CAND)
    (folder / "requests.jsonl").write_text(rows(SHOULD + NONE), encoding="utf-8", newline="\n")
    world = World(Path(unc), Path(unc, "base", "skills"), Path(unc, "pr", "skills"),
                  Path(unc, "requests.jsonl"), tmp_path / "run",
                  _fake_hermes(tmp_path, monkeypatch, _scanner("'safe'")))
    monkeypatch.setenv("TRIGGER_KEY", KEY)
    code = main(world.argv("http://127.0.0.1:9", "--dry-run"))
    err = capsys.readouterr().err
    assert code == 0, err[-500:]
    assert "127.0.0.1: 12 calls planned" in err


@needs_shares
def test_the_hermes_index_walks_the_top_of_a_share(share):
    folder, unc = share
    write_tree(folder, {"good/SKILL.md": skill("good")})
    assert hermes_index.skill_files(Path(unc)) == ["good/SKILL.md"]


@needs_shares
@needs_git
def test_eval_trigger_with_its_arms_at_the_tops_of_two_shares(tmp_path, capsys, monkeypatch):
    # The trusted root \\localhost holds the top of each share, and the two do not overlap.
    base, cand = tmp_path / "base", tmp_path / "pr"
    write_tree(base, BASE)
    write_tree(cand, CAND)
    requests = tmp_path / "requests.jsonl"
    requests.write_text(rows(SHOULD + NONE), encoding="utf-8", newline="\n")
    hermes = _fake_hermes(tmp_path, monkeypatch, _scanner("'safe'"))
    monkeypatch.setenv("TRIGGER_KEY", KEY)
    with local_share(base, f"sc{uuid.uuid4().hex[:8]}") as base_unc, \
            local_share(cand, f"sc{uuid.uuid4().hex[:8]}") as cand_unc:
        world = World(Path("\\\\localhost"), Path(base_unc), Path(cand_unc), requests,
                      tmp_path / "run", hermes)
        code = main(world.argv("http://127.0.0.1:9", "--dry-run"))
    err = capsys.readouterr().err
    assert code == 0, err[-500:]
    assert "127.0.0.1: 12 calls planned" in err


@needs_shares
def test_a_copilot_cache_below_the_top_of_a_share_it_must_stay_out_of_is_refused(share,
                                                                                  monkeypatch):
    _, unc = share
    monkeypatch.setenv("XDG_CACHE_HOME", unc + "\\cache")
    with pytest.raises(copilot_cli.CopilotCliError, match="^the cache path is inside "):
        copilot_cli.cache_file([Path(unc)])


@needs_shares
def test_the_copilot_index_reads_the_top_of_a_share(share):
    folder, unc = share
    write_tree(folder / ".github" / "skills", {"good/SKILL.md": skill("good")})
    assert copilot_index.read_arm(Path(unc)).skills == (copilot_index.Loaded(
        ".github/skills/good/SKILL.md", ".github/skills", "good", "Use when testing. Short.", False),)


@needs_shares
def test_lint_checks_the_top_of_a_share(share, capsys):
    folder, unc = share
    write_tree(folder / ".github" / "skills", {"good/SKILL.md": skill("good")})
    code = main(["lint", "--hosts", "copilot", unc])
    out, err = capsys.readouterr()
    assert code == 0, (out + err)[-500:]
    assert "1 file checked (1 skill)" in out + err
