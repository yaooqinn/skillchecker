"""The test helpers: a test that needs a symlink is skipped only where none can be created."""
import errno
import os

import pytest

from helpers import ERROR_PRIVILEGE_NOT_HELD, can_create_links, needs_symlinks


def test_symlink_tests_skip_only_where_links_cannot_be_created(tmp_path):
    (tmp_path / "file").touch()
    try:
        (tmp_path / "link").symlink_to(tmp_path / "file")
    except OSError:  # Windows without the symlink privilege or developer mode
        assert needs_symlinks.args == (True,)
    else:
        assert needs_symlinks.args == (False,)


def _refuse(error: OSError):
    def symlink(*args, **kwargs):
        raise error
    return symlink


def test_the_privilege_error_means_links_cannot_be_created(monkeypatch):
    error = OSError(errno.EPERM, "A required privilege is not held by the client")
    error.winerror = ERROR_PRIVILEGE_NOT_HELD  # set on every OS: only Windows sets it itself
    monkeypatch.setattr(os, "symlink", _refuse(error))
    assert can_create_links() is False


def test_another_error_creating_a_link_is_raised_not_skipped(monkeypatch):
    error = OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(os, "symlink", _refuse(error))
    with pytest.raises(OSError) as raised:
        can_create_links()
    assert raised.value is error
