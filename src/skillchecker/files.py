"""Find the files under a lint root and read them without leaving it."""
import errno
import os
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

SKIP_DIRS = frozenset({".git"})
MAX_BYTES = 1 << 20  # larger files are not read; skill text files are far smaller


def inside(path: str, root: str) -> bool:
    """Whether `path` is `root` or below it, both real paths. Compared as the OS spells them,
    not case-folded: a case-sensitive folder on Windows can hold `ARM` beside `arm`. And by
    prefix, not by os.path.commonpath, which takes the top of a Windows share, \\\\host\\share
    with no separator after it, for a relative path."""
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def is_link(st: os.stat_result) -> bool:
    """A symlink, or on Windows any reparse point, such as a junction, by its lstat."""
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _redirects(st: os.stat_result) -> bool:
    """A symlink, or on Windows a junction, by its lstat: a name the OS resolves to another path."""
    return stat.S_ISLNK(st.st_mode) or (
        os.name == "nt" and st.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT)


NAME_SURROGATE = 0x20000000  # the bit of a Windows reparse tag that stands for another name


def _other_surrogate(st: os.stat_result) -> bool:
    """On Windows, a reparse point other than a symlink or a junction that stands for another
    named entity, such as a WSL symlink, by its lstat: the OS may follow it, and where it leads
    is not read."""
    return (os.name == "nt" and not _redirects(st)
            and bool(getattr(st, "st_reparse_tag", 0) & NAME_SURROGATE))


MAX_LINKS = 40  # links one read follows, as Linux does; macOS follows fewer, Windows more
# Why a lookup past MAX_LINKS fails, as Linux and macOS say it: on Windows os.strerror has no
# text for ELOOP ("Unknown error").
TOO_MANY_LINKS = "Too many levels of symbolic links"


def _entry(name: str) -> bool:
    """Whether the OS reads `name`, joined to a folder, as one entry of that folder. On Windows
    a trailing dot or space is dropped, so 'x.' and '.. ' do not name themselves."""
    return (name not in ("", os.curdir, os.pardir) and "\0" not in name and os.sep not in name
            and (os.altsep is None or os.altsep not in name) and not os.path.splitdrive(name)[0]
            and not (os.name == "nt" and name[-1] in ". "))


def plain(path: str) -> str:
    """`path` without the prefix of a Windows extended-length or substitute name: \\\\?\\C:\\x
    is C:\\x and \\\\?\\UNC\\host\\share\\x, 'UNC' in any case, is \\\\host\\share\\x. Elsewhere
    `path` itself."""
    if os.name == "nt":
        if path[:8].upper() == "\\\\?\\UNC\\":
            return "\\" + path[7:]
        if path.startswith("\\\\?\\") and path[5:6] == ":":
            return path[4:]
    return path


def _after_root(drive: str, names: list[str], root: str) -> list[str] | None:
    """The names after `root` in the absolute path `drive` + `names`, or None when the path does
    not start with the root's own names. The drive compares without case on Windows; the names
    compare exactly, as a case-sensitive folder reads them, so another spelling of the root is
    outside."""
    root_drive, rest = os.path.splitdrive(plain(root))
    if os.path.normcase(drive) != os.path.normcase(root_drive):
        return None
    i = 0
    for want in filter(None, rest.split(os.sep)):
        while i < len(names) and names[i] in ("", os.curdir):
            i += 1
        if i == len(names) or names[i] != want:
            return None
        i += 1
    return names[i:]


def _names(path: Path, root: Path, real_root: str) -> list[str] | None:
    """The names of `path` after the root, or None when it does not start with it: after `root`
    when `path` is spelled from it, else after `real_root`, the root's real path. POSIX reads
    '..' after it follows a link, so 'link/..' is the parent of the link's target, and the names
    keep it; Windows folds '..' by name first, and so does os.path.abspath there."""
    if os.name == "nt":
        path, root = Path(os.path.abspath(path)), Path(os.path.abspath(root))
    else:  # a Path keeps '..'
        path, root = (p if p.is_absolute() else Path.cwd() / p for p in (Path(path), Path(root)))
    parts, top = PurePath(path).parts, PurePath(root).parts
    if os.path.normcase(parts[0]) == os.path.normcase(top[0]) and parts[1:len(top)] == top[1:]:
        return list(parts[len(top):])
    return _after_root(os.path.splitdrive(plain(str(path)))[0], list(parts[1:]), real_root)


def _target(target: str) -> tuple[str, list[str]]:
    """The drive and names of a link's `target`, as os.readlink returns it, read as the OS reads
    it. On Windows readlink gives a substitute name (see plain); there the OS folds '.' and
    '..' in a target by name before it follows the link, and only '\\\\' separates the names
    of a relative target: a '/' in one names no file, so it raises FileNotFoundError."""
    drive, rest = os.path.splitdrive(plain(target))
    if os.name == "nt" and os.altsep in rest and rest[:1] not in (os.sep, os.altsep) and not drive:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), target)
    parts = rest.replace(os.altsep or os.sep, os.sep).split(os.sep)
    if os.name == "nt":
        absolute, folded = not parts[0], []
        for part in parts:
            if part == os.pardir and folded and folded[-1] != os.pardir:
                folded.pop()
            elif part == os.pardir and absolute:
                continue  # the top folder's parent is itself
            elif part not in ("", os.curdir):
                folded.append(part)
        if not (absolute or folded):
            folded.append(os.curdir)  # the link's own folder
        if len(parts) > 1 and not parts[-1]:
            folded.append("")  # a trailing separator: the target must be a folder
        parts = [""] * absolute + folded
    return drive, parts


# The folders inside each real root that _resolve_inside has found in this lint run with no
# link on the way, as a tree of their names: {real root: {name: {name: ...}}}.
_FOLDERS: ContextVar[dict[str, dict] | None] = ContextVar("folders", default=None)


@contextmanager
def same_tree() -> Iterator[None]:
    """While it runs, _resolve_inside remembers the folders it finds with no link on the way,
    so the folders above many files are each looked up once. The tree must not change
    meanwhile, as each lookup assumes anyway."""
    token = _FOLDERS.set({})
    try:
        yield
    finally:
        _FOLDERS.reset(token)


def _resolve_inside(root: str, names: list[str]) -> list[str] | None:
    """The names below `root`, a real path, of the path `names` from it as the OS resolves it,
    or None when resolving it leaves `root` or meets a name that is not one entry of a folder.
    Each name is looked up with lstat in the folder resolved so far, '..' goes to that folder's
    parent, and a link's target is read and resolved in its place, so nothing outside `root`
    is looked up: a '..' above the root leaves it, even when the path comes back into it. A name
    that cannot be looked up raises the OSError of the lookup, or its ValueError for a name
    longer than Windows allows; a name after a file raises ENOTDIR, and one more link than
    MAX_LINKS ELOOP. The file system must not change while it runs, nor, in same_tree, while
    that runs: there a folder it found with no link on the way is not looked up again."""
    folders = _FOLDERS.get()
    pending, below = names[::-1], []  # names left, last first; the folders resolved so far
    # While no link is on the way, the remembered folders of `root` and of each name of below.
    nodes = None if folders is None else [folders.setdefault(root, {})]
    is_dir, links = True, 0
    while pending:
        name = pending.pop()
        if not is_dir:
            raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR),
                                     os.path.join(root, *below))
        if name in ("", os.curdir):
            continue
        if name == os.pardir:
            if not below:
                return None
            below.pop()
            if nodes is not None:
                nodes.pop()
            continue
        if nodes is not None and name in nodes[-1]:
            below.append(name)
            nodes.append(nodes[-1][name])
            continue
        if not _entry(name):
            return None
        path = os.path.join(root, *below, name)
        st = os.lstat(path)
        if _other_surrogate(st):
            return None
        if not _redirects(st):
            below.append(name)
            is_dir = stat.S_ISDIR(st.st_mode)
            if nodes is not None and is_dir:  # no link on the way yet: remember a folder
                nodes.append(nodes[-1].setdefault(name, {}))
            elif nodes is not None:  # a file: nothing below it to remember
                nodes = None
            continue
        nodes = None
        links += 1
        if links > MAX_LINKS:
            raise OSError(errno.ELOOP, TOO_MANY_LINKS, path)
        drive, parts = _target(os.readlink(path))
        if parts[0]:  # relative to the link's folder
            if drive:
                return None  # 'c:x' on Windows: relative to the current folder of drive c:
        else:
            parts = _after_root(drive, parts, root)
            if parts is None:
                return None
            below = []
        pending.extend(parts[::-1])
    return below


def _ends_in_link(root: str, names: list[str]) -> bool:
    """Whether the last of `names` from `root`, a real path, is a symlink, as os.path.islink
    tells, with its folder looked up as _resolve_inside looks it up."""
    try:
        folder = _resolve_inside(root, names[:-1])
        return (folder is not None and _entry(names[-1])
                and stat.S_ISLNK(os.lstat(os.path.join(root, *folder, names[-1])).st_mode))
    except (OSError, ValueError):
        return False


def exists_inside(root: str, names: list[str]) -> bool | None:
    """Whether the path `names` from `root`, a real path, exists as the OS resolves it, or None
    when resolving it leaves `root` or meets a name that is not one entry of a folder; looked up
    as _resolve_inside does."""
    try:
        return None if _resolve_inside(root, names) is None else True
    except (OSError, ValueError):
        return False


def _resolved(path: Path, root: Path) -> tuple[str, list[str] | None]:
    """The real path of `root`, and the names below it of `path` as _resolve_inside resolves
    them, or None (see resolve_inside)."""
    real_root = os.path.realpath(root, strict=True)
    names = _names(path, root, real_root)
    return real_root, None if names is None else _resolve_inside(real_root, names)


def resolve_inside(path: Path, root: Path) -> str | None:
    """The real path of `path`, resolved as read resolves a file, so no name outside `root` is
    looked up; None when resolving it leaves the root or meets a name that is not one entry of
    a folder. Raises the OSError or ValueError of a lookup, as _resolve_inside does; its link
    budget and the path lengths it passes differ from the OS's own lookup of `path`."""
    real_root, below = _resolved(path, root)
    return None if below is None else os.path.join(real_root, *below)


def resolve_names(path: Path, root: Path) -> list[str] | None:
    """The names below the real path of `root` of the real path of `path`, resolved and
    raising as resolve_inside: no link is among them, so they are the path the walk lists the
    file at, whatever links a path to it goes through."""
    return _resolved(path, root)[1]


def stays_inside(root: str, path: str) -> bool:
    """Whether the relative `path`, names joined by '/' (or the OS's own separator), names a
    file inside `root`, a real path, however the OS reads it: it is not rooted by the rules of
    any OS ('/x', '\\\\x', 'c:x'), each name is one entry of a folder with no ':' (a drive or
    a stream on Windows), '..' never goes above the root by name, and no link on the way leaves
    the root, whether '..' is read after the links are followed, as POSIX does, or first, as
    Windows does."""
    if PurePosixPath(path).anchor or PureWindowsPath(path).anchor:
        return False
    names, folded = path.replace(os.sep, "/").split("/"), []
    for name in names:
        if name == os.pardir:
            if not folded:
                return False
            folded.pop()
        elif name not in ("", os.curdir):
            if not _entry(name) or ":" in name:
                return False
            folded.append(name)
    # exists_inside stops at a missing name: what follows it is looked up only in `folded`.
    return exists_inside(root, names) is not None and exists_inside(root, folded) is not None


LEAVES_ROOT = "symlink to a path outside the lint root"


def discover(root: Path, kinds_of: Callable[[str], tuple[str, ...]],
             skip: Callable[[str], bool] = lambda rel: False
             ) -> tuple[list[tuple[str, tuple[str, ...], Path]], list[tuple[str, str]]]:
    """([(relative POSIX path, its kinds, path to open)], [(relative path, why it was not
    walked)]); a file with no kind is left out.
    A link is resolved as read resolves a path, so no name outside the root is looked up.
    Directory links that stay inside the root are followed, as hosts follow them; one that
    leads back up the tree is skipped. A link that leaves the root is reported as LEAVES_ROOT,
    whatever it leads to, as that cannot be told without a lookup outside, unless the walk
    leaves out both a directory and a file of its name. A link that does not resolve is a
    file, which read reports. A directory for which `skip` is true, one no path below which
    can get a kind, is not walked; `skip("")` is asked for the root itself."""
    real_root = os.path.realpath(root)
    files: list[tuple[str, tuple[str, ...], Path]] = []
    problems: list[tuple[str, str]] = []

    # Each open directory's entries left, its prefix, its names below the real root, and the
    # real paths of it and the folders above it. A stack, not recursion: a tree can be deeper
    # than Python's recursion limit.
    stack: list[tuple[Iterator[os.DirEntry], str, list[str], frozenset[str]]] = []

    def enter(below: list[str], prefix: str, chain: frozenset[str]) -> None:
        try:
            # By its real path, so the OS follows no link on the way.
            with os.scandir(os.path.join(real_root, *below)) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            problems.append((prefix.rstrip("/") or ".", f"directory not readable ({exc.strerror})"))
            return
        stack.append((iter(entries), prefix, below, chain))

    if not skip(""):
        enter([], "", frozenset({real_root}))
    while stack:
        entries, prefix, below, chain = stack[-1]
        entry = next(entries, None)
        if entry is None:
            stack.pop()
            continue
        rel = prefix + entry.name
        names: list[str] | None = [*below, entry.name]
        try:
            st = entry.stat(follow_symlinks=False)
            if _redirects(st) or _other_surrogate(st):
                # From the root by `rel`, as read resolves the path it is given: the links on
                # the way count toward MAX_LINKS.
                names = _resolve_inside(real_root, rel.split("/"))
                if names is not None:
                    st = os.lstat(os.path.join(real_root, *names))  # its last name is no link
            is_dir = names is not None and stat.S_ISDIR(st.st_mode)
        except (OSError, ValueError):
            is_dir = False
        if names is None:
            if not ((entry.name in SKIP_DIRS or skip(rel)) and not kinds_of(rel)):
                problems.append((rel, LEAVES_ROOT))
            continue
        if not is_dir:
            kinds = kinds_of(rel)
            if kinds:
                files.append((rel, kinds, Path(root, *rel.split("/"))))
            continue
        if entry.name in SKIP_DIRS or skip(rel):
            continue
        real = os.path.join(real_root, *names)
        if real not in chain:  # a link back up the tree would loop
            enter(names, rel + "/", chain | {real})
    return files, problems


def unresolvable(exc: Exception) -> str:
    """Why a lookup failed: an OSError, or the ValueError Python raises before it asks the OS,
    such as for a path longer than Windows allows."""
    return f"not resolvable ({exc.strerror if isinstance(exc, OSError) else exc})"


def _not_resolved(exc: OSError, path: Path, root: Path) -> str:
    """Why `path` could not be resolved inside `root` (see resolve_inside), which raised `exc`:
    'broken symlink' when its last name is a link, else 'file not found' or the OS's reason.
    read and file_state both give it, so a file that a check looks up and the walk lists gets
    one reason: lint drops only equal findings."""
    real_root, names = "", None
    try:
        real_root = os.path.realpath(root, strict=True)
        names = _names(path, root, real_root)
    except (OSError, ValueError):
        pass
    if names and _ends_in_link(real_root, names):
        return "broken symlink"
    return "file not found" if isinstance(exc, FileNotFoundError) else unresolvable(exc)


def file_state(path: Path, root: Path) -> bool | str:
    """Whether `path` is a regular file, as a host that follows links sees it: False when it
    does not exist (a dangling link inside `root` included) or is not a file, or why it cannot
    be told inside `root`, such as LEAVES_ROOT for a path that leaves it, whatever it leads to.
    It is resolved as read resolves a path, so no name outside the root is looked up, and it
    is not opened."""
    try:
        real = resolve_inside(path, root)
        if real is None:
            return LEAVES_ROOT
        mode = os.lstat(real).st_mode  # its last name is no link
    except FileNotFoundError:
        return False
    except OSError as exc:
        return _not_resolved(exc, path, root)
    except ValueError as exc:
        return unresolvable(exc)
    return stat.S_ISREG(mode)


def read(path: Path, root: Path) -> bytes | str:
    """The bytes of a regular file inside `root`, or why it was not read. The path is resolved
    name by name from the root, so no name outside the root is looked up: on Windows a link to
    a network path would make that lookup a network request."""
    try:
        real = resolve_inside(path, root)
    except OSError as exc:
        return _not_resolved(exc, path, root)
    except ValueError as exc:
        return unresolvable(exc)
    if real is None:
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
