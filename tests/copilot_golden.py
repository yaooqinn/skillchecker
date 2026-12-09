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
when a load message names no SKILL.md of the case. A failed run shows the CLI's output by digest.

With `--check-render`, the script then renders each `render` case with skillchecker's renderer
and the texts the CLI wrote, and stops unless the result is the section the CLI sent (its
`section_digest`). The texts stay in memory. CI's copilot-capture job runs every case this way
into an empty directory, and compares that directory with tests/fixtures/copilot-index/.
"""
import argparse
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from copilot_cases import (CASES, CLI_PACKAGE, CLI_SHA256, CLI_TEXT, CLI_VERSION,  # noqa: E402
                           Link)

OUT = HERE / "fixtures" / "copilot-index"
PORT = 18080
# The settings a case may give the CLI (Case.env).
CASE_SETTINGS = {"SKILL_CHAR_BUDGET"}
SECTION = re.compile(r"<skill>\n<available_skills>.*?</available_skills>\n</skill>", re.S)
LOAD_LOG = re.compile(r"\[rust:copilot_runtime::shared_api::skills\] "
                      r"(Skill load (?:error|warning)): (.*)$")
# The parts of a section, by structure. Probe text is XML-escaped in it, so holds no '<'.
HEAD, TAIL = "<skill>\n<available_skills>\n", "</available_skills>\n</skill>"
ENTRY = re.compile(r"<skill>\n  <name>([^<\n]+)</name>\n  <description>([^<]*)</description>\n"
                   r"  <location>(project|user|builtin)</location>\n</skill>\n")
# The names on the names line: a listed name has no space (the CLI lists a name with a space
# with a '-'), so a line of prose does not pass.
NAMES = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*(?:, [A-Za-z0-9][A-Za-z0-9._:-]*)*\n")
# The path a load message names: an error starts with it, a warning quotes it.
LOAD_ERROR = re.compile(r"(?P<path>[^\n]+?/SKILL\.md): .+", re.S)
LOAD_WARNING = re.compile(r".*?'(?P<path>[^'\n]+/SKILL\.md)'.*", re.S)
# The `skill` tool with its two descriptions taken out: any other field, or any other value,
# stops the capture, so no other text the CLI wrote is kept.
TOOL_SHAPE = {"name": "skill", "description": None,
              "parameters": {"type": "object", "properties": {"skill": {
                  "type": "string", "description": None}}, "required": ["skill"]}}


def digest(text: str) -> dict:
    """What a fixture keeps of a text the CLI wrote: the SHA-256 of its UTF-8 bytes and its
    length in UTF-16 code units (the unit of the CLI's limits)."""
    return {"sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "utf16_len": len(text.encode("utf-16-le")) // 2}


def placeholder(cli_id: str) -> str:
    return f'<cli-text id="{cli_id}"/>'


def redact_section(name: str, section: str) -> tuple[str, dict]:
    """The section with each span the CLI wrote replaced by a placeholder, and those spans by
    id: a built-in entry's description and the names line's prefix. A section that is not the
    wrapper, entries and at most one names line stops the capture, so no other CLI text is kept."""
    if not (section.startswith(HEAD) and section.endswith(TAIL)):
        sys.exit(f"{name}: the section does not have the expected wrapper")
    body, pos, out, texts = section[len(HEAD):-len(TAIL)], 0, [HEAD], {}
    while m := ENTRY.match(body, pos):
        skill, description, location = m.groups()
        if location == "builtin":
            texts[f"builtin/{skill}/description"] = description
            description = placeholder(f"builtin/{skill}/description")
        out.append(f"<skill>\n  <name>{skill}</name>\n  <description>{description}</description>\n"
                   f"  <location>{location}</location>\n</skill>\n")
        pos = m.end()
    rest = body[pos:]
    if rest:
        # The names line: the CLI's prefix, then the names joined by ", ". No listed name holds
        # ": ", so the prefix ends at the first.
        prefix, sep, names = rest.partition(": ")
        if not sep or "<" in prefix or not NAMES.fullmatch(names):
            sys.exit(f"{name}: unexpected text after the entries, at offset {len(HEAD) + pos}")
        texts["names-line/prefix"] = prefix + sep
        out.append(placeholder("names-line/prefix") + names)
    out.append(TAIL)
    return "".join(out), texts


def redact_tool(name: str, tool: dict) -> tuple[dict, dict]:
    """The `skill` tool with its two descriptions replaced by their digests, and those
    descriptions by id. A tool of any other shape stops the capture."""
    try:
        texts = {"skill/description": tool["description"],
                 "skill/parameters/properties/skill/description":
                     tool["parameters"]["properties"]["skill"]["description"]}
        shape = json.loads(json.dumps(tool))
        shape["description"] = shape["parameters"]["properties"]["skill"]["description"] = None
    except (KeyError, TypeError):
        shape, texts = None, {}
    if shape != TOOL_SHAPE or not all(isinstance(t, str) for t in texts.values()):
        sys.exit(f"{name}: the skill tool does not have the expected shape")
    redacted = json.loads(json.dumps(TOOL_SHAPE))
    redacted["description"] = digest(texts["skill/description"])
    redacted["parameters"]["properties"]["skill"]["description"] = digest(
        texts["skill/parameters/properties/skill/description"])
    return redacted, texts


def check_pinned(name: str, texts: dict) -> None:
    """Stop unless each text the CLI wrote is the pinned one (CLI_TEXT), so a fixture never
    records a new text unnoticed; the message gives the digest, never the text."""
    for cli_id, text in sorted(texts.items()):
        if digest(text) != CLI_TEXT.get(cli_id):
            sys.exit(f"{name}: {cli_id} is not the text CLI_TEXT pins: {digest(text)}")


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
    """The stand-in provider: OpenAI chat completions, streamed, one text answer. Every request,
    whatever its method, is recorded under its own number before its body is read."""
    out.mkdir(parents=True, exist_ok=True)
    numbers = itertools.count(1)
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            pass

        def record(self) -> bytes:
            with lock:
                number = next(numbers)
            path = out / f"{number:03d}.json"
            entry = {"method": self.command, "path": self.path, "body": None}
            path.write_text(json.dumps(entry))  # before the body: a cut request stays visible
            if "Transfer-Encoding" in self.headers:
                return b""  # only Content-Length framing is read; the record keeps no body
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length)
            if len(raw) == length:
                path.write_text(json.dumps({**entry, "body": raw.decode("utf-8", "replace")}))
            return raw

        def refuse(self):
            self.record()
            self.answer_404()

        def answer_404(self):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def __getattr__(self, name):
            # http.server answers a method with no do_<METHOD> with 501 and calls nothing, so
            # every other method is routed here and recorded.
            if name.startswith("do_"):
                return self.refuse
            raise AttributeError(name)

        def do_POST(self):
            raw = self.record()
            if not raw:
                return self.answer_404()
            body = json.loads(raw)
            chunk = {"id": "c1", "object": "chat.completion.chunk", "created": 0,
                     "model": body.get("model", "stub")}
            events = [{**chunk, "choices": [{"index": 0, "finish_reason": None,
                                             "delta": {"role": "assistant", "content": "ok"}}]},
                      {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                       "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}]
            data = ("".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data.encode())))
            self.end_headers()
            self.wfile.write(data.encode())

    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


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
    # No user or system git configuration, hooks or signing: only the commit is wanted.
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(base / "home"),
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    git = ["git", "-c", "user.name=capture", "-c", "user.email=capture@example.com",
           "-c", f"core.hooksPath={os.devnull}", "-c", "commit.gpgSign=false",
           "-C", str(base / "repo")]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "capture"]):
        subprocess.run([*git, *args], env=env, check=True)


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
        isolation = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TERM": "dumb",
                     "HOME": str(base / "home"), "XDG_CACHE_HOME": str(cache),
                     "XDG_CONFIG_HOME": str(base / "config"),
                     "XDG_STATE_HOME": str(base / "state"), "TMPDIR": str(base / "tmp"),
                     "COPILOT_OFFLINE": "true", "COPILOT_AUTO_UPDATE": "false",
                     "COPILOT_PROVIDER_BASE_URL": f"http://127.0.0.1:{PORT}/v1",
                     "COPILOT_MODEL": "capture-model",
                     "COPILOT_PROVIDER_MAX_PROMPT_TOKENS": "200000",
                     "COPILOT_PROVIDER_MAX_OUTPUT_TOKENS": "4096",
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
        where = [(i, m["role"]) for i, m in enumerate(body["messages"])
                 if isinstance(m["content"], str) and SECTION.search(m["content"])]
        if len(where) > 1:
            sys.exit(f"{name}: the skill section is in {len(where)} messages")
        sections = [s for i, _ in where for s in SECTION.findall(body["messages"][i]["content"])]
        if len(sections) > 1:
            sys.exit(f"{name}: {len(sections)} skill sections in one message")
        tools = [t["function"] for t in body.get("tools", [])]
        skill_tools = [t for t in tools if t["name"] == "skill"]
        expected = 1 if case.section else 0
        if len(sections) != expected or len(skill_tools) != expected:
            sys.exit(f"{name}: expected {expected} skill section and skill tool, got "
                     f"{len(sections)} and {len(skill_tools)}")
        log = {"Skill load error": [], "Skill load warning": []}
        for path in sorted((base / "home" / ".copilot" / "logs").glob("*.log")):
            for line in path.read_text(encoding="utf-8").splitlines():
                m = LOAD_LOG.search(line)
                if m:
                    log[m.group(1)].append(m.group(2).replace(str(base) + "/", ""))
        section = sections[0] if sections else None
        template, texts = redact_section(name, section) if section else (None, {})
        tool, tool_texts = redact_tool(name, skill_tools[0]) if skill_tools else (None, {})
        check_pinned(name, {**texts, **tool_texts})
        doc = {
            "cli": {"package": CLI_PACKAGE, "version": CLI_VERSION},
            "cwd": case.cwd, "env": case.env, "renderer": case.renderer,
            "refusals": case.refusals,
            "request": {"path": recorded[0]["path"], "fields": sorted(body),
                        "section_in": ({"message": where[0][0], "role": where[0][1]}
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
