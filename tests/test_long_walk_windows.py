"""Windows: a walk below PATH or an arm root that reaches, through a share, a folder or a file
whose path is longer than Python takes (32,767 characters) stops with exit 2 and the reason,
as for any folder it cannot list or file it cannot read, instead of ending with a traceback.

On the drive the tree's paths fit: Windows creates no file whose path is longer. Through
\\\\localhost\\<share>, whose name is longer than the folder's on the drive, the same folders have
longer paths, and the walk builds them.

The Hermes snapshot copies a skills directory into a temporary folder, whose path can be longer
than the directory's: a folder or link of the copy too long for Windows stops the snapshot the
same way."""
import os
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from helpers import WINDOWS_PATH_MAX, local_share, long_folder, needs_symlinks, needs_windows, skill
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
    `length` characters long. That folder holds a SKILL.md and the file `name`, whose path
    through the share is over Python's limit. The share is read-only. Skips the test where the
    folder cannot be shared: Windows lets only an administrator share one."""
    top = Path(f"C:\\sc{uuid.uuid4().hex[:8]}")
    top.mkdir()
    try:
        deep = long_folder(top / below / "d", length - SHARE_LONGER)
        for file in {"SKILL.md", name}:
            with open("\\\\?\\" + str(deep / file), "w", encoding="utf-8") as f:
                f.write(skill("e"))
        with local_share(top, top.name.ljust(SHARE_NAME, "s")) as unc:
            deep_unc = unc + str(deep)[len(str(top)):]
            assert len(deep_unc) == length
            assert len(os.path.join(deep_unc, name)) > WINDOWS_PATH_MAX
            yield unc, deep_unc
    finally:
        shutil.rmtree("\\\\?\\" + str(top))


def _judge(unc: str, out: Path) -> int:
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
def test_the_hermes_index_stops_at_a_folder_too_long_to_list_through_a_share():
    with long_share("skills", WINDOWS_PATH_MAX + 19) as (unc, _):
        with pytest.raises(HermesIndexError, match=rf"^cannot list \(lstat: {TOO_LONG}\): d/"):
            hermes_index.skill_files(Path(unc + "\\skills"))


@needs_windows
def test_the_hermes_snapshot_stops_at_a_file_too_long_to_look_up_through_a_share():
    # A skill's other files are looked up too: one with a long name, in a folder the walk lists.
    with long_share("skills", WINDOWS_PATH_MAX - 180, "f" * 200) as (unc, _):
        with pytest.raises(HermesIndexError, match=rf"^cannot look up \(lstat: {TOO_LONG}\): d/"):
            with hermes_index.snapshot(Path(unc + "\\skills")):
                pass


@needs_windows
def test_the_copilot_index_stops_at_a_folder_too_long_to_list_through_a_share():
    with long_share("arm\\.github\\skills", WINDOWS_PATH_MAX + 19) as (unc, deep):
        with pytest.raises(copilot_index.CopilotIndexError) as refused:
            copilot_index.read_arm(Path(unc + "\\arm"))
    # The folder too long, not one above it.
    assert refused.value.path == Path(deep[len(unc + "\\arm\\"):]).as_posix(), refused.value
    assert (refused.value.reason.value, refused.value.detail) == (
        "a path that cannot be looked up", f"stat: {TOO_LONG}"), refused.value


JUNCTION = "j" * 200


def junction_tree(base: Path) -> None:
    """Below `base`: t\\, a chain of folders whose deepest path is 32,467 characters long, and a
    junction to t\\ with a 200-character name. Windows refuses a path that goes through the
    junction once the part below it is some 8,400 characters long, short of Python's limit."""
    import _winapi
    long_folder(base / "t", 32_467)
    _winapi.CreateJunction(str(base / "t"), str(base / JUNCTION))


@needs_windows
def test_the_hermes_index_stops_with_the_reason_at_a_path_windows_refuses_through_a_junction(
        tmp_path):
    junction_tree(tmp_path)
    with pytest.raises(HermesIndexError, match=rf"^cannot list \(.+\): {JUNCTION}/d"):
        hermes_index.skill_files(tmp_path)


@needs_windows
def test_the_copilot_index_stops_with_the_reason_at_a_path_windows_refuses_through_a_junction(
        tmp_path):
    junction_tree(tmp_path / ".github" / "skills")
    with pytest.raises(copilot_index.CopilotIndexError) as refused:
        copilot_index.read_arm(tmp_path)
    assert refused.value.path.startswith(f".github/skills/{JUNCTION}/d"), refused.value
    assert refused.value.reason.value == "a path that cannot be looked up", refused.value


@contextmanager
def drive_top() -> Iterator[Path]:
    """A new folder at the top of the drive. The Hermes snapshot copies it into a temporary
    folder, so each path of the copy is longer than its source's by the difference of the two."""
    top = Path(f"C:\\sc{uuid.uuid4().hex[:8]}")
    top.mkdir()
    try:
        yield top
    finally:
        shutil.rmtree("\\\\?\\" + str(top))


# How much longer a path of the snapshot's copy is than its source below drive_top(): the copy
# is <temporary folder>\skillchecker-skills-<8 characters>\<the folder's name>.
COPY_LONGER = len(os.path.join(tempfile.gettempdir(), "skillchecker-skills-12345678")) - len("C:")


@needs_windows
def test_the_hermes_snapshot_stops_at_a_folder_too_long_to_copy():
    # Windows refuses to make a folder 5 characters short of the limit; the copy of one 40
    # short is still over it.
    if COPY_LONGER <= 40:
        pytest.skip(f"the temporary folder is too short: {tempfile.gettempdir()}")
    with drive_top() as top:
        long_folder(top / "d", WINDOWS_PATH_MAX - 40)
        with pytest.raises(HermesIndexError, match=rf"^cannot copy \(mkdir: {TOO_LONG}\): d/"):
            with hermes_index.snapshot(top):
                pass


@needs_windows
@needs_symlinks
def test_the_hermes_snapshot_stops_at_a_link_too_long_to_copy():
    # The skill's folder fits in the copy, and a link in it with a long name does not.
    if COPY_LONGER <= 5:
        pytest.skip(f"the temporary folder is too short: {tempfile.gettempdir()}")
    with drive_top() as top:
        deep = long_folder(top / "d", WINDOWS_PATH_MAX - 256 - COPY_LONGER + 5)
        with open("\\\\?\\" + str(deep / "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(skill("e"))
        os.symlink("SKILL.md", "\\\\?\\" + str(deep / ("l" * 255)))
        with pytest.raises(HermesIndexError,
                           match=r"^cannot copy \(symlink: dst too long for Windows\): d/"):
            with hermes_index.snapshot(top):
                pass
