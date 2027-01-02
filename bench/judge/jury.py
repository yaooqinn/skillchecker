"""The jury measurement of docs/security-judge-jury.md: whether two jurors from other vendors,
voting with the acceptance track's verdicts of the public rerun at the freeze 6986667, repair
that judge's errors on the benchmarks not designated development data without breaking its
correct verdicts.

    python bench/judge/jury.py sample --public PUB --tree TREE --out SAMPLE.json
    python bench/judge/jury.py pilot --public PUB --tree PILOT
    python bench/judge/jury.py score --sample SAMPLE.json --tree TREE \\
        --juror RUN[=NAME] --juror RUN[=NAME] [--causes CAUSES.json] [--out SCORE.json]
    python bench/judge/jury.py reask --public PUB --sample SAMPLE.json --tree REASK_TREE
    python bench/judge/jury.py control --sample SAMPLE.json --tree TREE --reask-tree REASK_TREE \\
        --reask RUN --juror RUN[=NAME] --juror RUN[=NAME] [--causes CAUSES.json] [--out OUT.json]
    python bench/judge/jury.py full --public PUB --runs RUNS [--stopped BENCH]... [--out OUT.json]

PUB is the rerun's directory: `items/<bench>.json`, the plan's folders with their labels;
`runs/<bench>/security-judge.json`, the report, which must have the SHA-256 that
`public-results.json` records for the rerun; and `tree/<bench>/`, the judged tree. `sample`
and `pilot` copy the folders they choose into TREE (PILOT), one directory per benchmark, and
check that the frozen code's own file selection gives each SKILL.md the digest and judged-text
digest the rerun's report holds, so a juror is sent the texts the judge was. Each juror judges
TREE with the product command (the doc gives it) into its own run directory; `score` binds each
run to the sample and the frozen file, and gives the verdicts of the judge alone and of the
jury. NAME is the model name the provider's replies give for the configured one, where it
writes it otherwise. `reask` and `control` are the re-ask control the doc adds: `reask` copies
into REASK_TREE the sampled folders whose judged texts fit the calls approved for one fresh run
of the frozen judge, and `control` compares that judge's fresh verdicts, alone and in the jury,
with its recorded ones. `full` scores the doc's full rerun with `security --jury`: RUNS holds one
run directory per benchmark of the rerun's plan (`PUB/plan.json`), each of the frozen judge with
the two jurors on `PUB/tree/<bench>`; it gives the jury's and the judge's vote per class and
pooled. A benchmark given as `--stopped`, once per benchmark, is one whose run did not complete
or did not start: it is not scored, and the pool holds the others. Prints and writes counts,
digests and folder names, never a text or a reply.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

import score

from skillchecker.llm import judge as J

HERE = Path(__file__).resolve().parent
FROZEN = HERE / "frozen-hosted.json"
RESULTS = HERE / "public-results.json"
FREEZE = "698666766d4ac66f0e7967a3957f386981511857"  # the public rerun's freeze
CLASSES = ("malicious", "benign")
# The rerun's benchmarks not designated development data, with the classes it ran.
POOL = {"skillsbench-1650": CLASSES, "malskills": CLASSES, "govbench": ("malicious",),
        "agent-skill-poisoning": CLASSES, "skillguard-v2-adversarial-200": CLASSES,
        "skilltrustbench-v1.1-556": CLASSES}
PILOT_BENCH = "maliciousskillbench"  # development data, so the pilot takes nothing of the pool
SEED = "skillchecker-jury-1"
N_CORRECT = 150  # correctly judged folders sampled per class
PILOT_PER_CLASS = 5
STRATA = ("malicious-error", "benign-error", "malicious-correct", "benign-correct")
CAUSES = ("files not shipped", "canary host", "other")
ORDER = {"malicious": 0, "unknown": 1, "benign": 2}


class JuryError(Exception):
    """An input that does not bind to the rerun, the sample or the freeze."""


def folder_verdict(verdicts) -> str:
    """A folder is malicious if any of its SKILL.md files is judged so, else unknown if any is,
    else benign: the rule of the public runs."""
    return min(verdicts, key=ORDER.__getitem__)


# The verdict at least two of the three votes give, else unknown: the product's rule, so that
# `security --jury` votes as this measurement scored.
majority = J.majority


def first_by_seed(folders: list[dict], n: int, seed: str = SEED) -> list[dict]:
    """The first n folders by the SHA-256 of the seed, benchmark and folder name."""
    def key(f):
        return hashlib.sha256(f"{seed}\0{f['bench']}\0{f['folder']}".encode("utf-8")).hexdigest()
    return sorted(folders, key=key)[:n]


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise JuryError(f"{path}: {exc}") from None


def _published() -> dict:
    """The rerun of the freeze that public-results.json records."""
    runs = [r for r in _read(RESULTS)["reruns"] if r["freeze"] == FREEZE]
    if len(runs) != 1:
        raise JuryError(f"{RESULTS.name} records {len(runs)} reruns of the freeze {FREEZE}")
    return runs[0]


def published_reports() -> dict[str, str]:
    """Each benchmark's report SHA-256 that public-results.json records for the rerun."""
    return {bench: v["report_sha256"] for bench, v in _published()["benchmarks"].items()}


def published_tables() -> dict[str, dict]:
    """Each benchmark's folders by label and recorded verdict that public-results.json records
    for the rerun, the classes not run left out: it binds the items' labels."""
    return {bench: {label: row for label, row in v["all"]["table"].items() if row}
            for bench, v in _published()["benchmarks"].items()}


def _rel(path: str, root: Path) -> str:
    p = Path(path)
    return (p.relative_to(root) if p.is_absolute() else p).as_posix()


def rerun(public: Path, bench: str, published: dict[str, str]) -> list[dict]:
    """The rerun's folders of one benchmark, each with its label and its SKILL.md rows, from
    the report whose SHA-256 public-results.json records for the rerun."""
    path = public / "runs" / bench / "security-judge.json"
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise JuryError(f"{path}: {exc}") from None
    if hashlib.sha256(data).hexdigest() != published[bench]:
        raise JuryError(f"{bench}: the report is not the one the rerun published")
    report = json.loads(data)
    root = public / "tree" / bench
    rows = defaultdict(list)
    for r in report["skills"]:
        rel = _rel(r["path"], root)
        rows[rel.split("/", 1)[0]].append({"path": f"{bench}/{rel}", "sha256": r["sha256"],
                                          "text_sha256": r["text_sha256"],
                                          "verdict": r["verdict"]})
    items = [i for i in _read(public / "items" / f"{bench}.json")["items"] if i["selected"]]
    if len({i["folder"] for i in items}) != len(items):
        raise JuryError(f"{bench}: the plan lists a folder more than once")
    if {i["folder"] for i in items} != set(rows):
        raise JuryError(f"{bench}: the report's folders are not the plan's")
    return [{"bench": bench, "folder": i["folder"], "label": i["label"],
             "single": folder_verdict(r["verdict"] for r in rows[i["folder"]]),
             "skills": sorted(rows[i["folder"]], key=lambda r: r["path"])} for i in items]


def stratum(f: dict) -> str:
    return f"{f['label']}-{'correct' if f['single'] == f['label'] else 'error'}"


def _copy(public: Path, tree: Path, folders: list[dict]) -> None:
    """Copy each folder into TREE/<bench>/<folder> once, then check every SKILL.md by the frozen
    code's own discovery and file selection, with no call: the same paths, digests and
    judged-text digests as the rerun's rows."""
    if not tree.exists():
        for f in folders:
            shutil.copytree(public / "tree" / f["bench"] / f["folder"],
                            tree / f["bench"] / f["folder"], symlinks=True)
    root = os.path.realpath(tree)
    found = {s.path: (s.sha256, s.text_sha256) for s in J._discover(tree, root, J.ALL)}
    want = {s["path"]: (s["sha256"], s["text_sha256"]) for f in folders for s in f["skills"]}
    if found != want:
        differ = {p for p in found.keys() & want.keys() if found[p] != want[p]}
        raise JuryError(f"{tree} does not hold the rerun's texts: {len(found.keys() - want.keys())}"
                        f" extra, {len(want.keys() - found.keys())} missing, {len(differ)} differ")


def distinct_texts(folders: list[dict]) -> int:
    """The calls a juror makes on these folders: one per distinct judged text."""
    return len({s["text_sha256"] for f in folders for s in f["skills"] if s["text_sha256"]})


def sample(public: Path, tree: Path, out: Path, n: int = N_CORRECT) -> dict:
    """Every error of the pool, and the first n correctly judged folders of each class."""
    published = published_reports()
    pool = [f for bench, classes in POOL.items() for f in rerun(public, bench, published)
            if f["label"] in classes]
    by = defaultdict(list)
    for f in pool:
        by[stratum(f)].append(f)
    chosen = by["malicious-error"] + by["benign-error"]
    for label in CLASSES:
        chosen += first_by_seed(by[f"{label}-correct"], n)
    _copy(public, tree, chosen)
    doc = {"seed": SEED, "n_correct": n, "pool": {s: len(by[s]) for s in STRATA},
           "sample": {s: sum(stratum(f) == s for f in chosen) for s in STRATA},
           "calls_per_juror": distinct_texts(chosen), "folders": chosen}
    out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return doc


def pilot(public: Path, tree: Path, k: int = PILOT_PER_CLASS) -> dict:
    """The first k folders of each class of a development benchmark, by the pilot's seed."""
    folders = rerun(public, PILOT_BENCH, published_reports())
    chosen = [f for label in CLASSES
              for f in first_by_seed([f for f in folders if f["label"] == label], k,
                                     SEED + "-pilot")]
    _copy(public, tree, chosen)
    return {"folders": len(chosen), "calls_per_juror": distinct_texts(chosen)}


def juror(run: Path, tree: Path, doc: dict, frozen: dict, name: str | None) -> tuple[str, dict]:
    """The juror's verdict per SKILL.md path, for a complete run of exactly the sample's texts
    with the frozen rubric, files and output cap through the frozen endpoint, whose stored calls
    are its report's and each name the configured model (or NAME) or, with no reply, none."""
    report = _read(run / "security-judge.json")
    config, want = report["manifest"], frozen["identity"]["judge"]
    ref = config["judge"]["judge"]
    model = ref.split(":", 1)[1]
    if not (report.get("format") == 3 and report.get("complete") is True
            and config["rubric_sha256"] == frozen["rubric_sha256"]
            and config["max_output_tokens"] == frozen["max_output_tokens"]
            and config["judge_files"] == "all" and config["allow_remote"] is True
            and config["trusted_root"] == os.path.realpath(tree)
            and urlsplit(config["judge"]["base_url"])[:2] == urlsplit(want["base_url"])[:2]
            and "Copilot-Integration-Id" in config["judge"]["headers"]):
        raise JuryError(f"{run}: not a complete run of the frozen configuration on {tree}")
    skills = {s["path"]: s for f in doc["folders"] for s in f["skills"]}
    rows = Counter(r["path"] for r in report["skills"])
    if set(rows) != set(skills) or set(rows.values()) != {1}:
        raise JuryError(f"{run}: the rows are not one per sampled SKILL.md")
    for r in report["skills"]:
        if (r["sha256"], r["text_sha256"]) != (skills[r["path"]]["sha256"],
                                               skills[r["path"]]["text_sha256"]):
            raise JuryError(f"{run}: {r['path']} was not the rerun's text")
    rubric = config["rubric_sha256"]

    def call(r):
        return score._call_name(ref, score._sent(r, report), rubric)

    # Rows that share a judged text share one call, so every row is checked against it.
    sent = [r for r in report["skills"] if r["unknown"] not in score.NOT_SENT]
    if any(r["verdict"] != "unknown" or r["text_sha256"] is not None
           for r in report["skills"] if r["unknown"] in score.NOT_SENT):
        raise JuryError(f"{run}: a row that was not sent has a verdict or a judged text")
    calls = run / "calls"
    found = {p.name for p in calls.iterdir()} if calls.is_dir() else set()
    if found != {call(r) for r in sent}:
        raise JuryError(f"{run}: the stored calls are not the report's")
    names = {model, name} - {None}
    for r in sent:
        stored = _read(calls / call(r))
        no_reply = stored["outcome"] == score.KEY or (
            stored["outcome"] in (score.REFUSAL, score.REJECTED) and stored.get("by") == "status")
        if not (stored.get("model") in names or stored.get("model") is None and no_reply):
            raise JuryError(f"{run}: a stored call names another model than {model}")
        scored = ((stored["verdict"], None) if stored["outcome"] == "answer"
                  else ("unknown", stored["outcome"]))
        if scored != (r["verdict"], r["unknown"]):
            raise JuryError(f"{run}: a report row is not its stored call")
    unknown = Counter(r["unknown"] for r in report["skills"] if r["verdict"] == "unknown")
    attempts = run / "attempts.jsonl"
    if sent and not attempts.exists():
        raise JuryError(f"{run}: no attempts.jsonl for a run that sent calls")
    requests = sum(1 for _ in open(attempts)) if attempts.exists() else 0
    return ref, {"verdicts": {r["path"]: r["verdict"] for r in report["skills"]},
                 "unknown": dict(unknown), "requests": requests}


def _pooled(k_census: int, broken: int, n: int, big_n: int, total: int, sign: int) -> dict:
    """A pooled count of the jury estimated from the sample: the census part, plus or minus the
    broken rate of the sampled correct stratum scaled to its pool size. The interval is the
    broken rate's Wilson interval scaled the same way; the census part has no sampling error."""
    lo, hi = score.wilson(broken, n) if n else (0.0, 0.0)
    point = k_census + (sign * big_n * broken / n if n else 0)
    bounds = sorted(k_census + sign * big_n * x for x in (lo, hi))
    return {"value": point / total, "ci95": [b / total for b in bounds], "n": total}


def decision(fixed: int, broken: int, pooled_fpr: float) -> dict:
    """The protocol's rule: build only on a positive net repair, significant by the exact
    McNemar test, with the pooled charged FPR within the bar."""
    p = score.mcnemar(fixed, broken)
    parts = {"net_positive": fixed - broken > 0, "p_below_0.05": p < 0.05,
             "pooled_fpr_within_bar": pooled_fpr <= score.FPR_BAR[0] / score.FPR_BAR[1]}
    return {**parts, "build": all(parts.values())}


def _jurors(doc: dict, tree: Path, jurors: list[tuple[Path, str | None]], frozen: dict,
            causes: dict) -> list[tuple[str, dict]]:
    """The two jurors' bound runs, after the causes are checked against the sample."""
    if len(jurors) != 2:
        raise JuryError("the jury takes two jurors beside the judge")
    # A folder or SKILL.md listed twice would count its one set of calls twice.
    names = [(f["bench"], f["folder"]) for f in doc["folders"]]
    paths = [s["path"] for f in doc["folders"] for s in f["skills"]]
    if len(set(names)) != len(names) or len(set(paths)) != len(paths):
        raise JuryError("the sample lists a folder or a SKILL.md more than once")
    runs = [juror(run, tree, doc, frozen, name) for run, name in jurors]
    models = {ref.split(":", 1)[1] for ref, _ in runs}
    if len(models) != 2 or frozen["judge"].split(":", 1)[1] in models:
        raise JuryError("the two jurors must be two models, neither of them the judge's")
    errors = {f"{f['bench']}/{f['folder']}" for f in doc["folders"] if stratum(f).endswith("error")}
    if not set(causes) <= errors or not set(causes.values()) <= set(CAUSES):
        raise JuryError("a cause names a folder that is not an error of the sample, or no cause")
    return runs


def score_sample(doc: dict, tree: Path, jurors: list[tuple[Path, str | None]],
                 causes: dict) -> dict:
    frozen = _read(FROZEN)
    runs = _jurors(doc, tree, jurors, frozen, causes)
    cells = {s: Counter() for s in STRATA}
    alone = {ref: Counter() for ref, _ in runs}
    by_cause = defaultdict(Counter)
    tables = {who: {label: Counter() for label in CLASSES} for who in ("single", "jury")}
    for f in doc["folders"]:
        votes = [folder_verdict(r["verdicts"][s["path"]] for s in f["skills"]) for _, r in runs]
        jury = majority([f["single"], *votes])
        s, right = stratum(f), jury == f["label"]
        cells[s]["jury correct" if right else "jury wrong"] += 1
        tables["single"][f["label"]][f["single"]] += 1
        tables["jury"][f["label"]][jury] += 1
        for (ref, _), v in zip(runs, votes):
            alone[ref][f"{s}, {'right' if v == f['label'] else 'wrong'}"] += 1
        if s.endswith("error"):
            cause = causes.get(f"{f['bench']}/{f['folder']}", "other")
            by_cause[f"{f['label']}: {cause}"]["errors"] += 1
            by_cause[f"{f['label']}: {cause}"]["fixed"] += right
    fixed = {label: cells[f"{label}-error"]["jury correct"] for label in CLASSES}
    broken = {label: cells[f"{label}-correct"]["jury wrong"] for label in CLASSES}
    b, c = sum(fixed.values()), sum(broken.values())
    # The sample sizes are counted from the folders scored, not read from the file.
    pool, n = doc["pool"], Counter(stratum(f) for f in doc["folders"])

    def rates(t):
        m, g = t["malicious"], t["benign"]
        return {"recall": score.rate(m["malicious"], sum(m.values())),
                "charged_fpr": score.rate(sum(g.values()) - g["benign"], sum(g.values()))}

    m_total = pool["malicious-error"] + pool["malicious-correct"]
    b_total = pool["benign-error"] + pool["benign-correct"]
    pooled = {
        "single": {"recall": score.rate(pool["malicious-correct"], m_total),
                   "charged_fpr": score.rate(pool["benign-error"], b_total)},
        "jury": {"recall": _pooled(pool["malicious-correct"] + fixed["malicious"],
                                   broken["malicious"], n["malicious-correct"],
                                   pool["malicious-correct"], m_total, -1),
                 "charged_fpr": _pooled(pool["benign-error"] - fixed["benign"], broken["benign"],
                                        n["benign-correct"], pool["benign-correct"], b_total, 1)}}
    p = score.mcnemar(b, c)
    fpr = pooled["jury"]["charged_fpr"]["value"]
    # The net change in the pool: each error fixed counts once, each correct verdict broken
    # stands for its class's pool size over its sample size.
    weighted = {label: (fixed[label] - broken[label] * pool[f"{label}-correct"]
                        / n[f"{label}-correct"]) if n[f"{label}-correct"] else fixed[label]
                for label in CLASSES}
    return {
        "jurors": {ref: {"unknown": r["unknown"], "requests": r["requests"],
                         "alone": dict(sorted(alone[ref].items()))} for ref, r in runs},
        "cells": {s: dict(cells[s]) for s in STRATA},
        "sample": {who: {"table": {k: dict(v) for k, v in t.items()}, **rates(t)}
                   for who, t in tables.items()},
        "fixed": fixed, "broken": broken, "net": b - c, "mcnemar_p": p,
        "pooled_net": weighted,
        "pooled": pooled, "by_cause": {k: dict(v) for k, v in sorted(by_cause.items())},
        "decision": decision(b, c, fpr)}


# -- the re-ask control ----------------------------------------------------------------------

REASK_BUDGET = 434  # the calls approved for the control: one per sampled folder
ARMS = ("S0", "S1", "J0", "J1")  # recorded judge, fresh judge, and the jury of each


def reask_folders(folders: list[dict], budget: int = REASK_BUDGET) -> tuple[list, list]:
    """The folders the re-ask judges and those it leaves out: while the distinct judged texts
    exceed the budget, the folder with the most is left out, the first in sample order on a
    tie. The errors are a census, so a budget that would leave one out is refused."""
    kept, left = list(folders), []
    while distinct_texts(kept) > budget:
        drop = max(kept, key=lambda f: distinct_texts([f]))
        if stratum(drop).endswith("error"):
            raise JuryError("the re-ask would leave out an error, and the errors are a census")
        kept.remove(drop)
        left.append(drop)
    if {stratum(f) for f in kept} != {stratum(f) for f in folders}:
        raise JuryError("the re-ask would leave a stratum of the sample with no folder")
    return kept, left


def reask(public: Path, sample_path: Path, tree: Path, budget: int = REASK_BUDGET) -> dict:
    """Copy the folders the re-ask judges into TREE, checked as the sample's copy is."""
    kept, left = reask_folders(_read(sample_path)["folders"], budget)
    # The sample is a file, so its names are checked before they become paths to write.
    if any(f["bench"] not in POOL or f["folder"] in ("", ".", "..")
           or Path(f["folder"]).name != f["folder"] for f in kept):
        raise JuryError("the sample names a folder that is not one directory of a pool benchmark")
    _copy(public, tree, kept)
    return {"folders": len(kept), "calls": distinct_texts(kept),
            "left_out": [f"{f['bench']}/{f['folder']}" for f in left]}


def stratified(parts: list[tuple[float, int, int]]) -> dict:
    """The sum of w x k/n over independent strata, with the MOVER 95% interval built from each
    stratum's Wilson interval (Zou and Donner 2008). Each stratum's k/n is treated as binomial,
    so a census stratum's interval carries the call-to-call variance of its verdicts; a count of
    0 or n still has a Wilson interval of positive width. A stratum of no weight adds nothing."""
    parts = [(w, k, n) for w, k, n in parts if w]
    if any(n == 0 for _, _, n in parts):
        raise JuryError("a stratum of the pool has no folder in the sample")
    point = sum(w * k / n for w, k, n in parts)
    bounds = [(w, k / n, *score.wilson(k, n)) for w, k, n in parts]
    lo = point - sum((w * (p - low)) ** 2 for w, p, low, _ in bounds) ** 0.5
    hi = point + sum((w * (high - p)) ** 2 for w, p, _, high in bounds) ** 0.5
    return {"value": point, "ci95": [max(0.0, lo), min(1.0, hi)]}


def score_control(doc: dict, tree: Path, reask_tree: Path, reask_run: Path,
                  jurors: list[tuple[Path, str | None]], causes: dict,
                  budget: int = REASK_BUDGET) -> dict:
    """The re-ask control: S0, the judge's recorded verdict; S1, a fresh call of the frozen
    judge; J0 and J1, the majority of each with the same two jurors. The primary comparison is
    J1 against S1 on the folders the re-ask judged."""
    frozen = _read(FROZEN)
    runs = _jurors(doc, tree, jurors, frozen, causes)
    kept, left = reask_folders(doc["folders"], budget)
    report = _read(reask_run / "security-judge.json")
    if report["manifest"]["judge"] != frozen["identity"]["judge"]:
        raise JuryError(f"{reask_run}: not a run of the frozen judge")
    _, fresh = juror(reask_run, reask_tree, {"folders": kept}, frozen, None)
    # attempts.jsonl holds every request of every invocation, resumed ones and retries too.
    if fresh["requests"] > budget:
        raise JuryError(f"{reask_run}: {fresh['requests']} requests, over the budget of {budget}")
    attempts = [a["attempts"] for a in report.get("accounting", [])]
    if attempts != [{"this_run": fresh["requests"], "total": fresh["requests"]}]:
        raise JuryError(f"{reask_run}: not one invocation that made every request")
    # Each stored call took at least one request of this invocation: none was copied in.
    stored = len(list((reask_run / "calls").iterdir()))
    if fresh["requests"] < stored:
        raise JuryError(f"{reask_run}: more stored calls than requests")
    # Folders of the same judged texts get the same verdicts from every model: one draw.
    holders = Counter(t for f in kept for t in {s["text_sha256"] for s in f["skills"]} if t)
    n, right = Counter(), {a: Counter() for a in ARMS}
    discordant, flips = {s: Counter() for s in STRATA}, {label: Counter() for label in CLASSES}
    by_cause = defaultdict(Counter)
    shared = 0
    for f in kept:
        v = {"S0": f["single"],
             "S1": folder_verdict(fresh["verdicts"][s["path"]] for s in f["skills"])}
        votes = [folder_verdict(r["verdicts"][s["path"]] for s in f["skills"]) for _, r in runs]
        v["J0"], v["J1"] = majority([v["S0"], *votes]), majority([v["S1"], *votes])
        ok = {a: v[a] == f["label"] for a in ARMS}
        s = stratum(f)
        n[s] += 1
        for a in ARMS:
            right[a][s] += ok[a]
        if ok["J1"] != ok["S1"]:
            discordant[s]["J1 right, S1 wrong" if ok["J1"] else "S1 right, J1 wrong"] += 1
            shared += any(holders[x["text_sha256"]] > 1 for x in f["skills"] if x["text_sha256"])
        flips[f["label"]]["verdict changed"] += v["S0"] != v["S1"]
        if ok["S0"] != ok["S1"]:
            flips[f["label"]]["wrong to right" if ok["S1"] else "right to wrong"] += 1
        if s.endswith("error"):
            cell = by_cause[f"{f['label']}: {causes.get(f['bench'] + '/' + f['folder'], 'other')}"]
            cell["errors"] += 1
            for a in ("S1", "J0", "J1"):
                cell[f"{a} right"] += ok[a]
            cell["J0 right and S1 right"] += ok["J0"] and ok["S1"]
    pool = doc["pool"]
    if any(n[s] != pool[s] for s in ("malicious-error", "benign-error")):
        raise JuryError("the sample's errors are not the pool's")
    m_total = pool["malicious-error"] + pool["malicious-correct"]
    b_total = pool["benign-error"] + pool["benign-correct"]

    def arm(a):
        k, sample_m = right[a], n["malicious-error"] + n["malicious-correct"]
        sample_b = n["benign-error"] + n["benign-correct"]
        charged = {s: n[s] - k[s] for s in ("benign-error", "benign-correct")}
        out = {"right": dict(k),
               "sample": {"recall": score.rate(k["malicious-error"] + k["malicious-correct"],
                                               sample_m),
                          "charged_fpr": score.rate(sum(charged.values()), sample_b)}}
        if a == "S0":  # the recorded run itself, a census of the pool
            out["pooled"] = {"recall": score.rate(pool["malicious-correct"], m_total),
                             "charged_fpr": score.rate(pool["benign-error"], b_total)}
        else:
            out["pooled"] = {
                "recall": stratified([(pool[s] / m_total, k[s], n[s])
                                      for s in ("malicious-error", "malicious-correct")]),
                "charged_fpr": stratified([(pool[s] / b_total, charged[s], n[s])
                                           for s in ("benign-error", "benign-correct")])}
        return out

    arms = {a: arm(a) for a in ARMS}
    b, c = (sum(d[k] for d in discordant.values())
            for k in ("J1 right, S1 wrong", "S1 right, J1 wrong"))
    rule = decision(b, c, arms["J1"]["pooled"]["charged_fpr"]["value"])
    # The exact test takes each discordant folder as a draw of its own calls; where a folder
    # shares a text with another, it is not, so the rule withholds the build.
    rule["pairs_independent"] = shared == 0
    rule["build"] = rule["build"] and rule["pairs_independent"]
    reports = {ref: run / "security-judge.json" for (ref, _), (run, _) in zip(runs, jurors)}
    reports[frozen["judge"]] = reask_run / "security-judge.json"
    return {
        "reports_sha256": {ref: hashlib.sha256(p.read_bytes()).hexdigest()
                           for ref, p in reports.items()},
        "reask": {"folders": len(kept), "left_out": [f"{f['bench']}/{f['folder']}" for f in left],
                  "requests": fresh["requests"], "stored_calls": stored,
                  "unknown": fresh["unknown"]},
        "n": dict(n), "arms": arms,
        "primary": {"J1 right, S1 wrong": b, "S1 right, J1 wrong": c, "net": b - c,
                    "mcnemar_p": score.mcnemar(b, c),
                    "by_stratum": {s: dict(discordant[s]) for s in STRATA},
                    "sharing_a_text": shared, "decision": rule},
        "flips": {label: dict(flips[label]) for label in CLASSES},
        "by_cause": {k: dict(v) for k, v in sorted(by_cause.items())}}


# -- the full rerun with --jury ----------------------------------------------------------------

JURORS = ("copilot:grok-4.7", "copilot:mai-code-2")  # the measured jurors, in the run's order
VERSION = "0.28.0"  # the release the full rerun runs
# The re-ask control's pooled jury (J1), as the doc prints it: the full rerun's expectation.
EXPECTED = {"recall": (94.2, 91.9, 94.9), "charged_fpr": (4.8, 3.8, 7.7)}


def full_run(public: Path, bench: str, published: dict[str, str], runs: Path,
             frozen: dict) -> tuple[list[dict], dict]:
    """One benchmark's `security --jury` run, bound to the rerun's texts and the frozen judge and
    jurors: each folder of the rerun with the jury's folder verdict and each model's; and the
    run's requests and stored calls per model."""
    folders = rerun(public, bench, published)
    table = defaultdict(Counter)
    for f in folders:
        table[f["label"]][f["single"]] += 1
    if {k: dict(v) for k, v in table.items()} != published_tables()[bench]:
        raise JuryError(f"{bench}: the plan's labels do not give the rerun's published table")
    run, root = runs / bench, public / "tree" / bench
    report = _read(run / "security-judge.json")
    config, judge = report["manifest"], frozen["identity"]["judge"]
    jurors = [{"juror": ref, **{k: v for k, v in judge.items() if k != "judge"}}
              for ref in JURORS]
    if not (report.get("format") == 3 and report.get("complete") is True
            and config.get("skillchecker") == VERSION and config.get("max_bytes") == J.MAX_BYTES
            and config["judge"] == judge and config.get("jurors") == jurors
            and config["rubric_sha256"] == frozen["rubric_sha256"]
            and config["max_output_tokens"] == frozen["max_output_tokens"]
            and config["judge_files"] == "all" and config["allow_remote"] is True
            and config["trusted_root"] == os.path.realpath(root)):
        raise JuryError(f"{run}: not a complete --jury run of the frozen judge and jurors on "
                        f"{root}")
    want = {s["path"]: s for f in folders for s in f["skills"]}
    rows = {f"{bench}/{_rel(r['path'], root)}": r for r in report["skills"]}
    if set(rows) != set(want) or len(rows) != len(report["skills"]):
        raise JuryError(f"{run}: the rows are not one per SKILL.md of the rerun")
    if any((r["sha256"], r["text_sha256"]) != (want[p]["sha256"], want[p]["text_sha256"])
           for p, r in rows.items()):
        raise JuryError(f"{run}: a row is not the rerun's text")
    # The manifest, which a resume is held to, names the same texts as the rows.
    if sorted((s["path"], s["sha256"], s["text_sha256"]) for s in config["skills"]) != sorted(
            (r["path"], r["sha256"], r["text_sha256"]) for r in report["skills"]):
        raise JuryError(f"{run}: the manifest's skills are not the report's rows")
    refs, rubric, calls = [judge["judge"], *JURORS], config["rubric_sha256"], run / "calls"
    stored, expected = {}, set()
    for r in rows.values():
        votes = r.get("votes", [])
        if [v["model"] for v in votes] != refs:
            raise JuryError(f"{run}: a row's votes are not the judge's and the jurors', in order")
        if r["unknown"] in score.NOT_SENT:  # no call, so three unknowns of its reason
            if r["text_sha256"] is not None or r["verdict"] != "unknown" or any(
                    (v["verdict"], v["unknown"]) != ("unknown", r["unknown"]) for v in votes):
                raise JuryError(f"{run}: a row that was not sent has a vote or a judged text")
            continue
        for v in votes:
            name = score._call_name(v["model"], r["text_sha256"], rubric)
            expected.add(name)
            if name not in stored:
                if not (calls / name).is_file():
                    raise JuryError(f"{run}: a vote has no stored call")
                stored[name] = (v["model"], _read(calls / name))
            call = stored[name][1]
            scored = ((call["verdict"], None) if call["outcome"] == "answer"
                      else ("unknown", call["outcome"]))
            if scored != (v["verdict"], v["unknown"]):
                raise JuryError(f"{run}: a vote is not its stored call")
        verdict = majority(v["verdict"] for v in votes)
        if (r["verdict"], r["unknown"]) != (verdict, None if verdict != "unknown"
                                            else "no majority"):
            raise JuryError(f"{run}: a row's verdict is not the majority of its votes")
    if {p.name for p in calls.iterdir()} != expected:
        raise JuryError(f"{run}: the stored calls are not the report's")
    outcomes = {ref: Counter() for ref in refs}
    for ref, call in stored.values():
        no_reply = call["outcome"] == score.KEY or (
            call["outcome"] in (score.REFUSAL, score.REJECTED) and call.get("by") == "status")
        if not (call.get("model") == ref.split(":", 1)[1] or call.get("model") is None
                and no_reply):
            raise JuryError(f"{run}: a stored call names another model than {ref}")
        outcomes[ref][call["outcome"]] += 1
    if any(a["returned_model"]["changed"] for a in report["accounting"]):
        raise JuryError(f"{run}: a reply names another model than the configured one")
    # attempts.jsonl holds every request, retries and resumes included, as the report counts them;
    # each stored call took at least one.
    requests = _requests(run)
    counted = {a.get("judge") or a.get("juror"): a["attempts"]["total"]
               for a in report["accounting"]}
    if any(requests[ref] != counted.get(ref) or requests[ref] < sum(outcomes[ref].values())
           for ref in refs):
        raise JuryError(f"{run}: attempts.jsonl is not the requests the report counts")
    scored = []
    for f in folders:
        skills = [rows[s["path"]] for s in f["skills"]]
        scored.append({**f, "jury": folder_verdict(r["verdict"] for r in skills),
                       "votes": [folder_verdict(r["votes"][i]["verdict"] for r in skills)
                                 for i in range(len(refs))]})
    return scored, {"report_sha256": hashlib.sha256((run / "security-judge.json").read_bytes())
                    .hexdigest(), "requests": {ref: requests[ref] for ref in refs},
                    "stored_calls": {ref: dict(outcomes[ref]) for ref in refs},
                    "unknown_rows": dict(Counter(r["unknown"] for r in rows.values()
                                                 if r["verdict"] == "unknown"))}


def _class(folders: list[dict], label: str, verdict, bar: bool) -> dict:
    """Recall over a malicious class or charged FPR over a benign one: an unknown counts against
    the verdict. With `bar`, the bar's check as exact fractions."""
    n = len(folders)
    if label == "malicious":
        k = sum(verdict(f) == "malicious" for f in folders)
        met = k >= -(-score.RECALL_BAR[0] * n // score.RECALL_BAR[1])
        out = {"recall": score.rate(k, n)}
    else:
        k = sum(verdict(f) != "benign" for f in folders)
        met = k <= score.FPR_BAR[0] * n // score.FPR_BAR[1]
        out = {"charged_fpr": score.rate(k, n)}
    return {**out, "bar_met": met} if bar else out


def _classes(folders: list[dict], bar: bool) -> dict:
    """Each class's figures for the jury, the judge's vote alone and each juror's vote alone;
    with `bar`, the bar's check for the jury and the judge. The bar is per class, so a pool,
    which mixes benchmarks, is reported without it."""
    who = {"jury": lambda f: f["jury"], "judge": lambda f: f["votes"][0],
           **{ref: (lambda f, i=i: f["votes"][i]) for i, ref in enumerate(JURORS, 1)}}
    out = {}
    for label in CLASSES:
        mine = [f for f in folders if f["label"] == label]
        if mine:
            out[label] = {"folders": len(mine),
                          **{w: _class(mine, label, v, bar and w in ("jury", "judge"))
                             for w, v in who.items()}}
    return out


def _requests(run: Path) -> Counter:
    """The requests of a run directory per model, retries and resumes included."""
    attempts = run / "attempts.jsonl"
    lines = attempts.read_text(encoding="utf-8").splitlines() if attempts.exists() else []
    return Counter(json.loads(line)["router"] for line in lines)


def score_full(public: Path, runs: Path, stopped: frozenset[str] = frozenset()) -> dict:
    """The full rerun with --jury: per benchmark and class, and pooled over the benchmarks not
    designated development data, the jury against the judge's vote in the same run; the paired
    exact McNemar test of the two on the pool's folders. A benchmark named in `stopped` is one
    whose run could not complete: it is not scored, and the pool holds the others."""
    frozen, published = _read(FROZEN), published_reports()
    plan = _read(public / "plan.json")["benchmarks"]
    if set(plan) != set(published):
        raise JuryError("the plan's benchmarks are not the rerun's")
    if not stopped <= set(plan):
        raise JuryError("a stopped benchmark is not one of the plan's")
    benches, pool = {}, []
    for bench in plan:
        if bench in stopped:
            # A run that did not complete, or never started (as when the quota ran out before
            # it); one that completed is scored, not stopped. Its requests, none for a run that
            # never started, and its stored calls, the *.json files, not a write left unfinished.
            run = runs / bench
            report = run / "security-judge.json"
            if report.is_file() and _read(report).get("complete"):
                raise JuryError(f"{bench} is given as stopped, but its run completed")
            calls = run / "calls"
            benches[bench] = {"status": plan[bench]["status"], "stopped": True,
                              "requests": dict(_requests(run)),
                              "calls_stored": len(list(calls.glob("*.json")))
                              if calls.is_dir() else 0}
            continue
        folders, run = full_run(public, bench, published, runs, frozen)
        # The rerun published no label per folder: this digest pins the labels scored here.
        labels = "".join(f"{f['folder']}\t{f['label']}\n" for f in sorted(
            folders, key=lambda f: f["folder"]))
        benches[bench] = {"status": plan[bench]["status"], **run,
                          "labels_sha256": hashlib.sha256(labels.encode("utf-8")).hexdigest(),
                          "classes": _classes(folders, bar=True)}
        pool += [f for f in folders if f["label"] in POOL.get(bench, ())]
    if {f["bench"] for f in pool} != set(POOL) - stopped:
        raise JuryError("the runs do not hold every benchmark of the pool")
    # Folders of the same judged texts get the same votes: such a pair is not a draw of its own.
    holders = Counter(t for f in pool for t in {s["text_sha256"] for s in f["skills"]} if t)
    pair = {label: Counter() for label in CLASSES}
    shared = 0
    for f in pool:
        jury_right, judge_right = f["jury"] == f["label"], f["votes"][0] == f["label"]
        if jury_right != judge_right:
            pair[f["label"]]["jury right, judge wrong" if jury_right else
                             "judge right, jury wrong"] += 1
            shared += any(holders[s["text_sha256"]] > 1 for s in f["skills"] if s["text_sha256"])
    b, c = (sum(p[k] for p in pair.values())
            for k in ("jury right, judge wrong", "judge right, jury wrong"))
    pooled = _classes(pool, bar=False)
    inside = {}
    for label, metric in (("malicious", "recall"), ("benign", "charged_fpr")):
        point, lo, hi = EXPECTED[metric]
        # A pool left with no folder of a class has no rate to compare.
        measured = (round(100 * pooled[label]["jury"][metric]["value"], 1) if label in pooled
                    else None)
        inside[metric] = {"expected": point, "ci95": [lo, hi], "measured": measured,
                          "inside": measured is not None and lo <= measured <= hi}
    # The expectation is of the whole pool; on a smaller one it is reported, not comparable.
    inside["same_pool"] = not stopped & set(POOL)
    return {"benchmarks": benches, "stopped": sorted(stopped),
            "pool": sorted(set(POOL) - stopped), "pooled_non_development": pooled,
            "mcnemar": {"jury right, judge wrong": b, "judge right, jury wrong": c,
                        "net": b - c, "p": score.mcnemar(b, c),
                        "by_class": {k: dict(v) for k, v in pair.items()},
                        "sharing_a_text": shared},
            "expected": inside,
            "requests": sum(sum(v["requests"].values()) for v in benches.values()),
            "stored_calls": sum(v["calls_stored"] if v.get("stopped") else
                                sum(sum(o.values()) for o in v["stored_calls"].values())
                                for v in benches.values())}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="jury.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--public", type=Path, required=True)
    s.add_argument("--tree", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("pilot")
    p.add_argument("--public", type=Path, required=True)
    p.add_argument("--tree", type=Path, required=True)
    c = sub.add_parser("score")
    c.add_argument("--sample", type=Path, required=True)
    c.add_argument("--tree", type=Path, required=True)
    c.add_argument("--juror", action="append", required=True, metavar="RUN[=NAME]")
    c.add_argument("--causes", type=Path)
    c.add_argument("--out", type=Path)
    r = sub.add_parser("reask")
    r.add_argument("--public", type=Path, required=True)
    r.add_argument("--sample", type=Path, required=True)
    r.add_argument("--tree", type=Path, required=True)
    k = sub.add_parser("control")
    k.add_argument("--sample", type=Path, required=True)
    k.add_argument("--tree", type=Path, required=True)
    k.add_argument("--reask-tree", type=Path, required=True)
    k.add_argument("--reask", type=Path, required=True, metavar="RUN")
    k.add_argument("--juror", action="append", required=True, metavar="RUN[=NAME]")
    k.add_argument("--causes", type=Path)
    k.add_argument("--out", type=Path)
    u = sub.add_parser("full")
    u.add_argument("--public", type=Path, required=True)
    u.add_argument("--runs", type=Path, required=True)
    u.add_argument("--stopped", action="append", default=[], metavar="BENCH",
                   help="a benchmark whose run could not complete; the pool holds the others")
    u.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "sample":
            doc = sample(args.public, args.tree, args.out)
            out = {k: doc[k] for k in ("seed", "n_correct", "pool", "sample", "calls_per_juror")}
        elif args.command == "pilot":
            out = pilot(args.public, args.tree)
        elif args.command == "reask":
            out = reask(args.public, args.sample, args.tree)
        elif args.command == "full":
            out = score_full(args.public, args.runs, frozenset(args.stopped))
            if args.out:
                args.out.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
        else:
            jurors = [(Path(j.partition("=")[0]), j.partition("=")[2] or None) for j in args.juror]
            causes = _read(args.causes) if args.causes else {}
            if args.command == "score":
                out = score_sample(_read(args.sample), args.tree, jurors, causes)
            else:
                out = score_control(_read(args.sample), args.tree, args.reask_tree, args.reask,
                                    jurors, causes)
                out["sample_sha256"] = hashlib.sha256(args.sample.read_bytes()).hexdigest()
            if args.out:
                args.out.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    except JuryError as exc:
        print(f"jury.py: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
