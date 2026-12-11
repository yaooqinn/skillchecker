import hashlib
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
    """A new folder below `base` whose path is `length` characters long, made through the
    \\\\?\\ prefix, which lifts Windows' 260-character limit."""
    path = str(base)
    while length - len(path) - 1 > 255:
        path += "\\" + "d" * 200
    path += "\\" + "e" * (length - len(path) - 1)
    os.makedirs("\\\\?\\" + path)
    return Path(path)


def short_spelling(path: Path) -> str:
    """`path` in its 8.3 names, with the \\\\?\\ prefix: a file can be made through it whose
    path in long names is longer than WINDOWS_PATH_MAX. Skips the test where the volume makes
    no 8.3 names."""
    import ctypes
    buf = ctypes.create_unicode_buffer(WINDOWS_PATH_MAX + 1)
    if not ctypes.windll.kernel32.GetShortPathNameW("\\\\?\\" + str(path), buf, len(buf)):
        raise ctypes.WinError()
    if len(buf.value) > len(str(path)) // 2:
        pytest.skip("the volume makes no 8.3 names")
    return buf.value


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
