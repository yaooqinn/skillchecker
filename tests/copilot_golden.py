"""Record the skill list the pinned GitHub Copilot CLI sends its model, for the trees in
tests/copilot_cases.py.

    python tests/copilot_golden.py --copilot path/to/copilot

`--copilot` is the `package/copilot` executable of the npm package CLI_PACKAGE at CLI_VERSION;
the script refuses any other file (CLI_SHA256). Each case runs once, in a fresh base directory
with its own HOME, as `copilot -p` with a model provider set to a stand-in server on 127.0.0.1
that records the request and answers "ok". The CLI runs offline (COPILOT_OFFLINE=true) and inside
a new network namespace whose only interface is loopback (`unshare -rn` and `ip` on Linux), so
no request can reach a model provider or GitHub. It writes one JSON file per case to
tests/fixtures/copilot-index/: where the skill list sits in the request, the `<skill>` section
of the system prompt that holds it, the `skill` tool, the names of the other tools, and the skill
load errors and warnings the CLI logged.

The CLI is under its own license, and skillchecker does not redistribute its text. A fixture
keeps what the probe trees wrote and the structure around it; each text the CLI wrote is kept as
a digest (SHA-256 of the UTF-8 bytes, length in UTF-16 code units): in the section, a
`<cli-text id="..."/>` placeholder with its digest in `cli_text`; in the `skill` tool, the
digest in place of each of its two descriptions; for a load message, the path it names and a
digest (of the text after the path for an error, of the whole message for a warning).
`section_digest` is the digest of the section as sent. The capture stops when a text with a
pinned id is not the one CLI_TEXT pins, when the section or the tool holds anything else, or
when a load message names no SKILL.md of the case. Before it writes a case's file, it also
stops unless each project or personal entry is one a SKILL.md of the case gives, with its
description exactly, each name on the names line is a listed or built-in skill's, and the
request's field names, the tool names and the section's role are identifiers (check_kept), so
no other text the CLI wrote is kept. A failed run shows the CLI's output by digest.

With `--check-render`, the script then renders each `render` case with skillchecker's renderer
and the texts the CLI wrote, and stops unless the result is the section the CLI sent (its
`section_digest`). The texts stay in memory. CI's copilot-capture job runs every case this way
into an empty directory, and compares that directory with tests/fixtures/copilot-index/.
"""
import argparse
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The checkout's package, whether or not it is installed: the provider process this script
# starts with a bare environment imports it too.
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]
from copilot_cases import (CASES, CLI_PACKAGE, CLI_SHA256, CLI_TEXT, CLI_VERSION,  # noqa: E402
                           Link)
# The structure a text is taken by, the stand-in provider, the CLI's environment and the git
# repository are the run-time capture's (skillchecker.llm.copilot_cli), so both run the CLI alike.
from skillchecker.llm import copilot_cli  # noqa: E402
from skillchecker.llm.copilot_cli import CopilotCliError, digest, placeholder  # noqa: E402

OUT = HERE / "fixtures" / "copilot-index"
PORT = 18080
# The settings a case may give the CLI (Case.env).
CASE_SETTINGS = {"SKILL_CHAR_BUDGET"}
LOAD_LOG = re.compile(r"\[rust:copilot_runtime::shared_api::skills\] "
                      r"(Skill load (?:error|warning)): (.*)$")
# The path a load message names: an error starts with it, a warning quotes it.
LOAD_ERROR = re.compile(r"(?P<path>[^\n]+?/SKILL\.md): .+", re.S)
LOAD_WARNING = re.compile(r".*?'(?P<path>[^'\n]+/SKILL\.md)'.*", re.S)


@contextmanager
def stopping(name: str) -> Iterator[None]:
    """Stop the capture of case `name` on a request the run-time capture's checks refuse: a
    section or a `skill` tool of another shape, or a text other than the one CLI_TEXT pins. The
    message shows ids and digests only."""
    try:
        yield
    except CopilotCliError as exc:
        sys.exit(f"{name}: {exc}")


# A request's field name, a tool's name and a message's role, as a fixture keeps them.
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# An entry of a kept section: a built-in one holds its description's placeholder.
KEPT_ENTRY = re.compile(r"<skill>\n  <name>([^<\n]+)</name>\n  <description>([^<]*|"
                        r"<cli-text id=\"[^\"]+\"/>)</description>\n"
                        r"  <location>(project|user|builtin)</location>\n</skill>\n")


def listed(case) -> dict:
    """{(location, name): {description}}: the project and personal entries the CLI may list
    for `case`, each description as written in the section. Each path that reaches a SKILL.md
    file of the case's tree, through its links as the OS follows them (_reached), is read as
    the renderer reads it, so a skill without a name is named after the folder it is reached
    by: a SKILL.md the renderer reads gives its name and description as the renderer reads them
    (the CLI's); one it refuses gives its entry in `case.listed`, if any. Raises ValueError on a
    `case.listed` path that is no such SKILL.md or one the renderer does not refuse."""
    from skillchecker.llm import copilot_index
    out: dict = {}
    with tempfile.TemporaryDirectory(prefix="copilot-listed-") as tmp:
        write_tree(Path(tmp), case.files)
        files = _reached(tmp)
        if stray := sorted(set(case.listed) - set(files)):
            raise ValueError(f"Case.listed names no SKILL.md of the case: {stray}")
        for path in files:
            try:
                skill = copilot_index._read_skill(tmp, "", path)
            except copilot_index.CopilotIndexError:
                continue
            if path in case.listed:
                raise ValueError(f"Case.listed names {path}, which the renderer does not refuse")
            if isinstance(skill, copilot_index.Loaded):
                out.setdefault((_location(path), skill.name), set()).add(skill.description)
    for path, (entry, description) in case.listed.items():
        out.setdefault((_location(path), entry), set()).add(description)
    return {key: {copilot_index._escape(d) for d in found} for key, found in out.items()}


def _reached(top: str) -> list[str]:
    """Each path below `top`, '/'-separated, that reaches a SKILL.md file inside `top`, through
    directory and file links: the OS resolves each name in turn. A folder outside `top`, or one
    on the path walked down to it, is not entered, and a file outside `top` is not read."""
    real_top, found, pending = os.path.realpath(top), [], [("", frozenset())]

    def inside(path: str) -> bool:
        real = os.path.realpath(path)
        return real == real_top or real.startswith(real_top + os.sep)

    while pending:
        rel, above = pending.pop()
        real = os.path.realpath(os.path.join(top, rel))
        if real in above or not inside(real):
            continue
        for name in sorted(os.listdir(os.path.join(top, rel))):
            path = posixpath.join(rel, name)
            full = os.path.join(top, path)
            if os.path.isdir(full):
                pending.append((path, above | {real}))
            elif name == "SKILL.md" and os.path.isfile(full) and inside(full):
                found.append(path)
    return sorted(found)


def _location(path: str) -> str:
    return "user" if path.startswith("home/") else "project"


def check_kept(name: str, case, doc: dict) -> None:
    """Stop unless each part `doc` keeps as the CLI sent it is the probe's own or a name: every
    project or personal entry is one the CLI may list for the case (`listed`), with its
    description as written; every name on the names line is a listed or built-in skill's; and
    the request's field names, the tool names and the section's role are identifiers. Only a
    built-in description and the names line's prefix are the CLI's, as placeholders. The
    message shows digests only."""
    from skillchecker.llm import copilot_index
    request = doc["request"]
    names = [*request["fields"], *request["tools"],
             *([request["section_in"]["role"]] if request["section_in"] else [])]
    for kept in names:
        if not isinstance(kept, str) or not IDENTIFIER.fullmatch(kept):
            sys.exit(f"{name}: the request keeps a name that is not an identifier: "
                     f"{digest(str(kept))}")
    section = doc["section"]
    if section is None:
        return
    if not (section.startswith(copilot_cli.HEAD) and section.endswith(copilot_cli.TAIL)):
        sys.exit(f"{name}: the kept section has another wrapper: {digest(section)}")
    body, pos, allowed = section[len(copilot_cli.HEAD):-len(copilot_cli.TAIL)], 0, listed(case)
    while m := KEPT_ENTRY.match(body, pos):
        entry, description, location = m.groups()
        if location == "builtin":
            if (entry not in copilot_index.BUILTINS
                    or description != placeholder(f"builtin/{entry}/description")):
                sys.exit(f"{name}: a built-in entry {digest(entry)} is not a known one, or "
                         f"keeps its description: {digest(description)}")
        elif description not in allowed.get((location, entry), ()):
            sys.exit(f"{name}: a {location} entry {digest(entry)} is not one the case lists, "
                     f"or its description is not the probe's: {digest(description)}")
        pos = m.end()
    rest, prefix = body[pos:], placeholder("names-line/prefix")
    if rest and not (rest.startswith(prefix) and copilot_cli.NAMES.fullmatch(rest[len(prefix):])):
        sys.exit(f"{name}: the kept section holds other text, at offset "
                 f"{len(copilot_cli.HEAD) + pos}: {digest(rest)}")
    known = {entry for _, entry in allowed} | set(copilot_index.BUILTINS)
    for entry in rest[len(prefix):-1].split(", ") if rest else ():
        if entry not in known:
            sys.exit(f"{name}: the names line keeps a name no skill of the case has: "
                     f"{digest(entry)}")


def skill_paths(case) -> set:
    """The case's SKILL.md files, from the folder the session starts in: the paths the CLI's
    load messages name."""
    return {path[len(case.cwd) + 1:] for path in case.files
            if path.startswith(case.cwd + "/") and path.endswith("/SKILL.md")}


def load_messages(name: str, lines: list, pattern: re.Pattern, paths: set) -> list:
    """Each load message as the path it names, one of `paths`, and a digest: of the text after
    the path for an error, of the whole message (path included) for a warning."""
    out = []
    for line in lines:
        m = pattern.fullmatch(line)
        if not m or m.group("path") not in paths:
            sys.exit(f"{name}: a load message names none of the case's SKILL.md paths: "
                     f"{digest(line)}")
        rest = line[m.end("path") + 2:] if pattern is LOAD_ERROR else line
        out.append({"path": m.group("path"), "message": digest(rest)})
    return sorted(out, key=lambda e: (e["path"], e["message"]["sha256"]))


def serve(out: Path) -> None:
    """The stand-in provider (copilot_cli.provider), which writes each request it records to
    `out` under its number."""
    out.mkdir(parents=True, exist_ok=True)

    def record(number: int, entry: dict) -> None:
        (out / f"{number:03d}.json").write_text(json.dumps(entry))
    ThreadingHTTPServer(("127.0.0.1", PORT), copilot_cli.provider(record)).serve_forever()


def write_tree(base: Path, files: dict) -> None:
    """Write a case's files below `base`: each text as UTF-8 with its line ends as written, and
    each Link. tests/test_copilot_index.py builds the trees the renderer reads with it."""
    for rel, content in files.items():
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, Link):
            path.symlink_to(Path(content.target))  # native separators, for Windows
        else:
            path.write_text(content, encoding="utf-8", newline="")


def build(base: Path, files: dict) -> None:
    write_tree(base, files)
    (base / "home").mkdir(exist_ok=True)
    (base / "repo").mkdir(exist_ok=True)
    copilot_cli.init_repo(base / "repo", base / "home")


INSIDE = """
set -eu
ip link set lo up
"$PYTHON" "$SCRIPT" --serve "$REQUESTS" 2> "$LOGS/stand-in" & stub=$!
for _ in $(seq 100); do (echo > /dev/tcp/127.0.0.1/{port}) 2>/dev/null && break; sleep 0.1; done
cd "$START"
status=0
timeout 300 "$COPILOT" --no-auto-update -p "Say hello." \
    > "$LOGS/stdout" 2> "$LOGS/stderr" || status=$?
kill $stub
exit $status
""".format(port=PORT)


def capture(name: str, case, copilot: Path, cache: Path) -> tuple[dict, dict]:
    """The case's fixture, and the texts the CLI wrote into its section by id. The texts are
    kept in memory only, for the render check."""
    with tempfile.TemporaryDirectory(prefix="copilot-capture-") as tmp:
        base = Path(tmp) / "base"
        build(base, case.files)
        logs, requests = Path(tmp) / "logs", Path(tmp) / "requests"
        logs.mkdir()
        (base / "tmp").mkdir()
        isolation = {**copilot_cli.cli_env(base, cache, f"http://127.0.0.1:{PORT}/v1"),
                     "PYTHON": sys.executable, "SCRIPT": str(Path(__file__).resolve()),
                     "REQUESTS": str(requests), "LOGS": str(logs),
                     "START": str(base / case.cwd), "COPILOT": str(copilot)}
        # A case may give only the CLI settings it studies, so the executable, the offline
        # provider, the session's directories and the process setup stay the ones checked here.
        if set(case.env) - CASE_SETTINGS:
            sys.exit(f"{name}: the case sets {sorted(set(case.env) - CASE_SETTINGS)}; a case may "
                     f"set only {sorted(CASE_SETTINGS)}")
        run = subprocess.run(["unshare", "-rn", "bash", "-c", INSIDE],
                             env={**isolation, **case.env},
                             stderr=subprocess.PIPE, text=True, errors="replace")
        if run.returncode != 0:
            # The CLI's output, and the stand-in's, which may quote a request, can hold text
            # the CLI wrote: they are shown by digest only. The rest (unshare, ip) is shown.
            held = {stream: digest((logs / stream).read_text(encoding="utf-8", errors="replace"))
                    for stream in ("stdout", "stderr", "stand-in") if (logs / stream).exists()}
            sys.exit(f"{name}: the capture exited {run.returncode}; its output by digest: "
                     f"{held}\n{run.stderr[-2000:]}")
        recorded = [json.loads(p.read_text()) for p in sorted(requests.glob("*.json"))]
        if ([(r["method"], r["path"]) for r in recorded] != [("POST", "/v1/chat/completions")]
                or recorded[0]["body"] is None):
            # The CLI chose the method and the path: shown by digest.
            sys.exit(f"{name}: expected one whole POST to /v1/chat/completions, got "
                     f"{len(recorded)} requests: "
                     f"{digest(json.dumps([(r['method'], r['path']) for r in recorded]))}")
        body = json.loads(recorded[0]["body"])
        with stopping(name):
            where, section, tools, skill_tool = copilot_cli.skill_parts(body)
        expected = 1 if case.section else 0
        if (section is not None) != case.section or (skill_tool is not None) != case.section:
            sys.exit(f"{name}: expected {expected} skill section and skill tool, got "
                     f"{int(section is not None)} and {int(skill_tool is not None)}")
        log = {"Skill load error": [], "Skill load warning": []}
        for path in sorted((base / "home" / ".copilot" / "logs").glob("*.log")):
            for line in path.read_text(encoding="utf-8").splitlines():
                m = LOAD_LOG.search(line)
                if m:
                    log[m.group(1)].append(m.group(2).replace(str(base) + "/", ""))
        with stopping(name):
            template, texts = copilot_cli.redact_section(section) if section else (None, {})
            tool, tool_texts = copilot_cli.redact_tool(skill_tool) if skill_tool else (None, {})
            copilot_cli.check_pinned({**texts, **tool_texts})
        doc = {
            "cli": {"package": CLI_PACKAGE, "version": CLI_VERSION},
            "cwd": case.cwd, "env": case.env, "renderer": case.renderer,
            "refusals": case.refusals,
            "request": {"path": recorded[0]["path"], "fields": sorted(body),
                        "section_in": ({"message": where[0], "role": where[1]}
                                       if where else None),
                        "tools": [t["name"] for t in tools]},
            "section": template,
            "section_digest": digest(section) if section else None,
            "cli_text": {i: digest(texts[i]) for i in sorted(texts)},
            "skill_tool": tool,
            "load_errors": load_messages(name, log["Skill load error"], LOAD_ERROR,
                                         skill_paths(case)),
            "load_warnings": load_messages(name, log["Skill load warning"], LOAD_WARNING,
                                           skill_paths(case)),
        }
        return doc, texts


def check_render(docs: dict, texts: dict, cases: dict) -> None:
    """Render each `render` case of `docs` with `texts`, the texts the CLI wrote into the
    captured sections, and stop unless the result is the section the CLI sent: its
    `section_digest`. The texts stay in memory; a message shows digests and ids only."""
    from skillchecker.llm import copilot_index
    for name, doc in docs.items():
        case = cases[name]
        if case.renderer != "render":
            continue
        with tempfile.TemporaryDirectory(prefix="copilot-render-") as tmp:
            write_tree(Path(tmp), case.files)
            (Path(tmp) / case.cwd).mkdir(parents=True, exist_ok=True)
            try:
                section = copilot_index.render(Path(tmp) / case.cwd, texts)
            except KeyError as missing:
                if missing.args[0] not in CLI_TEXT:
                    raise
                sys.exit(f"{name}: no capture gave the text {missing.args[0]} the renderer needs")
        found = digest(section)
        if found != doc["section_digest"]:
            sys.exit(f"{name}: the rendered section is {found}, not the one sent "
                     f"{doc['section_digest']}")
        print(f"{name}: the rendered section is the one sent, {found['sha256']}")


def main() -> None:
    if sys.argv[1:2] == ["--serve"]:
        serve(Path(sys.argv[2]))
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("--copilot", type=Path, required=True)
    parser.add_argument("--only", nargs="*", help="cases to record (default: all)")
    parser.add_argument("--out", type=Path, default=OUT,
                        help="where to write (default: tests/fixtures/copilot-index); CI writes "
                             "to an empty directory and compares the two trees")
    parser.add_argument("--check-render", action="store_true",
                        help="also render each `render` case with the texts the CLI wrote and "
                             "check it against the case's section_digest; the cases run must "
                             "give every text the renderer needs (all cases do)")
    args = parser.parse_args()
    found = hashlib.sha256(args.copilot.read_bytes()).hexdigest()
    if found != CLI_SHA256:
        sys.exit(f"{args.copilot} is not the pinned Copilot CLI {CLI_VERSION} (sha256 {found})")
    args.out.mkdir(parents=True, exist_ok=True)
    cache = Path(tempfile.mkdtemp(prefix="copilot-capture-cache-"))
    docs, texts = {}, {}
    try:
        for name in args.only or CASES:
            docs[name], found = capture(name, CASES[name], args.copilot.resolve(), cache)
            check_kept(name, CASES[name], docs[name])
            texts.update(found)  # each is its pinned text (check_pinned), whichever case gave it
            (args.out / f"{name}.json").write_text(json.dumps(docs[name], indent=1) + "\n",
                                                  encoding="utf-8")
            print(f"{name}: {(docs[name]['section'] or '').count('<name>')} entries, "
                  f"{len(docs[name]['load_errors'])} load errors")
    finally:
        shutil.rmtree(cache, ignore_errors=True)
    if args.check_render:
        check_render(docs, texts, CASES)


if __name__ == "__main__":
    main()
