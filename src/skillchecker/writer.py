"""skillchecker baseline write: a baseline with one entry for each finding the run has now, so
that the next lint with the same arguments reports none of them."""
import os
import shutil
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

import yaml

from . import baseline
from .config import ConfigError
from .files import MAX_BYTES, inside, unresolvable
from .model import Finding


@dataclass(frozen=True)
class Plan:
    """The text to write to a baseline, for `write` and `undo`."""
    real: Path  # the file to write, its links resolved once
    rel: str  # how the output names it, from the working directory
    new: bytes
    count: int  # its entries
    old: bytes | None  # the file's bytes when the plan was made; None: there was no file

    @property
    def unchanged(self) -> bool:
        return self.old == self.new


def plan(rel: str, path: Path, within: Path | None, runs: list[tuple[Path, list[Finding]]],
         reason: str, force: bool) -> Plan:
    """The baseline at `path` for `runs`, the findings before the baseline of each root that
    reads it, with paths relative to that root. Each finding gets an entry with its v2
    fingerprint, `reason`, its size if it has one, and its rule id and path as notes. `rel`
    names the baseline in errors; `within` as for config.read_text. Raises ConfigError when
    the baseline is outside `within`, its directory is missing, it is not a regular file, it
    holds other text and `force` is false, or the new text would be over 1 MiB."""
    if within is not None and not inside(os.path.abspath(path), os.path.abspath(within)):
        raise ConfigError(f"{rel}: outside the lint root")
    try:
        real = Path(os.path.realpath(path))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"{rel}: {unresolvable(exc)}") from None
    if within is not None and not inside(str(real), os.path.realpath(within)):
        raise ConfigError(f"{rel}: outside the lint root")
    # Not Path.is_dir, which before Python 3.14 raises for a name too long for the OS.
    if not os.path.isdir(real.parent):
        raise ConfigError(f"{rel}: its directory does not exist")
    first: dict[str, Finding] = {}
    found: dict[str, int | None] = {}
    for _, findings in runs:
        for f in findings:
            first.setdefault(f.fingerprint, f)
        baseline.measure(findings, found)
    # A bound below the size, known before the text is built: each entry holds the reason.
    if len(first) * len(reason.encode("utf-8", "surrogateescape")) > MAX_BYTES:
        raise ConfigError(f"{rel}: the baseline would be over 1 MiB; nothing written")
    # A size, as `repo.baseline-size` asks: the largest the finding has, in any root.
    entries = [{"fingerprint": value, "reason": reason,
                **({} if found[value] is None else {"size": found[value]}),
                "id": f.id, "path": f.path} for value, f in first.items()]
    new = _dump({"entries": entries}).encode("utf-8")
    if len(new) > MAX_BYTES:
        raise ConfigError(f"{rel}: the baseline would be over 1 MiB; nothing written")
    old = None
    if os.path.lexists(path):
        try:
            if not stat.S_ISREG(os.stat(real).st_mode):  # a FIFO may never reach end of file
                raise ConfigError(f"{rel}: not a regular file")
            old = real.read_bytes()
        except OSError as exc:
            raise ConfigError(f"{rel}: {exc.strerror or type(exc).__name__}") from None
        if old != new and not force:
            raise ConfigError(f"{rel}: exists; pass --force to replace it")
    return Plan(real, rel, new, len(entries), old)


def _dump(data: dict) -> str:
    """`data` as YAML that reads back the same. Non-ASCII text stays as written unless PyYAML
    would fold it, as it folds NEL (U+0085) in a quoted scalar to a space; then it is escaped."""
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=float("inf"))
    if yaml.safe_load(text) == data:
        return text
    return yaml.safe_dump(data, sort_keys=False, width=float("inf"))


def write(plan: Plan) -> None:
    """Write the plan's text, unless the file holds it already. A new file is created only if
    no file appeared since the plan; a replaced one must still hold what the plan read.
    Raises ConfigError when either fails, and OSError when the file cannot be written."""
    if plan.unchanged:
        return
    if plan.old is None:
        try:
            handle = open(plan.real, "xb")  # the OS gives it the mode the umask allows
        except FileExistsError:
            raise ConfigError(f"{plan.rel}: appeared while write ran; run it again") from None
        try:
            with handle:
                handle.write(plan.new)
        except BaseException:
            os.unlink(plan.real)
            raise
    elif plan.real.read_bytes() != plan.old:
        raise ConfigError(f"{plan.rel}: changed while write ran; run it again")
    else:
        replace_file(plan.real, plan.new)


def undo(plan: Plan) -> None:
    """Put back what `write` found: the old bytes, or no file. Raises ConfigError when the file
    no longer holds the bytes `write` wrote, which is then kept, and OSError when it cannot."""
    if plan.unchanged:
        return
    if plan.real.read_bytes() != plan.new:
        raise ConfigError("changed since write wrote it")
    if plan.old is None:
        os.unlink(plan.real)
    else:
        replace_file(plan.real, plan.old)


def replace_file(real: Path, data: bytes) -> None:
    """Replace the file `real` with `data`, keeping its mode, through a file next to it, so a
    failure leaves it as it was. Raises OSError when it cannot be written, also when `real`
    is gone."""
    handle, tmp = tempfile.mkstemp(dir=real.parent, prefix=f".{real.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        shutil.copymode(real, tmp)
        os.replace(tmp, real)
    except BaseException:
        os.unlink(tmp)
        raise
