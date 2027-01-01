"""`skillchecker eval trigger`: how often a router model loads the right skill, with the
baseline skill descriptions and with the candidate ones, from the index Hermes Agent shows.
The contract is docs/llm-layer.md, "The `eval trigger` command".

Every text written to a file or a stream passes run.serialize, which refuses one that holds
a loaded key.
"""
import argparse
import contextlib
import hashlib
import json
import math
import os
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from importlib.metadata import version
from pathlib import Path

from . import copilot_cli, copilot_index, hermes_source, run
from .client import Client
from .copilot_index import BUILTINS, CopilotIndexError, Loaded, NotLoaded
from .hermes_index import (HermesIndexError, HermesSource, quarantined, read_skills, render_index,
                           snapshot)
from .run import (KEY_IN_REPLY, Exchange, Model, RunError, RunFiles, add_call_options, call_policy,
                  check_passable, check_run_files, endpoints, holds_key, inside, link_below,
                  read_models, resolve, say, send, serialize, trusted_root, write)
from .transport import Keyring, LLMError, Policy, ProtocolError, TransportError
from .wire import Kind, parse_skills

FORMAT = 1
ARMS = ("baseline", "candidate")
VERDICTS = ("regression", "inconclusive", "pass")  # worst first
NO_ANSWER = (Kind.PARSE.value, Kind.TRUNCATED.value, Kind.REFUSAL.value, KEY_IN_REPLY)

INSTRUCTION = (
    "List the skills you would load before replying to the user's message. Do not answer the "
    "message. Reply with JSON only: {\"skills\": [\"<skill-name>\", ...]}, or {\"skills\": []} "
    "when no skill applies.")
# The copilot host's instruction, after the CLI's skill instructions and the list.
COPILOT_INSTRUCTION = (
    "No tool can be called here. List the skills you would invoke with the skill tool before "
    "replying to the user's message. Do not answer the message. Reply with JSON only: "
    "{\"skills\": [\"<skill-name>\", ...]}, or {\"skills\": []} when no skill applies.")
# The id of the <skills_instructions> element of the skill tool's description, which outputs
# show in its place.
INSTRUCTIONS_ID = "skill/description/skills_instructions"

class TriggerError(RunError):
    """Bad input to eval trigger: the command exits 2."""


# -- the command line ------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="skillchecker eval",
                                     description="Evaluate skills with a model.")
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("trigger", help="compare how often a router loads the right skill, "
                              "with the baseline and with the candidate descriptions")
    add = cmd.add_argument
    add("--host", choices=["hermes", "copilot"], required=True,
        help="the host whose skill index is rendered")
    add("--hermes-src", type=Path,
        help="with --host hermes: a git repository of Hermes Agent that holds the pinned commit")
    add("--hermes-python",
        help="with --host hermes: the Python 3.11+ interpreter the quarantine scan runs under")
    add("--copilot", type=Path,
        help=f"with --host copilot: the `package/copilot` executable of "
             f"{copilot_cli.CLI_PACKAGE}@{copilot_cli.CLI_VERSION}")
    add("--trusted-root", type=Path,
        help="both arm roots must resolve inside it (default: the git top level of the current "
             "directory)")
    add("--baseline", type=Path, required=True,
        help="the baseline skills directory (hermes) or repository root (copilot)")
    add("--candidate", type=Path, required=True,
        help="the candidate skills directory (hermes) or repository root (copilot)")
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
    add_call_options(add)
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


def _check_host_options(args) -> None:
    """Each host's own options are given, and the other host's are not."""
    hermes = ((args.hermes_src, "--hermes-src"), (args.hermes_python, "--hermes-python"))
    if args.host == "hermes":
        for value, option in hermes:
            if value is None:
                raise TriggerError(f"--host hermes needs {option}")
        if args.copilot is not None:
            raise TriggerError("--copilot is for --host copilot")
        return
    if args.copilot is None:
        raise TriggerError(f"--host copilot needs --copilot, the `package/copilot` executable of "
                           f"{copilot_cli.CLI_PACKAGE}@{copilot_cli.CLI_VERSION}")
    for value, option in hermes:
        if value is not None:
            raise TriggerError(f"{option} is for --host hermes")


def _settings(args) -> tuple[Policy, Gate]:
    """The numeric settings, checked; NaN fails every comparison, so each check is written to
    pass only in range."""
    checks = [
        ("--repeats", args.repeats >= 1 and args.repeats % 2 == 1, "is an odd number of 1 or more"),
        ("--alpha", 0 < args.alpha < 1, "is between 0 and 1"),
        ("--max-unexpected-load-increase", 0 <= args.max_unexpected_load_increase <= 1,
         "is from 0 to 1"),
        ("--max-no-answer", 0 <= args.max_no_answer <= 1, "is from 0 to 1"),
    ]
    for option, ok, rule in checks:
        if not ok:
            raise TriggerError(f"{option} {rule}")
    return call_policy(args), Gate(args.alpha, args.max_unexpected_load_increase,
                                   args.max_no_answer, args.fail_on_inconclusive)


# -- inputs and trust ------------------------------------------------------------------------


def _check_paths(args, root: str) -> None:
    """Before anything is read: --copilot is a path Python can pass to the OS; each arm root is
    a real directory path below the trusted root, with no link that could move its boundary
    into the other arm or elsewhere, and the two arms are disjoint; the run files resolve
    outside the trusted root."""
    arms = {}
    if args.copilot is not None:  # read before either arm, as spelled where it is opened
        check_passable("--copilot", args.copilot, Path.cwd() / args.copilot)
    for option, path in (("--baseline", args.baseline), ("--candidate", args.candidate)):
        arms[option] = resolve(option, path)
        if not inside(arms[option], root):
            raise TriggerError(f"{option} {path} resolves outside the trusted root {root}")
        link = link_below(path, root)
        if link is not None:
            raise TriggerError(f"{option} {path}: {link} is a symlink; an arm root must be a "
                               f"path below the trusted root {root} without links")
    base, cand = arms["--baseline"], arms["--candidate"]
    if inside(base, cand) or inside(cand, base):
        raise TriggerError(f"the baseline and the candidate overlap: {base} and {cand}")
    check_run_files(args.out, args.log, args.resume, root)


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


def _check_requests(requests: list[Request], skills: set[str], always_on: set[str],
                    named: str = "a skill in both arms") -> None:
    """The rules across rows, against the skills a request may expect, which are `named`."""
    ids: set[str] = set()
    groups: dict[tuple[str, str], str | None] = {}
    for n, r in enumerate(requests, 1):
        where = f"--requests line {n}"
        if r.id in ids:
            raise TriggerError(f"{where}: the id {r.id!r} repeats")
        ids.add(r.id)
        if r.expected is not None and r.expected not in skills:
            raise TriggerError(f"{where}: expected {r.expected!r} is not {named}")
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
    router: Model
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

    @property
    def ref(self) -> str:
        return self.router.ref

    def log_fields(self) -> dict:
        return {"router": self.router.ref, "arm": self.arm, "request": self.request.id,
                "repeat": self.repeat}


def _plan(requests: list[Request], routers: list[Model], repeats: int) -> list[Call]:
    """Each (request, repeat, router) runs both arms back to back; the first arm alternates with
    the request's index plus the repeat, so drift at the provider hits both arms alike."""
    calls = []
    for i, request in enumerate(requests):
        for k in range(repeats):
            first, second = ARMS[(i + k) % 2], ARMS[1 - (i + k) % 2]
            for router in routers:
                calls += [Call(router, first, request, k), Call(router, second, request, k)]
    return calls


# -- scoring and the gate --------------------------------------------------------------------


def sign_test(wins: int, losses: int) -> Fraction:
    """The one-sided exact sign test for "the candidate loses more often than it wins": the
    chance of at least `losses` losses in wins + losses fair coin flips."""
    d = wins + losses
    return Fraction(sum(math.comb(d, j) for j in range(losses, d + 1)), 2 ** d)


def _score(router: Model, requests: list[Request], repeats: int, records: dict[str, dict],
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


def _confusion(router: Model, requests: list[Request], repeats: int, records: dict[str, dict],
               always_on: set[str], listed: dict[str, set[str]]) -> dict:
    """The per-pair confusion table, over answered calls: for each expected skill, each other
    name a call returned, as a substitute (the expected skill missed) or a co-load (hit). A name
    the arm does not list counts under None, which no skill name can equal, once per call."""
    def others(arm: str, loaded: set[str], expected: str | None) -> set[str | None]:
        return {s if s in listed[arm] else None for s in loaded - {expected} - always_on}

    def order(rows: dict[str | None, dict], count: str) -> list[dict]:
        # By candidate count, then by name; the bucket after the names of its count.
        return [{"skill": s, **counts} for s, counts in sorted(
            rows.items(), key=lambda item: (-item[1][count]["candidate"], item[0] is None,
                                            item[0] or ""))]

    def zero() -> dict[str, int]:
        return dict.fromkeys(ARMS, 0)

    expected = {r.expected: {"calls": zero(), "hits": zero(), "zero_load": zero(), "others": {}}
                for r in requests if r.expected is not None}
    no_skill: dict = {"calls": zero(), "loaded": {}}
    for arm in ARMS:
        for r in requests:
            for k in range(repeats):
                record = records[Call(router, arm, r, k).name]
                if record["outcome"] != Kind.ANSWER.value:
                    continue  # counted in the no-answer rate
                loaded = set(record["skills"])
                if r.expected is None:
                    no_skill["calls"][arm] += 1
                    for s in others(arm, loaded, None):
                        no_skill["loaded"].setdefault(s, {"loads": zero()})["loads"][arm] += 1
                    continue
                row, hit = expected[r.expected], r.expected in loaded
                row["calls"][arm] += 1
                row["hits"][arm] += hit
                row["zero_load"][arm] += not loaded - always_on
                for s in others(arm, loaded, r.expected):
                    pair = row["others"].setdefault(s, {"substitute": zero(), "co_load": zero()})
                    pair["co_load" if hit else "substitute"][arm] += 1
    return {"expected": [{"skill": e, **row, "others": order(row["others"], "substitute")}
                         for e, row in sorted(expected.items())],
            "no_skill": {"calls": no_skill["calls"],
                         "loaded": order(no_skill["loaded"], "loads")}}


# -- output ----------------------------------------------------------------------------------


def _rate(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.3f}"


def _text_report(doc: dict) -> list[str]:
    lines = _copilot_lines(doc) if "copilot_cli" in doc else _hermes_lines(doc)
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
        lines += _confusion_lines(r["confusion"])
        lines += [f"  lost: {request_id}" for request_id in r["lost"]]
    lines.append(f"verdict: {doc['verdict']}")
    return lines


def _hermes_lines(doc: dict) -> list[str]:
    lines = [f"Hermes commit: {doc['hermes_commit']}"]
    for arm in ARMS:
        if doc["quarantined"][arm]:
            lines.append(f"quarantined in the {arm}: {', '.join(doc['quarantined'][arm])}")
    return lines + [f"skill {c['skill']} ({c['folder']}): {c['change']}"
                    for c in doc["quarantine_changes"]]


def _copilot_lines(doc: dict) -> list[str]:
    cli = doc["copilot_cli"]
    lines = [f"Copilot CLI: {cli['package']}@{cli['version']}, SHA-256 {cli['sha256']}"]
    for arm in ARMS:
        copies = doc["copies"][arm]
        lines += [f"in the {arm}: {c['folder']}: not loaded: {c['error']}"
                  for c in copies["not_loaded"]]
        lines += [f"in the {arm}: skill {c['skill']} ({c['folder']}): hidden"
                  for c in copies["hidden"]]
        lines += [f"in the {arm}: skill {c['skill']} ({c['folder']}): shadowed by {c['by']}"
                  for c in copies["shadowed"]]

    def where(arm: str, state: dict) -> str:
        found = state.get("folder") or state.get("location")
        detail = f" ({found}: {state['error']})" if "error" in state else (
            f" ({found})" if found else "")
        return f"{state['state']} in the {arm}{detail}"

    return lines + [f"skill {c['skill']}: {where('baseline', c['baseline'])}, "
                    f"{where('candidate', c['candidate'])}" for c in doc["name_changes"]]


def _confusion_lines(table: dict) -> list[str]:
    """The rows with a count other than calls and hits, each arm's count as `baseline ->
    candidate`. A listed name is shown after `skill `, so none reads as the bucket."""
    def pair(counts: dict) -> str:
        return f"{counts['baseline']} -> {counts['candidate']}"

    def other(skill: str | None) -> str:
        return "names not in the list" if skill is None else f"skill {skill}"

    lines = []
    for row in table["expected"]:
        if row["others"] or any(row["zero_load"].values()):
            lines.append(f"  expected {row['skill']}: calls {pair(row['calls'])}, hits "
                         f"{pair(row['hits'])}, zero-load {pair(row['zero_load'])}")
            lines += [f"    -> {other(o['skill'])}: substitute {pair(o['substitute'])}, co-load "
                      f"{pair(o['co_load'])}" for o in row["others"]]
    no_skill = table["no_skill"]
    if no_skill["loaded"]:
        lines.append(f"  no-skill requests: calls {pair(no_skill['calls'])}")
        lines += [f"    -> {other(o['skill'])}: loaded {pair(o['loads'])}"
                  for o in no_skill["loaded"]]
    return lines


def _emit(doc: dict, fmt: str, keyring: Keyring) -> None:
    if fmt == "json":
        sys.stdout.write(serialize(doc, keyring, "document"))
    else:
        say(_text_report(doc), keyring, sys.stdout)


# -- the run ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Early:
    """A fresh run's verdict before any call: no key is read, and the report is its only file."""
    code: int
    doc: dict


@dataclass(frozen=True)
class Prepared:
    """What a host gives a run that sends calls."""
    head: dict  # the host's fields of every report
    requests: list[Request]
    request_bytes: bytes
    changed: dict[str, bool]  # by each key a request may expect: whether its row changed
    listed: dict[str, set[str]]  # by arm, the names its list shows (the confusion table)
    # By arm, the system text sent; with the copilot host it holds the CLI's texts, which no
    # repr may show.
    system: dict[str, str] = field(repr=False)
    shown: dict[str, str]  # by arm, the system text as --log and --dry-run show it
    manifest: dict  # the host's part of the manifest
    inputs: list[tuple[str, object]]  # the arms' inputs the key check reads, by what they are


def _read_requests(args) -> tuple[bytes, list[Request]]:
    try:
        request_bytes = args.requests.read_bytes()
    except OSError as exc:
        raise TriggerError(f"--requests {args.requests}: {exc.strerror}") from None
    return request_bytes, _parse_requests(request_bytes)


def _prepare_hermes(args) -> Early | Prepared:
    """The index Hermes shows for each arm, after its scan, and the skills of both arms, which
    the requests must name; or the verdict of a fresh run that needs no call."""
    request_bytes, requests = _read_requests(args)
    hermes = HermesSource.at_pin(args.hermes_src)
    arms = {arm: _render_arm(arm, getattr(args, arm), hermes, args.hermes_python) for arm in ARMS}
    skills = _pair(arms["baseline"], arms["candidate"])
    _check_requests(requests, set(skills), set(args.always_on))
    changed = {key: skill.changed for key, skill in skills.items()}
    head = {"format": FORMAT, "hermes_commit": hermes_source.HERMES_COMMIT,
            "quarantined": {arm: arms[arm].quarantined for arm in ARMS},
            "quarantine_changes": [
                {"skill": key, "folder": skills[key].baseline.folder,
                 "change": skills[key].quarantine_change}
                for key in sorted(skills) if skills[key].quarantine_change is not None]}
    # Neither shortcut reads a key or sends a call. A resumed run takes neither: its manifest
    # must match first, and a mismatch exits 2.
    if not args.resume and any(c["change"] == "quarantined in candidate"
                               for c in head["quarantine_changes"]):
        # The host would hide a skill it lists today, whatever the routers answer.
        return Early(1, {**head, "complete": True, "verdict": "regression",
                         "reason": "a listed skill is quarantined in the candidate",
                         "skills": [{"skill": key, "changed": changed[key]}
                                    for key in sorted(changed)]})
    if not args.resume and arms["baseline"].index == arms["candidate"].index:
        return Early(0, {**head, "complete": True, "verdict": "no visible change",
                         "reason": "the rendered indexes are identical",
                         "skills": [{"skill": key, "changed": False} for key in sorted(changed)]})
    system = {arm: f"{arms[arm].index}\n\n{INSTRUCTION}" for arm in ARMS}
    # The skill rows count, not only the prompts: a category the index does not print still
    # decides whether a skill changed.
    manifest = {
        "hermes_commit": hermes_source.HERMES_COMMIT,
        "scanner_version": hermes_source.HERMES_SCANNER_VERSION,
        "index_sha256": {arm: _sha256(arms[arm].index.encode("utf-8")) for arm in ARMS},
        "skills": [{"skill": key, "changed": skills[key].changed,
                    **{arm: {"quarantined": isinstance(row, Quarantined), **vars(row)}
                       for arm, row in (("baseline", skills[key].baseline),
                                        ("candidate", skills[key].candidate))}}
                   for key in sorted(skills)]}
    return Prepared(
        head, requests, request_bytes, changed,
        {arm: {key for key, row in arms[arm].rows.items() if isinstance(row, Listed)}
         for arm in ARMS},
        system, system, manifest,
        [(f"the {arm} skills", [arms[arm].index, {key: vars(row) for key, row in
                                                  arms[arm].rows.items()}]) for arm in ARMS])


# The states of a name in an arm's list: shown (in an entry or on the names line), hidden by
# its winning copy, not loaded where the other arm's winning copy is, or absent.
LISTED, HIDDEN, NOT_LOADED, ABSENT = "listed", "hidden", "not loaded", "absent"


def _folder(path: str) -> str:
    return path.rpartition("/")[0]  # a SKILL.md's folder below the arm


def _copies(arm: copilot_index.Arm) -> dict:
    """The copies the report names but the run does not compare: hidden winners, skills that
    are not loaded, and copies a winner in an earlier root or path shadows."""
    winners = arm.winners()
    loaded = [s for s in arm.skills if isinstance(s, Loaded)]
    return {
        "hidden": [{"skill": s.name, "folder": _folder(s.path)} for s in loaded
                   if winners[s.name] is s and s.hidden],
        "not_loaded": [{"folder": _folder(s.path), "error": s.error.value} for s in arm.skills
                       if isinstance(s, NotLoaded)],
        "shadowed": [{"skill": s.name, "folder": _folder(s.path),
                      "by": _folder(winners[s.name].path)}
                     for s in loaded if winners[s.name] is not s],
    }


def _name_changes(arms: dict[str, copilot_index.Arm]) -> list[dict]:
    """Each name whose state differs between the arms, by name, with its state in each arm.
    A name shown in one arm and absent in the other is allowed only when the other arm holds,
    in its winning copy's folder, a skill that fails to load; any other such name exits 2."""
    winners = {arm: arms[arm].winners() for arm in ARMS}
    failed = {arm: {s.path: s for s in arms[arm].skills if isinstance(s, NotLoaded)}
              for arm in ARMS}

    def state(arm: str, other: str, name: str) -> dict:
        copy = winners[arm].get(name)
        if copy is not None:
            return {"state": HIDDEN if copy.hidden else LISTED, "folder": _folder(copy.path)}
        if name in BUILTINS:
            return {"state": LISTED, "location": "builtin"}
        theirs = winners[other].get(name)
        broken = failed[arm].get(theirs.path) if theirs is not None else None
        if broken is None:
            return {"state": ABSENT}
        return {"state": NOT_LOADED, "folder": _folder(broken.path), "error": broken.error.value}

    changes, only = [], {arm: [] for arm in ARMS}
    for name in sorted(set(BUILTINS).union(*winners.values())):
        states = {arm: state(arm, other, name) for arm, other in zip(ARMS, reversed(ARMS))}
        if states["baseline"]["state"] == states["candidate"]["state"]:
            continue
        for arm, other in zip(ARMS, reversed(ARMS)):
            if states[arm]["state"] == LISTED and states[other]["state"] == ABSENT:
                only[arm].append(name)
        changes.append({"skill": name, **states})
    if only["baseline"] or only["candidate"]:
        raise TriggerError(f"the arms do not list the same skills: listed only in the baseline: "
                           f"{only['baseline']}; listed only in the candidate: "
                           f"{only['candidate']}")
    return changes


def _copilot_row(row: copilot_index.Row, texts: Mapping[str, str]) -> dict:
    """What the list shows for a name: its entry, with a built-in skill's description as its
    id and digest, or the name on the names line."""
    where = "entry" if row.entry else "names line"
    if row.skill is None:
        cli_id = f"builtin/{row.name}/description"
        return {"state": where, "location": "builtin",
                **({"description": {"cli_text": cli_id, **copilot_cli.digest(texts[cli_id])}}
                   if row.entry else {})}
    return {"state": where, "location": "project", "folder": _folder(row.skill.path),
            **({"description": row.skill.description} if row.entry else {})}


def _shown_row(row: dict) -> tuple | None:
    """The part of a row the list shows: the entry, or the name alone on the names line."""
    if row["state"] == "entry":
        return row["state"], row["location"], json.dumps(row["description"], sort_keys=True)
    return (row["state"],) if row["state"] == "names line" else None


def _instructions(description: str) -> str:
    """The <skills_instructions> element of the skill tool's description, tags included;
    copilot_cli.check_texts found exactly one."""
    opening, closing = copilot_cli.INSTRUCTIONS
    start = description.index(opening)
    return description[start:description.index(closing, start) + len(closing)]


def _refused(arm: str, exc: CopilotIndexError) -> TriggerError:
    """The renderer's refusal, its reason before the path below the arm: an error message is
    cut to 300 characters, and the path may be long."""
    detail = f" ({exc.detail})" if exc.detail else ""
    return TriggerError(f"--{arm}: {exc.reason.value}{detail}: {exc.path}")


def _prepare_copilot(args, root: str) -> Early | Prepared:
    """The list Copilot CLI shows for each arm, with the CLI's texts read at run time, and the
    names a request may expect; or the verdict of a fresh run that needs no call. The run
    decides in the order of docs/eval-trigger-copilot.md, Skills across the arms."""
    cli = {"package": copilot_cli.CLI_PACKAGE, "version": copilot_cli.CLI_VERSION,
           "sha256": copilot_cli.CLI_SHA256}
    # 1. The CLI's texts, before either arm is read. Only the requests sent hold them: every
    # output shows a placeholder or a digest instead. The cache holds them too, so it may be
    # none of the files the run writes.
    protected = (Path(root), args.out) + ((args.log,) if args.log is not None else ())
    try:
        texts = copilot_cli.read_texts(args.copilot, protected=protected,
                                       write_cache=not args.dry_run)
    except copilot_cli.CopilotCliError as exc:
        raise TriggerError(f"--copilot: {exc}") from None
    placeholders = {cli_id: copilot_cli.placeholder(cli_id) for cli_id in texts}
    # 2. Input the renderer refuses.
    arms = {}
    for arm in ARMS:
        try:
            arms[arm] = copilot_index.read_arm(getattr(args, arm))
        except CopilotIndexError as exc:
            raise _refused(arm, exc) from None
    # 3. Names that come or go.
    changes = _name_changes(arms)
    # 4. The requests, against the names either arm shows.
    listings = {arm: copilot_index.listing(arms[arm], texts) for arm in ARMS}
    listed = {arm: {row.name for row in listings[arm]} for arm in ARMS}
    request_bytes, requests = _read_requests(args)
    _check_requests(requests, listed["baseline"] | listed["candidate"], set(args.always_on),
                    "a skill either arm lists")
    states = {c["skill"]: c for c in changes}
    by_name = {arm: {row.name: row for row in listings[arm]} for arm in ARMS}
    # Each name a request may expect, by arm: what the list shows for it, or, where it shows
    # nothing, the name's state there (which differs from the other arm's, so is a change).
    rows = {name: {arm: _copilot_row(by_name[arm][name], texts) if name in by_name[arm]
                   else states[name][arm] for arm in ARMS}
            for name in sorted(listed["baseline"] | listed["candidate"])}
    changed = {name: _shown_row(row["baseline"]) != _shown_row(row["candidate"])
               for name, row in rows.items()}
    head = {"format": FORMAT, "copilot_cli": cli,
            "copies": {arm: _copies(arms[arm]) for arm in ARMS}, "name_changes": changes}
    skills = [{"skill": name, "changed": changed[name]} for name in sorted(changed)]
    # 5. A skill the baseline lists that fails to load in the candidate: Copilot would stop
    # listing it. A resumed run compares its manifest instead.
    if not args.resume and any(c["baseline"]["state"] == LISTED
                               and c["candidate"]["state"] == NOT_LOADED for c in changes):
        return Early(1, {**head, "complete": True, "verdict": "regression",
                         "reason": "a skill the baseline lists fails to load in the candidate",
                         "skills": skills})
    # 6. An empty list: the CLI sends no list and no skill tool, so no request loads a skill.
    sections, shown = {}, {}
    for arm in ARMS:
        try:
            sections[arm] = copilot_index.section(listings[arm], texts)
        except CopilotIndexError as exc:
            raise _refused(arm, exc) from None
        shown[arm] = copilot_index.section(listings[arm], placeholders)
    # 7. No visible change.
    if not args.resume and sections["baseline"] == sections["candidate"]:
        return Early(0, {**head, "complete": True, "verdict": "no visible change",
                         "reason": "the rendered lists are identical", "skills": skills})
    instructions = _instructions(texts["skill/description"])
    manifest = {"copilot_cli": cli,
                "section_sha256": {arm: _sha256(sections[arm].encode("utf-8")) for arm in ARMS},
                "skills": [{"skill": name, "changed": changed[name], **rows[name]}
                           for name in sorted(rows)]}
    return Prepared(
        head, requests, request_bytes, changed, listed,
        {arm: f"{instructions}\n\n{sections[arm]}\n\n{COPILOT_INSTRUCTION}" for arm in ARMS},
        {arm: f"{copilot_cli.placeholder(INSTRUCTIONS_ID)}\n\n{shown[arm]}\n\n"
              f"{COPILOT_INSTRUCTION}" for arm in ARMS},
        manifest,
        [(f"the {arm} skills", [shown[arm], {name: row[arm] for name, row in rows.items()},
                                head["copies"][arm]]) for arm in ARMS] + [
            ("the skills", changes)])


def _check_inputs(args, prepared: Prepared, keyring: Keyring) -> None:
    """Before the run is created, no input that can reach a file or the output holds a loaded
    key: such output raises (see run.serialize), and a setting with the key replaced could not be
    told from one spelled '***'. Errors name the input, never its text."""
    inputs = [(f"--{name.replace('_', '-')}", value) for name, value in vars(args).items()]
    inputs.append(("the request file", [vars(r) for r in prepared.requests]))
    for what, value in inputs + prepared.inputs:
        if holds_key(json.dumps(value, ensure_ascii=True, default=str), keyring):
            raise TriggerError(f"{what} holds a loaded key")


def _manifest(args, gate: Gate, prepared: Prepared, routers: list[Model],
              clients: dict[str, Client]) -> dict:
    """Everything that decides a call or the verdict: a run resumes only with all of it equal."""
    return {
        "format": FORMAT, "skillchecker": version("skillchecker"),
        **prepared.manifest,
        "requests_sha256": _sha256(prepared.request_bytes),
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
            write(args.out / "trigger.json", serialize(doc, files.keyring, "document"))
    _emit(doc, args.format, files.keyring)


def _trigger(args, keyring: Keyring, started: float) -> int:
    _check_host_options(args)
    policy, gate = _settings(args)
    routers = read_models(args.router, endpoints(args.endpoint), "router")
    root = trusted_root(args.trusted_root)
    _check_paths(args, root)
    prepared = _prepare_hermes(args) if args.host == "hermes" else _prepare_copilot(args, root)
    deadline_at = None if args.deadline is None else started + args.deadline
    files = RunFiles(args.out, keyring, deadline_at, args.log)
    if isinstance(prepared, Early):
        # No key is read and no call sent; trigger.json alone is written, with its reason.
        _finish_early(args, files, prepared.doc)
        return prepared.code

    requests, head = prepared.requests, prepared.head
    clients = run.clients(routers, [f"router {n}" for n in range(1, len(routers) + 1)], args,
                          keyring, policy, files)
    _check_inputs(args, prepared, keyring)
    manifest = _manifest(args, gate, prepared, routers, clients)
    if args.resume:
        stored = json.loads((args.out / "manifest.json").read_text(encoding="utf-8"))
        if stored != json.loads(serialize(manifest, keyring, "document")):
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
        system, shown = prepared.system, prepared.shown
        hosts = {r.endpoint.base_url.host: 0 for r in routers}
        for c in to_send:
            hosts[c.router.endpoint.base_url.host] += 1
        ceiling = "none" if args.max_requests is None else args.max_requests
        say([f"{host}: {n} calls planned" for host, n in hosts.items()]
             + [f"request ceiling: {ceiling}"], keyring, sys.stderr)
        if args.dry_run:
            first = (to_send or plan)[0]
            say([f"first call: router {first.router.ref}, {first.arm}"]
                 + [f"system | {line}" for line in shown[first.arm].split("\n")]
                 + [f"user | {line}" for line in first.request.text.split("\n")],
                 keyring, sys.stderr)
            return 0

        if not args.resume:
            files.create(manifest)
        exchange = Exchange(lambda c: (system[c.arm], c.request.text), parse_skills, "skills",
                            shown=lambda c: (shown[c.arm], c.request.text))
        errors = send(to_send, clients, exchange, files, args.jobs)
        records = files.records(plan, exchange.field, routers)
        unanswered = [c for c, exc in errors if isinstance(exc, (ProtocolError, TransportError))]
        accounting = run.accounting(routers, "router", plan, records, unanswered, files)
        say(run.accounting_lines(accounting, "router"), keyring, sys.stderr)
        if errors:
            write(args.out / "trigger.json", serialize({
                **head, "complete": False, "verdict": None, "manifest": manifest,
                "accounting": accounting}, keyring, "document"))
            call, exc = errors[0]
            raise TriggerError(f"router {routers.index(call.router) + 1}: {exc}; {len(records)} "
                               f"of {len(plan)} calls stored; continue with --resume")
        always_on = set(args.always_on)
        results = [{**_score(r, requests, args.repeats, records, always_on, prepared.changed,
                             gate),
                    "confusion": _confusion(r, requests, args.repeats, records, always_on,
                                            prepared.listed)}
                   for r in routers]
        verdict = min((r["verdict"] for r in results), key=VERDICTS.index)
        doc = {**head, "complete": True, "verdict": verdict, "manifest": manifest,
               "routers": results, "accounting": accounting}
        write(args.out / "trigger.json", serialize(doc, keyring, "document"))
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
    # OSError: a run file. The copilot host's errors are raised as TriggerError, with the
    # option they concern; caught here too, so none can end the run with another code.
    except (RunError, LLMError, HermesIndexError, copilot_cli.CopilotCliError, CopilotIndexError,
            OSError) as exc:
        message = keyring.clean(exc)
    # Outside the except block: a KeyInOutput raised here does not chain to the error.
    say([f"skillchecker: {message}"], keyring, sys.stderr)
    return 2
