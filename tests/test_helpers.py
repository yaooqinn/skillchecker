"""The test helpers: a test that needs a symlink is skipped only where none can be created."""
from helpers import needs_symlinks


def test_symlink_tests_skip_only_where_links_cannot_be_created(tmp_path):
    (tmp_path / "file").touch()
    try:
        (tmp_path / "link").symlink_to(tmp_path / "file")
    except OSError:  # Windows without the symlink privilege or developer mode
        assert needs_symlinks.args == (True,)
    else:
        assert needs_symlinks.args == (False,)
