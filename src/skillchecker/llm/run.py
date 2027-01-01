"""The run machinery of the commands that call models: the options and settings of their
calls, the endpoints and model references, the trusted-root path checks, the one way to a run
file or a stream, the run directory, sending a run's calls, and their accounting. The contract
is docs/llm-layer.md, "Endpoints, keys and transport", "Inputs and trust", "Output, logs and
run files" and "Run directory, manifest and resume".

A command brings its own calls, which name their stored files and their --log lines (Call),
and its own Exchange: the prompt of a call, and how an answer's text is parsed and stored.

Every text written to a file or a stream passes serialize, which refuses one that holds a
loaded key.
"""
import contextlib
import errno
import json
import math
import os
import re
import stat
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, Literal, Protocol, TextIO, TypeVar

from ..emit import plain
from ..files import inside
from . import hermes_source
from .client import DEFAULT_MAX_OUTPUT_TOKENS, Client, Endpoint
from .transport import (Attempt, Attempts, BadRequest, BaseURL, Keyring, LLMError, Policy,
                        SetupError)
from .wire import Kind, Outcome, Usage, Wire

KEY_IN_REPLY = "no answer: key"  # a reply that holds a loaded key, stored without its text
KEY_RECORD = {"outcome": KEY_IN_REPLY, "reason": "reply holds a key"}


class RunError(Exception):
    """Bad input, or a run that cannot go on: the command exits 2."""


class RunDeadline(LLMError):
    """--deadline has passed: no attempt starts."""


# -- the command line ------------------------------------------------------------------------


# name: (wire, base URL, key variable, cap field)
BUILT_IN_ENDPOINTS = {
    "openai": (Wire.OPENAI_RESPONSES, "https://api.openai.com/v1", "OPENAI_API_KEY", None),
    "anthropic": (Wire.ANTHROPIC, "https://api.anthropic.com/v1", "ANTHROPIC_API_KEY", None),
    "ollama": (Wire.OPENAI_CHAT, "http://localhost:11434/v1", None, "max_tokens"),
}


def add_call_options(add: Callable) -> None:
    """The options of a command's calls, its --log, --dry-run and --format, given to `add`, a
    parser's add_argument."""
    add("--max-requests", type=int,
        help="a ceiling on the HTTP requests this run sends, retries included")
    add("--retries", type=int, default=3)
    add("--max-wait", type=float, default=120.0, help="the longest wait before a retry, in seconds")
    add("--timeout", type=float, default=300.0, help="seconds for each socket operation")
    add("--call-deadline", type=float, default=600.0, help="seconds for each attempt")
    add("--deadline", type=float, help="seconds for the run: no attempt starts after it")
    add("--jobs", type=int, default=4, help="calls at once (default: 4)")
    add("--max-output-tokens", type=int, default=DEFAULT_MAX_OUTPUT_TOKENS)
    add("--endpoint", action="append", default=[],
        metavar="NAME=WIRE,URL[,key=VAR][,cap=FIELD][,header=NAME:VALUE...]",
        help="add or replace an endpoint")
    add("--log", type=Path,
        help="a file for the request body of each call, outside the trusted root")
    add("--dry-run", action="store_true", help="print the plan and the first prompt; send nothing")
    add("--format", choices=["text", "json"], default="text", help="the report on stdout")


def call_policy(args) -> Policy:
    """The settings of add_call_options, checked; NaN fails every comparison, so each check is
    written to pass only in range."""
    checks = [
        ("--jobs", args.jobs >= 1, "is at least 1"),
        ("--max-requests", args.max_requests is None or args.max_requests >= 0, "is at least 0"),
        ("--max-output-tokens", args.max_output_tokens >= 1, "is at least 1"),
        ("--deadline", args.deadline is None or 0 < args.deadline < math.inf,
         "is a number of seconds above 0"),
    ]
    for option, ok, rule in checks:
        if not ok:
            raise RunError(f"{option} {rule}")
    try:
        return Policy(args.timeout, args.call_deadline, args.retries, args.max_wait)
    except SetupError as exc:
        raise RunError(f"--timeout, --call-deadline, --max-wait, --retries: {exc}") from None


def endpoints(options: list[str]) -> dict[str, Endpoint]:
    """The built-in endpoints, then each --endpoint. An error names an --endpoint by its
    position and quotes none of it: a key typed in by mistake would show."""
    found = {name: Endpoint(name, wire, BaseURL.parse(url), key, cap)
             for name, (wire, url, key, cap) in BUILT_IN_ENDPOINTS.items()}
    for n, option in enumerate(options, 1):
        try:
            endpoint = _endpoint(option)
        except SetupError as exc:
            raise RunError(f"endpoint {n}: {exc}") from None
        found[endpoint.name] = endpoint
    return found


def _endpoint(option: str) -> Endpoint:
    name, eq, rest = option.partition("=")
    wire, _, rest = rest.partition(",")
    url, *extras = rest.split(",")
    if not eq or not url:
        raise SetupError("an --endpoint is "
                         "NAME=WIRE,URL[,key=VAR][,cap=FIELD][,header=NAME:VALUE...]")
    if wire not in {w.value for w in Wire}:
        raise SetupError(f"the wire is one of {', '.join(w.value for w in Wire)}")
    given: dict[str, str] = {}
    headers: list[tuple[str, str]] = []
    for extra in extras:
        field, eq, value = extra.partition("=")
        if eq and field == "header":
            header, _, header_value = value.partition(":")
            headers.append((header, header_value))
            continue
        if not eq or field not in ("key", "cap") or field in given:
            raise SetupError("after the URL come key=VAR and cap=FIELD, each at most once, and "
                             "header=NAME:VALUE, any number of times")
        given[field] = value
    return Endpoint(name, Wire(wire), BaseURL.parse(url), given.get("key"), given.get("cap"),
                    tuple(headers))


@dataclass(frozen=True)
class Model:
    ref: str  # ENDPOINT:MODEL, as given
    endpoint: Endpoint
    model: str


def read_models(refs: list[str], known: dict[str, Endpoint], label: str) -> list[Model]:
    """The model of each reference. An error names a reference by `label` and its position."""
    found: list[Model] = []
    for n, ref in enumerate(refs, 1):
        name, colon, model = ref.partition(":")  # the first ':' only: ollama:llama3:8b
        if not colon or not model:
            raise RunError(f"{label} {n}: a {label} is ENDPOINT:MODEL")
        if name not in known:
            raise RunError(f"{label} {n}: unknown endpoint; known: "
                           f"{', '.join(sorted(BUILT_IN_ENDPOINTS))} and those --endpoint adds")
        if any(m.ref == ref for m in found):
            raise RunError(f"{label} {n} repeats an earlier {label}")
        found.append(Model(ref, known[name], model))
    return found


def clients(models: list[Model], labels: list[str], args, keyring: Keyring, policy: Policy,
            files: "RunFiles") -> dict[str, Client]:
    """One client per model, by its reference; an error names a model by its label, such as
    "router 2". Every key is loaded first: the first client freezes the keyring."""
    for label, m in zip(labels, models, strict=True):
        if m.endpoint.key_variable is not None:
            try:
                keyring.load(m.endpoint.key_variable)
            except SetupError as exc:
                raise RunError(f"{label}: {exc}") from None
    attempts = Attempts(args.max_requests, log=files.attempt)
    made = {}
    for label, m in zip(labels, models, strict=True):
        try:
            made[m.ref] = Client(m.endpoint, m.model, keyring, attempts, policy,
                                 args.max_output_tokens)
        except SetupError as exc:
            raise RunError(f"{label}: {exc}") from None
    return made


# -- inputs and trust ------------------------------------------------------------------------


def resolve(option: str, path: Path) -> str:
    """os.path.realpath of the path `option` names, which must be one Python can pass to the
    OS (see check_passable)."""
    try:
        real = os.path.realpath(path)  # Python 3.10 raises the ValueError here
    except ValueError as exc:
        raise _unpassable(option, path, exc) from None
    check_passable(option, path, real)
    return real


def check_passable(option: str, path: Path, *also: str | Path) -> None:
    """Refuse a path Python cannot pass to the OS, as on Windows one over 32,767 characters,
    for which Python raises ValueError, not OSError, from the first call that uses it. `also`
    are other spellings of the path that will be used."""
    for name in (path, *also):
        try:
            os.lstat(name)
        except OSError:  # such as a missing path: reported where it is used
            pass
        except ValueError as exc:
            raise _unpassable(option, path, exc) from None


def _unpassable(option: str, path: Path, exc: ValueError) -> RunError:
    # The reason before the path: an error message is cut to 300 characters.
    return RunError(f"{option}: cannot resolve ({exc}): {path}")


def trusted_root(given: Path | None) -> str:
    if given is not None:
        return resolve("--trusted-root", given)
    # The same minimal git as the Hermes export: no key, no user or system config.
    top = hermes_source._git(Path.cwd(), "rev-parse", "--show-toplevel",
                             failure="the current directory is not in a git repository; pass "
                                     "--trusted-root")
    return os.path.realpath(top.decode("utf-8").strip())


def link_below(path: Path, root: str) -> str | None:
    """The first component of `path` that is a symlink at or below `root`, such as an alias of
    `root` outside it, or that leads below `root` from outside it. Components are taken as
    written, so `pr/../base` checks `pr`.

    Each component costs time bounded by the length of a path the OS accepts and the links it
    leads through, so the time is linear in the number of components: down to `root`, the
    real path of each one follows from the one before (_RealPath); below it only links count,
    and the walk ends where no longer path can be looked up. Where the real path of a
    component does not follow from the one before, the real path of each component is found
    on its own (_link_by_prefix): a root that does not exist, a drive-relative Windows path
    ('D:x', below that drive's working folder), a Windows name that ends in a space or a dot,
    which Windows trims from the last name of a path only, and a Windows real path that keeps
    the \\\\?\\ prefix, as os.path.realpath does for a folder with such a name, and then for
    the links it resolves below it, which the real path of the whole path would not keep."""
    parts = (Path.cwd() / path).parts
    if not os.path.lexists(root) or not os.path.isabs(parts[0]):
        return _link_by_prefix(parts, root, 0)
    real = _RealPath(parts[0])
    for n, part in enumerate(parts):
        if n and part == os.pardir:
            real.up()  # never at or below `root`, as the path below it is not
            continue
        if os.name == "nt" and part.endswith((" ", ".")):
            return _link_by_prefix(parts, root, n)
        # A name in the real path's folder is not below `root` when that folder is not.
        moved = real.down(part) if n else True
        if os.name == "nt" and real.head.startswith("\\\\?\\"):
            return _link_by_prefix(parts, root, n)
        if real.equals(root):
            walked = os.path.join(*parts[:n + 1])
            return walked if os.path.islink(walked) else _link_after(walked, parts, n)
        if moved and inside(real.head, root):  # moved: `tail` is empty
            return os.path.join(*parts[:n + 1])
    return None


def _link_by_prefix(parts: tuple[str, ...], root: str, start: int) -> str | None:
    """link_below from parts[start], the parts before it not at or below `root`: the real path
    of each leading part on its own, in time quadratic in the number of parts."""
    for n in range(start, len(parts)):
        walked = os.path.join(*parts[:n + 1])
        real = os.path.realpath(walked)
        if real == root:
            return walked if os.path.islink(walked) else _link_after(walked, parts, n)
        if inside(real, root):
            return walked
    return None


def _link_after(walked: str, parts: tuple[str, ...], n: int) -> str | None:
    """The first of the components after parts[n], which `walked` joins, that is a link."""
    last_up = max((m for m, part in enumerate(parts) if part == os.pardir), default=-1)
    for m in range(n + 1, len(parts)):
        walked = os.path.join(walked, parts[m])
        try:
            if stat.S_ISLNK(os.lstat(walked).st_mode):
                return walked
        except (OSError, ValueError) as exc:  # as os.path.islink: not a link
            if _unreachable(exc, parts[m]) and (os.name != "nt" or m > last_up):
                return None
    return None


def _unreachable(exc: OSError | ValueError, name: str) -> bool:
    """Whether a lookup of a path that ends in `name`, failed with `exc`, fails for any longer
    path too: Python refuses a path for its length; the name, or a folder above it, does not
    exist or is not a folder; or the path is too long. Not so for other errors, such as one
    that denies reading the attributes of a folder whose names can still be looked up, nor on
    Windows for a name that ends in a space or a dot, which it trims from the last name only."""
    if isinstance(exc, ValueError):
        return True
    return (exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ENAMETOOLONG)
            and not (os.name == "nt" and name.endswith((" ", "."))))


class _RealPath:
    """os.path.realpath of a path that grows or shrinks by one component at a time, from an
    absolute anchor, each step in time bounded by the length of a path the OS accepts: the real
    path of an existing folder, `head`, and the names below it that do not exist, `tail`, which
    os.path.realpath keeps as written."""

    def __init__(self, anchor: str):
        self.head = os.path.realpath(anchor)
        self.tail: list[str] = []
        # Windows folds a '..' with the name before it, before it looks a path up: the real
        # path of each folder above `head`, to go back to.
        self._above: list[str] = []

    def equals(self, path: str) -> bool:
        """Whether the real path is `path`, which exists, as a name in `tail` does not."""
        return not self.tail and self.head == path

    def up(self) -> None:
        if self.tail:
            self.tail.pop()
        elif os.name == "nt":
            self.head = self._above.pop() if self._above else self.head
        else:
            self.head = os.path.dirname(self.head)

    def down(self, name: str) -> bool:
        """Add `name`; whether the real path is now other than a name in the folder before,
        such as where a link leads."""
        if not self.tail:
            child = os.path.join(self.head, name)
            try:
                st = os.lstat(child)
            except (OSError, ValueError) as exc:
                if not _unreachable(exc, name):
                    return self._go(os.path.realpath(child))
            else:
                # On Windows the real path has each name as its folder holds it, such as in
                # its case.
                if os.name == "nt" or stat.S_ISLNK(st.st_mode):
                    return self._go(os.path.realpath(child))
                return self._go(child)
        self.tail.append(name)
        return False

    def _go(self, real: str) -> bool:
        moved = os.path.dirname(real) != self.head
        if os.name == "nt":
            self._above.append(self.head)
        self.head = real
        return moved


def check_run_files(out: Path, log: Path | None, resume: bool, root: str) -> None:
    """Before anything is read: the run files resolve outside the trusted root, --log outside
    --out, where it could be or replace a run file, Python can pass each path the run writes
    below --out to the OS, and --out holds a run exactly when the run resumes."""
    real = {}
    for option, path in (("--out", out), ("--log", log)):
        if path is not None:
            real[option] = resolve(option, path)
            if inside(real[option], root):
                raise RunError(f"{option} {path} must be outside the trusted root {root}")
    if log is not None and inside(real["--log"], real["--out"]):
        raise RunError(f"--log {log} must be outside --out {out}")
    # As long as the longest path the run writes below --out, calls/<64 hex digits>.json.tmp,
    # which can be too long where --out is not; one name, so no folder below --out is looked up.
    check_passable("--out", out / ("0" * len(os.path.join("calls", "0" * 64 + ".json.tmp"))))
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
    # The prompt as --log shows it, where the one sent holds text that no output may show;
    # None: as sent.
    shown: Callable[[C], tuple[str, str]] | None = None
    # True: an HTTP 400 from the endpoint is the call's outcome, stored as Kind.REJECTED, and
    # the run goes on; False: it stops the run, as any other error status.
    rejected: bool = False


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


def say(lines: list[str], keyring: Keyring, stream: TextIO) -> None:
    """The lines, each through serialize, all of them before the first is written. Every line
    starts with fixed text, so none starts with '::'."""
    stream.write("".join([serialize(line, keyring, "line") for line in lines]))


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


def _open_log(log: Path) -> None:
    """Open --log as each call opens it, writing nothing. Not a FIFO or a device, such as
    /dev/stdout, where an open and a close would end the stream for its reader."""
    try:
        try:
            mode = os.stat(log).st_mode
        except FileNotFoundError:  # the open makes it
            mode = 0
        if not (stat.S_ISFIFO(mode) or stat.S_ISCHR(mode)):
            _append(log, "")
    except OSError as exc:
        # The reason before the path: an error message is cut to 300 characters.
        raise RunError(f"--log: cannot open ({exc.strerror}): {log}") from None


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
        planned from the same stored calls would both send the missing ones. Then --log is
        opened, as each call appends to it, so one the OS cannot open stops the run before
        anything else is written to the run directory."""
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
            if self._log is not None:
                _open_log(self._log)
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

    def records(self, calls: Iterable[Call], field: str, models: list[Model]) -> dict[str, dict]:
        """Each stored call of `calls`, by name, with only what a report reads: its outcome,
        its value (`field`), its usage, and whether the model its reply named matched the
        configured one, changed from it or is missing (RETURNED_MODEL). Each file is read
        alone and the rest dropped: the reply text and the model string are the provider's,
        and a long run's replies need not fit in memory at once."""
        configured = {m.ref: m.model for m in models}
        stored, kept = self.stored(), {}
        for c in calls:
            if c.name in stored:
                r = json.loads((self.calls / c.name).read_text(encoding="utf-8"))
                returned = r.get("model")
                kept[c.name] = {
                    "outcome": r["outcome"], field: r.get(field), "usage": r.get("usage"),
                    "model": ("missing" if returned is None else
                              "matched" if returned == configured[c.ref] else "changed")}
        return kept


def _record(outcome: Outcome[T], exchange: Exchange[C, T]) -> dict:
    """The stored call, as the reply gave it; it is scored as stored (see RunFiles.store). A
    refusal or rejection by HTTP status, which has no reply, says so ("by": "status")."""
    usage = outcome.usage
    record = {"outcome": outcome.kind.value, "text": outcome.text,
              exchange.field: outcome.value,
              "usage": {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens},
              "model": outcome.model}
    if outcome.by_status:
        record["by"] = "status"
    return record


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
            system, user = exchange.prompt(call)  # once: a prompt may draw a nonce
            files.log(call, client.body(*(exchange.shown(call) if exchange.shown is not None
                                          else (system, user))))
            try:
                outcome = client.call(system, user, exchange.parse)
            except BadRequest:
                if not exchange.rejected:
                    raise
                outcome = Outcome(Kind.REJECTED, "", None, Usage(None, None), None,
                                  by_status=True)
            files.store(call, _record(outcome, exchange))
        except (LLMError, OSError) as exc:
            with lock:
                errors.append((call, exc))
                stop.set()

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(work, calls))
    return errors


# How the model a stored call's reply named compares with the configured one. The report
# counts these, never the string: the server chooses it, and it could be any text.
RETURNED_MODEL = ("matched", "changed", "missing")


def accounting(models: list[Model], label: str, plan: list[C], records: dict[str, dict],
               unanswered: list[C], files: RunFiles) -> list[dict]:
    """Per model: the calls planned, stored and left unanswered, the attempts in this
    invocation and in all, the tokens the replies count, and how the models they name compare
    with the configured one. `records` is RunFiles.records."""
    total = files.attempts_total()
    rows = []
    for m in models:
        mine = [records[c.name] for c in plan if c.ref == m.ref and c.name in records]
        # A call stored without its reply (KEY_IN_REPLY) has unknown usage.
        usage = [r["usage"] or {"input_tokens": None, "output_tokens": None} for r in mine]
        rows.append({
            label: m.ref,
            "planned": sum(c.ref == m.ref for c in plan), "stored": len(mine),
            "unanswered": sum(c.ref == m.ref for c in unanswered),
            "attempts": {"this_run": files.sent.get(m.ref, 0), "total": total.get(m.ref, 0)},
            "prompt_tokens": sum(u["input_tokens"] or 0 for u in usage),
            "completion_tokens": sum(u["output_tokens"] or 0 for u in usage),
            "usage_unknown": sum(None in (u["input_tokens"], u["output_tokens"]) for u in usage),
            "returned_model": {kind: sum(r["model"] == kind for r in mine)
                               for kind in RETURNED_MODEL},
        })
    return rows


def accounting_lines(rows: list[dict], label: str) -> list[str]:
    lines = []
    for a in rows:
        lines.append(f"{label} {a[label]}: {a['planned']} calls planned, {a['stored']} stored, "
                     f"{a['unanswered']} unanswered; {a['attempts']['this_run']} attempts in this "
                     f"run, {a['attempts']['total']} in all; {a['prompt_tokens']} prompt and "
                     f"{a['completion_tokens']} completion tokens, {a['usage_unknown']} calls with "
                     "unknown usage")
        lines.append(f"{label} {a[label]}: returned model: " + ", ".join(
            f"{a['returned_model'][kind]} {kind}" for kind in RETURNED_MODEL))
    return lines
