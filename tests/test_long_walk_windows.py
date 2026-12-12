"""Windows: a walk below PATH or an arm root that reaches, through a share, a folder whose path
is longer than Python takes (32,767 characters) stops with exit 2 and the folder it could not
list, as for any folder it cannot list, instead of ending with a traceback.

On the drive the tree's paths fit: Windows creates no file whose path is longer. Through
\\\\localhost\\<share>, whose name is longer than the folder's on the drive, the same folders have
longer paths, and the walk builds them."""
import re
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


@contextmanager
def long_share(below: str, length: int = WINDOWS_PATH_MAX - 60) -> Iterator[str]:
    """\\\\localhost\\<share>, a share of a new folder at the top of the drive. Its folder `below`
    holds d\\, and in the deepest folder of d\\, whose path on the drive is `length` characters
    long, a SKILL.md. Through the share the SKILL.md's path is over Python's limit; by default
    its folder's is too. Skips the test where the folder cannot be shared: Windows lets only an
    administrator share one."""
    top = Path(f"C:\\sc{uuid.uuid4().hex[:8]}")
    top.mkdir()
    share = top.name.ljust(SHARE_NAME, "s")
    try:
        deep = long_folder(top / below / "d", length)
        with open("\\\\?\\" + str(deep / "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(skill("e"))
        made = subprocess.run(["powershell", "-NoProfile", "-Command",
                               f"New-SmbShare -Name {share} -Path '{top}'"],
                              capture_output=True, text=True)
        if made.returncode != 0:
            pytest.skip(f"cannot share a folder: {made.stderr.strip()[-200:]}")
        unc = f"\\\\localhost\\{share}"
        assert len(unc + str(deep / "SKILL.md")[len(str(top)):]) > WINDOWS_PATH_MAX
        try:
            yield unc
        finally:
            subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"Remove-SmbShare -Name {share} -Force"], capture_output=True)
    finally:
        shutil.rmtree("\\\\?\\" + str(top), ignore_errors=True)


@needs_windows
@pytest.mark.parametrize("length, why", [
    # The deepest folder's path through the share is over the limit.
    (WINDOWS_PATH_MAX - 60, "cannot list skills/d/"),
    # The folder's is not, by 4 characters, and the SKILL.md's in it is. Windows may still
    # refuse to list a folder that close to the limit, which is no traceback either.
    (WINDOWS_PATH_MAX - 83, "/SKILL.md: cannot be read: |cannot list skills/d/")])
def test_security_judge_stops_at_a_path_too_long_through_a_share(tmp_path, capsys, monkeypatch,
                                                                 length, why):
    monkeypatch.delenv("JUDGE_KEY", raising=False)
    # The trusted root is a folder of the share, not its top (#265).
    with long_share("ws\\skills", length) as unc:
        code = main(["security", "--judge", "local:m", "--endpoint",
                     "local=openai-chat,http://127.0.0.1:9,key=JUDGE_KEY,cap=max_tokens",
                     "--trusted-root", unc + "\\ws", "--out", str(tmp_path / "run"),
                     unc + "\\ws\\skills"])
    err = capsys.readouterr().err
    assert code == 2, err[-500:]
    assert re.search(why, err), err[-500:]
    assert not (tmp_path / "run").exists()


@needs_windows
def test_the_hermes_index_stops_at_a_folder_too_long_to_list_through_a_share():
    with long_share("skills") as unc:
        with pytest.raises(HermesIndexError, match="cannot list "):
            hermes_index.skill_files(Path(unc + "\\skills"))


@needs_windows
def test_the_copilot_index_stops_at_a_folder_too_long_to_list_through_a_share():
    with long_share("arm\\.github\\skills") as unc:
        with pytest.raises(copilot_index.CopilotIndexError):
            copilot_index.read_arm(Path(unc + "\\arm"))
