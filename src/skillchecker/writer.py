"""skillchecker baseline write: a baseline with one entry for each finding the run has now, so
that the next lint with the same arguments reports none of them."""
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import yaml

from . import baseline
from .config import ConfigError, read_text
from .files import MAX_BYTES, inside
from .model import Finding


@dataclass(frozen=True)
class Plan:
    """The text to write to a baseline, for `write`."""
    real: Path  # the file to write, its links resolved once
    new: str
    count: int  # its entries
    replace: bool  # the file existed when the plan was made, and may be replaced
    unchanged: bool  # the file already holds `new`


def plan(root: Path, path: Path, within: Path | None, home: Path,
         runs: list[tuple[Path, list[Finding]]], reason: str, force: bool) -> Plan:
    """The baseline at `path` for `runs`, the findings before the baseline of each root that
    reads it, with paths relative to that root. Each finding gets an entry with its v2
    fingerprint, `reason`, its size if it has one, and its rule id and path as notes. `root`
    names the baseline in errors; `within` as for config.read_text; `home` as for
    baseline.Baseline.reports. Raises ConfigError when the baseline is outside `within` or is
    itself linted, when it exists, holds other text and `force` is false, or when the new
    text would be over 1 MiB or would not hide every finding without a report of its own."""
    rel = baseline._relative(path, root)
    if within is not None and not (
            inside(os.path.abspath(path), os.path.abspath(within))
            and inside(os.path.realpath(path), os.path.realpath(within))):
        raise ConfigError(f"{rel}: outside the lint root")
    real = Path(os.path.realpath(path))
    if any(os.path.realpath(r / f.path) == str(real) for r, findings in runs for f in findings):
        raise ConfigError(f"{rel}: the baseline is itself linted, so writing it would change "
                          "its own findings; name another file")
    first: dict[str, Finding] = {}
    found: dict[str, int | None] = {}
    for _, findings in runs:
        for f in findings:
            first.setdefault(f.fingerprint, f)
        baseline.measure(findings, found)
    # A size, as `repo.baseline-size` asks: the largest the finding has, in any root.
    entries = [{"fingerprint": value, "reason": reason,
                **({} if found[value] is None else {"size": found[value]}),
                "id": f.id, "path": f.path} for value, f in first.items()]
    new = yaml.safe_dump({"entries": entries}, sort_keys=False, allow_unicode=True,
                         width=float("inf"))
    if len(new.encode("utf-8")) > MAX_BYTES:
        raise ConfigError(f"{rel}: the baseline would be over 1 MiB; nothing written")
    written = baseline.parse(path, rel, new)
    if any(written.hide(findings) for _, findings in runs) or written.reports(root, home, found):
        raise ConfigError(f"{rel}: the baseline would not hide every finding; nothing written")
    exists = os.path.lexists(path)
    try:
        unchanged = exists and read_text(path, within) == new
    except ConfigError:  # unreadable, so not the same text
        unchanged = False
    if exists and not unchanged and not force:
        raise ConfigError(f"{rel}: exists; pass --force to replace it")
    return Plan(real, new, len(entries), exists, unchanged)


def write(plan: Plan) -> None:
    """Write the plan's text, unless the file holds it already. Raises ConfigError when a file
    appeared where none was, and OSError when it cannot be written."""
    if plan.unchanged:
        return
    if not plan.replace and os.path.lexists(plan.real):
        raise ConfigError(f"{plan.real.name}: appeared while write ran; run it again")
    plan.real.parent.mkdir(parents=True, exist_ok=True)
    replace_file(plan.real, plan.new.encode("utf-8"))


def replace_file(real: Path, data: bytes) -> None:
    """Replace or create the file `real` with `data`, through a file next to it, so a failure
    leaves it as it was. A replaced file keeps its mode; a new one gets the mode the umask
    gives a new file. Raises OSError when it cannot be written."""
    handle, tmp = tempfile.mkstemp(dir=real.parent, prefix=f".{real.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        if real.exists():
            shutil.copymode(real, tmp)
        else:  # mkstemp makes the file readable by its owner only
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)
        os.replace(tmp, real)
    except BaseException:
        os.unlink(tmp)
        raise
