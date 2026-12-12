import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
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

# Names the OS cannot look up: one name over 255 characters, one over the 32,767 characters of
# a Windows path, and a path over that length in short names.
TOO_LONG = [pytest.param("b" * 300, id="long-name"),
            pytest.param("b" * 33000, id="very-long-name"),
            pytest.param("a/" * 17000 + "b", id="long-path")]


def link_chain(link: Path, target: str, length: int = 70, directory: bool = False) -> None:
    """`link` -> `link`.1 -> ... -> `target`, `length` links in all: by default more than the OS
    follows (40 on Linux, 32 on macOS, 63 on Windows), so opening it fails, though Python's
    realpath resolves it. Windows needs `directory` for links to a directory."""
    names = [link.name] + [f"{link.name}.{i}" for i in range(1, length)]
    for name, to in zip(names, names[1:] + [target]):
        os.symlink(to, link.with_name(name), target_is_directory=directory)


def v2(rule_id: str, path: str, host: str, shown: str, n: int = 1) -> str:
    """The v2 fingerprint, written out from its definition: what the finding shows, numbered."""
    text = "\0".join(("v2", rule_id, path, host, shown))
    return f"{hashlib.sha256(text.encode()).hexdigest()[:16]}-{n}"


def skill(name: str, *extra: str, body: str = "# Skill\n") -> str:
    """SKILL.md text with a name, a short description, `extra` frontmatter lines and `body`."""
    head = [f"name: {name}", "description: Use when testing. Short."] + list(extra)
    return "---\n" + "\n".join(head) + "\n---\n" + body


# On Windows Python refuses a path over this many characters, with ValueError, not OSError.
WINDOWS_PATH_MAX = 32767
needs_windows = pytest.mark.skipif(os.name != "nt",
                                   reason="only Windows limits a path's length in Python")


def long_folder(base: Path, length: int) -> Path:
    """A new folder below `base` whose path is `length` UTF-16 units long, as Windows and
    Python's limit count them, made through the \\\\?\\ prefix, which lifts Windows'
    260-character limit."""
    path = str(base)
    units = len(path.encode("utf-16-le")) // 2
    while length - units - 1 > 255:
        path += "\\" + "d" * 200
        units += 201
    path += "\\" + "e" * (length - units - 1)
    os.makedirs("\\\\?\\" + path)
    return Path(path)


@contextmanager
def local_share(folder: Path, name: str) -> Iterator[str]:
    """\\\\localhost\\<name>, a read-only share of `folder`, removed on exit. Skips the test
    where the folder cannot be shared: Windows lets only an administrator share one."""
    made = subprocess.run(["powershell", "-NoProfile", "-Command",
                           f"New-SmbShare -Name {name} -Path '{folder}'"],
                          capture_output=True, text=True)
    if made.returncode != 0:
        pytest.skip(f"cannot share a folder: {made.stderr.strip()[-200:]}")
    try:
        yield f"\\\\localhost\\{name}"
    finally:
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Remove-SmbShare -Name {name} -Force -ErrorAction Stop"],
                       capture_output=True, check=True)


def userns() -> bool:
    """Whether the namespaces the run-time capture runs the CLI in can be made here, with the
    same `unshare` arguments, and the capture's other tools are on PATH."""
    from skillchecker.llm.copilot_cli import UNSHARE
    if not (sys.platform.startswith("linux")
            and all(shutil.which(tool) for tool in ("unshare", "ip", "git"))):
        return False
    try:
        return subprocess.run(["unshare", *UNSHARE, "true"], capture_output=True,
                              timeout=30).returncode == 0
    except subprocess.TimeoutExpired:
        return False


# CI's copilot-capture job makes the namespaces possible and tells the tests so: there a
# blocked namespace fails them instead of skipping them.
REQUIRE_USERNS = "SKILLCHECKER_REQUIRE_USERNS"
needs_userns = pytest.mark.skipif(not userns() and os.environ.get(REQUIRE_USERNS) != "1",
                                  reason="needs unprivileged namespaces (`unshare`), `ip` and "
                                         "`git` (Linux)")
