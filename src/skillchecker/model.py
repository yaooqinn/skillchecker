"""Domain types: rules, host profiles, the repository config and findings."""
import hashlib
from collections import Counter
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path

from jsonschema.protocols import Validator

from .formats import FORMATS, SchemaValidator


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
    # The validator of a `schema` check, built from it once, when the rule is made; else None.
    validator: Validator | None = field(default=None, init=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.check and self.check["type"] == "schema":
            object.__setattr__(self, "validator", SchemaValidator(
                self.check["schema"], format_checker=FORMATS))


@dataclass(frozen=True)
class KindGlobs:
    globs: tuple[str, ...]  # a file has the kind when one of these matches it
    exclude: tuple[str, ...] = ()  # and none of these does
    skill_folders: bool = False  # also the files in or below a folder that holds a SKILL.md
    # also the files that a plugin of each (format of engine.PLUGIN_FORMATS, role) gives that
    # role: 'manifest' (the manifest the format reads for a plugin), 'agents' (the files it
    # loads as agents), 'mcp-servers' (the files its manifest, or a marketplace entry, names
    # in mcpServers) or 'marketplace' (the marketplace file it reads in a folder)
    plugin_files: frozenset[tuple[str, str]] = frozenset()


@dataclass(frozen=True)
class KindProfile:
    kind: str  # the file kind it checks
    schema: dict | None
    rules: tuple[Rule, ...]
    skip_in_plugin: tuple[str, ...] = ()  # globs from a plugin root of files these rules skip
    paths: KindGlobs | None = None  # the files it checks, matched as a kind's; None is all
    parser: str | None = None  # a key of frontmatter.PARSERS for this kind; None: the host's


@dataclass(frozen=True)
class HostProfile:
    host: str
    kinds: dict[str, KindProfile]  # ordered: for each of its kinds, a file gets the first entry
    # that checks it
    parser: str = "pyyaml"  # a key of frontmatter.PARSERS: the YAML parser the host uses


@dataclass(frozen=True)
class RepoConfig:
    hosts: tuple[str, ...]
    host_dirs: tuple[Path, ...]  # like the baseline, relative to the config file's directory
    kinds: dict[str, KindGlobs]  # a file gets every kind that matches it (#32), in this order
    allowed_keys: dict[str, frozenset[str]]
    host_roots: dict[str, tuple[str, ...]]  # host profile -> more roots of its in-root rules
    # A user location as the hosts' docs name it, such as ~ or ~/.copilot/skills -> the
    # folders of the lint root, as globs, that are each that location.
    user_dirs: dict[str, tuple[str, ...]]
    rules: dict[str, tuple[Rule, ...]]  # kind -> repository rules
    baseline: Path | None
    # Where the config's own files (host-dirs, baseline) must be: the lint root when the
    # checkout supplies the config, None when the user names it with --config.
    data_root: Path | None = None
    packs: tuple[str, ...] = ()  # the rule packs whose rules are in `rules`


@dataclass(frozen=True)
class Summary:
    """What a lint run checked, over every root; its findings are counted where they print."""
    files: dict[str, int]  # kind name -> files a selected rule or schema checked; every kind
    checked: int  # those files, a file of two kinds once
    hosts: tuple[str, ...]
    packs: tuple[str, ...]
    accepted: int  # findings a baseline hid


class Unmasked:
    """The detail of a finding whose message masks it, before masking: it tells apart findings
    that show alike (#133), such as two masked keys of one length on one line. Only its digest
    is kept (see Finding.identity), made once, so findings that share a detail, such as a long
    link target that many reference links use, hash it once (#333); no report holds either."""
    __slots__ = ("digest",)

    def __init__(self, text: str) -> None:
        self.digest = _identity(text)


def _identity(text: str) -> bytes:
    """What a finding keeps of its detail before masking. A digest, so a finding holds no copy
    of a detail its message hides, such as a link target that many reference links share.
    surrogatepass gives distinct texts distinct bytes, which surrogateescape does not."""
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest()


def _encode(text: str) -> bytes:
    """`text` as the fingerprints hash it. surrogateescape: a POSIX file name may hold bytes
    that are not UTF-8. A YAML escape can give a lone surrogate surrogateescape does not cover,
    such as "\\uD800"; only then, surrogatepass encodes it. Its bytes can equal another text's
    (ED A0 80 is also "\\uDCED\\uDCA0\\uDC80" escaped), so they follow 0xFF, which never starts
    the other branch's: the text starts with "v2", which is ASCII."""
    try:
        return text.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:
        return b"\xff" + text.encode("utf-8", "surrogatepass")


@dataclass(frozen=True)
class Finding:
    id: str
    path: str
    line: int | None
    host: str
    severity: Severity
    source: str
    message: str
    # 16 hex digits, then `-N` once `number` has numbered the findings of its lint root.
    fingerprint: str
    # A size limit's measured size, in the limit's unit (lines, bytes): a baseline entry with a
    # size accepts the finding up to it. Not hashed, so an entry survives edits to the file.
    size: int | None = None
    # A digest of the detail before masking (see Unmasked), else of the detail as shown: two
    # findings equal in it and every other field are one. In memory only; never printed.
    identity: bytes = field(default=b"", repr=False)

    @staticmethod
    def make(rule: Rule, path: str, line: int | None, detail: str = "",
             anchor: str | Unmasked | None = None, size: int | None = None) -> "Finding":
        """The fingerprint hashes the rule, the path, the host and the detail as the message
        shows it, or `anchor` when it is a string: a fixed text for a detail that moves with
        edits that leave the finding the same, or the detail without data the tool owns, such
        as a host's roots or a profile's limit. Never file text the message does not show, nor
        the line number, so a baseline entry survives edits above the finding. An Unmasked
        `anchor` goes into the identity only."""
        shown = anchor if isinstance(anchor, str) else f"{detail}"  # as the message formats it
        digest = hashlib.sha256(_encode("\0".join(("v2", rule.id, path, rule.host, shown))))
        message = f"{rule.message}: {detail}" if detail else rule.message
        return Finding(rule.id, path, line, rule.host, rule.severity, rule.source, message,
                       digest.hexdigest()[:16], size,
                       anchor.digest if isinstance(anchor, Unmasked) else _identity(f"{detail}"))

    def to_dict(self) -> dict:
        return {"id": self.id, "path": self.path, "line": self.line, "host": self.host,
                "severity": self.severity.value, "source": self.source, "message": self.message,
                "fingerprint": self.fingerprint}

    def sort_key(self) -> tuple:
        return (self.path, self.line or 0, self.host, self.id, self.message)


def number(findings: list[Finding]) -> list[Finding]:
    """`findings`, each fingerprint followed by `-N`: the finding is the Nth in the list with
    those 16 hex digits. Such findings share the rule, path and host, so a list sorted by line
    from the order the checks yield them numbers them by line and then in that order. Run once
    per lint root, and once per baseline for its own findings."""
    seen: Counter[str] = Counter()
    numbered = []
    for f in findings:
        seen[f.fingerprint] += 1
        numbered.append(replace(f, fingerprint=f"{f.fingerprint}-{seen[f.fingerprint]}"))
    return numbered
