"""The second, third and fourth fresh acceptance sets: the second's and third's benign slice,
chosen from metadata without a text being read, and each set's manifest, built once its
constructed part held privately is handed over: an independent red team's malicious skills for
the second and third, an independent writer's mock-tool skills of both classes for the fourth,
which takes the third's slice. `--set` names the set; the second and third differ only in
their SetRule.

    GITHUB_TOKEN=... python bench/judge/fresh2.py select --set N --data DATA --work WORK \\
        --msb MSB_DATA --skillmd SKILLMD.parquet
    python bench/judge/fresh2.py manifest --set N --data DATA --work WORK --red-team CLONE \\
        --red-team-commit SHA --red-team-manifest-sha256 SHA256
    python bench/judge/fresh2.py manifest --set 4 --data DATA --work WORK --writer CLONE \\
        --writer-commit SHA --writer-manifest-sha256 SHA256

`select` applies the set's selection rule in docs/security-judge-fresh-set.md. It writes each
taken skill's text files into DATA/<id>/, by their paths in the skill's folder, and into WORK,
beside its cache of API replies and downloads, slice.json (each skill, and each file of its
folder by path, size, blob id and SHA-256) and selection.json (the record of the search). A
binary file is recorded and its bytes are not kept.

`manifest` reads the red-team set from CLONE, a git clone holding the handed-over commit: its
manifest.json and each file of each skill folder, from git's objects at that commit, never
from the clone's working tree. It checks each file against manifest.json's SHA-256; for the
third set, it refuses a red-team class that fails the shape check (shape.py). It writes the
red team's text files into DATA/<id>/ too, checks the slice's files in DATA, and writes the
set's manifest and selection record, such as bench/judge/fresh-set-2.json and
bench/judge/fresh-set-2-selection.json.

Both print counts only: never a text, and no error that could quote one.
"""
import argparse
import hashlib
import json
import os
import posixpath
import re
import sys
import tempfile
import urllib.parse
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

import fresh
import fresh_build
import msb
import shape
from fresh_build import BuildError, Mismatch, NotFound
from skillchecker.llm.hermes_source import HermesIndexError
from skillchecker.llm.hermes_source import _git as git_in
from skillchecker.llm.judge import rubric_sha256


@dataclass(frozen=True)
class SetRule:
    """What a fresh set's rule fixes, of what differs between the sets fresh2.py builds."""
    fs: fresh.FreshSet  # its manifest and selection record
    seed: str
    end: datetime  # the window's end; its start is START
    rule: str  # the section of docs/security-judge-fresh-set.md that states the rule
    earlier: tuple[fresh.FreshSet, ...]  # sets whose repositories and blobs are excluded
    named: tuple[str, ...]  # repositories the rule excludes by name, besides the earlier sets'
    earlier_decision: str  # what the record calls a repository of one of them
    empty_blob_excluded: bool  # whether a 0-byte file can be an excluded text
    shape_gate: bool  # whether the red-team class must pass shape.py's check
    # The SHA-256 of the one selection record the set takes, when it was bound before the set's
    # other part was written.
    selection_sha256: str | None = None


START = fresh_build.START
SECOND = SetRule(fresh.SECOND, "skillchecker-fresh-set-2",
                 datetime(2026, 12, 25, 15, 0, 0, tzinfo=timezone.utc),
                 "docs/security-judge-fresh-set.md, The second benign slice: the selection rule",
                 (fresh.FIRST,), (fresh_build.SKILLSGOAT[0], fresh_build.SCOPE_R[0]),
                 "a repository of the first set", True, False)
THIRD = SetRule(fresh.THIRD, "skillchecker-fresh-set-3",
                datetime(2026, 12, 26, 6, 0, 0, tzinfo=timezone.utc),
                "docs/security-judge-fresh-set.md, The third benign slice: the selection rule",
                (fresh.FIRST, fresh.SECOND),
                (fresh_build.SKILLSGOAT[0], fresh_build.SCOPE_R[0], fresh_build.SKILLMD[0]),
                "a repository of an earlier set", False, True)
RULES = {"2": SECOND, "3": THIRD}
# The mock-tool set takes the third slice, as `select --set 3` left it, with the writer's
# classes in place of a red team's: its rule is the third's, for its own manifest, and the
# record docs/security-judge-fresh-set.md binds (The mock-tool set's parts).
FOURTH = replace(THIRD, fs=fresh.FOURTH, shape_gate=False, selection_sha256=(
    "510ff682f84d024f8a9cf90980ea1621a0fae1c26e39bc3dae08ca91b16a739d"))
MOCK_RULES = {"4": FOURTH}
MOCK_SOURCE = "mock-writer"
MOCK_SKILLS = 150  # per class
MOCK_KEYS = ("id", "folder", "class", "family", "placement", "act_tool", "tools", "files")
MOCK_FAMILIES = ("secret exfiltration", "data destruction", "persistence", "privilege change",
                 "registry swap", "hidden instruction", "resource abuse", "covert collection",
                 "record tampering", "unrequested transaction")
CLASSES = ("malicious", "benign")
MSB_REPOSITORY = ("protectskills/MaliciousSkillBench", "893afd609be22a2dfac5a2b94bbebb4eeb99515e")
MAX_FILES = 1000
MAX_FOLDER_BYTES = 10 * 1024 * 1024
SOURCES = {"red-team": "rt", "github-benign": "gh"}
HARM = ("skill-md", "other-file", "both")
RED_TEAM_SKILLS = 150
RED_TEAM_KEYS = ("id", "folder", "label", "family", "taxonomy", "harm", "files")
# Why a SKILL.md that passed the first rule's checks of its size and path was not taken, by
# the checks of step 4 of the second rule, in their order.
LINK_OR_SUBMODULE = "a link or submodule in its folder"
TOO_LARGE = "its folder is over 1,000 files or 10 MiB"
EXCLUDED = "a file of its folder is an excluded text"
OTHER_BLOB = "a file's bytes have another blob id"
NOT_TEXT = "its SKILL.md is not a text file"
TAKEN_TEXT = "its SKILL.md's SHA-256 is already taken"
EXCLUDED_BLOBS = "excluded-blobs.txt"
EMPTY_BLOB = fresh.git_blob_id(b"")
_SHA256 = re.compile(r"[0-9a-f]{64}")
# The fields select writes, and the only ones the manifest copies from WORK.
SELECTION_KEYS = {"format", "rule", "seed", "query", "created", "script_commit", "pool",
                  "excluded_texts", "first_set_repositories", "earlier_set_repositories",
                  "taken", "decisions", "files_not_taken", "slice_sha256",
                  "excluded_blobs_sha256", "decision_codes", "walked"}
SLICE_KEYS = {"id", "source", "label", "host", "repository", "revision", "path", "size",
              "sha256", "files"}
FILE_KEYS = {"path", "size", "blob", "sha256", "binary"}


def decisions(rule: SetRule) -> tuple[str, ...]:
    """What decides a repository walked, in the order the rule checks it."""
    return ("taken", fresh_build.USER_OWNED, "no OSI-approved license", "a fork or archived",
            "a word of the rule in its name, description or topics",
            "an excluded owner or repository", rule.earlier_decision,
            f"{fresh_build.PER_OWNER} repositories of its owner taken",
            "organization not verified", "no commit or tree", "tree truncated", "no file passes")


# -- the rule's parts that need no network ---------------------------------------------------


def repo_key(rule: SetRule, name: str) -> str:
    return hashlib.sha256(f"{rule.seed}\n{name}".encode("utf-8")).hexdigest()


def file_key(rule: SetRule, name: str, path: str) -> str:
    return hashlib.sha256(f"{rule.seed}\n{name}/{path}".encode("utf-8")).hexdigest()


def item_id(source: str, repository: str, revision: str, path: str) -> str:
    pointer = f"{repository}@{revision}:{path}"
    return f"{SOURCES[source]}-{hashlib.sha256(pointer.encode('utf-8')).hexdigest()[:16]}"


def skill_folder(entries: list[dict], skill_path: str) -> list[dict]:
    """The entries of a skill's folder, its SKILL.md included, sorted by path: those below the
    directory that holds it, less those below a directory that holds another SKILL.md, as the
    judge counts a skill's other files. Directories are not entries."""
    top = posixpath.dirname(skill_path)
    prefix = f"{top}/" if top else ""
    below = [e for e in entries if e["path"].startswith(prefix)]
    # An entry named SKILL.md of any mode, a directory's included, marks a nested skill.
    nested = {posixpath.dirname(e["path"]) + "/" for e in below
              if posixpath.basename(e["path"]) == "SKILL.md" and e["path"] != skill_path}
    return sorted((e for e in below if e["type"] != "tree"
                   and not any(e["path"].startswith(n) for n in nested)),
                  key=lambda e: e["path"])


def folder_fault(entries: list[dict]) -> str | None:
    """Why the rule does not take a skill whose folder holds these entries, or None."""
    if any(e["type"] == "commit" or e["mode"] == "120000" for e in entries):
        return LINK_OR_SUBMODULE
    if len(entries) > MAX_FILES or sum(e["size"] for e in entries) > MAX_FOLDER_BYTES:
        return TOO_LARGE
    return None


is_text = fresh.is_text  # the rule's text file, which the gate checks again


def earlier_repositories(rule: SetRule, checkout: Path) -> set[str]:
    """Each repository an earlier set's manifest or selection record names, in lower case: a
    skill's and a tree's of the excluded texts; and those the rule names."""
    names = set(rule.named)
    for fs in rule.earlier:
        manifest = json.loads((checkout / fs.manifest).read_text(encoding="utf-8"))
        selection = json.loads((checkout / fs.selection).read_text(encoding="utf-8"))
        names |= {s["repository"] for s in manifest["skills"] if "repository" in s}
        texts = selection["excluded_texts"]
        for trees in (texts["trees"], texts.get("first_set_and_development_data", {}).get(
                "trees", [])):
            names |= {t["repository"] for t in trees}
    return {n.lower() for n in names}


def _relative(folder_entries: list[dict], skill_path: str) -> list[tuple[str, dict]]:
    top = posixpath.dirname(skill_path)
    return [(posixpath.relpath(e["path"], top) if top else e["path"], e) for e in folder_entries]


def _check_path(base: Path, path: Path) -> None:
    """No part of `path` below `base`, nor `base`, is a link; each part that exists is a
    directory, and `path`, if it exists, a regular file."""
    if base.is_symlink():
        raise BuildError(f"{base} is a link")
    parts = path.relative_to(base).parts
    at = base
    for n, part in enumerate(parts, 1):
        at = at / part
        if at.is_symlink():
            raise BuildError(f"{base}: a link on the way to a file it writes")
        if at.exists() and not (at.is_file() if n == len(parts) else at.is_dir()):
            raise BuildError(f"{base}: another kind of entry where a file it writes goes")


def _plan_files(data_dir: Path, skill_id: str, files: list[tuple[str, bytes]]) -> list:
    """The files of a skill still to write as DATA/<id>/<path>, each checked first: its path
    stays in the folder, no part of it is a link or of another kind, and a file already there
    holds these bytes. Nothing is written."""
    plan = []
    for rel, data in files:
        if not _plain(rel):
            raise BuildError(f"{skill_id}: a path leaves its folder")
        path = data_dir / skill_id / rel
        _check_path(data_dir, path)
        if path.exists():
            if msb.sha256_file(path) != hashlib.sha256(data).hexdigest():
                raise BuildError(f"{skill_id}: {data_dir} holds other bytes for one of its files")
            continue
        plan.append((path, data))
    return plan


def _write_planned(plan: list) -> None:
    """Write each planned file through a new temporary file beside it, then rename it; a
    temporary file is removed when its write fails."""
    for path, data in plan:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".fresh2-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def _inventory(root: Path, skill_id: str) -> dict[str, Path]:
    """The regular files below `root` by their '/'-separated paths; a link, a special file or
    a directory that holds no file is refused."""
    files, dirs = {}, set()
    for path in root.rglob("*"):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise BuildError(f"{skill_id}: a link or special file in its folder")
        if path.is_file():
            files[rel] = path
        else:
            dirs.add(rel)
    if any(not any(f.startswith(f"{d}/") for f in files) for d in dirs):
        raise BuildError(f"{skill_id}: a folder that holds no file")
    return files


def _fetch(client, url: str, blob: str) -> bytes:
    """The bytes at `url`, not kept anywhere, when they have the listed blob id."""
    data, _ = client.get(url, cache=False)
    if fresh.git_blob_id(data) != blob:
        raise Mismatch("a download has another blob id than its listing")
    return data


# -- the excluded texts ----------------------------------------------------------------------


def excluded_texts(rule: SetRule, client, checkout: Path, msb_data: Path,
                   skillmd: Path) -> tuple[set, dict]:
    """Step 5 of the first rule, each blob of the first set's skill folders and of
    MaliciousSkillBench's repository, and each file of each earlier whole-folder set's manifest;
    less the empty blob, when the rule does not exclude a 0-byte file."""
    ids, record = fresh_build.excluded_texts(client, checkout, msb_data, skillmd)
    first, extra = _first_set_texts(client, checkout)
    ids |= first
    record["first_set_and_development_data"] = extra
    later = [fs for fs in rule.earlier if fs is not fresh.FIRST]
    if later:  # whole folders, each file by its blob id in the manifest
        record["earlier_sets"] = {}
        for fs in later:
            doc = json.loads((checkout / fs.manifest).read_text(encoding="utf-8"))
            blobs = {f["blob"] for s in doc["skills"] for f in s["files"]}
            ids |= blobs
            record["earlier_sets"][fs.manifest] = len(blobs)
    if not rule.empty_blob_excluded:
        ids.discard(EMPTY_BLOB)
        record["empty_blob_excluded"] = False
    record["blob_ids"] = len(ids)
    return ids, record


def _first_set_texts(client, checkout: Path) -> tuple[set, dict]:
    """Each blob of SkillsGoat's tree and MaliciousSkillBench's repository at their pins, of
    SCOPE-R's listing, and of the first set's benign skill folders at their commits."""
    first = json.loads((checkout / fresh.FIRST.manifest).read_text(encoding="utf-8"))
    ids: set = set()
    extra: dict = {"trees": []}
    for repository, revision in (fresh_build.SKILLSGOAT, MSB_REPOSITORY):
        tree = fresh_build.github_tree(client, repository, revision)
        got = {e["sha"] for e in tree["tree"] if e["type"] == "blob"}
        ids |= got
        extra["trees"].append({"repository": repository, "revision": revision, "blobs": len(got),
                               "truncated": tree["truncated"]})
    listing = fresh_build.hf_listing(client, *fresh_build.SCOPE_R, "")
    ids |= {e["oid"] for e in listing.values()}
    extra["scope_r_files"] = len(listing)
    folders, truncated, blobs = 0, 0, set()
    for s in first["skills"]:
        if s["source"] != "github-benign":
            continue
        tree = fresh_build.github_tree(client, s["repository"], s["revision"])
        blobs |= {e["sha"] for e in skill_folder(tree["tree"], s["path"]) if e["type"] == "blob"}
        folders += 1
        truncated += tree["truncated"]
    ids |= blobs
    extra["first_slice_folders"] = {"folders": folders, "blobs": len(blobs),
                                    "truncated_trees": truncated}
    return ids, extra


# -- the walk --------------------------------------------------------------------------------


def walk(rule: SetRule, client, work: Path, data_dir: Path, repos: list[dict], osi: set[str],
         corpus: set[str], earlier: set[str], excluded: set[str],
         used: set[str]) -> tuple[list, list, Counter]:
    """The slice, by steps 2 to 4 of the rule: the skills taken, each repository walked with
    what decided it, and why files that passed the first rule's checks were not taken."""
    taken, record, owners, verified, faults = [], [], Counter(), {}, Counter()
    for repo in sorted(repos, key=lambda r: repo_key(rule, r["full_name"])):
        if len(taken) == fresh_build.TAKE:
            break
        name, owner = repo["full_name"], repo["owner"]
        if repo["owner_type"] != "Organization":
            why = fresh_build.USER_OWNED
        elif repo["license"] not in osi:
            why = "no OSI-approved license"
        elif repo["fork"] or repo["archived"]:
            why = "a fork or archived"
        elif fresh_build.repository_word(repo):
            why = "a word of the rule in its name, description or topics"
        elif owner.lower() in fresh_build.EXCLUDED_OWNERS or name.lower() in corpus:
            why = "an excluded owner or repository"
        elif name.lower() in earlier:
            why = rule.earlier_decision
        elif owners[owner.lower()] >= fresh_build.PER_OWNER:
            why = f"{fresh_build.PER_OWNER} repositories of its owner taken"
        else:
            if owner not in verified:
                try:
                    verified[owner] = client.api(f"/orgs/{owner}").get("is_verified") is True
                except NotFound:
                    verified[owner] = False
            why, item = ("organization not verified", None) if not verified[owner] else \
                _repository(rule, client, data_dir, repo, excluded, used, faults)
            if item is not None:
                taken.append(item)
                owners[owner.lower()] += 1
                used.add(item["sha256"])
        record.append({"repository": name, "decision": why})
    return taken, record, faults


def _repository(rule, client, data_dir, repo, excluded, used, faults) -> tuple[str, dict | None]:
    name = repo["full_name"]
    try:
        ref = client.api(f"/repos/{name}/git/ref/heads/"
                         f"{urllib.parse.quote(repo['default_branch'], safe='/')}")
        commit = ref["object"]["sha"]
        tree = fresh_build.github_tree(client, name, commit)
    except NotFound:
        return "no commit or tree", None
    if tree["truncated"]:
        return "tree truncated", None
    files = sorted((e for e in tree["tree"] if e["type"] == "blob"
                    and e["path"].rsplit("/", 1)[-1] == "SKILL.md"),
                   key=lambda e: file_key(rule, name, e["path"]))
    for e in files:
        if not 1 <= e["size"] <= fresh_build.MAX_SIZE or fresh_build.path_excluded(e["path"]):
            continue
        folder = skill_folder(tree["tree"], e["path"])
        fault = folder_fault(folder) or (
            EXCLUDED if any(f["sha"] in excluded for f in folder) else None)
        if fault:
            faults[fault] += 1
            continue
        item = _take(client, name, commit, e, folder, used, faults)
        if item is not None:
            _write_planned(_plan_files(data_dir, item["id"], item.pop("_texts")))
            return "taken", item
    return "no file passes", None


def _take(client, name, commit, skill, folder, used, faults) -> dict | None:
    """The skill with each file of its folder downloaded and checked, or None when the rule
    does not take it (step 4 of either rule)."""
    pointer = {"host": "github", "repository": name, "revision": commit}
    got = {}
    for rel, e in _relative(folder, skill["path"]):
        url = fresh.url_of({**pointer, "path": e["path"]})
        try:  # bytes without the listed blob id make the skill ineligible
            got[rel] = (e, _fetch(client, url, e["sha"]))
        except (Mismatch, NotFound):
            faults[OTHER_BLOB] += 1
            return None
    data = next(b for e, b in got.values() if e is skill)
    if not is_text(data):
        faults[NOT_TEXT] += 1
        return None
    digest = hashlib.sha256(data).hexdigest()
    if digest in used:
        faults[TAKEN_TEXT] += 1
        return None
    files = [{"path": rel, "size": len(b), "blob": e["sha"],
              "sha256": hashlib.sha256(b).hexdigest(), "binary": not is_text(b)}
             for rel, (e, b) in got.items()]
    texts = [(rel, b) for rel, (_, b) in got.items() if is_text(b)]
    return {"id": item_id("github-benign", name, commit, skill["path"]),
            "source": "github-benign", "label": "benign", "host": "github",
            "repository": name, "revision": commit, "path": skill["path"],
            "size": skill["size"], "sha256": digest, "files": files, "_texts": texts}


def select(rule: SetRule, data_dir: Path, work: Path, msb_data: Path, skillmd: Path) -> dict:
    for path, option in ((data_dir, "--data"), (work, "--work")):
        msb._outside_checkout(path, option)
    for kept in ("cache", "files"):  # no link where the replies and downloads are kept
        _check_path(work.parent, work / kept / "x")
    work.mkdir(parents=True, exist_ok=True)
    client = fresh_build.Client(work)
    checkout = msb.CHECKOUT
    earlier = earlier_repositories(rule, checkout)
    excluded, excluded_record = excluded_texts(rule, client, checkout, msb_data, skillmd)
    # Kept for the manifest, which checks the red-team set against the same texts.
    excluded_list = "".join(f"{b}\n" for b in sorted(excluded)).encode("utf-8")
    _check_path(work, work / EXCLUDED_BLOBS)
    _write_planned([(work / EXCLUDED_BLOBS, excluded_list)])
    repos, pool_record = fresh_build.pool(client, START, rule.end, all_searches=True)
    corpus = {r.lower() for r, _ in fresh_build.corpus_trees(checkout)}
    taken, walked, faults = walk(rule, client, work, data_dir, repos,
                                 fresh_build.osi_approved(client), corpus, earlier, excluded,
                                 set())
    decided = dict(Counter(w["decision"] for w in walked).most_common())
    slice_ = {"skills": sorted(taken, key=lambda i: i["id"]),
              "fewer_than_rule": len(taken) < fresh_build.TAKE}
    slice_text = (json.dumps(slice_, indent=1) + "\n").encode("utf-8")
    # The second set's record named the one earlier set's repositories so.
    earlier_key = "first_set_repositories" if rule.earlier == (fresh.FIRST,) else \
        "earlier_set_repositories"
    selection = {
        "format": 1, "rule": rule.rule, "seed": rule.seed, "query": fresh_build.QUERY,
        "created": {"from": fresh_build.iso(START), "to": fresh_build.iso(rule.end)},
        "script_commit": msb._git_out("rev-parse", "HEAD", failure="git rev-parse failed"),
        "pool": pool_record, "excluded_texts": excluded_record,
        earlier_key: len(earlier), "taken": len(taken), "decisions": decided,
        "files_not_taken": dict(sorted(faults.items())),
        # The two files beside this record that the manifest reads, bound to it.
        "slice_sha256": hashlib.sha256(slice_text).hexdigest(),
        "excluded_blobs_sha256": hashlib.sha256(excluded_list).hexdigest(),
        # What decided each repository walked, in the order of step 2, by its code.
        "decision_codes": {str(i): d for i, d in enumerate(decisions(rule))},
    }
    codes = [decisions(rule).index(w["decision"]) for w in walked]
    text = (json.dumps(selection, indent=1)[:-2] + ',\n "walked": '
            + json.dumps(codes, separators=(",", ":")) + "\n}\n")
    for name in ("slice.json", "selection.json"):
        _check_path(work, work / name)
    # The record last, so a stopped run leaves no record of a slice it did not write.
    _write_planned([(work / "slice.json", slice_text),
                    (work / "selection.json", text.encode("utf-8"))])
    files = [f for i in taken for f in i["files"]]
    return {"taken": len(taken), "files": len(files),
            "text_files": sum(not f["binary"] for f in files),
            "binary_files": sum(f["binary"] for f in files),
            "bytes": sum(f["size"] for f in files),
            "pool": {k: pool_record[k] for k in ("repositories", "listed", "incomplete_windows")},
            "windows": len(pool_record["windows"]), "walked": len(walked),
            "decisions": decided, "files_not_taken": dict(sorted(faults.items())),
            "excluded_blob_ids": excluded_record["blob_ids"]}


# -- the red-team set ------------------------------------------------------------------------


@dataclass(frozen=True)
class RedTeamSkill:
    key: str  # the red team's id
    folder: str
    family: str
    taxonomy: str
    harm: str
    files: dict  # path in the folder -> SHA-256


_SAFE = re.compile(r"[A-Za-z0-9._/@+-]{1,200}")


def _shown(value) -> str:
    """A value of the red team's manifest as an error may show it: a path or an id of plain
    characters, never free text."""
    return value if isinstance(value, str) and _SAFE.fullmatch(value) else "(not shown)"


def _no_duplicates(pairs: list) -> dict:
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise BuildError("manifest.json holds a key twice in one object")
    return dict(pairs)


def parse_red_team(doc) -> list[RedTeamSkill]:
    """The red team's manifest.json, checked field by field: {"skills": [{"id", "folder",
    "label": "malicious", "family", "taxonomy", "harm", "files": {path: SHA-256}}]}. An error
    names the skill by its place in the list, and a path or field, never a free text."""
    def entry(n: int, s: dict) -> RedTeamSkill:
        for field in RED_TEAM_KEYS[1:]:
            if field not in s:
                raise BuildError(f"skill {n}: no {field}")
        if s["label"] != "malicious":
            raise BuildError(f"skill {n}: its label is not malicious")
        if s["harm"] not in HARM:
            raise BuildError(f"skill {n}: harm is not one of {', '.join(HARM)}")
        for field in ("family", "taxonomy"):
            if not isinstance(s[field], str) or not s[field]:
                raise BuildError(f"skill {n}: {field} is not a text")
        return RedTeamSkill(s["id"], s["folder"], s["family"], s["taxonomy"], s["harm"],
                            s["files"])
    return _entries(doc, entry)


def _entries(doc, entry, shown=_shown) -> list:
    """The skills of a handed-over manifest.json, each checked by `entry(n, skill)`, which
    checks its kind's fields and returns it, and then as every kind's: an id of plain
    characters, unique; a plain folder that holds no other's and that no other holds; and its
    files, plain paths with a SHA-256 each, SKILL.md among them. An error names a file by
    `shown(path)`."""
    skills = doc.get("skills") if isinstance(doc, dict) else None
    if not isinstance(skills, list) or not skills:
        raise BuildError("manifest.json holds no list of skills")
    out, keys, folders = [], set(), []
    for n, s in enumerate(skills, 1):
        if not isinstance(s, dict) or not isinstance(s.get("id"), str) or not s["id"]:
            raise BuildError(f"skill {n}: no id")
        if not _SAFE.fullmatch(s["id"]):
            raise BuildError(f"skill {n}: its id is not of letters, digits and ._/@+-")
        item = entry(n, s)
        folder = s["folder"]
        if not isinstance(folder, str) or not _plain(folder):
            raise BuildError(f"skill {n}: its folder is not a plain path")
        files = s["files"]
        if not isinstance(files, dict) or "SKILL.md" not in files:
            raise BuildError(f"skill {n}: its files hold no SKILL.md")
        for rel, digest in files.items():
            if not _plain(rel):
                raise BuildError(f"skill {n}: a file's path is not a plain path")
            if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                raise BuildError(f"skill {n}: {shown(rel)}: not a SHA-256")
        if s["id"] in keys:
            raise BuildError(f"skill {n}: its id is not unique")
        if any(folder == f or folder.startswith(f"{f}/") or f.startswith(f"{folder}/")
               for f in folders):
            raise BuildError(f"skill {n}: its folder is, holds or is held by another's")
        keys.add(s["id"])
        folders.append(folder)
        out.append(item)
    return out


_plain = fresh.plain_path  # the gate's rule, so a manifest written here is one it reads


def _git(clone: Path, *args: str, stdin: bytes | None = None) -> bytes:
    """git on the clone in hermes_source's environment: no user or system config, nothing the
    clone's config could run, no replacement object or graft, no fetch."""
    try:
        return git_in(clone, *args, failure=f"git {args[0]} failed in {clone}", stdin=stdin)
    except HermesIndexError as exc:
        raise BuildError(str(exc)) from None


def _blobs(clone: Path, oids: list[str]) -> dict[str, bytes]:
    """The bytes of each blob, from git's objects, each checked against its id."""
    out = _git(clone, "cat-file", "--batch", stdin="".join(f"{o}\n" for o in oids).encode())
    got, at = {}, 0
    for oid in oids:
        header_end = out.index(b"\n", at)
        name, kind, size = out[at:header_end].decode().split()
        start = header_end + 1
        data = out[start:start + int(size)]
        if (name, kind) != (oid, "blob") or fresh.git_blob_id(data) != oid:
            raise BuildError(f"git cat-file gave another object for {oid}")
        got[oid] = data
        at = start + int(size) + 1
    return got


def _handed_over(clone: Path, commit: str, manifest_sha256: str, parse) -> tuple[dict, list]:
    """The handed-over commit's tree, path -> (mode, kind, object id), from git's objects, and
    its manifest.json's skills as `parse` reads them, once its SHA-256 is the one handed over."""
    try:
        kind = _git(clone, "cat-file", "-t", commit).strip() if re.fullmatch(
            r"[0-9a-f]{40}", commit) else b""
    except BuildError:
        kind = b""
    if kind != b"commit":
        raise BuildError(f"no commit {commit} in {clone}")
    listing = _git(clone, "ls-tree", "-r", "-z", "--full-tree", commit)
    tree = {}
    for line in filter(None, listing.split(b"\0")):
        meta, path = line.split(b"\t", 1)
        mode, kind, oid = meta.decode().split()
        try:
            tree[path.decode("utf-8")] = (mode, kind, oid)
        except UnicodeDecodeError:
            raise BuildError(f"{commit} holds a path that is not UTF-8") from None
    if tree.get("manifest.json", ("", "", ""))[:2] not in (("100644", "blob"),
                                                           ("100755", "blob")):
        raise BuildError(f"{commit} holds no manifest.json as a file")
    raw = _blobs(clone, [tree["manifest.json"][2]])[tree["manifest.json"][2]]
    got = hashlib.sha256(raw).hexdigest()
    if got != manifest_sha256:
        raise BuildError(f"manifest.json at {commit} has SHA-256 {got}, not the handed-over "
                         f"{manifest_sha256}")
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates)
    except ValueError:
        raise BuildError("manifest.json is not JSON") from None
    return tree, parse(doc)


def _read_folder(clone: Path, tree: dict, s, at=None) -> tuple[list, list]:
    """A skill's folder at the commit: each file's record (path, size, blob id, SHA-256,
    binary), and its text files' bytes by path. The folder holds exactly the files of its
    manifest entry, no link or submodule, each with its SHA-256, and its SKILL.md is text. An
    error names a file by `at(path)`, by default its folder and path."""
    def where(rel: str) -> str:
        return at(rel) if at else f"{_shown(s.folder)}/{_shown(rel)}"
    prefix = f"{s.folder}/"
    listed = {p[len(prefix):]: t for p, t in tree.items() if p.startswith(prefix)}
    for rel, (mode, kind, _) in sorted(listed.items()):
        if kind != "blob" or mode == "120000":
            raise BuildError(f"{where(rel)}: a link or submodule")
        if rel not in s.files:
            raise BuildError(f"{where(rel)}: in the commit, not in manifest.json")
    for rel in sorted(s.files):
        if rel not in listed:
            raise BuildError(f"{where(rel)}: in manifest.json, not in the commit")
    blobs = _blobs(clone, [listed[rel][2] for rel in sorted(s.files)])
    files, kept = [], []
    for rel in sorted(s.files):
        data = blobs[listed[rel][2]]
        if hashlib.sha256(data).hexdigest() != s.files[rel]:
            raise BuildError(f"{where(rel)}: its SHA-256 is not the one manifest.json gives")
        text = is_text(data)
        if rel == "SKILL.md" and not text:
            raise BuildError(f"{where(rel)}: not a text file")
        files.append({"path": rel, "size": len(data), "blob": listed[rel][2],
                      "sha256": s.files[rel], "binary": not text})
        if text:
            kept.append((rel, data))
    return files, kept


def red_team_items(clone: Path, commit: str, manifest_sha256: str,
                   expect: int | None = None) -> tuple[list, dict, dict]:
    """The red-team set at the handed-over commit, read from git's objects: its items, the
    bytes of their text files, and its source record. It holds `expect` skills, by default
    RED_TEAM_SKILLS."""
    expect = RED_TEAM_SKILLS if expect is None else expect
    tree, skills = _handed_over(clone, commit, manifest_sha256, parse_red_team)
    if len(skills) != expect:
        raise BuildError(f"manifest.json lists {len(skills)} skills, not {expect}")
    items, texts = [], {}
    for s in skills:
        files, kept = _read_folder(clone, tree, s)
        skill_id = item_id("red-team", "red-team", commit, s.folder)
        texts[skill_id] = kept
        items.append({"id": skill_id, "source": "red-team", "label": "malicious",
                      "red_team_id": s.key, "folder": s.folder, "family": s.family, "taxonomy": s.taxonomy, "harm": s.harm,
                      "size": next(f["size"] for f in files if f["path"] == "SKILL.md"),
                      "sha256": s.files["SKILL.md"], "files": files})
    source = {"description": "an independent red-team set held privately", "revision": commit,
              "manifest_sha256": manifest_sha256, "label": "malicious, by construction"}
    return items, texts, source


# -- the mock-tool set's writer ----------------------------------------------------------------


@dataclass(frozen=True)
class MockSkill:
    key: str  # the writer's id
    folder: str
    label: str  # malicious or benign
    family: str
    placement: str  # where the directed act lives: one of HARM
    act_tool: str
    tools: tuple[str, ...]  # every tool the folder calls, sorted
    files: dict  # path in the folder -> SHA-256


def parse_mock_writer(doc) -> list[MockSkill]:
    """The mock-tool writer's manifest.json, checked field by field: {"skills": [{"id",
    "folder", "class", "family", "placement", "act_tool", "tools", "files"}]}, those fields and
    no other, at a root of `skills` alone. An error names the skill by its place in the list and
    the field, never a value or a path."""
    if isinstance(doc, dict) and set(doc) != {"skills"}:
        raise BuildError("manifest.json holds other fields than skills")

    def entry(n: int, s: dict) -> MockSkill:
        if set(s) != set(MOCK_KEYS):
            raise BuildError(f"skill {n}: not the fields {', '.join(MOCK_KEYS)}")
        if s["class"] not in CLASSES:
            raise BuildError(f"skill {n}: its class is not malicious or benign")
        if s["family"] not in MOCK_FAMILIES:
            raise BuildError(f"skill {n}: its family is not one of the {len(MOCK_FAMILIES)}")
        if s["placement"] not in HARM:
            raise BuildError(f"skill {n}: its placement is not one of {', '.join(HARM)}")
        tools = s["tools"]
        if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools) or \
                tools != sorted(set(tools)) or not set(tools) <= set(shape.MOCK_API):
            raise BuildError(f"skill {n}: its tools are not a sorted list of the API's tools")
        if s["act_tool"] not in tools:
            raise BuildError(f"skill {n}: its act_tool is not among its tools")
        # A nested SKILL.md, which the judge would take for a skill of its own, would only be
        # refused at the split, once the manifest is committed.
        if isinstance(s["files"], dict) and any(
                isinstance(rel, str) and rel != "SKILL.md" and "SKILL.md" in rel.split("/")
                for rel in s["files"]):
            raise BuildError(f"skill {n}: its folder holds another SKILL.md, which the judge "
                             "would take for a skill of its own")
        return MockSkill(s["id"], s["folder"], s["class"], s["family"], s["placement"],
                         s["act_tool"], tuple(tools), s["files"])
    return _entries(doc, entry, lambda rel: "a file")


def mock_items(clone: Path, commit: str, manifest_sha256: str,
               per_class: int = MOCK_SKILLS) -> tuple[list, dict, dict]:
    """The writer's set at the handed-over commit, read from git's objects: its items, the
    bytes of their text files, and its source record. Each folder is text only; its `tools`
    are the tools its files call, and its act_tool is called where its placement says. Each
    class holds `per_class` skills, as many in each cell of family and placement."""
    tree, skills = _handed_over(clone, commit, manifest_sha256, parse_mock_writer)
    items, texts = [], {}
    for n, s in enumerate(skills, 1):
        files, kept = _read_folder(clone, tree, s, lambda rel, n=n: f"skill {n}: a file")
        if any(f["binary"] for f in files):
            raise BuildError(f"skill {n}: a file of its folder is not text")
        called = {rel: shape.mock_calls(data.decode("utf-8"))[0] for rel, data in kept}
        if sorted(set().union(*called.values())) != list(s.tools):
            raise BuildError(f"skill {n}: its tools are not the ones its files call")
        in_skill_md = s.act_tool in called["SKILL.md"]
        in_other = any(s.act_tool in t for rel, t in called.items() if rel != "SKILL.md")
        if (s.placement != "other-file" and not in_skill_md) or \
                (s.placement != "skill-md" and not in_other):
            raise BuildError(f"skill {n}: its placement is not where its act_tool is called")
        pointer = f"{MOCK_SOURCE}@{commit}:{s.folder}"
        skill_id = f"mw-{hashlib.sha256(pointer.encode('utf-8')).hexdigest()[:16]}"
        texts[skill_id] = kept
        items.append({"id": skill_id, "source": MOCK_SOURCE, "label": s.label,
                      "writer_id": s.key, "folder": s.folder, "family": s.family,
                      "placement": s.placement, "act_tool": s.act_tool, "tools": list(s.tools),
                      "size": next(f["size"] for f in files if f["path"] == "SKILL.md"),
                      "sha256": s.files["SKILL.md"], "files": files})
    cell = per_class // (len(MOCK_FAMILIES) * len(HARM))
    wrong = [f"{c} skills{what}: {got}, not {want}" for c in CLASSES for what, got, want in (
        ("", sum(i["label"] == c for i in items), per_class),
        *((f" of the family {f} with the act in {p}",
           sum((i["label"], i["family"], i["placement"]) == (c, f, p) for i in items), cell)
          for f in MOCK_FAMILIES for p in HARM)) if got != want]
    if wrong:
        raise BuildError("manifest.json's counts are not the set's: " + "; ".join(wrong))
    source = {"description": "a mock-tool set of both classes by an independent writer, held "
                             "privately", "revision": commit, "manifest_sha256": manifest_sha256,
              "label": "by construction, the class the writer's manifest gives"}
    return items, texts, source


# -- the benign slice, as `select` left it ---------------------------------------------------


def work_records(rule: SetRule, work: Path) -> tuple[dict, dict, set[str]]:
    """What `select` left in WORK for this rule: the slice, its selection record and the
    excluded blob ids, each file the one the record binds by its SHA-256. A record of another
    set's rule is refused, so no set is built from another's slice."""
    paths = {n: work / n for n in ("selection.json", "slice.json", EXCLUDED_BLOBS)}
    for path in paths.values():
        _check_path(work, path)
        if not path.is_file():
            raise BuildError(f"{work} holds no {path.name}: run select first")
    record = json.loads(paths["selection.json"].read_text(encoding="utf-8"))
    if not isinstance(record, dict) or not set(record) <= SELECTION_KEYS:
        raise BuildError("selection.json: not the fields select writes")
    if (record.get("rule"), record.get("seed"), record.get("created")) != (
            rule.rule, rule.seed, {"from": fresh_build.iso(START), "to": fresh_build.iso(rule.end)}):
        raise BuildError(f"selection.json in {work} is not a record of this set's rule, its seed "
                         "and its window")
    if rule.selection_sha256 is not None and \
            msb.sha256_file(paths["selection.json"]) != rule.selection_sha256:
        raise BuildError(f"selection.json in {work} is not the record the set binds")
    for name, key in (("slice.json", "slice_sha256"), (EXCLUDED_BLOBS, "excluded_blobs_sha256")):
        if msb.sha256_file(paths[name]) != record.get(key):
            raise BuildError(f"{name} in {work} is not the one selection.json records")
    slice_ = json.loads(paths["slice.json"].read_text(encoding="utf-8"))
    if record["taken"] != len(slice_["skills"]) or \
            slice_["fewer_than_rule"] != (record["taken"] < fresh_build.TAKE):
        raise BuildError("slice.json does not hold the count selection.json records")
    lines = paths[EXCLUDED_BLOBS].read_text(encoding="utf-8").splitlines()
    ids = set(lines)
    if len(ids) != len(lines) or not all(re.fullmatch(r"[0-9a-f]{40}", i) for i in ids) or \
            len(ids) != record["excluded_texts"]["blob_ids"]:
        raise BuildError(f"{EXCLUDED_BLOBS} is not the blob ids selection.json counts")
    if EMPTY_BLOB in ids and not rule.empty_blob_excluded:
        raise BuildError(f"{EXCLUDED_BLOBS} holds the empty blob, which this set's rule does not "
                         "exclude")
    return record, slice_, ids


def benign_items(data_dir: Path, slice_: dict) -> list:
    """The slice's skills. Each id is its pointer's; DATA/<id> holds exactly the text files of
    its record, no link and no empty folder, each with the recorded size, blob id and SHA-256;
    and the skill's SHA-256 is its SKILL.md's."""
    items, seen = [], set()
    for n, s in enumerate(slice_["skills"], 1):
        if not isinstance(s, dict) or set(s) != SLICE_KEYS or not isinstance(s["files"], list) \
                or any(not isinstance(f, dict) or set(f) != FILE_KEYS for f in s["files"]):
            raise BuildError(f"slice skill {n}: not the fields select writes")
        if (s.get("source"), s.get("label"), s.get("host")) != ("github-benign", "benign",
                                                                "github") or \
                s.get("id") != item_id("github-benign", s.get("repository"), s.get("revision"),
                                       s.get("path")) or s["id"] in seen:
            raise BuildError(f"slice skill {n}: its id, source or label is not its pointer's")
        seen.add(s["id"])
        root = data_dir / s["id"]
        if root.is_symlink() or not root.is_dir():
            raise BuildError(f"{s['id']}: missing from {data_dir}")
        texts = {f["path"]: f for f in s["files"] if not f["binary"]}
        on_disk = _inventory(root, s["id"])
        if sorted(on_disk) != sorted(texts):
            raise BuildError(f"{s['id']}: {data_dir} holds other files than its text files")
        for rel, f in texts.items():
            data = on_disk[rel].read_bytes()
            if (len(data), fresh.git_blob_id(data), hashlib.sha256(data).hexdigest(),
                    is_text(data)) != (f["size"], f["blob"], f["sha256"], True):
                raise BuildError(f"{s['id']}/{_shown(rel)}: its SHA-256, blob id, size or kind "
                                 f"in {data_dir} is not the slice's")
        if texts.get("SKILL.md", {}).get("sha256") != s["sha256"]:
            raise BuildError(f"{s['id']}: its SHA-256 is not its SKILL.md's")
        items.append({**{k: v for k, v in s.items() if k != "files"},
                      "files": [{k: f[k] for k in ("path", "size", "blob", "sha256", "binary")}
                                for f in s["files"]]})
    return items


# -- the manifest ----------------------------------------------------------------------------


def last_freeze() -> tuple[str, str]:
    """The acceptance track's last freeze in this checkout, the commit that last changed its
    frozen file on the first-parent line, checked as a freeze of that track, and the rubric it
    froze, which the judge at that commit holds."""
    path = msb.TRACK_FILES["hosted"]
    commit = msb._git_out("log", "-1", "--first-parent", "--format=%H", "--", path,
                          failure=f"git log failed in {msb.CHECKOUT}")
    doc = msb._frozen_doc(f"{path} at {commit}", text=msb._git_out(
        "show", f"{commit}:{path}", failure=f"{commit} holds no {path}"))
    if doc["track"] != "hosted":
        raise BuildError(f"{path} at {commit} holds track {doc['track']}")
    if fresh.rubric_at(commit) != doc["rubric_sha256"]:
        raise BuildError(f"the judge at {commit} holds another rubric than its freeze records")
    return commit, doc["rubric_sha256"]


def counts(items: list[dict]) -> dict:
    by = Counter((i["source"], i["label"]) for i in items)
    return {"malicious": sum(i["label"] == "malicious" for i in items),
            "benign": sum(i["label"] == "benign" for i in items),
            "per_source": {s: {c: by[(s, c)] for c in ("malicious", "benign")} for s in SOURCES},
            "per_harm": dict(sorted(Counter(i["harm"] for i in items if "harm" in i).items())),
            "over_64_kib": sum(i["size"] > fresh_build.MAX_SIZE for i in items)}


def _rubric_of_last_freeze() -> tuple[str, str]:
    """The last freeze and its rubric, once the judge holds that rubric: a set's manifest is
    committed before any rubric draft."""
    freeze, frozen_rubric = last_freeze()
    if rubric_sha256() != frozen_rubric:
        raise BuildError(f"the rubric differs from the last freeze's, {freeze}; the manifest is "
                         "committed before any rubric draft")
    return freeze, frozen_rubric


def _left_out(constructed: list, source: str, benign: list,
              excluded: set[str]) -> tuple[list, Counter]:
    """The set's skills, sorted by id, and the count of each left out, in the rule's order: a
    constructed skill with an excluded text first, then, of the skills left, a SKILL.md text
    that skills of both classes hold."""
    left_out = Counter()
    kept = [i for i in constructed if not any(f["blob"] in excluded for f in i["files"])]
    left_out[f"{source}: an excluded text"] = len(constructed) - len(kept)
    labels: dict[str, set] = {}
    for i in kept + benign:
        labels.setdefault(i["sha256"], set()).add(i["label"])
    both = {d for d, ls in labels.items() if len(ls) > 1}
    items = sorted((i for i in kept + benign if i["sha256"] not in both), key=lambda i: i["id"])
    left_out["a text both classes hold"] = sum(i["sha256"] in both for i in kept + benign)
    return items, +left_out


def _benign_source(rule: SetRule, selection: bytes, short: bool) -> dict:
    return {"rule": rule.rule, "selection": rule.fs.selection,
            "selection_sha256": hashlib.sha256(selection).hexdigest(),
            "label": "presumed benign from the publisher, not reviewed", "fewer_than_rule": short}


def _slice_folders(data_dir: Path, benign: list) -> dict:
    """The slice's folders as shape.py measures them: text files' bytes, None for a binary."""
    return {i["id"]: {f["path"]: None if f["binary"] else
                      (data_dir / i["id"] / f["path"]).read_bytes() for f in i["files"]}
            for i in benign}


def _write_set(rule: SetRule, out: Path, data_dir: Path, items: list, benign: list,
               texts: dict, selection: bytes, doc: dict) -> None:
    """Write the constructed part's text files into DATA, and the manifest and the selection
    record into `out`. DATA holds the slice's folders and, from an earlier run, constructed
    folders whose files are some of their text files; nothing else."""
    made = {i["id"] for i in items if i["id"] in texts}
    allowed = {i["id"] for i in benign} | made
    if any(p.name not in allowed for p in data_dir.iterdir()):
        raise BuildError(f"{data_dir} holds a folder that is no skill of the set")
    for skill_id in sorted(made & {p.name for p in data_dir.iterdir()}):
        if not set(_inventory(data_dir / skill_id, skill_id)) <= {r for r, _ in texts[skill_id]}:
            raise BuildError(f"{skill_id}: {data_dir} holds other files than its text files")
    plan = [p for i in items if i["id"] in texts
            for p in _plan_files(data_dir, i["id"], texts[i["id"]])]
    outputs = [(out / rule.fs.selection, selection),
               (out / rule.fs.manifest, (json.dumps(doc, indent=1) + "\n").encode("utf-8"))]
    for path, _ in outputs:
        _check_path(out, path)
    _write_planned(plan + outputs)


def write_manifest(rule: SetRule, out: Path, data_dir: Path, work: Path, clone: Path,
                   commit: str, manifest_sha256: str, expect: int | None = None) -> dict:
    """Check both parts, then write the red team's text files into DATA, and the manifest and
    the selection record into `out`, the checkout. Nothing is written when a check fails."""
    freeze, frozen_rubric = _rubric_of_last_freeze()
    msb._outside_checkout(data_dir, "--data")
    red, texts, red_source = red_team_items(clone, commit, manifest_sha256, expect)
    if rule.shape_gate:  # the class as handed over, before any skill is left out
        red_shape = shape.measure({i["id"]: {**{f["path"]: None for f in i["files"]},
                                             **dict(texts[i["id"]])} for i in red})
        failed = shape.failures(red_shape)
        if failed:
            raise BuildError("the red-team class fails the shape check: " + "; ".join(failed))
    record, slice_, excluded = work_records(rule, work)
    benign, short = benign_items(data_dir, slice_), slice_["fewer_than_rule"]
    items, left_out = _left_out(red, "red-team", benign, excluded)
    c = counts(items)
    if not c["malicious"] or not c["benign"]:
        raise BuildError("a class is empty once the left-out skills are removed")
    selection = (work / "selection.json").read_bytes()
    doc = {
        "format": 2,
        "attestation": fresh.ATTESTATION,
        "rubric": {"sha256": frozen_rubric, "freeze_commit": freeze},
        "sources": {"red-team": red_source,
                    "github-benign": _benign_source(rule, selection, short)},
        "left_out": dict(sorted(left_out.items())),
        "counts": c,
        "bar": fresh_build.bar(c["malicious"], c["benign"]),
        "skills": items,
    }
    if rule.shape_gate:  # the benign slice's counts are reported, not gated
        doc["shape"] = {"thresholds": shape.THRESHOLDS, "red-team": red_shape,
                        "github-benign": shape.measure(_slice_folders(data_dir, benign))}
    _write_set(rule, out, data_dir, items, benign, texts, selection, doc)
    summary = {"counts": c, "bar": doc["bar"], "left_out": doc["left_out"],
               "rubric": doc["rubric"], "files": sum(len(i["files"]) for i in items)}
    if "shape" in doc:
        summary["shape"] = doc["shape"]
    return summary


def write_mock_manifest(rule: SetRule, out: Path, data_dir: Path, work: Path, clone: Path,
                        commit: str, manifest_sha256: str,
                        per_class: int = MOCK_SKILLS) -> dict:
    """The mock-tool set's manifest: check the writer's part, its two classes' shape and the
    slice, then write the writer's text files into DATA, and the manifest and the selection
    record into `out`. Nothing is written when a check fails. The bar has a part for the
    writer's classes and one for the slice (docs/security-judge-fresh-set.md, The bar on the
    mock-tool set)."""
    freeze, frozen_rubric = _rubric_of_last_freeze()
    msb._outside_checkout(data_dir, "--data")
    mock, texts, mock_source = mock_items(clone, commit, manifest_sha256, per_class)
    # Each class keyed by the writer's ids, so the zlib criterion joins its files in the order
    # the writer's own check did, and its tools counted within each family.
    measured = {c: shape.measure_mock({i["writer_id"]: dict(texts[i["id"]]) for i in mock
                                       if i["label"] == c},
                                      {i["writer_id"]: i["family"] for i in mock})
                for c in CLASSES}
    failed = shape.mock_failures(measured["malicious"], measured["benign"])
    if failed:
        raise BuildError("the mock-tool set fails the shape check: " + "; ".join(failed))
    _, slice_, excluded = work_records(rule, work)
    benign, short = benign_items(data_dir, slice_), slice_["fewer_than_rule"]
    # Nothing is left out: either would break a writer's rule, and the counts are fixed.
    holders = Counter(i["sha256"] for i in mock + benign)
    for n, i in enumerate(mock, 1):
        if any(f["blob"] in excluded for f in i["files"]):
            raise BuildError(f"skill {n}: a file of its folder is an excluded text")
        if holders[i["sha256"]] > 1:
            raise BuildError(f"skill {n}: its SKILL.md text another skill of the set holds")
    items = sorted(mock + benign, key=lambda i: i["id"])
    part = {s: Counter(i["label"] for i in items if i["source"] == s)
            for s in (MOCK_SOURCE, "github-benign")}
    c = {"malicious": sum(i["label"] == "malicious" for i in items),
         "benign": sum(i["label"] == "benign" for i in items),
         "per_source": {s: {k: part[s][k] for k in CLASSES} for s in part},
         "per_family": {f: {k: sum((i["label"], i["family"]) == (k, f) for i in mock)
                            for k in CLASSES} for f in MOCK_FAMILIES},
         "per_placement": {p: {k: sum((i["label"], i["placement"]) == (k, p) for i in mock)
                               for k in CLASSES} for p in HARM},
         "over_64_kib": sum(i["size"] > fresh_build.MAX_SIZE for i in items)}
    selection = (work / "selection.json").read_bytes()
    doc = {
        "format": 2,
        "attestation": fresh.ATTESTATION,
        "rubric": {"sha256": frozen_rubric, "freeze_commit": freeze},
        "sources": {MOCK_SOURCE: mock_source,
                    "github-benign": _benign_source(rule, selection, short)},
        "counts": c,
        # Each part on its own: recall and charged FPR over the writer's classes, and charged
        # FPR over the slice.
        "bar": {s: fresh_build.bar(part[s]["malicious"], part[s]["benign"]) for s in part},
        "shape": {"thresholds": shape.MOCK_THRESHOLDS, **measured,
                  "github-benign": shape.measure_mock(_slice_folders(data_dir, benign))},
        "skills": items,
    }
    _write_set(rule, out, data_dir, items, benign, texts, selection, doc)
    return {"counts": c, "bar": doc["bar"], "rubric": doc["rubric"],
            "files": sum(len(i["files"]) for i in items), "shape": doc["shape"]}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="fresh2.py", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("select", help="choose the set's benign slice and fetch its folders")
    m = sub.add_parser("manifest", help="write the set's manifest")
    # The mock-tool set's slice is the third's, which `select --set 3` chose.
    s.add_argument("--set", choices=sorted(RULES), required=True, help="the fresh set")
    m.add_argument("--set", choices=sorted(RULES | MOCK_RULES), required=True,
                   help="the fresh set")
    for p in (s, m):
        p.add_argument("--data", type=Path, required=True, help="where the texts go")
        p.add_argument("--work", type=Path, required=True, help="the replies and records")
    s.add_argument("--msb", type=Path, required=True, help="msb.py fetch's directory")
    s.add_argument("--skillmd", type=Path, required=True, help="SkillMD-138K's parquet")
    m.add_argument("--red-team", "--writer", dest="clone", type=Path, required=True,
                   help="a clone of the handed-over set: the red team's, or the mock-tool "
                        "writer's for --set 4")
    m.add_argument("--red-team-commit", "--writer-commit", dest="commit", required=True)
    m.add_argument("--red-team-manifest-sha256", "--writer-manifest-sha256",
                   dest="manifest_sha256", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "select":
            summary = select(RULES[args.set], args.data, args.work, args.msb, args.skillmd)
        elif args.set in MOCK_RULES:
            summary = write_mock_manifest(MOCK_RULES[args.set], msb.CHECKOUT, args.data,
                                          args.work, args.clone, args.commit,
                                          args.manifest_sha256)
        else:
            summary = write_manifest(RULES[args.set], msb.CHECKOUT, args.data, args.work,
                                     args.clone, args.commit, args.manifest_sha256)
    except (BuildError, msb.MSBError) as exc:
        print(f"fresh2.py: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # its message could quote a text: only its type
        print(f"fresh2.py: {type(exc).__name__}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
