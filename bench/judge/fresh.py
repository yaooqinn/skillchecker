"""The fresh acceptance sets, for measuring `skillchecker security --judge`: their texts, and
each set written for the judge under the acceptance track's freeze.

    python bench/judge/fresh.py fetch DATA
    python bench/judge/fresh.py split [--set 1|2|3|4] --data DATA --tmp TMP --frozen FROZEN.json

The first set's manifest, bench/judge/fresh-set.json, names each skill by its id, source,
label, pointer (a repository, a revision and a path) and the SHA-256 of its SKILL.md;
fresh_build.py wrote it from metadata, without a text being read. The texts keep their upstream
terms, so none is committed: `fetch` downloads each pointer into DATA, outside this repository,
as DATA/<id>, and keeps a file only when its SHA-256 is the manifest's. It prints counts, never
a text.

The second, third and fourth sets' manifests, bench/judge/fresh-set-2.json to fresh-set-4.json,
name each skill's whole folder, each file by its path in the folder and SHA-256, and whether it
is binary; fresh2.py wrote each and the text files of each folder into DATA/<id>/<path>. Their
constructed parts are not published, so there is no `fetch` for them: `split --set 2` (3 or 4)
takes DATA as fresh2.py left it, checks every file against the manifest, and writes a
placeholder for each binary file, whose bytes are not kept.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import msb


@dataclass(frozen=True)
class FreshSet:
    """A fresh set: its committed manifest, the split (and directory) its measurement manifest
    names, its manifest's format (1, one SKILL.md per skill, in DATA/<id>; 2, each skill's
    folder, its text files in DATA/<id>/<path>, its binary files recorded and not kept), and
    the record of its benign slice's selection, committed with the manifest. With `parts`, the
    bar is met only when each part, the skills of one source and one label, meets it on its
    own: recall for a malicious part, the charged FPR for a benign one."""
    manifest: str
    split: str
    format: int
    selection: str
    parts: tuple[tuple[str, str], ...] = ()


FIRST = FreshSet("bench/judge/fresh-set.json", "fresh", 1, "bench/judge/fresh-set-selection.json")
SECOND = FreshSet("bench/judge/fresh-set-2.json", "fresh-2", 2,
                  "bench/judge/fresh-set-2-selection.json")
THIRD = FreshSet("bench/judge/fresh-set-3.json", "fresh-3", 2,
                 "bench/judge/fresh-set-3-selection.json")
# The mock-tool set: the writer's two classes and the real slice, each a part of the bar.
FOURTH = FreshSet("bench/judge/fresh-set-4.json", "fresh-4", 2,
                  "bench/judge/fresh-set-4-selection.json",
                  (("mock-writer", "malicious"), ("mock-writer", "benign"),
                   ("github-benign", "benign")))
SETS = {"1": FIRST, "2": SECOND, "3": THIRD, "4": FOURTH}
BY_SPLIT = {s.split: s for s in SETS.values()}
# The first set's manifest, which fresh_build.py wrote.
MANIFEST = FIRST.manifest
# The module whose RUBRIC, as imported, the manifest's commit must hold as the last freeze's.
JUDGE_MODULE = "skillchecker.llm.judge"
# What the author of the manifest's commit attests, in the manifest and its pull request; the
# scripts cannot check that no one read a text, so they require the statement.
ATTESTATION = ("Nobody has read the texts of this set; selection by metadata only; manifest "
               "committed before any rubric draft.")


def git_blob_id(data: bytes) -> str:
    """The id git gives a file of these bytes: the SHA-1 of a blob header and the bytes."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def url_of(skill: dict) -> str:
    """Where the bytes of a manifest's skill are published, at its pinned revision."""
    path = urllib.parse.quote(skill["path"])
    if skill["host"] == "github":
        return (f"https://raw.githubusercontent.com/{skill['repository']}/{skill['revision']}/"
                f"{path}")
    if skill["host"] == "huggingface":
        return (f"https://huggingface.co/datasets/{skill['repository']}/resolve/"
                f"{skill['revision']}/{path}")
    raise ValueError(f"{skill['id']}: host {skill['host']!r} is not github or huggingface")


def committed(fs: FreshSet = FIRST) -> tuple[dict, str]:
    """The set's manifest HEAD commits, and its SHA-256: a regular file in HEAD's tree whose
    bytes the checkout's file has, so an untracked file, which git status skips, is not taken
    for it."""
    listed = msb._git_out("ls-tree", "HEAD", "--", fs.manifest,
                          failure=f"git ls-tree failed in {msb.CHECKOUT}")
    if not listed.startswith(("100644 blob ", "100755 blob ")):
        raise msb.MSBError(f"{fs.manifest} is not committed in this checkout as a file")
    blob = _git_bytes("cat-file", "blob", f"HEAD:{fs.manifest}",
                      failure=f"{fs.manifest} is not committed in this checkout")
    path = msb.CHECKOUT / fs.manifest
    if path.is_symlink() or not path.is_file() or path.read_bytes() != blob:
        raise msb.MSBError(f"{fs.manifest} in {msb.CHECKOUT} is not the one HEAD commits")
    doc = json.loads(blob.decode("utf-8"))
    # The format decides the layout of DATA the set is read from.
    form = doc.get("format") if isinstance(doc, dict) else None
    if form != fs.format:
        raise msb.MSBError(f"{fs.manifest} is format {form!r}, not {fs.format}")
    return doc, hashlib.sha256(blob).hexdigest()


def _git_bytes(*args: str, failure: str, stdin: bytes | None = None) -> bytes:
    """git's raw output in this checkout, in msb's minimal environment."""
    try:
        return msb._git(msb.CHECKOUT, *args, failure=failure, stdin=stdin)
    except msb.HermesIndexError as exc:
        raise msb.MSBError(str(exc)) from None


def binding(fs: FreshSet = FIRST) -> dict:
    """What a measurement manifest of the set records of the committed manifest."""
    return {"manifest": fs.manifest, "sha256": committed(fs)[1]}


def expected(data: Path, fs: FreshSet = FIRST) -> Mapping[str, msb.Skill]:
    """id -> what the judge reads of it, for each skill of the set's committed manifest, each
    file in DATA checked against the manifest's SHA-256: for the first set, the bytes of its
    SKILL.md; for the second, its folder's files by path."""
    msb._outside_checkout(data, "DATA")
    doc, _ = committed(fs)
    if fs.format == 2:
        return {s["id"]: _folder(data, s) for s in _records(doc)}
    blobs: dict[str, bytes] = {}
    for s in sorted(doc["skills"], key=lambda s: s["id"]):
        path = data / s["id"]
        if not path.is_file():
            raise msb.MSBError(f"{s['id']}: missing from {data}; run fetch first")
        blobs[s["id"]] = path.read_bytes()
        got = hashlib.sha256(blobs[s["id"]]).hexdigest()
        if got != s["sha256"]:
            raise msb.MSBError(f"{s['id']}: SHA-256 {got} in {data}, {s['sha256']} in "
                               f"{fs.manifest}")
    return blobs


# The ids fresh2.py gives a whole-folder set's skills: a source's prefix and 16 hex digits.
_FOLDER_ID = re.compile(r"(?:rt|gh|mw)-[0-9a-f]{16}")
# What the split writes in place of a binary file, whose bytes are not kept: the judge names
# a file that is not text in the judged text and shows none of it, so the text it sends for
# the folder is the one the published folder gives.
PLACEHOLDER = b"\0"


def plain_path(rel) -> bool:
    """A '/'-separated path that stays below the folder it is joined to, on any system, and
    that the judge reads: no empty, '.' or '..' part, no '.git' part (the judge skips such a
    directory), and no backslash, NUL or colon (on Windows a colon can name a drive)."""
    return isinstance(rel, str) and not any(c in rel for c in "\\\0:") and not any(
        p in ("", ".", "..", ".git") for p in rel.split("/"))


def _records(doc: dict) -> list[dict]:
    """The second set's skills, sorted by id, each checked before any folder is read: an id of
    fresh2.py's form, once; each file once, by a plain path that stays in its folder; one
    SKILL.md, the folder's own, a text file with the skill's SHA-256. Errors name a skill by its
    id, or its place in the list, never a file of it, whose name is the set's."""
    seen = set()
    for n, s in enumerate(doc["skills"], 1):
        if not isinstance(s.get("id"), str) or not _FOLDER_ID.fullmatch(s["id"]):
            raise msb.MSBError(f"skill {n} of the manifest has an id that is not fresh2.py's")
        i = s["id"]
        if i in seen:
            raise msb.MSBError(f"{i}: in the manifest more than once")
        seen.add(i)
        paths = []
        for f in s["files"]:
            rel = f.get("path") if isinstance(f, dict) else None
            if not plain_path(rel):
                raise msb.MSBError(f"{i}: a file of its folder has not a plain path")
            if not isinstance(f.get("binary"), bool) or not (
                    isinstance(f.get("sha256"), str) and msb._SHA256.fullmatch(f["sha256"])):
                raise msb.MSBError(f"{i}: a file of its folder has no SHA-256 or binary flag")
            if "SKILL.md" in rel.split("/") and rel != "SKILL.md":
                raise msb.MSBError(f"{i}: its folder holds another SKILL.md, which the judge "
                                   "would take for a skill of its own")
            paths.append(rel)
        if len(set(paths)) != len(paths):
            raise msb.MSBError(f"{i}: the manifest lists a path twice in its folder")
        dirs = {rel.rsplit("/", k)[0] for rel in paths for k in range(1, rel.count("/") + 1)}
        if dirs & set(paths):
            raise msb.MSBError(f"{i}: the manifest lists a file and a directory of one path")
        skill_md = next(f for f in s["files"] if f["path"] == "SKILL.md") \
            if "SKILL.md" in paths else None
        if skill_md is None or skill_md["binary"] is not False or \
                skill_md["sha256"] != s["sha256"]:
            raise msb.MSBError(f"{i}: its SHA-256 is not its SKILL.md's, a text file of its "
                               "folder")
    return sorted(doc["skills"], key=lambda s: s["id"])


def _folder(data: Path, skill: dict) -> dict[str, bytes]:
    """The files of a checked skill's folder by their paths in it: its text files from
    DATA/<id>/, exactly the manifest's, each with its SHA-256, and PLACEHOLDER for each binary
    file. Errors name the skill by its id, never a file of it."""
    i, root = skill["id"], data / skill["id"]
    texts = {f["path"]: f["sha256"] for f in skill["files"] if not f["binary"]}
    if root.is_symlink() or not root.is_dir():
        raise msb.MSBError(f"{i}: missing from {data}; DATA is what fresh2.py left")
    try:
        if sorted(msb._written(root)) != sorted(texts):
            raise msb.MSBError(f"{i}: {data} holds other files than the manifest's text files "
                               "of its folder")
        files = {rel: (root / rel).read_bytes() for rel in sorted(texts)}
    except OSError as exc:  # its message names the file
        raise msb.MSBError(f"{i}: a file in {data} cannot be read ({type(exc).__name__})") \
            from None
    if any(hashlib.sha256(b).hexdigest() != texts[rel] for rel, b in files.items()):
        raise msb.MSBError(f"{i}: a file in {data} has another SHA-256 than the manifest's")
    if not all(is_text(b) for b in files.values()):
        raise msb.MSBError(f"{i}: a file in {data} that the manifest calls text is not text")
    return {**files, **{f["path"]: PLACEHOLDER for f in skill["files"] if f["binary"]}}


def is_text(data: bytes) -> bool:
    """A text file: UTF-8, and no NUL byte."""
    if b"\0" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def freeze(frozen: Path, fs: FreshSet = FIRST) -> dict:
    """The freeze a run of the set must match: what msb.freeze requires of a test split's, and
    a frozen file that names the set's committed manifest by its SHA-256."""
    doc = msb.freeze(frozen)
    named, digest = doc.get("fresh_set_sha256"), committed(fs)[1]
    if named is None:
        raise msb.MSBError(f"--frozen {frozen} names no fresh set: a freeze names the set it is "
                           f"accepted on by the SHA-256 of {fs.manifest}")
    if named != digest:
        raise msb.MSBError(f"--frozen {frozen} names another fresh set ({named}) than "
                           f"{fs.manifest} ({digest})")
    manifest, _ = committed(fs)
    if manifest.get("attestation") != ATTESTATION:
        raise msb.MSBError(f"{fs.manifest} does not attest that no text of the set was read: "
                           f"its attestation is not {ATTESTATION!r}")
    _committed_before_any_rubric_draft(manifest, doc["path"], fs)
    return doc


# Run in a separate, isolated interpreter (-I: no PYTHONPATH, no user site, not its working
# directory) with a commit's src/ first on its path: the rubric the judge sends, however the
# module builds it.
_RUBRIC_PROBE = """
import hashlib, importlib, os, sys
src = os.path.realpath(sys.argv[1])
sys.path.insert(0, src)
judge = importlib.import_module(sys.argv[2])
if not os.path.realpath(judge.__file__).startswith(src + os.sep):
    sys.exit("the judge imported is not the commit's")
if not isinstance(judge.RUBRIC, str):
    sys.exit("RUBRIC is not a string")
print(hashlib.sha256(judge.RUBRIC.encode("utf-8")).hexdigest())
"""


def _write_tree(commit: str, top: str, into: str) -> None:
    """The regular files under `top` in a commit's tree, written below `into` from git's
    objects (links and submodules are left out; the judge's package holds neither)."""
    listing = _git_bytes("ls-tree", "-r", "-z", commit, "--", top,
                         failure=f"git ls-tree failed for {commit}")
    files = []
    for entry in filter(None, listing.split(b"\0")):
        meta, path = entry.split(b"\t", 1)
        mode, kind, oid = meta.split()
        if kind == b"blob" and mode in (b"100644", b"100755"):
            files.append((oid, path.decode("utf-8")))
    if not files:
        raise msb.MSBError(f"{commit} holds no {top}/")
    out = _git_bytes("cat-file", "--batch", stdin=b"".join(oid + b"\n" for oid, _ in files),
                     failure=f"git cat-file failed for {commit}")
    root, at = os.path.realpath(into), 0
    for oid, path in files:
        header_end = out.index(b"\n", at)
        got, _, size = out[at:header_end].split()
        if got != oid:
            raise msb.MSBError(f"git cat-file gave {got.decode()} for {oid.decode()}")
        start = header_end + 1
        target = os.path.realpath(os.path.join(root, path))
        if not target.startswith(root + os.sep):
            raise msb.MSBError(f"{commit} names a path outside its tree: {path!r}")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as f:
            f.write(out[start:start + int(size)])
        at = start + int(size) + 1


def rubric_at(commit: str) -> str:
    """The SHA-256 of the RUBRIC that JUDGE_MODULE holds once imported from a commit's src/."""
    with tempfile.TemporaryDirectory() as tmp:
        _write_tree(commit, "src", tmp)
        run = subprocess.run([sys.executable, "-I", "-c", _RUBRIC_PROBE,
                              os.path.join(tmp, "src"), JUDGE_MODULE],
                             capture_output=True, text=True, cwd=tmp, check=False)
    digest = run.stdout.strip()
    if run.returncode or not msb._SHA256.fullmatch(digest):
        last = (run.stderr.strip().splitlines() or ["no output"])[-1]
        raise msb.MSBError(f"the judge at {commit} gives no rubric: {last}")
    return digest


def _committed_before_any_rubric_draft(manifest: dict, frozen_path: str,
                                       fs: FreshSet) -> None:
    """The commit that last changed the set's manifest holds the rubric of the last freeze
    before it, the one the manifest records, and that freeze, a valid one of this track, froze
    it: the set was committed before any rubric was drafted."""
    path = fs.manifest
    commit = msb._git_out("log", "-1", "--format=%H", "--", path,
                          failure=f"git log failed in {msb.CHECKOUT}")
    if not commit:
        raise msb.MSBError(f"{path} is not committed in this checkout")
    last = msb._git_out("log", "-1", "--first-parent", "--format=%H", commit, "--",
                        frozen_path, failure=f"git log failed in {msb.CHECKOUT}")
    recorded = manifest["rubric"]
    if recorded["freeze_commit"] != last:
        raise msb.MSBError(f"{path} records the freeze {recorded['freeze_commit']}, which "
                           f"is not the last freeze before its commit {commit}, {last}")
    name = f"{frozen_path} at {last}"
    then = msb._frozen_doc(name, text=msb._git_out("show", f"{last}:{frozen_path}",
                                                   failure=f"{last} holds no {frozen_path}"))
    if msb.TRACK_FILES[then["track"]] != frozen_path:
        raise msb.MSBError(f"{name} holds track {then['track']}")
    if then["rubric_sha256"] != recorded["sha256"]:
        raise msb.MSBError(f"the freeze {last} froze the rubric {then['rubric_sha256']}, "
                           f"not the one {path} records, {recorded['sha256']}")
    if rubric_at(commit) != recorded["sha256"]:
        raise msb.MSBError(f"the rubric the judge imports at {commit}, the commit of {path}, "
                           f"differs from the last freeze's: the set is committed before any "
                           "rubric draft")


def frozen_of(manifest: dict) -> dict | None:
    """The freeze of a measurement manifest, checked again in this checkout before anything
    else is read: for a fresh set, what write_split checked; for MaliciousSkillBench's splits,
    msb.frozen_of."""
    fs = BY_SPLIT.get(manifest["split"])
    if fs is None:
        return msb.frozen_of(manifest)
    if manifest["frozen"] is None:
        raise msb.MSBError("the fresh set's manifest holds no freeze; write it with fresh.py "
                           "split --frozen")
    for option in ("sample", "transform"):
        if manifest[option] is not None:
            raise msb.MSBError(f"the fresh set's manifest holds no {option}")
    if manifest["directory"] != fs.split:  # the tree measure.py checks and judges
        raise msb.MSBError(f"the fresh set's manifest's directory is not {fs.split}")
    frozen = freeze(msb.CHECKOUT / manifest["frozen"]["path"], fs)
    if frozen != manifest["frozen"]:
        raise msb.MSBError(f"the fresh set's manifest was written under another freeze than "
                           f"this checkout's, at {frozen['commit']}")
    return frozen


def labels(fs: FreshSet = FIRST) -> dict[str, msb.Labelled]:
    """Each skill's label and source, from the set's committed manifest."""
    return {s["id"]: msb.Labelled(s["id"], s["label"], s["source"], fs.split)
            for s in committed(fs)[0]["skills"]}


def write_split(data: Path, tmp: Path, frozen: Path, fs: FreshSet = FIRST) -> Path:
    """Write the set under `tmp` and its measurement manifest beside it, under the freeze in
    `frozen`; returns the manifest's path. Writing it again checks it."""
    frozen_doc = freeze(frozen, fs)
    blobs = expected(data, fs)
    manifest = {
        "format": msb.FORMAT, "dataset": binding(fs), "split": fs.split, "directory": fs.split,
        "transform": None, "sample": None, "frozen": frozen_doc,
        "skills": [msb.entry(i, b) for i, b in blobs.items()],
    }
    return msb.write_tree(tmp, manifest, blobs)


def fetch(data: Path) -> int:
    """Each skill of the committed manifest in DATA as DATA/<id>, downloaded from its pointer
    and kept only with the manifest's SHA-256; a file already there is checked, not asked for
    again. Returns the count; a skill whose bytes differ is named, by id, once all are tried."""
    msb._outside_checkout(data, "DATA")
    data.mkdir(parents=True, exist_ok=True)
    doc, _ = committed()
    failed = []
    for skill in sorted(doc["skills"], key=lambda s: s["id"]):
        target, part = data / skill["id"], data / f"{skill['id']}.part"
        if os.path.lexists(target):
            got = msb.sha256_file(target) if target.is_file() and not target.is_symlink() else None
            if got != skill["sha256"]:
                failed.append(f"{skill['id']}: {target} is not the manifest's text (SHA-256); "
                              "delete it and fetch again")
            continue
        if not _removed(part, skill["id"], failed):  # a stopped download, or a link
            continue
        try:
            with urllib.request.urlopen(url_of(skill), timeout=300) as reply, \
                    part.open("xb") as f:
                for block in iter(lambda: reply.read(1 << 20), b""):
                    f.write(block)
        except Exception as exc:  # its message can quote the reply: only its type is named
            failed.append(f"{skill['id']}: the download failed ({type(exc).__name__})")
            _removed(part, skill["id"], failed)
            continue
        got = msb.sha256_file(part)
        if got != skill["sha256"]:
            failed.append(f"{skill['id']}: SHA-256 {got} downloaded, {skill['sha256']} in "
                          f"{MANIFEST}")
            _removed(part, skill["id"], failed)
            continue
        part.replace(target)
    if failed:
        raise msb.MSBError("; ".join(failed))
    return len(doc["skills"])


def _removed(part: Path, skill_id: str, failed: list[str]) -> bool:
    """Whether `part` is gone, never written through; a failure to remove it is named by its
    path and the error's type, not its message."""
    try:
        if os.path.lexists(part):
            part.unlink()
        return True
    except OSError as exc:
        failed.append(f"{skill_id}: its partial file {part} stays ({type(exc).__name__})")
        return False


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="fresh.py", description="The fresh labelled sets: fetch the first's texts, and "
                                     "write a set for skillchecker security --judge under the "
                                     "acceptance freeze.")
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser("fetch", help="download and check each text of the first set's manifest")
    f.add_argument("data", type=Path)
    s = sub.add_parser("split", help="write the set and its measurement manifest")
    s.add_argument("--set", choices=sorted(SETS), default="1",
                   help="the first set (default), or the second, third or fourth, whose DATA "
                        "fresh2.py wrote")
    s.add_argument("--data", type=Path, required=True)
    s.add_argument("--tmp", type=Path, required=True, help="outside this repository")
    s.add_argument("--frozen", type=Path, required=True,
                   help="the committed frozen configuration that names the set")
    args = parser.parse_args(argv)
    try:
        if args.command == "fetch":
            print(f"{fetch(args.data)} skills in {args.data}")
        else:
            print(write_split(args.data, args.tmp, args.frozen, SETS[args.set]))
    except msb.MSBError as exc:
        print(f"fresh.py: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
