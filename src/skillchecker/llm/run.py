"""The run machinery of the commands that call models: the trusted-root path checks, the one
way to a run file or a stream, the run directory, and sending a run's calls. The contract is
docs/llm-layer.md, "Inputs and trust", "Output, logs and run files" and "Run directory,
manifest and resume".

A command brings its own calls, which name their stored files and their --log lines (Call),
and its own Exchange: the prompt of a call, and how an answer's text is parsed and stored.

Every text written to a file or a stream passes serialize, which refuses one that holds a
loaded key.
"""
import contextlib
import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, Literal, Protocol, TypeVar

from ..emit import plain
from . import hermes_source
from .client import Client
from .transport import Attempt, Keyring, LLMError
from .wire import Outcome

KEY_IN_REPLY = "no answer: key"  # a reply that holds a loaded key, stored without its text
KEY_RECORD = {"outcome": KEY_IN_REPLY, "reason": "reply holds a key"}


class RunError(Exception):
    """Bad input, or a run that cannot go on: the command exits 2."""


class RunDeadline(LLMError):
    """--deadline has passed: no attempt starts."""


# -- inputs and trust ------------------------------------------------------------------------


def inside(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:  # another drive, on Windows
        return False


def trusted_root(given: Path | None) -> str:
    if given is not None:
        return os.path.realpath(given)
    # The same minimal git as the Hermes export: no key, no user or system config.
    top = hermes_source._git(Path.cwd(), "rev-parse", "--show-toplevel",
                             failure="the current directory is not in a git repository; pass "
                                     "--trusted-root")
    return os.path.realpath(top.decode("utf-8").strip())


def link_below(path: Path, root: str) -> str | None:
    """The first component of `path` that is a symlink below `root`, or that leads into `root`
    from outside it. Components are taken as written, so `pr/../base` checks `pr`."""
    walked, below = Path(), False
    for part in (Path.cwd() / path).parts:
        walked /= part
        real = os.path.realpath(walked)
        if os.path.islink(walked) if below else (real != root and inside(real, root)):
            return str(walked)
        below = below or real == root
    return None


def check_run_files(out: Path, log: Path | None, resume: bool, root: str) -> None:
    """Before anything is read: the run files resolve outside the trusted root, and --out holds
    a run exactly when the run resumes."""
    for option, path in (("--out", out), ("--log", log)):
        if path is not None and inside(os.path.realpath(path), root):
            raise RunError(f"{option} {path} must be outside the trusted root {root}")
    try:
        held = out.exists() and any(out.iterdir())
    except OSError as exc:
        raise RunError(f"--out {out}: {exc.strerror}") from None
    if resume and not (out / "manifest.json").is_file():
        raise RunError(f"--resume: {out} holds no run")
    if not resume and held:
        raise RunError(f"--out {out} is not empty; pass --resume to continue its run")


# -- calls -----------------------------------------------------------------------------------


class Call(Protocol):
    """One call of a run: `name` is its stored file's name, `ref` the ENDPOINT:MODEL reference
    of the client that sends it, and log_fields() the fields of its --log line, before the
    request body."""

    @property
    def name(self) -> str: ...

    @property
    def ref(self) -> str: ...

    def log_fields(self) -> dict: ...


C = TypeVar("C", bound=Call)
T = TypeVar("T")


@dataclass(frozen=True)
class Exchange(Generic[C, T]):
    """What a command sends in a call, and what it keeps of the answer."""
    prompt: Callable[[C], tuple[str, str]]  # the system text and the user text
    # The value of an answer's text, which json.dumps can write; None: no answer: parse.
    parse: Callable[[str], T | None]
    field: str  # the stored call's field that holds the value


class KeyInOutput(Exception):
    """A text about to be written holds a loaded key. Inputs are checked before the run is
    created and a stored call that holds one is replaced, so for anything else it is a bug."""


# A JSON string literal from its opening quote to its closing quote, or to the first character
# that cannot be in one.
_LITERAL = re.compile(r'"(?:[^"\\\x00-\x1f]|\\["\\/bfnrt]|\\u[0-9a-fA-F]{4})*')


def _literals(text: str) -> Iterator[str]:
    """Each JSON string literal in `text`, decoded. Any quote can open one, so the closing quote
    of a literal is tried as the opening quote of the next. A quote escaped inside a literal
    would open a suffix of it, which the decoded literal already holds; so the scan is linear."""
    start = text.find('"')
    while start != -1:
        end = _LITERAL.match(text, start).end()
        if text.startswith('"', end):
            yield json.loads(text[start:end + 1])
            start = end
        else:
            start = text.find('"', end)


def holds_key(text: str, keyring: Keyring, depth: int = 3) -> bool:
    """Whether `text` holds a loaded key, in any case: as written, or in a JSON string literal
    in it once decoded, and so on in the decoded text, `depth` levels down. A reply can quote
    JSON that quotes JSON, and each level escapes a key's quotes and backslashes again."""
    return keyring.holds_key(text) or depth > 0 and any(
        holds_key(literal, keyring, depth - 1) for literal in _literals(text))


def serialize(value, keyring: Keyring, form: Literal["line", "record", "document"]) -> str:
    """The one way to a run file, the log or a stream: a "line" through lint's plain(), or JSON
    on one line ("record") or indented ("document") with every '#', which JSON text holds only
    inside strings, written as an escape, so no '##[' or '##vso[' appears; with a newline.
    Raises KeyInOutput if the text, or the line before plain() escaped it, holds a loaded key."""
    if form == "line":
        text = plain(value) + "\n"
    else:
        text = json.dumps(value, ensure_ascii=True, indent=1 if form == "document" else None)
        text = text.replace("#", "\\u0023") + "\n"
    if holds_key(text, keyring) or form == "line" and holds_key(value, keyring):
        raise KeyInOutput(f"a {form} about to be written holds a loaded key")
    return text


# Windows: no newline translation below Python's own.
_NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
_APPEND = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)


def write(path: Path, text: str) -> None:
    """Write `text` to a temporary name with mode 0600, then rename it to `path`."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    with open(os.open(tmp, _NEW, 0o600), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def _append(path: Path, text: str) -> None:
    """`text` appended to `path`, which is made or set to mode 0600."""
    with open(os.open(path, _APPEND, 0o600), "a", encoding="utf-8", newline="\n") as f:
        if os.name == "posix":  # the mode of os.open applies only to a file it creates
            os.fchmod(f.fileno(), 0o600)
        f.write(text)


LOCK = "lock"  # in the run directory while an invocation holds it


class RunFiles:
    """The run directory: the manifest, one file per stored call, and attempts.jsonl, where one
    line is appended before each HTTP request is sent, so the attempts of every invocation,
    killed ones included, can be summed."""

    def __init__(self, out: Path, keyring: Keyring, deadline_at: float | None, log: Path | None):
        self.out, self.calls = out, out / "calls"
        self.keyring = keyring
        self._deadline_at = deadline_at
        self._log = log
        self._log_lock = threading.Lock()
        self.sent: dict[str, int] = {}  # attempts this invocation, by router reference

    @contextlib.contextmanager
    def lock(self, fresh: bool):
        """Hold the run directory from planning to the report. Two invocations that each
        planned from the same stored calls would both send the missing ones."""
        self.out.mkdir(mode=0o700, exist_ok=True)
        os.chmod(self.out, 0o700)
        path = self.out / LOCK
        try:
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            raise RunError(f"{path} exists: another invocation is using this run, or one "
                           f"stopped before removing it; if none is running, delete "
                           f"{path}") from None
        try:
            if fresh and any(p.name != LOCK for p in self.out.iterdir()):
                raise RunError(f"--out {self.out} is not empty; pass --resume to continue its "
                               "run")
            yield
        finally:
            path.unlink()

    def create(self, manifest: dict) -> None:
        self.calls.mkdir(mode=0o700, exist_ok=True)
        write(self.out / "manifest.json", serialize(manifest, self.keyring, "document"))

    def stored(self) -> set[str]:
        if not self.calls.is_dir():
            return set()
        return {p.name for p in self.calls.iterdir() if p.name.endswith(".json")}

    def attempt(self, attempt: Attempt) -> None:
        """The Attempts log, called before each send under its lock. Raising stops the send."""
        if self._deadline_at is not None and time.monotonic() >= self._deadline_at:
            raise RunDeadline("the run deadline passed")
        ref = f"{attempt.endpoint}:{attempt.model}"
        line = {"router": ref, "host": attempt.host, "attempt": attempt.number}
        _append(self.out / "attempts.jsonl", serialize(line, self.keyring, "record"))
        self.sent[ref] = self.sent.get(ref, 0) + 1

    def attempts_total(self) -> dict[str, int]:
        path, total = self.out / "attempts.jsonl", {}
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                ref = json.loads(line)["router"]
                total[ref] = total.get(ref, 0) + 1
        return total

    def log(self, call: Call, body: dict) -> None:
        if self._log is not None:
            with self._log_lock:
                _append(self._log, serialize({**call.log_fields(), "body": body}, self.keyring,
                                             "record"))

    def store(self, call: Call, record: dict) -> None:
        """A record that holds a loaded key, in any field and in any form serialize finds, is
        stored as KEY_RECORD: the reply is untrusted, and the key can be in its text, names,
        model or token counts, quoted in JSON any number of times."""
        try:
            text = serialize(record, self.keyring, "record")
        except KeyInOutput:
            text = serialize(KEY_RECORD, self.keyring, "record")
        write(self.calls / call.name, text)

    def records(self, calls: Iterable[Call]) -> dict[str, dict]:
        stored = self.stored()
        return {c.name: json.loads((self.calls / c.name).read_text(encoding="utf-8"))
                for c in calls if c.name in stored}


def _record(outcome: Outcome[T], exchange: Exchange[C, T]) -> dict:
    """The stored call, as the reply gave it; it is scored as stored (see RunFiles.store)."""
    usage = outcome.usage
    return {"outcome": outcome.kind.value, "text": outcome.text,
            exchange.field: outcome.value,
            "usage": {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens},
            "model": outcome.model}


def send(calls: list[C], clients: dict[str, Client], exchange: Exchange[C, T], files: RunFiles,
         jobs: int) -> list[tuple[C, Exception]]:
    """Send `calls`, `jobs` at once, storing each answer. The first error, of a call or of a
    run file, stops the run: no call starts after it. Returns the errors, in the order they
    happened."""
    errors: list[tuple[C, Exception]] = []
    lock, stop = threading.Lock(), threading.Event()

    def work(call: C) -> None:
        if stop.is_set():
            return
        client = clients[call.ref]
        try:
            system, user = exchange.prompt(call)
            files.log(call, client.body(system, user))
            files.store(call, _record(client.call(system, user, exchange.parse), exchange))
        except (LLMError, OSError) as exc:
            with lock:
                errors.append((call, exc))
                stop.set()

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(work, calls))
    return errors
