"""needs_symlinks and the probe behind it: which machines skip the tests that make links."""
import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest

from helpers import ERROR_PRIVILEGE_NOT_HELD, can_create_links, needs_symlinks


def test_symlink_tests_skip_only_where_links_cannot_be_created(tmp_path):
    (tmp_path / "file").touch()
    (tmp_path / "dir").mkdir()
    try:
        (tmp_path / "file-link").symlink_to(tmp_path / "file")
        (tmp_path / "dir-link").symlink_to(tmp_path / "dir", target_is_directory=True)
    except OSError:  # Windows without the symlink privilege or developer mode
        assert needs_symlinks.args == (True,)
    else:
        assert needs_symlinks.args == (False,)


def _refuse(error: OSError, *, directories_only: bool = False):
    real = os.symlink

    def symlink(src, dst, target_is_directory=False, **kwargs):
        if target_is_directory or not directories_only:
            raise error
        return real(src, dst, target_is_directory, **kwargs)
    return symlink


def _privilege_error() -> OSError:
    error = OSError(errno.EPERM, "A required privilege is not held by the client")
    error.winerror = ERROR_PRIVILEGE_NOT_HELD  # set on every OS: only Windows sets it itself
    return error


@pytest.mark.parametrize("directories_only", [False, True])
def test_the_privilege_error_means_links_cannot_be_created(monkeypatch, directories_only):
    monkeypatch.setattr(os, "symlink",
                        _refuse(_privilege_error(), directories_only=directories_only))
    assert can_create_links() is False


@pytest.mark.parametrize("directories_only", [False, True])
def test_another_error_creating_a_link_is_raised_not_skipped(monkeypatch, directories_only):
    error = OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(os, "symlink", _refuse(error, directories_only=directories_only))
    with pytest.raises(OSError) as raised:
        can_create_links()
    assert raised.value is error


@pytest.mark.skipif(os.name == "nt", reason="the probe runs only on Windows")
def test_modules_import_where_the_temp_directory_cannot_hold_links():
    # The probe looks for the Windows privilege only: elsewhere a temp directory that cannot
    # hold links must not stop the modules that make no link from being collected.
    code = ("import errno, os\n"
            "def symlink(*args, **kwargs):\n"
            "    raise OSError(errno.EOPNOTSUPP, 'Operation not supported')\n"
            "os.symlink = symlink\n"
            "import helpers\n")
    done = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parent,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
