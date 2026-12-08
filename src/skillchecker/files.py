"""Find the files under a lint root and read them without leaving it."""
import os
import stat
from collections.abc import Callable
from pathlib import Path

SKIP_DIRS = frozenset({".git"})
MAX_BYTES = 1 << 20  # larger files are not read; skill text files are far smaller


def inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def is_link(st: os.stat_result) -> bool:
    """A symlink, or on Windows any reparse point, such as a junction, by its lstat."""
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _redirects(st: os.stat_result) -> bool:
    """A symlink, or on Windows a junction, by its lstat: a name the OS resolves to another path."""
    return stat.S_ISLNK(st.st_mode) or (
        os.name == "nt" and st.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT)


MAX_LINKS = 40  # links one lookup follows, as on Linux; more fail with ELOOP


def exists_inside(path: str, root: str) -> bool | None:
    """Whether `path`, normalized and inside the real path `root`, exists as the OS resolves it,
    or None when resolving it leaves `root`. Each name is looked up with lstat and a link's
    target is read, not followed, so nothing outside `root` is looked up."""
    names = path[len(root):].split(os.sep)[::-1]
    here, links = root, 0
    while names:
        name = names.pop()
        if name in ("", os.curdir):
            continue
        if name == os.pardir:
            here = os.path.dirname(here)
            if not inside(here, root):
                return None
            continue
        here = os.path.join(here, name)
        try:
            if not _redirects(os.lstat(here)):
                continue
            target = os.readlink(here)
        except (OSError, ValueError):  # ValueError: a NUL in the name
            return False
        links += 1
        if links > MAX_LINKS:
            return False
        if target.startswith("\\\\?\\") and target[5:6] == ":":
            target = target[4:]  # a junction's target on Windows: \\?\C:\...
        target = target.replace(os.altsep or os.sep, os.sep)
        if target.startswith(os.sep) or os.path.splitdrive(target)[0]:  # rooted
            target = os.path.normpath(target)
            if not inside(target, root):
                return None
            here, target = root, target[len(root):]
        else:
            here = os.path.dirname(here)
        names.extend(target.split(os.sep)[::-1])
    return True


def discover(root: Path, kind_of: Callable[[str], str | None]
             ) -> tuple[list[tuple[str, str, Path]], list[tuple[str, str]]]:
    """([(relative POSIX path, kind, path to open)], [(relative path, why it was not walked)]).
    Directory links that stay inside the root are followed, as hosts follow them; one that
    leads back up the tree is skipped, and one that leads outside the root is reported."""
    real_root = os.path.realpath(root)
    files: list[tuple[str, str, Path]] = []
    problems: list[tuple[str, str]] = []

    def walk(directory: Path, prefix: str, chain: frozenset[str]) -> None:
        try:
            with os.scandir(directory) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            problems.append((prefix.rstrip("/") or ".", f"directory not readable ({exc.strerror})"))
            return
        for entry in entries:
            rel = prefix + entry.name
            try:
                is_dir = entry.is_dir()  # follows a link
            except OSError:
                is_dir = False
            if not is_dir:
                kind = kind_of(rel)
                if kind is not None:
                    files.append((rel, kind, Path(entry.path)))
                continue
            if entry.name in SKIP_DIRS:
                continue
            real = os.path.realpath(entry.path)
            if not inside(real, real_root):
                problems.append((rel, "symlink to a directory outside the lint root"))
            elif real not in chain:  # a link back up the tree would loop
                walk(Path(entry.path), rel + "/", chain | {real})

    walk(Path(root), "", frozenset({real_root}))
    return files, problems


def file_state(path: Path, root: Path) -> bool | str:
    """Whether `path` is a regular file, as a host that follows links sees it: False when it
    does not exist (a dangling link included) or is not a file, or why it cannot be told inside
    `root`. The file is not opened."""
    try:
        # The OS's own lookup: Python's realpath follows more links than the kernel does.
        mode = os.stat(path).st_mode
    except FileNotFoundError:
        return False
    except OSError as exc:
        return f"not resolvable ({exc.strerror})"
    if not stat.S_ISREG(mode):
        return False
    if not inside(os.path.realpath(path), os.path.realpath(root)):
        return "symlink to a path outside the lint root"
    return True


def read(path: Path, root: Path) -> bytes | str:
    """The bytes of a regular file inside `root`, or why it was not read."""
    try:
        real = os.path.realpath(path, strict=True)
    except OSError:
        return "broken symlink" if os.path.islink(path) else "file not found"
    if not inside(real, os.path.realpath(root)):
        return "symlink to a file outside the lint root"
    try:
        if not stat.S_ISREG(os.stat(real).st_mode):
            return "not a regular file"  # a FIFO or a device may never reach end of file
        # Non-blocking, so a file swapped for a FIFO after the check cannot hang the open.
        fd = os.open(real, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return "not a regular file"
            data = handle.read(MAX_BYTES + 1)
    except OSError as exc:
        return f"not readable ({exc.strerror})"
    return "over 1 MiB" if len(data) > MAX_BYTES else data
