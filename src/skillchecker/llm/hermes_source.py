"""The files of the pinned Hermes Agent commit, taken from a git repository that holds it.

Running Hermes's own code needs that code and nothing else: a working tree can hold local
changes, and ignored files such as stale bytecode, that Python would run instead. So the code
is exported from the commit's objects into a fresh directory. `git archive` is not used: it
applies the repository's attributes and filter drivers, which can run commands and change the
bytes. Git runs with a minimal environment, so no key reaches it, and without the user's or
the system's git configuration.

Standard library only: tests/hermes_golden.py loads this file by its path, under Hermes's own
interpreter, so that the golden files and the quarantine scan run the same export.
"""
import os
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

HERMES_COMMIT = "caafe5389ae585ef77387a962aee05b1bcf17029"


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
        listing = _git(self.path, "ls-tree", "-r", "-z", "--full-tree", HERMES_COMMIT,
                       failure="cannot list the files of the Hermes commit")
        files = []
        for entry in filter(None, listing.split(b"\0")):
            meta, _, raw = entry.partition(b"\t")
            mode, kind, oid = meta.decode("ascii").split()
            path = raw.decode("utf-8")
            parts = PurePosixPath(path).parts
            if path.startswith("/") or ".." in parts or ".git" in parts:
                raise HermesIndexError(f"the Hermes commit holds an unsafe path: {path!r}")
            # Only regular files: the pinned commit holds no links or submodules.
            if kind == "blob" and mode in ("100644", "100755") and include(path):
                files.append((path, oid))
        blobs = _git(self.path, "cat-file", "--batch", stdin="".join(f"{oid}\n" for _, oid in files).encode(),
                     failure="cannot read the files of the Hermes commit")
        with tempfile.TemporaryDirectory(prefix="hermes-pin-") as tmp:
            top, at = Path(tmp, "src"), 0
            for path, oid in files:
                header_end = blobs.find(b"\n", at)
                header = blobs[at:header_end].decode("ascii", "replace").split()
                if header_end < 0 or len(header) != 3 or header[:2] != [oid, "blob"]:
                    raise HermesIndexError(f"git did not return the committed {path}")
                size, start = int(header[2]), header_end + 1
                target = top / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(blobs[start:start + size])
                at = start + size + 1
            yield top


def _git(path: Path, *args: str, failure: str, stdin: bytes | None = None) -> bytes:
    """Run git on the repository at `path` with nothing but PATH, LANG and an empty HOME from
    the caller: no key, no GIT_DIR or other repository selection, no user or system config.
    The command-line settings disable what a repository's own config could run."""
    with tempfile.TemporaryDirectory(prefix="hermes-git-home-") as home:
        env = {"PATH": os.environ.get("PATH", ""), "HOME": home, "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}
        if "LANG" in os.environ:
            env["LANG"] = os.environ["LANG"]
        if os.name == "nt":
            env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
        command = ["git", "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
                   "-C", os.path.abspath(path), *args]
        try:
            done = subprocess.run(command, input=stdin, capture_output=True, env=env, cwd=home)
        except OSError as exc:
            raise HermesIndexError(f"cannot run git to read the Hermes repository: {type(exc).__name__}") from None
    if done.returncode != 0:
        raise HermesIndexError(failure)
    return done.stdout
