"""MaliciousSkillBench at a pinned revision, for measuring `skillchecker security --judge`.

    python bench/judge/msb.py fetch DATA
    python bench/judge/msb.py split --data DATA --tmp TMP [--split validation|test]
        [--transform headings] [--sample N] [--frozen FROZEN.json]

`fetch` downloads primary.parquet and splits/source_disjoint.csv at the pinned revision, without
a token, and keeps a file only when its SHA-256 is the pinned one. `split` writes each row of one
split of the source-disjoint protocol as TMP/<directory>/<benchmark_id>/SKILL.md (the row's
skill_text, else its public_skill_text), and beside that directory a measurement manifest: the
two file digests, the split, and each benchmark_id with the SHA-256 of its text. Labels and
sources stay in the CSV, and the manifest stays outside the judged directory, so the model sees
only the text. Each written file is read back and checked against the manifest.

The skill texts keep their upstream terms: TMP must be outside this repository. Reading Parquet
needs pyarrow.
"""
import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

REPOSITORY = "ProtectSkills/MaliciousSkillBench"
REVISION = "d4b42ce5766a6e0359c987cf59c1007cb3795a90"
SOURCE = f"https://huggingface.co/datasets/{REPOSITORY}/resolve/{REVISION}"
PARQUET, CSV = "primary.parquet", "source_disjoint.csv"
# Local name -> (path at the revision, SHA-256).
PINNED = {
    PARQUET: ("primary.parquet",
              "1d6382017f259bde0b699d402318f3c03f16b2e8ed2363a346b77a5465f06a06"),
    CSV: ("splits/source_disjoint.csv",
          "b39846be5adde9b5a9d79019833b2990a3cc71965f5229e5789c6a1da6a20b43"),
}
FORMAT = 1
SPLITS = ("validation", "test")
LABELS = {"1": "malicious", "0": "benign"}
FROZEN_KEYS = ("judge", "identity", "rubric_sha256", "max_output_tokens")
CHECKOUT = Path(__file__).resolve().parents[2]


class MSBError(Exception):
    """Data that is not the pinned revision, or a split that cannot be written as asked."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def inside(path: Path, top: Path) -> bool:
    return Path(os.path.realpath(path)).is_relative_to(os.path.realpath(top))


# -- fetch -----------------------------------------------------------------------------------


def fetch(dest: Path, source: str = SOURCE) -> None:
    """Each pinned file in `dest`. A file already there is kept when its digest is the pinned
    one and refused otherwise; a download is kept only with the pinned digest."""
    dest.mkdir(parents=True, exist_ok=True)
    for name, (remote, digest) in PINNED.items():
        target = dest / name
        if target.exists():
            _check_digest(target, digest)
            continue
        part = dest / f"{name}.part"
        with urllib.request.urlopen(f"{source}/{remote}", timeout=300) as reply, \
                part.open("wb") as f:
            for block in iter(lambda: reply.read(1 << 20), b""):
                f.write(block)
        try:
            _check_digest(part, digest, name)
        except MSBError:
            part.unlink()
            raise
        part.replace(target)


def _check_digest(path: Path, digest: str, name: str | None = None) -> None:
    got = sha256_file(path)
    if got != digest:
        raise MSBError(f"{name or path.name}: SHA-256 {got}, expected {digest} (revision "
                       f"{REVISION}); delete {path} and fetch again")


def verified(data: Path, names=None) -> dict[str, str]:
    """The pinned files in `data` (or those of them in `names`), each checked: name ->
    SHA-256."""
    names = list(names or PINNED)
    for name in names:
        if not (data / name).is_file():
            raise MSBError(f"{data / name} is missing; run fetch first")
        _check_digest(data / name, PINNED[name][1])
    return {name: PINNED[name][1] for name in names}


# -- the labels ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Labelled:
    id: str
    label: str  # "malicious" or "benign"
    source: str
    split: str


def read_csv(path: Path) -> dict[str, Labelled]:
    """The split table: one row per benchmark_id."""
    rows: dict[str, Labelled] = {}
    with path.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            i = r["benchmark_id"]
            if i in rows:
                raise MSBError(f"{path.name}: {i} more than once")
            if r["label"] not in LABELS:
                raise MSBError(f"{path.name}: {i}: label {r['label']!r} is not 0 or 1")
            rows[i] = Labelled(i, LABELS[r["label"]], r["source_id"], r["split"])
    return rows


def read_texts(path: Path, wanted: dict[str, Labelled]) -> dict[str, str]:
    """The text of each wanted id: skill_text, else public_skill_text. Each id must be in the
    Parquet file once, with the label the CSV gives it, and have a text."""
    import pyarrow.parquet as pq  # only this step reads Parquet

    table = pq.read_table(path, columns=["benchmark_id", "label", "skill_text",
                                         "public_skill_text"]).to_pydict()
    texts: dict[str, str] = {}
    for i, label, text, public in zip(table["benchmark_id"], table["label"],
                                      table["skill_text"], table["public_skill_text"]):
        if i not in wanted:
            continue
        if i in texts:
            raise MSBError(f"{path.name}: {i} more than once")
        if LABELS.get(label) != wanted[i].label:
            raise MSBError(f"{i}: label {label!r} in {path.name}, {wanted[i].label} in {CSV}")
        texts[i] = text if text else public
        if not texts[i]:
            raise MSBError(f"{i}: no skill_text and no public_skill_text")
    missing = sorted(set(wanted) - set(texts))
    if missing:
        raise MSBError(f"{path.name}: no row for {', '.join(missing[:5])}")
    return texts


# -- the template transform ------------------------------------------------------------------

_ATX = re.compile(r" {0,3}#{1,6}(?:[ \t]|$)")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")


def strip_headings(text: str) -> str:
    """The text without its ATX heading lines (up to three spaces, one to six '#', then a space,
    a tab or the end of the line) outside fenced code blocks; nothing else changes. A fence
    closes on a line of only the same character, at least as many, as CommonMark has it."""
    out, fence = [], None
    for line in re.split(r"(?<=\n)", text):
        body = line.rstrip("\n").rstrip("\r")
        opening = _FENCE.match(body)
        if fence is None:
            if opening:
                fence = opening.group(1)
            elif _ATX.match(body):
                continue
        elif opening and opening.group(1)[0] == fence[0] and len(opening.group(1)) >= len(
                fence) and not body[opening.end():].strip():
            fence = None
        out.append(line)
    return "".join(out)


TRANSFORMS = {"headings": strip_headings}


# -- one split -------------------------------------------------------------------------------


def write_split(data: Path, tmp: Path, split: str, transform: str | None = None,
                sample: int | None = None, frozen: Path | None = None) -> Path:
    """Write one split under `tmp` and its manifest beside it; returns the manifest's path.
    Writing the same split again leaves the same files; a tree that differs is refused."""
    if split not in SPLITS:
        raise MSBError(f"--split is one of {', '.join(SPLITS)}")
    if split == "test":
        if transform is not None or sample is not None:
            raise MSBError("--transform and --sample are for validation only")
        frozen_doc = _committed_frozen(frozen)
    elif frozen is not None:
        raise MSBError("--frozen is for --split test")
    else:
        frozen_doc = None
    if inside(tmp, CHECKOUT):
        raise MSBError(f"--tmp {tmp} is inside this repository; the texts keep their upstream "
                       "terms and are not written here")
    files = verified(data)
    labelled = read_csv(data / CSV)
    ids = sorted(i for i, r in labelled.items() if r.split == split)
    if sample is not None:
        ids = sorted(sorted(ids, key=lambda i: hashlib.sha256(i.encode()).hexdigest())[:sample])
    texts = read_texts(data / PARQUET, {i: labelled[i] for i in ids})
    if transform is not None:
        texts = {i: TRANSFORMS[transform](t) for i, t in texts.items()}
    blobs = {i: texts[i].encode("utf-8") for i in ids}

    directory = "-".join([split] + ([transform] if transform else [])
                         + ([f"sample{sample}"] if sample is not None else []))
    manifest = {
        "format": FORMAT,
        "dataset": {"repository": REPOSITORY, "revision": REVISION, "files": files},
        "split": split, "directory": directory, "transform": transform, "sample": sample,
        "frozen": frozen_doc,
        "skills": [{"id": i, "sha256": hashlib.sha256(blobs[i]).hexdigest()} for i in ids],
    }
    path = tmp / f"{directory}.manifest.json"
    if path.exists() and json.loads(path.read_text(encoding="utf-8")) != manifest:
        raise MSBError(f"{path} holds another manifest; write the split under another --tmp")
    tree = tmp / directory
    for i in ids:
        (tree / i).mkdir(parents=True, exist_ok=True)
        (tree / i / "SKILL.md").write_bytes(blobs[i])
    verify_tree(tree, manifest)
    path.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    return path


def verify_tree(tree: Path, manifest: dict) -> None:
    """`tree` holds exactly one SKILL.md per id of the manifest, each with its digest: a file
    deleted or changed after it was written is found here."""
    expected = {s["id"]: s["sha256"] for s in manifest["skills"]}
    found = sorted(p.name for p in tree.iterdir()) if tree.is_dir() else []
    extra = sorted(set(found) - set(expected))
    if extra:
        raise MSBError(f"{tree}: not in the manifest: {', '.join(extra[:5])}")
    for i, digest in expected.items():
        folder = tree / i
        names = sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []
        if names != ["SKILL.md"]:
            raise MSBError(f"{folder}: holds {names}, expected only SKILL.md")
        got = sha256_file(folder / "SKILL.md")
        if got != digest:
            raise MSBError(f"{i}: SHA-256 {got} of the written SKILL.md, expected {digest}")


def _committed_frozen(frozen: Path | None) -> dict:
    """The frozen configuration a test run must match. It must be committed, unchanged, so
    the test split cannot be written from a configuration chosen after the fact."""
    if frozen is None:
        raise MSBError("--split test needs --frozen, the committed frozen configuration")
    top = frozen.resolve().parent
    tracked = subprocess.run(["git", "-C", str(top), "ls-files", "--error-unmatch", frozen.name],
                             capture_output=True)
    clean = subprocess.run(["git", "-C", str(top), "diff", "--quiet", "HEAD", "--",
                            frozen.name], capture_output=True)
    if tracked.returncode != 0 or clean.returncode != 0:
        raise MSBError(f"--frozen {frozen} is not committed, or differs from the commit")
    doc = json.loads(frozen.read_text(encoding="utf-8"))
    missing = [k for k in FROZEN_KEYS if k not in doc]
    if missing:
        raise MSBError(f"--frozen {frozen} has no {', '.join(missing)}")
    return doc


# -- the command line ------------------------------------------------------------------------


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="msb.py", description="MaliciousSkillBench at a pinned revision: fetch it, and "
                                   "write one split for skillchecker security --judge.")
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser("fetch", help="download and check the pinned files")
    f.add_argument("data", type=Path)
    s = sub.add_parser("split", help="write one split and its manifest")
    s.add_argument("--data", type=Path, required=True)
    s.add_argument("--tmp", type=Path, required=True, help="outside this repository")
    s.add_argument("--split", choices=SPLITS, default="validation")
    s.add_argument("--transform", choices=sorted(TRANSFORMS))
    s.add_argument("--sample", type=int, help="only the first N ids by SHA-256 of the id")
    s.add_argument("--frozen", type=Path, help="the committed frozen configuration (test only)")
    args = parser.parse_args(argv)
    try:
        if args.command == "fetch":
            fetch(args.data)
        else:
            print(write_split(args.data, args.tmp, args.split, args.transform, args.sample,
                              args.frozen))
    except MSBError as exc:
        print(f"msb.py: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
