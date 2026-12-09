import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

# The Windows error for a link created without the symlink privilege or developer mode.
ERROR_PRIVILEGE_NOT_HELD = 1314


def can_create_links() -> bool:
    """Whether a file link and a directory link can be created, as the tests create them. Only
    the privilege error means they cannot; any other error is raised."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "file").touch()
        (base / "dir").mkdir()
        try:
            os.symlink(base / "file", base / "file-link")
            # Windows needs target_is_directory for a link to a directory.
            os.symlink(base / "dir", base / "dir-link", target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) == ERROR_PRIVILEGE_NOT_HELD:
                return False
            raise
    return True


# Probed on Windows only, where creating a link needs a privilege; elsewhere a link can be made.
needs_symlinks = pytest.mark.skipif(os.name == "nt" and not can_create_links(),
                                    reason="creating a symlink needs the symlink privilege or "
                                           "developer mode")
needs_fifo = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Windows has no FIFOs")
needs_openssl = pytest.mark.skipif(shutil.which("openssl") is None,
                                   reason="making test certificates needs the openssl command")


def link_chain(link: Path, target: str, length: int = 70) -> None:
    """`link` -> `link`.1 -> ... -> `target`, `length` links in all: more than the OS follows
    (40 on Linux, 32 on macOS, 63 on Windows), so opening it fails, though Python's realpath
    resolves it."""
    names = [link.name] + [f"{link.name}.{i}" for i in range(1, length)]
    for name, to in zip(names, names[1:] + [target]):
        os.symlink(to, link.with_name(name))


def skill(name: str, *extra: str, body: str = "# Skill\n") -> str:
    """SKILL.md text with a name, a short description, `extra` frontmatter lines and `body`."""
    head = [f"name: {name}", "description: Use when testing. Short."] + list(extra)
    return "---\n" + "\n".join(head) + "\n---\n" + body


def userns() -> bool:
    """Whether a network namespace with only loopback can be made here (`unshare -rn`)."""
    if not (sys.platform.startswith("linux") and shutil.which("unshare") and shutil.which("ip")):
        return False
    return subprocess.run(["unshare", "-rn", "true"], capture_output=True).returncode == 0


# CI's copilot-capture job makes the namespace possible and tells the tests so: there a blocked
# namespace fails them.
REQUIRE_USERNS = "SKILLCHECKER_REQUIRE_USERNS"
needs_userns = pytest.mark.skipif(not userns() and os.environ.get(REQUIRE_USERNS) != "1",
                                  reason="needs `unshare -rn` and `ip` (Linux)")
