"""The files of the pinned Hermes Agent commit, taken from a git repository that holds it.

Running Hermes's own code needs that code and nothing else: a working tree can hold local
changes, and ignored files such as stale bytecode, that Python would run instead. So the code
is exported from the commit's objects into a fresh directory. `git archive` is not used: it
applies the repository's attributes and filter drivers, which can run commands and change the
bytes. Git runs with a minimal environment, so no key reaches it, without the user's or the
system's git configuration, and with no transport allowed, so it reads only local objects.

The export trusts nothing git returns. Git only reads objects; this module hashes each one and
compares it with its name, starting from the pinned commit id, and reads the trees itself. So
every exported byte is the commit's. Replacement objects and grafts are off as well, so a
repository that uses them still exports.

Standard library only: tests/hermes_golden.py loads this file by its path, under Hermes's own
interpreter, so that the golden files and the quarantine scan run the same export.
"""
import hashlib
import os
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

HERMES_COMMIT = "caafe5389ae585ef77387a962aee05b1bcf17029"
# SCANNER_VERSION in tools/skills_guard.py at HERMES_COMMIT.
HERMES_SCANNER_VERSION = "skills-guard-v16"

_DIRECTORY, _FILE_MODES = b"40000", (b"100644", b"100755")


class HermesIndexError(Exception):
    """Input the index cannot be rendered from exactly, or a Hermes checkout or scan that
    failed. The command exits 2."""


@dataclass(frozen=True)
class HermesSource:
    """A git repository that holds HERMES_COMMIT. Build it with `at_pin`."""
    path: Path

    @classmethod
    def at_pin(cls, path: Path) -> "HermesSource":
        """`path`, checked to be a git repository that holds HERMES_COMMIT. Its working tree
        is never read."""
        path = Path(path)
        if not path.is_dir():
            raise HermesIndexError(f"no Hermes checkout at {path}")
        _git(path, "rev-parse", "--git-dir", failure=f"{path} is not a git repository")
        _git(path, "cat-file", "-e", f"{HERMES_COMMIT}^{{commit}}",
             failure=f"the Hermes repository at {path} does not hold commit {HERMES_COMMIT}")
        return cls(path)

    @contextmanager
    def exported(self, include: Callable[[str], bool]) -> Iterator[Path]:
        """A fresh directory holding each file of HERMES_COMMIT whose '/'-separated path
        `include` accepts, byte for byte as committed; removed on exit."""
        commit = self._objects([HERMES_COMMIT], b"commit")[HERMES_COMMIT]
        if not commit.startswith(b"tree ") or commit[45:46] != b"\n":
            raise HermesIndexError("the Hermes commit names no tree")
        files, level = [], [("", commit[5:45].decode("ascii"))]
        while level:
            trees, level, below = self._objects([oid for _, oid in level], b"tree"), [], level
            for prefix, oid in below:
                for mode, name, child in _entries(trees[oid]):
                    path = prefix + name
                    if mode == _DIRECTORY:
                        level.append((path + "/", child))
                    # Only regular files: the pinned commit holds no links or submodules.
                    elif mode in _FILE_MODES and include(path):
                        files.append((path, child))
        blobs = self._objects([oid for _, oid in files], b"blob")
        with tempfile.TemporaryDirectory(prefix="hermes-pin-") as tmp:
            top = Path(tmp, "src")
            for path, oid in files:
                target = top / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(blobs[oid])
            yield top

    def _objects(self, oids: list[str], kind: bytes) -> dict[str, bytes]:
        """The content of each object, read by git and checked here against its SHA-1 name."""
        wanted = list(dict.fromkeys(oids))
        out = _git(self.path, "cat-file", "--batch", stdin="".join(f"{oid}\n" for oid in wanted).encode(),
                   failure="cannot read the objects of the Hermes commit")
        found, at = {}, 0
        for oid in wanted:
            end = out.find(b"\n", at)
            header = out[at:end].split() if end >= 0 else []
            if len(header) != 3 or header[:2] != [oid.encode(), kind] or not header[2].isdigit():
                raise HermesIndexError(f"git did not return the {kind.decode()} {oid} of the Hermes commit")
            data = out[end + 1:end + 1 + int(header[2])]
            if hashlib.sha1(b"%s %d\0" % (kind, len(data)) + data).hexdigest() != oid:
                raise HermesIndexError(f"the {kind.decode()} {oid} in the Hermes repository does not match its name")
            found[oid], at = data, end + 1 + len(data) + 1
        return found


def _entries(tree: bytes) -> Iterator[tuple[bytes, str, str]]:
    """(mode, name, object id) of each entry of a raw SHA-1 tree object."""
    at = 0
    while at < len(tree):
        space, nul = tree.find(b" ", at), tree.find(b"\0", at)
        if space < 0 or nul < space or nul + 21 > len(tree):
            raise HermesIndexError("a tree of the Hermes commit is malformed")
        name = tree[space + 1:nul].decode("utf-8")
        if name in ("", ".", "..", ".git") or "/" in name:
            raise HermesIndexError(f"the Hermes commit holds an unsafe path: {name!r}")
        yield tree[at:space], name, tree[nul + 1:nul + 21].hex()
        at = nul + 21


def _git(path: Path, *args: str, failure: str, stdin: bytes | None = None) -> bytes:
    """Run git on the repository at `path` with nothing but PATH, LANG and an empty HOME from
    the caller: no key, no GIT_DIR or other repository selection, no user or system config.
    The command-line settings disable what a repository's own config could run, and
    replacement objects and grafts, which make git return other objects than those named.

    Git stays local. A partial clone fetches a missing object from its promisor remote when
    the object is read; GIT_NO_LAZY_FETCH stops that only from Git 2.44, and older versions
    ignore it. So no transport is allowed either: protocol.allow=never, and the empty
    GIT_ALLOW_PROTOCOL list, which also overrides any protocol setting in the repository's
    config. The lazy fetch of an older git then fails before it starts a transport or a remote
    helper, and a missing object is an error."""
    with tempfile.TemporaryDirectory(prefix="hermes-git-home-") as home:
        env = {"PATH": os.environ.get("PATH", ""), "HOME": home, "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "", "GIT_TERMINAL_PROMPT": "0",
               "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.path.join(home, "no-grafts")}
        if "LANG" in os.environ:
            env["LANG"] = os.environ["LANG"]
        if os.name == "nt":
            env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
        command = ["git", "--no-replace-objects", "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
                   "-c", "protocol.allow=never", "-C", os.path.abspath(path), *args]
        try:
            done = subprocess.run(command, input=stdin, capture_output=True, env=env, cwd=home)
        except OSError as exc:
            raise HermesIndexError(f"cannot run git to read the Hermes repository: {type(exc).__name__}") from None
    if done.returncode != 0:
        raise HermesIndexError(failure)
    return done.stdout
