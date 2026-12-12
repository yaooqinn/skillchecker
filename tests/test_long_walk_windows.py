"""Windows: a walk below PATH or an arm root that reaches, through a share, a folder or a file
whose path is longer than Python takes (32,767 characters) stops with exit 2 and the reason,
as for any folder it cannot list or file it cannot read, instead of ending with a traceback.

On the drive the tree's paths fit: Windows creates no file whose path is longer. Through
\\\\localhost\\<share>, whose name is longer than the folder's on the drive, the same folders have
longer paths, and the walk builds them."""
import os
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from helpers import WINDOWS_PATH_MAX, long_folder, needs_windows, skill
from skillchecker.cli import main
from skillchecker.llm import copilot_index, hermes_index
from skillchecker.llm.hermes_source import HermesIndexError

# A share's name has at most 80 characters.
SHARE_NAME = 80
# How much longer a path is through the share than on the drive: \\localhost\ and the share's
# name, for C:\ and the shared folder's name.
SHARE_LONGER = len("\\\\localhost\\") + SHARE_NAME - len("C:\\sc12345678")
TOO_LONG = "path too long for Windows"


@contextmanager
def long_share(below: str, length: int, name: str = "SKILL.md") -> Iterator[tuple[str, str]]:
    """\\\\localhost\\<share>, a share of a new folder at the top of the drive, and the path
    through the share of the deepest folder of d\\ in the share's folder `below`, which is
    `length` characters long. That folder holds the file `name`, whose path through the share
    is over Python's limit. Skips the test where the folder cannot be shared: Windows lets
    only an administrator share one."""
    top = Path(f"C:\\sc{uuid.uuid4().hex[:8]}")
    top.mkdir()
    share = top.name.ljust(SHARE_NAME, "s")
    unc = f"\\\\localhost\\{share}"
    try:
        deep = long_folder(top / below / "d", length - SHARE_LONGER)
        with open("\\\\?\\" + str(deep / name), "w", encoding="utf-8") as f:
            f.write(skill("e"))
        made = subprocess.run(["powershell", "-NoProfile", "-Command",
                               f"New-SmbShare -Name {share} -Path '{top}'"],
                              capture_output=True, text=True)
        if made.returncode != 0:
            pytest.skip(f"cannot share a folder: {made.stderr.strip()[-200:]}")
        try:
            deep_unc = unc + str(deep)[len(str(top)):]
            assert len(deep_unc) == length
            assert len(os.path.join(deep_unc, name)) > WINDOWS_PATH_MAX
            yield unc, deep_unc
        finally:
            subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"Remove-SmbShare -Name {share} -Force"], capture_output=True)
    finally:
        shutil.rmtree("\\\\?\\" + str(top), ignore_errors=True)


def _judge(unc: str, out: Path) -> int:
    # The trusted root is a folder of the share, not its top (#265).
    return main(["security", "--judge", "local:m", "--endpoint",
                 "local=openai-chat,http://127.0.0.1:9,key=JUDGE_KEY,cap=max_tokens",
                 "--trusted-root", unc + "\\ws", "--out", str(out), unc + "\\ws\\skills"])


@needs_windows
def test_security_judge_stops_at_a_folder_too_long_to_list_through_a_share(tmp_path, capsys,
                                                                           monkeypatch):
    monkeypatch.delenv("JUDGE_KEY", raising=False)
    with long_share("ws\\skills", WINDOWS_PATH_MAX + 19) as (unc, _):
        code = _judge(unc, tmp_path / "run")
    err = capsys.readouterr().err
    assert code == 2, err[-500:]
    # The reason comes before the folder's path, which the message is cut short of.
    assert f"cannot list (scandir: {TOO_LONG}): skills/d/" in err, err[-500:]
    assert not (tmp_path / "run").exists()


@needs_windows
def test_security_judge_stops_at_a_skill_md_too_long_to_read_through_a_share(tmp_path, capsys,
                                                                            monkeypatch):
    monkeypatch.delenv("JUDGE_KEY", raising=False)
    # The folder's path through the share fits; the SKILL.md's in it is one character over.
    with long_share("ws\\skills", WINDOWS_PATH_MAX - len("\\SKILL.md") + 1) as (unc, deep):
        try:
            os.scandir(deep).close()
        except OSError as exc:
            pytest.skip(f"Windows lists no folder this close to the limit: {exc}")
        code = _judge(unc, tmp_path / "run")
    err = capsys.readouterr().err
    assert code == 2, err[-500:]
    assert f"cannot read (open: {TOO_LONG}): skills/d/" in err, err[-500:]
    assert not (tmp_path / "run").exists()


@needs_windows
def test_the_hermes_index_stops_at_a_folder_too_long_to_list_through_a_share():
    with long_share("skills", WINDOWS_PATH_MAX + 19) as (unc, _):
        with pytest.raises(HermesIndexError, match=rf"^cannot list \(lstat: {TOO_LONG}\): d/"):
            hermes_index.skill_files(Path(unc + "\\skills"))


@needs_windows
def test_the_hermes_snapshot_stops_at_a_file_too_long_to_read_through_a_share():
    # A skill's other files are copied too: one with a long name, in a folder the walk lists.
    with long_share("skills\\s", WINDOWS_PATH_MAX - 180, "f" * 200) as (unc, _):
        Path(unc, "skills", "s", "SKILL.md").write_text(skill("s"), encoding="utf-8")
        with pytest.raises(HermesIndexError, match=rf"^cannot read \(open: {TOO_LONG}\): s/d/"):
            with hermes_index.snapshot(Path(unc + "\\skills")):
                pass


@needs_windows
def test_the_copilot_index_stops_at_a_folder_too_long_to_list_through_a_share():
    with long_share("arm\\.github\\skills", WINDOWS_PATH_MAX + 19) as (unc, _):
        with pytest.raises(copilot_index.CopilotIndexError) as refused:
            copilot_index.read_arm(Path(unc + "\\arm"))
    assert refused.value.path.startswith(".github/skills/d/"), refused.value
