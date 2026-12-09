"""Domain types: rules, host profiles, the repository config and findings."""
import hashlib
from dataclasses import dataclass
from enum import Enum
from pathlib import Path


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


def line_anchor(lines: list[str], line: int | None, detail: str) -> str:
    """The fingerprint anchor of a finding by default: the text of its line and its detail."""
    text = lines[line - 1].strip() if line is not None and line <= len(lines) else ""
    return f"{text}\0{detail}"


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
             anchor: str | None = None, size: int | None = None) -> "Finding":
        """`anchor` is what the fingerprint hashes besides the rule, path and host; by default
        the text of the line and the detail. Not the line number, so a baseline entry survives
        edits above the finding; the detail, so two findings on one line stay apart."""
        if anchor is None:
            anchor = line_anchor(lines, line, detail)
        # surrogateescape: a POSIX file name may hold bytes that are not UTF-8.
        key = "\0".join((rule.id, path, rule.host, anchor)).encode("utf-8", "surrogateescape")
        digest = hashlib.sha256(key).hexdigest()
        message = f"{rule.message}: {detail}" if detail else rule.message
        return Finding(rule.id, path, line, rule.host, rule.severity, rule.source, message,
                       digest[:16], size)

    def to_dict(self) -> dict:
        return {"id": self.id, "path": self.path, "line": self.line, "host": self.host,
                "severity": self.severity.value, "source": self.source, "message": self.message,
                "fingerprint": self.fingerprint}

    def sort_key(self) -> tuple:
        return (self.path, self.line or 0, self.host, self.id, self.message)
