"""Domain types: rules, host profiles, the repository config and findings."""
import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, NamedTuple

from jsonschema.protocols import Validator


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class Rule:
    id: str
    host: str  # a host profile name, or "repo" for repository rules
    severity: Severity
    source: str
    message: str
    check: dict | None  # None: raised by the kind's JSON Schema through x-rule
    # The validator of a `schema` check, built once when the rule is loaded; else None.
    validator: Validator | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        schema = bool(self.check) and self.check["type"] == "schema"
        if schema != (self.validator is not None) or \
                schema and self.validator.schema is not self.check["schema"]:
            raise ValueError(f"rule {self.id}: a validator goes with a schema check, and only "
                             "with the schema it was built from")


@dataclass(frozen=True)
class KindProfile:
    kind: str  # the file kind it checks
    schema: dict | None
    rules: tuple[Rule, ...]
    skip_in_plugin: tuple[str, ...] = ()  # globs from a plugin root of files these rules skip
    paths: tuple[str, ...] = ()  # globs, as in-root roots, of the files it checks; () is all
    parser: str | None = None  # a key of frontmatter.PARSERS for this kind; None: the host's


@dataclass(frozen=True)
class KindGlobs:
    globs: tuple[str, ...]  # a file has the kind when one of these matches it
    exclude: tuple[str, ...] = ()  # and none of these does
    plugin_agents: bool = False  # also the files a Claude Code plugin loads as subagents


@dataclass(frozen=True)
class HostProfile:
    host: str
    kinds: dict[str, KindProfile]  # ordered: a file gets the first entry that checks it
    parser: str = "pyyaml"  # a key of frontmatter.PARSERS: the YAML parser the host uses


@dataclass(frozen=True)
class RepoConfig:
    hosts: tuple[str, ...]
    host_dirs: tuple[Path, ...]  # like the baseline, relative to the config file's directory
    kinds: dict[str, KindGlobs]  # ordered: the first matching kind wins
    allowed_keys: dict[str, frozenset[str]]
    host_roots: dict[str, tuple[str, ...]]  # host profile -> more roots of its in-root rules
    rules: dict[str, tuple[Rule, ...]]  # kind -> repository rules
    baseline: Path | None
    # Where the config's own files (host-dirs, baseline) must be: the lint root when the
    # checkout supplies the config, None when the user names it with --config.
    data_root: Path | None = None
    # The top-level exclude, already in each kind's `exclude`; kept apart to prune the walk.
    exclude: tuple[str, ...] = ()


class LineAnchor(NamedTuple):
    """The fingerprint anchor of a finding by default: its line, which the fingerprint hashes
    stripped, and its detail. They are not joined, so that the findings of one rule on one long
    line hash the line once (see Finding.make)."""
    line: str
    detail: str


def line_anchor(lines: list[str], line: int | None, detail: str) -> LineAnchor:
    return LineAnchor(lines[line - 1] if line is not None and line <= len(lines) else "", detail)


class _Same:
    """A key equal only to a key for the same object, so a line of up to 1 MiB is found without
    reading it, and two equal lines are not compared."""
    __slots__ = ("value",)

    def __init__(self, value: str) -> None:
        self.value = value

    def __hash__(self) -> int:
        return id(self.value)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Same) and other.value is self.value


# [(rule id, path, host, line) -> the hash of the fingerprint key up to the detail, copied for
# each finding and never updated] inside hashing_lines_once; [None] after it, as a context
# copied inside it sees; None outside it.
_LINE_DIGESTS: ContextVar[list | None] = ContextVar("line_digests", default=None)


@contextmanager
def hashing_lines_once() -> Iterator[None]:
    """Inside, a rule's findings on one long line hash the line once, as a line may hold
    thousands of findings. The lines stay referenced until forget_lines or the end of the
    block."""
    box: list = [{}]
    token = _LINE_DIGESTS.set(box)
    try:
        yield
    finally:
        box[0] = None  # closed for a context copied inside the block too
        _LINE_DIGESTS.reset(token)


def forget_lines() -> None:
    """Drop the hashes and the lines they hold, as when the next file starts."""
    if (box := _LINE_DIGESTS.get()) is not None and box[0] is not None:
        box[0].clear()


# The shortest line whose hash hashing_lines_once keeps. Hashing a shorter line again costs
# about as much as looking its hash up, and a file may have a finding on each of thousands of
# such lines, or many findings with no line, whose line is empty.
LONG_LINE = 1024  # characters


def _line_digest(rule_id: str, path: str, host: str, line: str) -> Any:  # a hashlib state
    box = _LINE_DIGESTS.get()
    digests = None if box is None or len(line) < LONG_LINE else box[0]
    key = (str(rule_id), str(path), str(host), _Same(line))  # by text, as joined
    if digests is None or (state := digests.get(key)) is None:
        state = hashlib.sha256("\0".join((rule_id, path, host, f"{line.strip()}", ""))
                               .encode("utf-8", "surrogateescape"))
        if digests is not None:
            digests[key] = state
    return state.copy()


@dataclass(frozen=True)
class Finding:
    id: str
    path: str
    line: int | None
    host: str
    severity: Severity
    source: str
    message: str
    fingerprint: str
    # A size limit's measured size, in the limit's unit (lines, bytes): a baseline entry with a
    # size accepts the finding up to it. Not hashed, so an entry survives edits to the file.
    size: int | None = None

    @staticmethod
    def make(rule: Rule, path: str, line: int | None, lines: list[str], detail: str = "",
             anchor: str | LineAnchor | None = None, size: int | None = None) -> "Finding":
        """`anchor` is what the fingerprint hashes besides the rule, path and host; by default
        the text of the line and the detail. Not the line number, so a baseline entry survives
        edits above the finding; the detail, so two findings on one line stay apart."""
        if anchor is None:
            anchor = line_anchor(lines, line, detail)
        # surrogateescape: a POSIX file name may hold bytes that are not UTF-8.
        try:
            if isinstance(anchor, LineAnchor):  # the same key as the text and detail joined by \0
                state = _line_digest(rule.id, path, rule.host, anchor.line)
                state.update(f"{anchor.detail}".encode("utf-8", "surrogateescape"))  # as joined
            else:
                state = hashlib.sha256("\0".join((rule.id, path, rule.host, anchor))
                                       .encode("utf-8", "surrogateescape"))
        except UnicodeEncodeError:
            # A YAML escape can give a lone surrogate surrogateescape does not cover, such as
            # "\uD800"; only then, surrogatepass encodes the key, so no fingerprint that could
            # be computed before changes. Its bytes can equal another key's (ED A0 80 is also
            # "\uDCED\uDCA0\uDC80" escaped), so they follow 0xFF, which never starts the other
            # branch's: a rule id is ASCII.
            parts = ((anchor.line.strip(), anchor.detail) if isinstance(anchor, LineAnchor)
                     else (anchor,))
            state = hashlib.sha256(b"\xff" + "\0".join((rule.id, path, rule.host, *parts))
                                   .encode("utf-8", "surrogatepass"))
        digest = state.hexdigest()
        message = f"{rule.message}: {detail}" if detail else rule.message
        return Finding(rule.id, path, line, rule.host, rule.severity, rule.source, message,
                       digest[:16], size)

    def to_dict(self) -> dict:
        return {"id": self.id, "path": self.path, "line": self.line, "host": self.host,
                "severity": self.severity.value, "source": self.source, "message": self.message,
                "fingerprint": self.fingerprint}

    def sort_key(self) -> tuple:
        return (self.path, self.line or 0, self.host, self.id, self.message)
