"""Fetch the pinned GitHub Copilot CLI executable by integrity, for CI's copilot-capture job.

    python tests/copilot_fetch.py DEST

Reads the npm registry's record of CLI_PACKAGE at CLI_VERSION and stops unless it lists the
pinned tarball (CLI_TARBALL) with the pinned integrity (CLI_INTEGRITY); downloads the tarball and
stops unless its SHA-512 is that integrity; writes the tarball's `package/copilot`, and nothing
else of it, to DEST and stops unless its SHA-256 is CLI_SHA256. DEST is written only when every
check passed. Messages show digests, never the package's content.
"""
import base64
import hashlib
import json
import os
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]  # the pins are the checkout's package's
from copilot_cases import (CLI_INTEGRITY, CLI_PACKAGE, CLI_SHA256, CLI_TARBALL,  # noqa: E402
                           CLI_VERSION)

REGISTRY = f"https://registry.npmjs.org/{CLI_PACKAGE}/{CLI_VERSION}"
EXECUTABLE = "package/copilot"
CHUNK = 1 << 20
# A download from the registry takes seconds; one CI run took 19 minutes at a slow connection.
# A download still running after DEADLINE seconds is begun again on a new connection.
DEADLINE = 180
ATTEMPTS = 3


def download(path: Path) -> str:
    """Download CLI_TARBALL to `path` and return its integrity. A download that fails, or that
    has not finished after DEADLINE seconds, is begun again, up to ATTEMPTS downloads."""
    for attempt in range(1, ATTEMPTS + 1):
        sha512, start = hashlib.sha512(), time.monotonic()
        try:
            with urllib.request.urlopen(CLI_TARBALL, timeout=60) as reply, path.open("wb") as f:
                while chunk := reply.read(CHUNK):
                    if time.monotonic() - start > DEADLINE:
                        raise TimeoutError(f"not finished after {DEADLINE} seconds")
                    sha512.update(chunk)
                    f.write(chunk)
            return "sha512-" + base64.b64encode(sha512.digest()).decode()
        except OSError as exc:  # URLError, a socket timeout and TimeoutError among them
            print(f"download {attempt} of {ATTEMPTS} of the tarball failed: {exc}",
                  file=sys.stderr)
    sys.exit(f"the tarball did not download in {ATTEMPTS} tries")


def fetch(dest: Path, registry: str = REGISTRY) -> None:
    with urllib.request.urlopen(registry, timeout=60) as reply:
        record = json.load(reply)
    dist = record.get("dist") or {}
    listed = (record.get("name"), record.get("version"), dist.get("tarball"),
              dist.get("integrity"))
    pinned = (CLI_PACKAGE, CLI_VERSION, CLI_TARBALL, CLI_INTEGRITY)
    if listed != pinned:
        fields = [f for f, a, b in zip(("name", "version", "tarball", "integrity"), listed, pinned)
                  if a != b]
        sys.exit(f"the registry lists another {', '.join(fields)} for {CLI_PACKAGE}@{CLI_VERSION} "
                 f"than the pins")
    # Next to DEST, so the executable is renamed into place, not copied.
    with tempfile.TemporaryDirectory(prefix=".copilot-fetch-", dir=dest.parent) as tmp:
        tgz, out = Path(tmp) / "cli.tgz", Path(tmp) / "copilot"
        found = download(tgz)
        if found != CLI_INTEGRITY:
            sys.exit(f"the tarball's integrity is {found}, not the pinned {CLI_INTEGRITY}")
        sha256 = hashlib.sha256()
        with tarfile.open(tgz, "r:gz") as tar:
            try:
                member = tar.getmember(EXECUTABLE)
            except KeyError:
                sys.exit(f"the tarball holds no {EXECUTABLE}")
            if not member.isfile():
                sys.exit(f"the tarball's {EXECUTABLE} is not a regular file")
            with tar.extractfile(member) as src, out.open("wb") as f:
                while chunk := src.read(CHUNK):
                    sha256.update(chunk)
                    f.write(chunk)
        if sha256.hexdigest() != CLI_SHA256:
            sys.exit(f"the tarball's {EXECUTABLE} has SHA-256 {sha256.hexdigest()}, not the "
                     f"pinned {CLI_SHA256}")
        out.chmod(0o755)
        os.replace(out, dest)
    print(f"{CLI_PACKAGE}@{CLI_VERSION}: tarball {CLI_INTEGRITY}, {EXECUTABLE} sha256 "
          f"{CLI_SHA256}, written to {dest}")


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: python tests/copilot_fetch.py DEST")
    dest = Path(sys.argv[1])
    if os.path.lexists(dest):
        sys.exit(f"{dest} exists")
    fetch(dest)


if __name__ == "__main__":
    main()
