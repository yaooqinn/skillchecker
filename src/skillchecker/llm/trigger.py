"""`skillchecker eval trigger`: how often a router model loads the right skill, with the
baseline skill descriptions and with the candidate ones, from the index Hermes Agent shows.
The contract is docs/llm-layer.md, "The `eval trigger` command".

Every text written to a file or a stream passes _serialize, which refuses one that holds a
loaded key.
"""
import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
from importlib.metadata import version
from pathlib import Path
from typing import Literal

from ..emit import plain
from . import hermes_source
from .client import DEFAULT_MAX_OUTPUT_TOKENS, Client, Endpoint
from .hermes_index import (HermesIndexError, HermesSource, quarantined, read_skills, render_index,
                           snapshot)
from .transport import (Attempt, Attempts, BaseURL, Keyring, LLMError, Policy, ProtocolError,
                        SetupError, TransportError)
from .wire import Kind, Outcome, Wire, parse_skills, request_body

FORMAT = 1
ARMS = ("baseline", "candidate")
VERDICTS = ("regression", "inconclusive", "pass")  # worst first
KEY_IN_REPLY = "no answer: key"  # a reply that holds a loaded key, stored without its text
KEY_RECORD = {"outcome": KEY_IN_REPLY, "reason": "reply holds a key"}
NO_ANSWER = (Kind.PARSE.value, Kind.TRUNCATED.value, Kind.REFUSAL.value, KEY_IN_REPLY)

INSTRUCTION = (
    "List the skills you would load before replying to the user's message. Do not answer the "
    "message. Reply with JSON only: {\"skills\": [\"<skill-name>\", ...]}, or {\"skills\": []} "
    "when no skill applies.")

# name: (wire, base URL, key variable, cap field)
BUILT_IN_ENDPOINTS = {
    "openai": (Wire.OPENAI_RESPONSES, "https://api.openai.com/v1", "OPENAI_API_KEY", None),
    "anthropic": (Wire.ANTHROPIC, "https://api.anthropic.com/v1", "ANTHROPIC_API_KEY", None),
    "ollama": (Wire.OPENAI_CHAT, "http://localhost:11434/v1", None, "max_tokens"),
}


class TriggerError(Exception):
    """Bad input, or a run that cannot go on: the command exits 2."""


class RunDeadline(LLMError):
    """--deadline has passed: no attempt starts."""


# -- the command line ------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="skillchecker eval",
                                     description="Evaluate skills with a model.")
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("trigger", help="compare how often a router loads the right skill, "
                              "with the baseline and with the candidate descriptions")
    add = cmd.add_argument
    add("--host", choices=["hermes"], required=True, help="the host whose skill index is rendered")
    add("--hermes-src", type=Path, required=True,
        help="a git repository of Hermes Agent that holds the pinned commit")
    add("--hermes-python", required=True,
        help="the Python 3.11+ interpreter the quarantine scan runs under")
    add("--trusted-root", type=Path,
        help="both arm roots must resolve inside it (default: the git top level of the current "
             "directory)")
    add("--baseline", type=Path, required=True, help="the baseline skills directory")
    add("--candidate", type=Path, required=True, help="the candidate skills directory")
    add("--requests", type=Path, required=True, help="the JSONL request file")
    add("--router", action="append", required=True, metavar="ENDPOINT:MODEL",
        help="a router model; repeat for more")
    add("--always-on", action="append", default=[], metavar="NAME",
        help="a skill that may load on any request")
    add("--repeats", type=int, default=3, help="calls per (request, arm, router); odd (default: 3)")
    add("--out", type=Path, required=True, help="the run directory, outside the trusted root")
    add("--resume", action="store_true", help="continue the run in --out")
    add("--alpha", type=_decimal, default="0.05", help="the sign test's level (default: 0.05)")
    add("--max-unexpected-load-increase", type=_decimal, default="0.05",
        help="the largest rise in the share of calls with an unexpected load (default: 0.05)")
    add("--max-no-answer", type=_decimal, default="0",
        help="the largest no-answer rate of an arm (default: 0)")
    add("--fail-on-inconclusive", action="store_true", help="exit 1 on an inconclusive verdict")
    add("--max-requests", type=int,
        help="a ceiling on the HTTP requests this run sends, retries included")
    add("--retries", type=int, default=3)
    add("--max-wait", type=float, default=120.0, help="the longest wait before a retry, in seconds")
    add("--timeout", type=float, default=300.0, help="seconds for each socket operation")
    add("--call-deadline", type=float, default=600.0, help="seconds for each attempt")
    add("--deadline", type=float, help="seconds for the run: no attempt starts after it")
    add("--jobs", type=int, default=4, help="calls at once (default: 4)")
    add("--max-output-tokens", type=int, default=DEFAULT_MAX_OUTPUT_TOKENS)
    add("--endpoint", action="append", default=[], metavar="NAME=WIRE,URL[,key=VAR][,cap=FIELD]",
        help="add or replace an endpoint")
    add("--log", type=Path,
        help="a file for the request body of each call, outside the trusted root")
    add("--dry-run", action="store_true", help="print the plan and the first prompt; send nothing")
    add("--format", choices=["text", "json"], default="text", help="the report on stdout")
    return parser


def _decimal(text: str) -> Fraction:
    """A gate setting, exactly: the gate compares it with ratios of counts, and a float would
    round both, so a rate at the setting could exceed it."""
    try:
        if "/" not in text:
            return Fraction(text)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(f"not a decimal number: {text!r}")


@dataclass(frozen=True)
class Gate:
    alpha: Fraction
    max_unexpected_load_increase: Fraction
    max_no_answer: Fraction
    fail_on_inconclusive: bool


def _settings(args) -> tuple[Policy, Gate]:
    """The numeric settings, checked; NaN fails every comparison, so each check is written to
    pass only in range."""
    checks = [
        ("--repeats", args.repeats >= 1 and args.repeats % 2 == 1, "is an odd number of 1 or more"),
        ("--alpha", 0 < args.alpha < 1, "is between 0 and 1"),
        ("--max-unexpected-load-increase", 0 <= args.max_unexpected_load_increase <= 1,
         "is from 0 to 1"),
        ("--max-no-answer", 0 <= args.max_no_answer <= 1, "is from 0 to 1"),
        ("--jobs", args.jobs >= 1, "is at least 1"),
        ("--max-requests", args.max_requests is None or args.max_requests >= 0, "is at least 0"),
        ("--max-output-tokens", args.max_output_tokens >= 1, "is at least 1"),
        ("--deadline", args.deadline is None or 0 < args.deadline < math.inf,
         "is a number of seconds above 0"),
    ]
    for option, ok, rule in checks:
        if not ok:
            raise TriggerError(f"{option} {rule}")
    try:
        policy = Policy(args.timeout, args.call_deadline, args.retries, args.max_wait)
    except SetupError as exc:
        raise TriggerError(f"--timeout, --call-deadline, --max-wait, --retries: {exc}") from None
    return policy, Gate(args.alpha, args.max_unexpected_load_increase, args.max_no_answer,
                        args.fail_on_inconclusive)


def _endpoints(options: list[str]) -> dict[str, Endpoint]:
    """The built-in endpoints, then each --endpoint. An error names an --endpoint by its
    position and quotes none of it: a key typed in by mistake would show."""
    endpoints = {name: Endpoint(name, wire, BaseURL.parse(url), key, cap)
                 for name, (wire, url, key, cap) in BUILT_IN_ENDPOINTS.items()}
    for n, option in enumerate(options, 1):
        try:
            endpoint = _endpoint(option)
        except SetupError as exc:
            raise TriggerError(f"endpoint {n}: {exc}") from None
        endpoints[endpoint.name] = endpoint
    return endpoints


def _endpoint(option: str) -> Endpoint:
    name, eq, rest = option.partition("=")
    wire, _, rest = rest.partition(",")
    url, *extras = rest.split(",")
    if not eq or not url:
        raise SetupError("an --endpoint is NAME=WIRE,URL[,key=VAR][,cap=FIELD]")
    if wire not in {w.value for w in Wire}:
        raise SetupError(f"the wire is one of {', '.join(w.value for w in Wire)}")
    given: dict[str, str] = {}
    for extra in extras:
        field, eq, value = extra.partition("=")
        if not eq or field not in ("key", "cap") or field in given:
            raise SetupError("after the URL come key=VAR and cap=FIELD, each at most once")
        given[field] = value
    return Endpoint(name, Wire(wire), BaseURL.parse(url), given.get("key"), given.get("cap"))


@dataclass(frozen=True)
class Router:
    ref: str  # ENDPOINT:MODEL, as given
    endpoint: Endpoint
    model: str


def _routers(refs: list[str], endpoints: dict[str, Endpoint]) -> list[Router]:
    routers: list[Router] = []
    for n, ref in enumerate(refs, 1):
        label, colon, model = ref.partition(":")  # the first ':' only: ollama:llama3:8b
        if not colon or not model:
            raise TriggerError(f"router {n}: a router is ENDPOINT:MODEL")
        if label not in endpoints:
            raise TriggerError(f"router {n}: unknown endpoint; known: "
                               f"{', '.join(sorted(BUILT_IN_ENDPOINTS))} and those --endpoint adds")
        if any(r.ref == ref for r in routers):
            raise TriggerError(f"router {n} repeats an earlier router")
        routers.append(Router(ref, endpoints[label], model))
    return routers


# -- inputs and trust ------------------------------------------------------------------------


def _inside(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:  # another drive, on Windows
        return False


def _trusted_root(given: Path | None) -> str:
    if given is not None:
        return os.path.realpath(given)
    # The same minimal git as the Hermes export: no key, no user or system config.
    top = hermes_source._git(Path.cwd(), "rev-parse", "--show-toplevel",
                             failure="the current directory is not in a git repository; pass "
                                     "--trusted-root")
    return os.path.realpath(top.decode("utf-8").strip())


def _link_below(path: Path, root: str) -> str | None:
    """The first component of `path` that is a symlink below `root`, or that leads into `root`
    from outside it. Components are taken as written, so `pr/../base` checks `pr`."""
    walked, below = Path(), False
    for part in (Path.cwd() / path).parts:
        walked /= part
        real = os.path.realpath(walked)
        if os.path.islink(walked) if below else (real != root and _inside(real, root)):
            return str(walked)
        below = below or real == root
    return None


def _check_paths(args, root: str) -> None:
    """Before anything is read: each arm root is a real directory path below the trusted root,
    with no link that could move its boundary into the other arm or elsewhere, and the two arms
    are disjoint; the run files resolve outside the trusted root."""
    arms = {}
    for option, path in (("--baseline", args.baseline), ("--candidate", args.candidate)):
        arms[option] = os.path.realpath(path)
        if not _inside(arms[option], root):
            raise TriggerError(f"{option} {path} resolves outside the trusted root {root}")
        link = _link_below(path, root)
        if link is not None:
            raise TriggerError(f"{option} {path}: {link} is a symlink; an arm root must be a "
                               f"path below the trusted root {root} without links")
    base, cand = arms["--baseline"], arms["--candidate"]
    if _inside(base, cand) or _inside(cand, base):
        raise TriggerError(f"the baseline and the candidate overlap: {base} and {cand}")
    for option, path in (("--out", args.out), ("--log", args.log)):
        if path is not None and _inside(os.path.realpath(path), root):
            raise TriggerError(f"{option} {path} must be outside the trusted root {root}")
    try:
        held = args.out.exists() and any(args.out.iterdir())
    except OSError as exc:
        raise TriggerError(f"--out {args.out}: {exc.strerror}") from None
    if args.resume and not (args.out / "manifest.json").is_file():
        raise TriggerError(f"--resume: {args.out} holds no run")
    if not args.resume and held:
        raise TriggerError(f"--out {args.out} is not empty; pass --resume to continue its run")


@dataclass(frozen=True)
class Request:
    id: str
    text: str
    expected: str | None  # None: a no-skill request
    group: tuple[str, str]  # ("group", name), or ("id", id) for a row without one


_REQUEST_FIELDS = {"id", "text", "expected", "group"}


class _RepeatedField(ValueError):
    pass


def _object(pairs: list[tuple[str, object]]) -> dict:
    """A JSON object whose names are distinct: json.loads keeps the last of a repeated one, and
    the earlier value would go unchecked."""
    row = dict(pairs)
    if len(row) != len(pairs):
        raise _RepeatedField
    return row


def _parse_requests(data: bytes) -> list[Request]:
    """The rows of a JSONL request file, each checked on its own."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise TriggerError("--requests is not UTF-8") from None
    requests = []
    # Split at \n only: str.splitlines also splits at U+2028, which a JSON string may hold.
    for n, line in enumerate(text.removesuffix("\n").split("\n"), 1):
        where = f"--requests line {n}"
        try:
            row = json.loads(line, object_pairs_hook=_object)
        except _RepeatedField:
            raise TriggerError(f"{where}: a field repeats") from None
        except ValueError:
            raise TriggerError(f"{where}: not JSON") from None
        if not isinstance(row, dict):
            raise TriggerError(f"{where}: not a JSON object")
        try:  # a \ud800 escape decodes to a lone surrogate, which no request can carry
            json.dumps(row, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:
            raise TriggerError(f"{where}: a string is not encodable as UTF-8") from None
        if set(row) - _REQUEST_FIELDS:
            raise TriggerError(f"{where}: unknown field; a row holds id, text, expected and group")
        expected, group = row.get("expected"), row.get("group")
        if not isinstance(row.get("id"), str) or not row["id"]:
            raise TriggerError(f"{where}: id is a non-empty string")
        if not isinstance(row.get("text"), str):
            raise TriggerError(f"{where}: text is a string")
        if not (isinstance(expected, list) and len(expected) <= 1
                and all(isinstance(e, str) for e in expected)):
            raise TriggerError(f"{where}: expected is a list of at most one skill name")
        if group is not None and (not isinstance(group, str) or not group):
            raise TriggerError(f"{where}: group is a non-empty string")
        requests.append(Request(row["id"], row["text"], expected[0] if expected else None,
                                ("group", group) if group is not None else ("id", row["id"])))
    return requests


def _check_requests(requests: list[Request], skills: set[str], always_on: set[str]) -> None:
    """The rules across rows, against the skills both arms hold."""
    ids: set[str] = set()
    groups: dict[tuple[str, str], str | None] = {}
    for n, r in enumerate(requests, 1):
        where = f"--requests line {n}"
        if r.id in ids:
            raise TriggerError(f"{where}: the id {r.id!r} repeats")
        ids.add(r.id)
        if r.expected is not None and r.expected not in skills:
            raise TriggerError(f"{where}: expected {r.expected!r} is not a skill in both arms")
        if r.expected in always_on:
            raise TriggerError(f"{where}: expected {r.expected!r} is always-on")
        if groups.setdefault(r.group, r.expected) != r.expected:
            raise TriggerError(f"{where}: the group {r.group[1]!r} mixes expected skills")
    if all(r.expected is None for r in requests):
        raise TriggerError("--requests holds no should-load request")
    if all(r.expected is not None for r in requests):
        raise TriggerError("--requests holds no no-skill request")


@dataclass(frozen=True)
class Listed:
    """A skill the index lists, keyed by its name."""
    folder: str  # below the arm root, '.' for the root
    category: str
    description: str


@dataclass(frozen=True)
class Quarantined:
    """A skill Hermes's scan hides, keyed by its folder path: Hermes never reads its name."""
    folder: str


@dataclass(frozen=True)
class Arm:
    index: str  # the rendered index
    rows: dict[str, Listed | Quarantined]  # by key

    @property
    def quarantined(self) -> list[str]:
        return sorted(row.folder for row in self.rows.values() if isinstance(row, Quarantined))


def _render_arm(arm: str, root: Path, hermes: HermesSource, python: str) -> Arm:
    """The index Hermes shows for `root`, and its skills by key."""
    with snapshot(root) as snap:
        scan = quarantined(snap, hermes, python)
        skills = read_skills(scan)
    rows: dict[str, Listed | Quarantined] = {
        s.name: Listed(s.path.rpartition("/")[0] or ".", s.category, s.description) for s in skills}
    for path in scan.hidden:
        folder = path.rpartition("/")[0] or "."
        if folder in rows:
            raise TriggerError(f"in the {arm}, {folder!r} is the folder of a quarantined skill and "
                               f"the name of the skill in {rows[folder].folder}; a request could "
                               "not tell them apart")
        rows[folder] = Quarantined(folder)
    return Arm(render_index(skills), rows)


@dataclass(frozen=True)
class Skill:
    """A skill as both arms hold it, under one key."""
    baseline: Listed | Quarantined
    candidate: Listed | Quarantined

    @property
    def changed(self) -> bool:
        """Whether its index row changed: a description, a category, or whether it is shown."""
        return _shown(self.baseline) != _shown(self.candidate)

    @property
    def quarantine_change(self) -> str | None:
        if isinstance(self.baseline, Listed) and isinstance(self.candidate, Quarantined):
            return "quarantined in candidate"
        if isinstance(self.baseline, Quarantined) and isinstance(self.candidate, Listed):
            return "listed in candidate"
        return None


def _shown(row: Listed | Quarantined) -> tuple[str, str] | None:
    return (row.category, row.description) if isinstance(row, Listed) else None


def _pair(base: Arm, cand: Arm) -> dict[str, Skill]:
    """The skills of the two arms, matched by key. A skill listed in one arm and quarantined in
    the other is matched by its folder and keyed by its name. A key that names a listed skill
    in one arm and a quarantined folder elsewhere in the other is refused: it is ambiguous."""
    skills: dict[str, Skill] = {}
    for key in base.rows.keys() & cand.rows.keys():
        b, c = base.rows[key], cand.rows[key]
        if b.folder != c.folder and isinstance(b, Quarantined) != isinstance(c, Quarantined):
            listed, hidden = (("baseline", b), ("candidate", c)) if isinstance(b, Listed) else (
                ("candidate", c), ("baseline", b))
            raise TriggerError(f"{key!r} is the name of the skill in {listed[1].folder} in the "
                               f"{listed[0]} and the folder of a quarantined skill in the "
                               f"{hidden[0]}; a request could not tell them apart")
        skills[key] = Skill(b, c)
    only = {arm: {k: r for k, r in rows.items() if k not in skills}
            for arm, rows in (("baseline", base.rows), ("candidate", cand.rows))}
    by_folder = {row.folder: key for key, row in only["candidate"].items()}
    for key, b in list(only["baseline"].items()):
        ckey = by_folder.get(b.folder)
        c = only["candidate"].get(ckey) if ckey is not None else None
        if c is not None and isinstance(b, Listed) != isinstance(c, Listed):
            name = key if isinstance(b, Listed) else ckey
            skills[name] = Skill(b, c)
            del only["baseline"][key], only["candidate"][ckey]
    if only["baseline"] or only["candidate"]:
        raise TriggerError(f"the arms do not hold the same skills: only in the baseline: "
                           f"{sorted(only['baseline'])}; only in the candidate: "
                           f"{sorted(only['candidate'])}")
    return skills


# -- calls -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Call:
    router: Router
    arm: str
    request: Request
    repeat: int  # from 0

    @property
    def name(self) -> str:
        """The stored call's file name: the SHA-256 of its identity as canonical JSON."""
        identity = {"router": self.router.ref, "arm": self.arm, "request": self.request.id,
                    "repeat": self.repeat}
        canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest() + ".json"


def _plan(requests: list[Request], routers: list[Router], repeats: int) -> list[Call]:
    """Each (request, repeat, router) runs both arms back to back; the first arm alternates with
    the request's index plus the repeat, so drift at the provider hits both arms alike."""
    calls = []
    for i, request in enumerate(requests):
        for k in range(repeats):
            first, second = ARMS[(i + k) % 2], ARMS[1 - (i + k) % 2]
            for router in routers:
                calls += [Call(router, first, request, k), Call(router, second, request, k)]
    return calls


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


def _holds_key(text: str, keyring: Keyring, depth: int = 3) -> bool:
    """Whether `text` holds a loaded key, in any case: as written, or in a JSON string literal
    in it once decoded, and so on in the decoded text, `depth` levels down. A reply can quote
    JSON that quotes JSON, and each level escapes a key's quotes and backslashes again."""
    return keyring.holds_key(text) or depth > 0 and any(
        _holds_key(literal, keyring, depth - 1) for literal in _literals(text))


def _serialize(value, keyring: Keyring, form: Literal["line", "record", "document"]) -> str:
    """The one way to a run file, the log or a stream: a "line" through lint's plain(), or JSON
    on one line ("record") or indented ("document") with every '#', which JSON text holds only
    inside strings, written as an escape, so no '##[' or '##vso[' appears; with a newline.
    Raises KeyInOutput if the text, or the line before plain() escaped it, holds a loaded key."""
    if form == "line":
        text = plain(value) + "\n"
    else:
        text = json.dumps(value, ensure_ascii=True, indent=1 if form == "document" else None)
        text = text.replace("#", "\\u0023") + "\n"
    if _holds_key(text, keyring) or form == "line" and _holds_key(value, keyring):
        raise KeyInOutput(f"a {form} about to be written holds a loaded key")
    return text


# Windows: no newline translation below Python's own.
_NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
_APPEND = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)


def _write(path: Path, text: str) -> None:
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
            raise TriggerError(f"{path} exists: another invocation is using this run, or one "
                               f"stopped before removing it; if none is running, delete "
                               f"{path}") from None
        try:
            if fresh and any(p.name != LOCK for p in self.out.iterdir()):
                raise TriggerError(f"--out {self.out} is not empty; pass --resume to continue "
                                   "its run")
            yield
        finally:
            path.unlink()

    def create(self, manifest: dict) -> None:
        self.calls.mkdir(mode=0o700, exist_ok=True)
        _write(self.out / "manifest.json", _serialize(manifest, self.keyring, "document"))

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
        _append(self.out / "attempts.jsonl", _serialize(line, self.keyring, "record"))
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
                _append(self._log, _serialize({"router": call.router.ref, "arm": call.arm,
                                               "request": call.request.id, "repeat": call.repeat,
                                               "body": body}, self.keyring, "record"))

    def store(self, call: Call, record: dict) -> None:
        """A record that holds a loaded key, in any field and in any form _serialize finds, is
        stored as KEY_RECORD: the reply is untrusted, and the key can be in its text, names,
        model or token counts, quoted in JSON any number of times."""
        try:
            text = _serialize(record, self.keyring, "record")
        except KeyInOutput:
            text = _serialize(KEY_RECORD, self.keyring, "record")
        _write(self.calls / call.name, text)

    def records(self, calls: list[Call]) -> dict[str, dict]:
        stored = self.stored()
        return {c.name: json.loads((self.calls / c.name).read_text(encoding="utf-8"))
                for c in calls if c.name in stored}


def _record(outcome: Outcome) -> dict:
    """The stored call, as the reply gave it; it is scored as stored (see RunFiles.store)."""
    usage = outcome.usage
    return {"outcome": outcome.kind.value, "text": outcome.text,
            "skills": None if outcome.value is None else list(outcome.value),
            "usage": {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens},
            "model": outcome.model}


def _send(calls: list[Call], clients: dict[str, Client], system: dict[str, str], files: RunFiles,
          jobs: int, max_output_tokens: int) -> list[tuple[Call, Exception]]:
    """Send `calls`, `jobs` at once, storing each answer. The first error, of a call or of a
    run file, stops the run: no call starts after it. Returns the errors, in the order they
    happened."""
    errors: list[tuple[Call, Exception]] = []
    lock, stop = threading.Lock(), threading.Event()

    def work(call: Call) -> None:
        if stop.is_set():
            return
        router, prompt = call.router, (system[call.arm], call.request.text)
        try:
            files.log(call, request_body(router.endpoint.wire, router.model, *prompt,
                                         router.endpoint.cap, max_output_tokens))
            files.store(call, _record(clients[router.ref].call(*prompt, parse_skills)))
        except (LLMError, OSError) as exc:
            with lock:
                errors.append((call, exc))
                stop.set()

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(work, calls))
    return errors


# -- scoring and the gate --------------------------------------------------------------------


def sign_test(wins: int, losses: int) -> Fraction:
    """The one-sided exact sign test for "the candidate loses more often than it wins": the
    chance of at least `losses` losses in wins + losses fair coin flips."""
    d = wins + losses
    return Fraction(sum(math.comb(d, j) for j in range(losses, d + 1)), 2 ** d)


def _score(router: Router, requests: list[Request], repeats: int, records: dict[str, dict],
           always_on: set[str], changed: dict[str, bool], gate: Gate) -> dict:
    should = [(r, r.expected) for r in requests if r.expected is not None]  # (request, its skill)
    hit: dict[str, dict[str, bool]] = {arm: {} for arm in ARMS}
    arms, load, silent = {}, {}, {}
    for arm in ARMS:
        n = {"should": 0, "none": 0, "extra_should": 0, "extra_none": 0, "answered": 0, "loaded": 0}
        no_answer = dict.fromkeys(NO_ANSWER, 0)
        for r in requests:
            hits = 0
            for k in range(repeats):
                record = records[Call(router, arm, r, k).name]
                answered = record["outcome"] == Kind.ANSWER.value
                # A no answer is not a hit and loads nothing.
                loaded = set(record["skills"]) if answered else set()
                if answered:
                    n["answered"] += 1
                    n["loaded"] += len(loaded)
                else:
                    no_answer[record["outcome"]] += 1
                unexpected = bool(loaded - {r.expected} - always_on)
                if r.expected is not None:
                    n["should"] += 1
                    n["extra_should"] += unexpected
                    hits += r.expected in loaded
                else:
                    n["none"] += 1
                    n["extra_none"] += unexpected
            if r.expected is not None:
                hit[arm][r.id] = 2 * hits > repeats  # a majority of the repeats
        calls = n["should"] + n["none"]
        # The gate compares these exactly; the report shows them as floats.
        load[arm] = {"should_load": Fraction(n["extra_should"], n["should"]),
                     "no_skill": Fraction(n["extra_none"], n["none"])}
        silent[arm] = Fraction(sum(no_answer.values()), calls)
        arms[arm] = {
            "hit_rate": sum(hit[arm].values()) / len(should),
            "unexpected_load": {kind: float(share) for kind, share in load[arm].items()},
            "no_answer": {kind.removeprefix("no answer: "): count / calls
                          for kind, count in no_answer.items()},
            "no_answer_rate": float(silent[arm]),
            "mean_skills": n["loaded"] / n["answered"] if n["answered"] else None,
        }
    table = {key: {"skill": key, "changed": changed[key], "should_load": 0,
                   "hits": dict.fromkeys(ARMS, 0), "wins": 0, "losses": 0}
             for key in sorted(changed)}
    groups: dict[tuple[str, str], list[Request]] = {}
    for r, skill in should:
        groups.setdefault(r.group, []).append(r)
        table[skill]["should_load"] += 1
        for arm in ARMS:
            table[skill]["hits"][arm] += hit[arm][r.id]
    wins = losses = 0
    for members in groups.values():
        base, cand = (sum(hit[arm][r.id] for r in members) for arm in ARMS)
        row = table[str(members[0].expected)]  # a group holds one expected skill
        if cand > base:
            wins, row["wins"] = wins + 1, row["wins"] + 1
        elif base > cand:
            losses, row["losses"] = losses + 1, row["losses"] + 1
    d, p = wins + losses, sign_test(wins, losses)
    rise = max(load["candidate"][kind] - load["baseline"][kind] for kind in load["baseline"])
    if (p < gate.alpha or rise > gate.max_unexpected_load_increase
            or any(silent[arm] > gate.max_no_answer for arm in ARMS)):
        verdict = "regression"
    elif Fraction(1, 2 ** d) >= gate.alpha or any(row["changed"] and not row["should_load"]
                                       for row in table.values()):
        verdict = "inconclusive"
    else:
        verdict = "pass"
    return {
        "router": router.ref, "verdict": verdict, "arms": arms,
        "paired": {"wins": wins, "losses": losses, "ties": len(groups) - d, "d": d,
                   "p_value": float(p)},
        "skills": list(table.values()),
        "requests": [{"id": r.id, **{arm: hit[arm][r.id] for arm in ARMS}} for r, _ in should],
        "lost": [r.id for r, _ in should if hit["baseline"][r.id] and not hit["candidate"][r.id]],
    }


def _accounting(routers: list[Router], plan: list[Call], records: dict[str, dict],
                unanswered: list[Call], files: RunFiles) -> list[dict]:
    total = files.attempts_total()
    rows = []
    for router in routers:
        mine = [records[c.name] for c in plan if c.router == router and c.name in records]
        # A call stored without its reply (KEY_IN_REPLY) has unknown usage.
        usage = [r.get("usage", {"input_tokens": None, "output_tokens": None}) for r in mine]
        rows.append({
            "router": router.ref,
            "planned": sum(c.router == router for c in plan), "stored": len(mine),
            "unanswered": sum(c.router == router for c in unanswered),
            "attempts": {"this_run": files.sent.get(router.ref, 0),
                         "total": total.get(router.ref, 0)},
            "prompt_tokens": sum(u["input_tokens"] or 0 for u in usage),
            "completion_tokens": sum(u["output_tokens"] or 0 for u in usage),
            "usage_unknown": sum(None in (u["input_tokens"], u["output_tokens"]) for u in usage),
            "models": sorted({r["model"] for r in mine if r.get("model") is not None}),
        })
    return rows


# -- output ----------------------------------------------------------------------------------


def _say(lines: list[str], keyring: Keyring, stream) -> None:
    """The lines, each through _serialize, all of them before the first is written. Every line
    starts with fixed text, so none starts with '::'."""
    stream.write("".join([_serialize(line, keyring, "line") for line in lines]))


def _rate(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.3f}"


def _text_report(doc: dict) -> list[str]:
    lines = [f"Hermes commit: {doc['hermes_commit']}"]
    for arm in ARMS:
        if doc["quarantined"][arm]:
            lines.append(f"quarantined in the {arm}: {', '.join(doc['quarantined'][arm])}")
    lines += [f"skill {c['skill']} ({c['folder']}): {c['change']}"
              for c in doc["quarantine_changes"]]
    for r in doc.get("routers", []):
        lines.append(f"router {r['router']}: verdict {r['verdict']}")
        for arm in ARMS:
            a = r["arms"][arm]
            no_answer = ", ".join(f"{kind} {_rate(v)}" for kind, v in a["no_answer"].items())
            load = a["unexpected_load"]
            lines.append(f"  {arm}: hit rate {_rate(a['hit_rate'])}; unexpected load on "
                         f"should-load {_rate(load['should_load'])}, on no-skill "
                         f"{_rate(load['no_skill'])}; no answer: {no_answer}; "
                         f"skills per answer {_rate(a['mean_skills'])}")
        pair = r["paired"]
        lines.append(f"  paired: {pair['wins']} wins, {pair['losses']} losses, "
                     f"{pair['ties']} ties, D={pair['d']}, p={pair['p_value']:.4g}")
        for row in r["skills"]:
            hits = row["hits"]
            lines.append(f"  skill {row['skill']}: {'changed' if row['changed'] else 'unchanged'}, "
                         f"{row['should_load']} should-load requests, hits "
                         f"{hits['baseline']} -> {hits['candidate']}, {row['wins']} wins, "
                         f"{row['losses']} losses")
        lines += [f"  lost: {request_id}" for request_id in r["lost"]]
    lines.append(f"verdict: {doc['verdict']}")
    return lines


def _accounting_lines(rows: list[dict]) -> list[str]:
    lines = []
    for a in rows:
        lines.append(f"router {a['router']}: {a['planned']} calls planned, {a['stored']} stored, "
                     f"{a['unanswered']} unanswered; {a['attempts']['this_run']} attempts in this "
                     f"run, {a['attempts']['total']} in all; {a['prompt_tokens']} prompt and "
                     f"{a['completion_tokens']} completion tokens, {a['usage_unknown']} calls with "
                     "unknown usage")
        if a["models"]:
            changed = " (changed during the run)" if len(a["models"]) > 1 else ""
            lines.append(f"router {a['router']}: returned models {', '.join(a['models'])}{changed}")
    return lines


def _emit(doc: dict, fmt: str, keyring: Keyring) -> None:
    if fmt == "json":
        sys.stdout.write(_serialize(doc, keyring, "document"))
    else:
        _say(_text_report(doc), keyring, sys.stdout)


# -- the run ---------------------------------------------------------------------------------


def _render(args, requests: list[Request]) -> tuple[dict[str, Arm], dict[str, Skill]]:
    """Each arm's index, after Hermes's scan, and the skills of both arms, which the requests
    must name."""
    hermes = HermesSource.at_pin(args.hermes_src)
    arms = {arm: _render_arm(arm, getattr(args, arm), hermes, args.hermes_python) for arm in ARMS}
    skills = _pair(arms["baseline"], arms["candidate"])
    _check_requests(requests, set(skills), set(args.always_on))
    return arms, skills


def _clients(args, routers: list[Router], keyring: Keyring, policy: Policy,
             files: RunFiles) -> dict[str, Client]:
    """One client per router. Every key is loaded first: the first client freezes the keyring."""
    for n, router in enumerate(routers, 1):
        if router.endpoint.key_variable is not None:
            try:
                keyring.load(router.endpoint.key_variable)
            except SetupError as exc:
                raise TriggerError(f"router {n}: {exc}") from None
    attempts = Attempts(args.max_requests, log=files.attempt)
    clients = {}
    for n, router in enumerate(routers, 1):
        try:
            clients[router.ref] = Client(router.endpoint, router.model, keyring, attempts, policy,
                                         args.max_output_tokens)
        except SetupError as exc:
            raise TriggerError(f"router {n}: {exc}") from None
    return clients


def _check_inputs(args, requests: list[Request], arms: dict[str, Arm], keyring: Keyring) -> None:
    """Before the run is created, no input that can reach a file or the output holds a loaded
    key: such output raises (see _serialize), and a setting with the key replaced could not be
    told from one spelled '***'. Errors name the input, never its text."""
    inputs = [(f"--{name.replace('_', '-')}", value) for name, value in vars(args).items()]
    inputs.append(("the request file", [vars(r) for r in requests]))
    inputs += [(f"the {arm} skills", [arms[arm].index, {key: vars(row) for key, row in
                                                       arms[arm].rows.items()}]) for arm in ARMS]
    for what, value in inputs:
        if _holds_key(json.dumps(value, ensure_ascii=True, default=str), keyring):
            raise TriggerError(f"{what} holds a loaded key")


def _manifest(args, gate: Gate, arms: dict[str, Arm], skills: dict[str, Skill],
              request_bytes: bytes, routers: list[Router], clients: dict[str, Client]) -> dict:
    """Everything that decides a call or the verdict: a run resumes only with all of it equal.
    The skill rows count, not only the prompts: a category the index does not print still
    decides whether a skill changed."""
    return {
        "format": FORMAT, "skillchecker": version("skillchecker"),
        "hermes_commit": hermes_source.HERMES_COMMIT,
        "scanner_version": hermes_source.HERMES_SCANNER_VERSION,
        "index_sha256": {arm: _sha256(arms[arm].index.encode("utf-8")) for arm in ARMS},
        "skills": [{"skill": key, "changed": skills[key].changed,
                    **{arm: {"quarantined": isinstance(row, Quarantined), **vars(row)}
                       for arm, row in (("baseline", skills[key].baseline),
                                        ("candidate", skills[key].candidate))}}
                   for key in sorted(skills)],
        "requests_sha256": _sha256(request_bytes),
        "always_on": sorted(set(args.always_on)),
        "routers": [{"router": r.ref, "wire": r.endpoint.wire.value,
                     "base_url": r.endpoint.base_url.url, "cap_field": r.endpoint.cap,
                     "headers": list(clients[r.ref].header_names)} for r in routers],
        "max_output_tokens": args.max_output_tokens, "repeats": args.repeats,
        "gate": {"alpha": str(gate.alpha),  # exact, as a fraction such as "1/20"
                 "max_unexpected_load_increase": str(gate.max_unexpected_load_increase),
                 "max_no_answer": str(gate.max_no_answer),
                 "fail_on_inconclusive": gate.fail_on_inconclusive},
    }


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _finish_early(args, files: RunFiles, doc: dict) -> None:
    """The report of a run that ends before any call. A dry run writes nothing."""
    if not args.dry_run:
        with files.lock(fresh=True):
            _write(args.out / "trigger.json", _serialize(doc, files.keyring, "document"))
    _emit(doc, args.format, files.keyring)


def _trigger(args, keyring: Keyring, started: float) -> int:
    policy, gate = _settings(args)
    routers = _routers(args.router, _endpoints(args.endpoint))
    root = _trusted_root(args.trusted_root)
    _check_paths(args, root)
    try:
        request_bytes = args.requests.read_bytes()
    except OSError as exc:
        raise TriggerError(f"--requests {args.requests}: {exc.strerror}") from None
    requests = _parse_requests(request_bytes)
    arms, skills = _render(args, requests)
    changed = {key: skill.changed for key, skill in skills.items()}
    head = {"format": FORMAT, "hermes_commit": hermes_source.HERMES_COMMIT,
            "quarantined": {arm: arms[arm].quarantined for arm in ARMS},
            "quarantine_changes": [
                {"skill": key, "folder": skills[key].baseline.folder,
                 "change": skills[key].quarantine_change}
                for key in sorted(skills) if skills[key].quarantine_change is not None]}
    # Neither shortcut reads a key or sends a call; each writes trigger.json alone, with its
    # reason. A resumed run takes neither: its manifest must match first, and a mismatch exits 2.
    deadline_at = None if args.deadline is None else started + args.deadline
    files = RunFiles(args.out, keyring, deadline_at, args.log)
    if not args.resume and any(c["change"] == "quarantined in candidate"
                               for c in head["quarantine_changes"]):
        # The host would hide a skill it lists today, whatever the routers answer.
        _finish_early(args, files, {
            **head, "complete": True, "verdict": "regression",
            "reason": "a listed skill is quarantined in the candidate",
            "skills": [{"skill": key, "changed": changed[key]} for key in sorted(changed)]})
        return 1
    if not args.resume and arms["baseline"].index == arms["candidate"].index:
        _finish_early(args, files, {
            **head, "complete": True, "verdict": "no visible change",
            "reason": "the rendered indexes are identical",
            "skills": [{"skill": key, "changed": False} for key in sorted(changed)]})
        return 0

    clients = _clients(args, routers, keyring, policy, files)
    _check_inputs(args, requests, arms, keyring)
    manifest = _manifest(args, gate, arms, skills, request_bytes, routers, clients)
    if args.resume:
        stored = json.loads((args.out / "manifest.json").read_text(encoding="utf-8"))
        if stored != json.loads(_serialize(manifest, keyring, "document")):
            raise TriggerError(f"--resume: the manifest in {args.out} does not match this run's "
                               "inputs; start a new run in an empty --out")
    # From planning to the report, this invocation alone holds the run. A dry run writes
    # nothing, so it takes no lock.
    with contextlib.nullcontext() if args.dry_run else files.lock(fresh=not args.resume):
        plan = _plan(requests, routers, args.repeats)
        done = files.stored()
        to_send = [c for c in plan if c.name not in done]
        if args.max_requests is not None and len(to_send) > args.max_requests:
            raise TriggerError(f"{len(to_send)} calls are not yet stored, more than "
                               f"--max-requests {args.max_requests}")
        system = {arm: f"{arms[arm].index}\n\n{INSTRUCTION}" for arm in ARMS}
        hosts = {r.endpoint.base_url.host: 0 for r in routers}
        for c in to_send:
            hosts[c.router.endpoint.base_url.host] += 1
        ceiling = "none" if args.max_requests is None else args.max_requests
        _say([f"{host}: {n} calls planned" for host, n in hosts.items()]
             + [f"request ceiling: {ceiling}"], keyring, sys.stderr)
        if args.dry_run:
            first = (to_send or plan)[0]
            _say([f"first call: router {first.router.ref}, {first.arm}"]
                 + [f"system | {line}" for line in system[first.arm].split("\n")]
                 + [f"user | {line}" for line in first.request.text.split("\n")],
                 keyring, sys.stderr)
            return 0

        if not args.resume:
            files.create(manifest)
        errors = _send(to_send, clients, system, files, args.jobs, args.max_output_tokens)
        records = files.records(plan)
        unanswered = [c for c, exc in errors if isinstance(exc, (ProtocolError, TransportError))]
        accounting = _accounting(routers, plan, records, unanswered, files)
        _say(_accounting_lines(accounting), keyring, sys.stderr)
        if errors:
            _write(args.out / "trigger.json", _serialize({
                **head, "complete": False, "verdict": None, "manifest": manifest,
                "accounting": accounting}, keyring, "document"))
            call, exc = errors[0]
            raise TriggerError(f"router {routers.index(call.router) + 1}: {exc}; {len(records)} "
                               f"of {len(plan)} calls stored; continue with --resume")
        always_on = set(args.always_on)
        results = [_score(r, requests, args.repeats, records, always_on, changed, gate)
                   for r in routers]
        verdict = min((r["verdict"] for r in results), key=VERDICTS.index)
        doc = {**head, "complete": True, "verdict": verdict, "manifest": manifest,
               "routers": results, "accounting": accounting}
        _write(args.out / "trigger.json", _serialize(doc, keyring, "document"))
        _emit(doc, args.format, keyring)
        if verdict == "regression" or (verdict == "inconclusive" and gate.fail_on_inconclusive):
            return 1
        return 0


def main(argv: list[str]) -> int:
    """`skillchecker eval ...`: 0 pass, 1 gate failed, 2 error."""
    started = time.monotonic()
    args = _parser().parse_args(argv)
    keyring = Keyring()
    try:
        return _trigger(args, keyring, started)
    except (TriggerError, LLMError, HermesIndexError, OSError) as exc:  # OSError: a run file
        message = keyring.clean(exc)
    # Outside the except block: a KeyInOutput raised here does not chain to the error.
    _say([f"skillchecker: {message}"], keyring, sys.stderr)
    return 2
