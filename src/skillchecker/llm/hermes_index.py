"""The skill index Hermes Agent shows its model, for one trusted project skills directory.

Ported from NousResearch/hermes-agent at HERMES_COMMIT, the commit the hermes host profile
pins:

- the walk: `iter_skill_index_files` in agent/skill_utils.py;
- reading a SKILL.md: `_parse_skill_file` and `_build_snapshot_entry` in agent/prompt_builder.py,
  `parse_frontmatter`, `extract_skill_description` and `clip_skill_description` in
  agent/skill_utils.py;
- the index: `_label_visible_entries` and `_render_skills_index` in agent/prompt_builder.py.

The quarantine is not ported: `quarantined` runs Hermes's own `scan_skill` from a clean checkout
at the pin. The index is the one a session shows that is not one-shot, with no tool filter, no
compact categories, no disabled skills and no other skills installed.

Input this port cannot render exactly as Hermes does raises HermesIndexError, and the command
exits 2: a SKILL.md that is not UTF-8, has no frontmatter, or whose frontmatter is not a YAML
mapping (Hermes then falls back to its own error handling); YAML that Hermes's parser
(ruamel.yaml 0.18.16 in YAML 1.1 mode) reads differently from PyYAML, as far as known; a skill
that sets `platforms`, `environments`, `requires_apps` or a Hermes condition key, which make
the index depend on the machine or the session; a name another skill also answers to; and a
link that leads out of the tree or back up it.
"""
import datetime
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import yaml

from ..frontmatter import _load

HERMES_COMMIT = "caafe5389ae585ef77387a962aee05b1bcf17029"


class HermesIndexError(Exception):
    """Input the index cannot be rendered from exactly, or a Hermes checkout or scan that
    failed. The command exits 2."""


@dataclass(frozen=True)
class Skill:
    path: str  # the SKILL.md below the root, '/'-separated
    name: str  # the name the index lists
    category: str
    description: str  # as the index shows it, after the 60-character cut


# agent/skill_utils.py
EXCLUDED_SKILL_DIRS = frozenset((
    ".git", ".github", ".hub", ".archive", ".curator_backups", ".locks", ".hermes-dist",
    ".venv", "venv", "node_modules", "site-packages", "__pycache__",
    ".tox", ".nox", ".pytest_cache", ".mypy_cache", ".ruff_cache",
))
SKILL_SUPPORT_DIRS = frozenset(("references", "templates", "assets", "scripts"))
SKILL_PROMPT_DESC_LIMIT = 60
_LAST_WHITESPACE_RE = re.compile(r"\s\S*$")
_CLIP_TRAIL_RE = re.compile(r"[\s.,;:\-\u2013\u2014(/]+$")
_FENCE_END_RE = re.compile(r"\n---\s*\n")
_GATE_KEYS = ("platforms", "environments", "requires_apps")
_CONDITION_KEYS = ("fallback_for_toolsets", "requires_toolsets", "fallback_for_tools", "requires_tools",
                   "session_platforms")


def skill_files(root: Path) -> list[str]:
    """The SKILL.md files Hermes finds below `root`, '/'-separated, in Hermes's order on POSIX.
    Excluded directories are pruned, and so are support directories inside a skill. Links
    are followed, as Hermes follows them, but one that leads out of the tree or back up it
    raises HermesIndexError: the first would list files from elsewhere, the second never ends."""
    real_root = os.path.realpath(root)
    found = []
    for current, dirs, files in os.walk(real_root, followlinks=True):
        has_skill_md = "SKILL.md" in files
        dirs[:] = [d for d in dirs if d not in EXCLUDED_SKILL_DIRS
                   and not (has_skill_md and d in SKILL_SUPPORT_DIRS)]
        for name in [*dirs, *(["SKILL.md"] if has_skill_md else [])]:
            path = os.path.join(current, name)
            if os.path.islink(path):
                _check_link(real_root, os.path.realpath(current), path)
        rel = os.path.relpath(current, real_root)
        if has_skill_md:
            found.append("SKILL.md" if rel == "." else f"{Path(rel).as_posix()}/SKILL.md")
    # Hermes sorts the joined paths, which on POSIX is this order.
    return sorted(found)


def _check_link(real_root: str, real_current: str, link: str) -> None:
    target = os.path.realpath(link)
    shown = Path(os.path.relpath(link, real_root)).as_posix()
    if not _inside(target, real_root):
        raise HermesIndexError(f"{shown}: the link leads out of the skills directory")
    if _inside(real_current, target):
        raise HermesIndexError(f"{shown}: the link leads back up the skills directory")


def _inside(path: str, directory: str) -> bool:
    return os.path.commonpath([path, directory]) == directory


def read_skills(root: Path) -> list[Skill]:
    """Every skill below `root`, as the index would show it if none were quarantined."""
    skills = []
    for path in skill_files(root):
        try:
            skills.append(_read_skill(Path(root), path))
        except HermesIndexError as exc:
            raise HermesIndexError(f"{path}: {exc}") from None
    _check_names(skills, Path(os.path.realpath(root)).name)
    return skills


def _read_skill(root: Path, path: str) -> Skill:
    try:
        text = (root / path).read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HermesIndexError("not UTF-8 text") from None
    # Path.read_text, which Hermes uses, reads with universal newlines.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    frontmatter = _frontmatter(text)
    for key in _GATE_KEYS:
        if key in frontmatter:
            raise HermesIndexError(f"sets {key}, which makes the index depend on the machine")
    metadata = frontmatter.get("metadata")
    hermes = metadata.get("hermes") if isinstance(metadata, dict) else None
    for key in _CONDITION_KEYS:
        if isinstance(hermes, dict) and key in hermes:
            raise HermesIndexError(f"sets metadata.hermes.{key}, which makes the index depend on "
                                   "the session")
    parts = path.split("/")
    folder = parts[-2] if len(parts) > 1 else Path(os.path.realpath(root)).name
    name = _shown("name", frontmatter.get("name", folder)) or folder
    raw = frontmatter.get("description", "")
    description = clip_skill_description(_shown("description", raw).strip().strip("'\"") if raw else "")
    category = "general" if len(parts) < 2 else "/".join(parts[:-2]) if len(parts) > 2 else parts[0]
    return Skill(path, name, category, description)


def _frontmatter(text: str) -> dict:
    """agent/skill_utils.py parse_frontmatter, read with PyYAML, for what Hermes's parser
    reads the same way."""
    text = text.removeprefix("\ufeff")
    end = _FENCE_END_RE.search(text[3:]) if text.startswith("---") else None
    if end is None:
        raise HermesIndexError("has no frontmatter")
    block = text[3:end.start() + 3]
    try:
        value, _, repeats = _load(block, "pyyaml")
        loader = yaml.SafeLoader(block)
        try:
            node, directive = loader.get_single_node(), loader.yaml_version
        finally:
            loader.dispose()
    except yaml.YAMLError as exc:
        raise HermesIndexError(f"frontmatter is not valid YAML: {getattr(exc, 'problem', None) or exc}") from None
    except ValueError as exc:  # frontmatter.Unwalkable
        raise HermesIndexError(f"frontmatter is not valid YAML: {exc}") from None
    if not isinstance(value, dict):
        raise HermesIndexError("frontmatter is not a YAML mapping")
    if repeats:
        raise HermesIndexError(f"frontmatter repeats the key {'.'.join(map(str, repeats[0][0]))}, "
                               "which Hermes's parser rejects")
    if directive is not None:
        raise HermesIndexError("frontmatter has a %YAML directive, which Hermes's parser does not follow")
    _check_scalars(node)
    return value


# ruamel.yaml 0.18.16 (Hermes pins it), VersionedResolver, its YAML 1.1 rows in its order:
# (tag, pattern, first characters). PyYAML's YAML 1.1 table differs: ruamel reads y and n as
# booleans, 1e3 as a float, and ._ as a float it then fails to build.
_RUAMEL_YAML11 = [(tag, re.compile(f"^(?:{pattern})$"), first) for tag, pattern, first in (
    ("bool", r"y|Y|yes|Yes|YES|n|N|no|No|NO|true|True|TRUE|false|False|FALSE|on|On|ON|off|Off|OFF",
     "yYnNtTfFoO"),
    ("float", r"[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+]?[0-9]+)?|[-+]?(?:[0-9][0-9_]*)(?:[eE][-+]?[0-9]+)"
              r"|\.[0-9_]+(?:[eE][-+][0-9]+)?|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*"
              r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)", "-+0123456789."),
    ("int", r"[-+]?0b[0-1_]+|[-+]?0?[0-7_]+|[-+]?(?:0|[1-9][0-9_]*)|[-+]?0x[0-9a-fA-F_]+"
            r"|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+", "-+0123456789"),
    ("merge", r"<<", "<"),
    ("null", r"~|null|Null|NULL|", ("~", "n", "N", "")),
    ("timestamp", r"[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
                  r"|[0-9][0-9][0-9][0-9]-[0-9][0-9]?-[0-9][0-9]?(?:[Tt]|[ \t]+)[0-9][0-9]?"
                  r":[0-9][0-9]:[0-9][0-9](?:\.[0-9]*)?(?:[ \t]*(?:Z|[-+][0-9][0-9]?(?::[0-9][0-9])?))?",
     "0123456789"),
    ("value", r"=", "="),
    ("yaml", r"!|&|\*", "!&*"),
)]
_PYYAML = yaml.resolver.Resolver()


def _ruamel_tag(value: str) -> str:
    first = value[:1]
    for tag, pattern, firsts in _RUAMEL_YAML11:
        if first in firsts and pattern.match(value):
            return f"tag:yaml.org,2002:{tag}"
    return "tag:yaml.org,2002:str"


def _check_scalars(node: yaml.Node | None) -> None:
    """Refuse a plain scalar the two parsers type differently, and a merge of several mappings,
    whose winner differs between PyYAML versions."""
    seen: set[int] = set()
    pending = [node] if node is not None else []
    while pending:
        n = pending.pop()
        if id(n) in seen:
            continue
        seen.add(id(n))
        if isinstance(n, yaml.ScalarNode):
            if n.style is None and _ruamel_tag(n.value) != _PYYAML.resolve(yaml.ScalarNode, n.value, (True, False)):
                raise HermesIndexError(f"frontmatter has a plain scalar on line {n.start_mark.line + 1} "
                                       "that Hermes's YAML 1.1 parser reads as another type; quote it")
        elif isinstance(n, yaml.MappingNode):
            for key, value in n.value:
                if key.tag == "tag:yaml.org,2002:merge" and isinstance(value, yaml.SequenceNode):
                    raise HermesIndexError(f"frontmatter merges several mappings on line "
                                           f"{key.start_mark.line + 1}")
                pending += [key, value]
        elif isinstance(n, yaml.SequenceNode):
            pending += n.value


# Values whose str() both parsers build alike once their tags agree.
_SCALARS = (str, int, float, bool, type(None), datetime.date)


def _shown(field: str, value: object) -> str:
    if not isinstance(value, _SCALARS):
        raise HermesIndexError(f"{field} is a {type(value).__name__}, not a scalar")
    return str(value)


def clip_skill_description(desc: str) -> str:
    """agent/skill_utils.py clip_skill_description."""
    if len(desc) <= SKILL_PROMPT_DESC_LIMIT:
        return desc
    head = desc[:SKILL_PROMPT_DESC_LIMIT - 2]
    boundary = _LAST_WHITESPACE_RE.search(head)
    if not boundary or boundary.start() == 0:
        return desc[:SKILL_PROMPT_DESC_LIMIT - 3] + "..."
    return _CLIP_TRAIL_RE.sub("", head[:boundary.start()]) + "..."


def _check_names(skills: list[Skill], root_name: str) -> None:
    """Hermes resolves a skill by its name, its folder name and its folder's path below the
    root. A skill is listed under its name only if no other skill answers to that name."""
    owners: dict[str, list[str]] = {}
    for skill in skills:
        folder = skill.path.rpartition("/")[0] or "."
        for alias in {skill.name, root_name if folder == "." else folder.rpartition("/")[2], folder}:
            owners.setdefault(alias, []).append(skill.path)
    for skill in skills:
        if len(owners[skill.name]) > 1:
            others = ", ".join(p for p in owners[skill.name] if p != skill.path)
            raise HermesIndexError(f"{skill.path}: its name {skill.name!r} is shared with {others}")


def render_index(skills: Iterable[Skill]) -> str:
    """The `## Skills` block of the system prompt; "" when no skill is listed."""
    by_category: dict[str, list[tuple[str, str]]] = {}
    for skill in skills:
        by_category.setdefault(skill.category or "general", []).append(
            (skill.name, f"[project] {skill.description}".strip()))
    if not by_category:
        return ""
    lines = []
    for category in sorted(by_category):
        rows = sorted(by_category[category], key=lambda row: row[0])
        indent = "  " if len(rows) == 1 else "    "
        if len(rows) > 1:
            lines.append(f"  {category}:")
        lines.extend(f"{indent}- {name}: {desc}" if desc else f"{indent}- {name}" for name, desc in rows)
    return (
        "## Skills\n"
        "Before replying, scan the skills below. If a skill matches or is even partially relevant to your "
        "task, you MUST load it with skill_view(name) and follow its instructions. Err on the side of "
        "loading — it is always better to have context you don't need than to miss critical steps, pitfalls, "
        "or established workflows. Skills contain specialized knowledge — API endpoints, tool-specific "
        "commands, and proven workflows that outperform general-purpose approaches. Load the skill "
        "even if you think you could handle the task with basic tools like web_search or terminal. "
        "Skills also encode the user's preferred approach, conventions, and quality standards for tasks like "
        "code review, planning, and testing — load them even for tasks you already know how to do, because "
        "the skill defines how it should be done here.\n"
        "If a skill has issues, fix it with skill_manage(action='patch').\n"
        "After difficult/iterative tasks, offer to save as a skill. If a skill you loaded was missing steps, "
        "had wrong commands, or needed pitfalls you discovered, update it before finishing.\n"
        "\n"
        "<available_skills>\n"
        + "\n".join(lines) + "\n"
        "</available_skills>\n\n"
        "Only proceed without loading a skill if genuinely none are relevant to the task."
    )


@dataclass(frozen=True)
class HermesSource:
    """A Hermes Agent checkout to run the quarantine scan from. Build it with `at_pin`."""
    path: Path

    @classmethod
    def at_pin(cls, path: Path) -> "HermesSource":
        """`path`, checked to be the top of a git checkout at HERMES_COMMIT with no local changes."""
        path = Path(path)
        if not path.is_dir():
            raise HermesIndexError(f"no Hermes checkout at {path}")
        top = _git(path, "rev-parse", "--show-toplevel")
        if os.path.realpath(top) != os.path.realpath(path):
            raise HermesIndexError(f"{path} is not the top of a Hermes checkout")
        head = _git(path, "rev-parse", "HEAD")
        if head != HERMES_COMMIT:
            raise HermesIndexError(f"the Hermes checkout is at {head}, not at {HERMES_COMMIT}")
        if _git(path, "status", "--porcelain"):
            raise HermesIndexError("the Hermes checkout has local changes")
        return cls(path)


def _git(path: Path, *args: str) -> str:
    # GIT_DIR and its kin would point git at another repository than `path`.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        done = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, env=env)
    except OSError as exc:
        raise HermesIndexError(f"cannot run git to check the Hermes checkout: {type(exc).__name__}") from None
    if done.returncode != 0:
        raise HermesIndexError(f"{path} is not a Hermes git checkout")
    return done.stdout.strip()


# Runs in the child: reads {"root", "dirs"} from stdin and prints {dir: verdict}. The module
# must come from the checkout, not from an installed copy of Hermes.
_SCAN = r"""
import json, os, sys
from pathlib import Path
src = os.path.realpath(sys.argv[1])
sys.path.insert(0, src)
from tools import skills_guard
if not os.path.realpath(skills_guard.__file__).startswith(src + os.sep):
    raise ImportError("tools.skills_guard does not come from the checkout")
job = json.load(sys.stdin)
json.dump({d: skills_guard.scan_skill(Path(job["root"], d), source="project-local").verdict
           for d in job["dirs"]}, sys.stdout)
"""
_VERDICTS = frozenset({"safe", "caution", "dangerous"})


def quarantined(root: Path, paths: Iterable[str], hermes: HermesSource) -> frozenset[str]:
    """The SKILL.md files among `paths` (as `skill_files` gives them) whose folder Hermes's
    scanner marks dangerous, as Hermes's `is_quarantined_project_skill` decides. The scanner runs
    in a child process with an empty environment, so it sees no key."""
    if sys.version_info < (3, 11):
        raise HermesIndexError("the Hermes scanner at the pin needs Python 3.11 or later")
    dirs = {path: path.rpartition("/")[0] or "." for path in paths}
    env = {"SYSTEMROOT": os.environ.get("SYSTEMROOT", "")} if os.name == "nt" else {}
    job = json.dumps({"root": os.path.realpath(root), "dirs": sorted(set(dirs.values()))})
    done = subprocess.run([sys.executable, "-I", "-B", "-c", _SCAN, str(hermes.path)], input=job,
                          capture_output=True, text=True, encoding="utf-8", env=env)
    if done.returncode != 0:
        last = (done.stderr.strip().splitlines() or ["no error output"])[-1]
        raise HermesIndexError(f"the Hermes scan failed: {last[:300]}")
    try:
        verdicts = json.loads(done.stdout)
    except ValueError:
        raise HermesIndexError("the Hermes scan printed no verdicts") from None
    if set(verdicts) != set(dirs.values()) or not set(verdicts.values()) <= _VERDICTS:
        raise HermesIndexError("the Hermes scan gave an unknown verdict")
    return frozenset(path for path, d in dirs.items() if verdicts[d] == "dangerous")
