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
load errors and warnings the CLI logged. Only these parts are kept: the CLI is not open source,
and the rest of its prompt is not needed to render the list.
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
from copilot_cases import CASES, CLI_PACKAGE, CLI_SHA256, CLI_VERSION, Link  # noqa: E402

OUT = HERE / "fixtures" / "copilot-index"
PORT = 18080
SECTION = re.compile(r"<skill>\n<available_skills>.*?</available_skills>\n</skill>", re.S)
LOAD_LOG = re.compile(r"\[rust:copilot_runtime::shared_api::skills\] "
                      r"(Skill load (?:error|warning)): (.*)$")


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


def build(base: Path, files: dict) -> None:
    for rel, content in files.items():
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, Link):
            os.symlink(content.target, path)
        else:
            path.write_text(content, encoding="utf-8", newline="")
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
"$PYTHON" "$SCRIPT" --serve "$REQUESTS" & stub=$!
for _ in $(seq 100); do (echo > /dev/tcp/127.0.0.1/{port}) 2>/dev/null && break; sleep 0.1; done
cd "$START"
status=0
timeout 300 "$COPILOT" --no-auto-update -p "Say hello." \
    > "$LOGS/stdout" 2> "$LOGS/stderr" || status=$?
kill $stub
exit $status
""".format(port=PORT)


def capture(name: str, case, copilot: Path, cache: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="copilot-capture-") as tmp:
        base = Path(tmp) / "base"
        build(base, case.files)
        logs, requests = Path(tmp) / "logs", Path(tmp) / "requests"
        logs.mkdir()
        (base / "tmp").mkdir()
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TERM": "dumb",
               "HOME": str(base / "home"), "XDG_CACHE_HOME": str(cache),
               "XDG_CONFIG_HOME": str(base / "config"), "XDG_STATE_HOME": str(base / "state"),
               "TMPDIR": str(base / "tmp"), "COPILOT_OFFLINE": "true",
               "COPILOT_AUTO_UPDATE": "false",
               "COPILOT_PROVIDER_BASE_URL": f"http://127.0.0.1:{PORT}/v1",
               "COPILOT_MODEL": "capture-model", "COPILOT_PROVIDER_MAX_PROMPT_TOKENS": "200000",
               "COPILOT_PROVIDER_MAX_OUTPUT_TOKENS": "4096",
               "PYTHON": sys.executable, "SCRIPT": str(Path(__file__).resolve()),
               "REQUESTS": str(requests), "LOGS": str(logs), "START": str(base / case.cwd),
               "COPILOT": str(copilot), **case.env}
        run = subprocess.run(["unshare", "-rn", "bash", "-c", INSIDE], env=env,
                             stderr=subprocess.PIPE, text=True, errors="replace")
        if run.returncode != 0:
            cli = logs / "stderr"
            stderr = cli.read_text(encoding="utf-8", errors="replace") if cli.exists() else ""
            sys.exit(f"{name}: the capture exited {run.returncode}\n{run.stderr[-2000:]}"
                     f"{stderr[-2000:]}")
        recorded = [json.loads(p.read_text()) for p in sorted(requests.glob("*.json"))]
        if ([(r["method"], r["path"]) for r in recorded] != [("POST", "/v1/chat/completions")]
                or recorded[0]["body"] is None):
            sys.exit(f"{name}: expected one whole model request, got "
                     f"{[(r['method'], r['path']) for r in recorded]}")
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
        return {
            "cli": {"package": CLI_PACKAGE, "version": CLI_VERSION},
            "cwd": case.cwd, "env": case.env, "renderer": case.renderer,
            "refusals": case.refusals,
            "request": {"path": recorded[0]["path"], "fields": sorted(body),
                        "section_in": ({"message": where[0][0], "role": where[0][1]}
                                       if where else None),
                        "tools": [t["name"] for t in tools]},
            "section": sections[0] if sections else None,
            "skill_tool": skill_tools[0] if skill_tools else None,
            "load_errors": sorted(log["Skill load error"]),
            "load_warnings": sorted(log["Skill load warning"]),
        }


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
    args = parser.parse_args()
    digest = hashlib.sha256(args.copilot.read_bytes()).hexdigest()
    if digest != CLI_SHA256:
        sys.exit(f"{args.copilot} is not the pinned Copilot CLI {CLI_VERSION} (sha256 {digest})")
    args.out.mkdir(parents=True, exist_ok=True)
    cache = Path(tempfile.mkdtemp(prefix="copilot-capture-cache-"))
    try:
        for name in args.only or CASES:
            doc = capture(name, CASES[name], args.copilot.resolve(), cache)
            (args.out / f"{name}.json").write_text(json.dumps(doc, indent=1) + "\n",
                                                  encoding="utf-8")
            print(f"{name}: {(doc['section'] or '').count('<name>')} entries, "
                  f"{len(doc['load_errors'])} load errors")
    finally:
        shutil.rmtree(cache, ignore_errors=True)


if __name__ == "__main__":
    main()
