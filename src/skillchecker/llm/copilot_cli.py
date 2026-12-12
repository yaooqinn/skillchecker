"""The texts GitHub Copilot CLI writes into its skill list, read at run time from the user's own
copy of the pinned CLI (docs/eval-trigger-copilot.md, CLI text at run time).

The CLI is under its own license, and skillchecker does not redistribute its text. This module
holds the pins of those texts (CLI_TEXT: by id, the SHA-256 of the UTF-8 bytes and the length in
UTF-16 code units) and two probe trees of skillchecker's own text (PROBES). read_texts checks
the executable's SHA-256, runs it once on each probe tree, offline and in a network namespace
whose only interface is loopback, with a stand-in model provider on 127.0.0.1 that hands the
request back in memory; takes the texts from the requests by their structure; checks them
against CLI_TEXT; and keeps them in a private cache. Every failure raises CopilotCliError, and the
command exits 2. No message, and no repr of the texts, holds a text the CLI wrote: they show ids
and digests. The CLI's own output is not read.

tests/copilot_golden.py records the captures with the same pins, probe trees, structure, stand-in
provider and environment.

Run as a script (`python -I copilot_cli.py --inside`), the module is the process inside the
namespace: it imports the standard library only.
"""
import errno
import hashlib
import itertools
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NoReturn

# The pinned Copilot CLI: the npm package of the Linux x64 build, and the SHA-256 of the
# `package/copilot` executable inside it.
CLI_VERSION = "1.0.123"
CLI_PACKAGE = "@github/copilot-linux-x64"
CLI_TARBALL = "https://registry.npmjs.org/@github/copilot-linux-x64/-/copilot-linux-x64-1.0.123.tgz"
CLI_INTEGRITY = (
    "sha512-kbSksDyFLEId44E/rfwhpTQpzLyDmEKlUxf4l04UO0sd1f3WJs+GKqaJzmylG55WBNLQ4o6HS2YAgAVFzU4Ghw==")
CLI_SHA256 = "5b37a27c8437e7ccde6a8c2d6b570a4fe1d5f235aa234faec509bff7f37783ce"
# The texts the pinned CLI writes into the skill part of its request, by id: the SHA-256 of the
# UTF-8 bytes and the length in UTF-16 code units. The texts themselves are not kept.
CLI_TEXT = {
    "skill/description": {
        "sha256": "a24818d95bec4ca96e9cb00836a568f391a894a6d288320274a4c6711ec1ac97",
        "utf16_len": 762},
    "skill/parameters/properties/skill/description": {
        "sha256": "c6d9b442ff5ddee9d13a74191ca60c6a3599f14880f5ca1779eccc98e6cd3158",
        "utf16_len": 56},
    "builtin/customize-cloud-agent/description": {
        "sha256": "b96d547993e3bf5142f5c01773688c2cad8c12a4cfddd3ca54cddf43838b101f",
        "utf16_len": 329},
    "builtin/github-pr-media/description": {
        "sha256": "6911e8b48dad09cfe8ed00b26792dc96939bc2ec9ab7b523d1d41e1109d8c444",
        "utf16_len": 211},
    "builtin/pr-stack/description": {
        "sha256": "13d8211a1ba58bcc468dc604fcf86112a43ae3221b97ee759a72b846929359f0",
        "utf16_len": 278},
    "names-line/prefix": {
        "sha256": "5c7fe5372b7f10e989048d283816ce42b1cbfa79cad93b6baaa3b544085ab0cf",
        "utf16_len": 46},
}
# Seconds a probe's CLI may run, and seconds each step around it (the namespace check, git) may.
TIMEOUT = 300
SETUP_TIMEOUT = 60
# The namespaces the CLI runs in: a user namespace, to make the others unprivileged; a network
# namespace, which has only loopback; and a PID namespace whose first process is the capture's,
# so every process the CLI starts, in any session, is killed when that process ends, and that
# process is killed when `unshare` is.
UNSHARE = ("--user", "--map-root-user", "--net", "--pid", "--fork", "--kill-child")
# Bytes a cache file may hold: the six texts are a few kilobytes.
CACHE_LIMIT = 1 << 20


class CopilotCliError(Exception):
    """The CLI's texts cannot be read: the command exits 2. The message shows ids and digests,
    never a text the CLI wrote."""


# --- The probe trees ---

def skill(name: str | None, description: str | None, extra: str = "", body: str = "Body.\n") -> str:
    """A SKILL.md with the frontmatter lines given."""
    front = (f"name: {name}\n" if name is not None else "") + (
        f"description: {description}\n" if description is not None else "") + extra
    return f"---\n{front}---\n{body}"


GH = "repo/.github/skills"


def budget(last: int, last_text: str = "") -> dict:
    """13 skills whose list entries are 1,098 characters each (14,274 in all), a 14th whose
    entry is 98 + `last` characters, and a short 15th. `last_text` replaces the end of the
    14th description, so that its escaped or UTF-16 length differs from its length."""
    files = {}
    for i in range(1, 14):
        files[f"{GH}/s{i:03d}/SKILL.md"] = skill(f"s{i:03d}", (f"s{i:03d} " + "x" * 1100)[:1000])
    text = ("s014 " + "x" * 1100)[:last - len(last_text)] + last_text
    files[f"{GH}/s014/SKILL.md"] = skill("s014", text)
    files[f"{GH}/s015/SKILL.md"] = skill("s015", "tail")
    return files


# The trees the capture runs, by name: paths below a fresh base directory, whose `repo/` is a git
# repository where the session starts. With one skill, the list holds the built-in entries; over
# the budget, it holds the names line. Each request also holds the `skill` tool. Both are capture
# cases (tests/copilot_cases.py), so CI regenerates them with the real CLI.
PROBES = {
    "one-skill": {f"{GH}/probe/SKILL.md": skill("probe", "A skill that skillchecker's probe "
                                                         "lists.")},
    "budget-over": budget(629),  # 15,001 units of entries
}


# --- The texts, by the structure of a request ---

SECTION = re.compile(r"<skill>\n<available_skills>.*?</available_skills>\n</skill>", re.S)
HEAD, TAIL = "<skill>\n<available_skills>\n", "</available_skills>\n</skill>"
# A listed name has no space (the CLI lists a name with a space with a '-') and at most 64
# characters, so prose does not pass for a name: a built-in skill's name becomes part of an id,
# which messages show.
NAME = r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}"
# An entry. Probe text is XML-escaped in it, so holds no '<'.
ENTRY = re.compile(rf"<skill>\n  <name>({NAME})</name>\n  <description>([^<]*)</description>\n"
                   r"  <location>(project|user|builtin)</location>\n</skill>\n")
NAMES = re.compile(rf"{NAME}(?:, {NAME})*\n")
# The `skill` tool with its two descriptions taken out: any other field, or any other value,
# is refused, so no other text the CLI wrote is taken.
TOOL_SHAPE = {"name": "skill", "description": None,
              "parameters": {"type": "object", "properties": {"skill": {
                  "type": "string", "description": None}}, "required": ["skill"]}}
INSTRUCTIONS = ("<skills_instructions>", "</skills_instructions>")


def digest(text: str) -> dict:
    """What may be shown of a text the CLI wrote: the SHA-256 of its UTF-8 bytes and its length
    in UTF-16 code units (the unit of the CLI's limits)."""
    # A lone surrogate (a JSON escape can give one) has no UTF-8 form: kept as is, it gives a
    # digest no pin has, not an error.
    return {"sha256": hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest(),
            "utf16_len": len(text.encode("utf-16-le", "surrogatepass")) // 2}


def placeholder(cli_id: str) -> str:
    return f'<cli-text id="{cli_id}"/>'


def redact_section(section: str) -> tuple[str, dict]:
    """The section with each span the CLI wrote replaced by a placeholder, and those spans by
    id: a built-in entry's description and the names line's prefix. A section that is not the
    wrapper, entries and at most one names line is refused, so no other CLI text is taken."""
    if not (section.startswith(HEAD) and section.endswith(TAIL)):
        raise CopilotCliError("the section does not have the expected wrapper")
    body, pos, out, texts = section[len(HEAD):-len(TAIL)], 0, [HEAD], {}
    while m := ENTRY.match(body, pos):
        name, description, location = m.groups()
        if location == "builtin":
            if f"builtin/{name}/description" in texts:
                raise CopilotCliError(f"the built-in skill {name} is listed twice")
            texts[f"builtin/{name}/description"] = description
            description = placeholder(f"builtin/{name}/description")
        out.append(f"<skill>\n  <name>{name}</name>\n  <description>{description}</description>\n"
                   f"  <location>{location}</location>\n</skill>\n")
        pos = m.end()
    rest = body[pos:]
    if rest:
        # The names line: the CLI's prefix, then the names joined by ", ". No listed name holds
        # ": ", so the prefix ends at the first.
        prefix, sep, names = rest.partition(": ")
        if not sep or "<" in prefix or not NAMES.fullmatch(names):
            raise CopilotCliError(f"unexpected text after the entries, at offset {len(HEAD) + pos}")
        texts["names-line/prefix"] = prefix + sep
        out.append(placeholder("names-line/prefix") + names)
    out.append(TAIL)
    return "".join(out), texts


def redact_tool(tool: dict) -> tuple[dict, dict]:
    """The `skill` tool with its two descriptions replaced by their digests, and those
    descriptions by id. A tool of any other shape is refused."""
    try:
        texts = {"skill/description": tool["description"],
                 "skill/parameters/properties/skill/description":
                     tool["parameters"]["properties"]["skill"]["description"]}
        shape = json.loads(json.dumps(tool))
        shape["description"] = shape["parameters"]["properties"]["skill"]["description"] = None
    except (KeyError, TypeError):
        shape, texts = None, {}
    if shape != TOOL_SHAPE or not all(isinstance(t, str) for t in texts.values()):
        raise CopilotCliError("the skill tool does not have the expected shape")
    redacted = json.loads(json.dumps(TOOL_SHAPE))
    redacted["description"] = digest(texts["skill/description"])
    redacted["parameters"]["properties"]["skill"]["description"] = digest(
        texts["skill/parameters/properties/skill/description"])
    return redacted, texts


def skill_parts(body: dict) -> tuple[tuple[int, str] | None, str | None, list, dict | None]:
    """The parts of a chat completions request body that hold the skill list: (the index and
    role of the message that holds the section, the section, every tool's function, the
    `skill` tool), None where a part is missing. More than one section or `skill` tool is
    refused."""
    try:
        messages = body["messages"]
        where = [(i, m["role"]) for i, m in enumerate(messages)
                 if isinstance(m["content"], str) and SECTION.search(m["content"])]
        sections = [s for i, _ in where for s in SECTION.findall(messages[i]["content"])]
        tools = [t["function"] for t in body.get("tools", [])]
        skill_tools = [t for t in tools if t["name"] == "skill"]
    except (KeyError, TypeError, AttributeError):
        raise CopilotCliError("the request does not have the expected shape") from None
    if len(where) > 1:
        raise CopilotCliError(f"the skill section is in {len(where)} messages")
    if len(sections) > 1:
        raise CopilotCliError(f"{len(sections)} skill sections in one message")
    if len(skill_tools) > 1:
        raise CopilotCliError(f"{len(skill_tools)} skill tools")
    return (where[0] if where else None, sections[0] if sections else None, tools,
            skill_tools[0] if skill_tools else None)


def texts_of_requests(requests: list) -> dict:
    """The texts the CLI wrote into a probe's request, by id. `requests` is every request the
    stand-in provider received, as `provider` records them; a run must send one whole POST to
    /v1/chat/completions, with one skill section and one `skill` tool."""
    if [(r["method"], r["path"]) for r in requests] != [("POST", "/v1/chat/completions")] \
            or requests[0]["body"] is None:
        # The CLI chose the methods and the paths: only the count is shown.
        raise CopilotCliError(f"the Copilot CLI sent {len(requests)} requests, not one whole "
                              f"POST to /v1/chat/completions")
    try:
        body = json.loads(requests[0]["body"])
    except ValueError:
        raise CopilotCliError("the request body is not JSON") from None
    _, section, _, tool = skill_parts(body)
    if section is None or tool is None:
        raise CopilotCliError(f"expected one skill section and one skill tool, got "
                              f"{int(section is not None)} and {int(tool is not None)}")
    _, texts = redact_section(section)
    _, tool_texts = redact_tool(tool)
    return {**texts, **tool_texts}


def check_pinned(texts: Mapping[str, str]) -> None:
    """Refuse a text that is not the one CLI_TEXT pins under its id, or that no pin names."""
    for cli_id, text in sorted(texts.items()):
        if cli_id not in CLI_TEXT:
            raise CopilotCliError(f"the Copilot CLI wrote a text no pin names: {cli_id}, "
                                  f"{digest(text)}")
        if digest(text) != CLI_TEXT[cli_id]:
            raise CopilotCliError(f"{cli_id} is not the text Copilot CLI {CLI_VERSION} writes: "
                                  f"found {digest(text)}, pinned {CLI_TEXT[cli_id]}")


def check_texts(texts: Mapping[str, str]) -> "CliTexts":
    """The texts, once each pinned id has its pinned text and the `skill` tool's description
    holds exactly one <skills_instructions> element."""
    check_pinned(texts)
    missing = sorted(set(CLI_TEXT) - set(texts))
    if missing:
        raise CopilotCliError(f"the capture gave no {', '.join(missing)}")
    description = texts["skill/description"]
    opening, closing = (description.count(tag) for tag in INSTRUCTIONS)
    if not (opening == closing == 1
            and description.index(INSTRUCTIONS[0]) < description.index(INSTRUCTIONS[1])):
        raise CopilotCliError(f"skill/description does not hold exactly one "
                              f"<skills_instructions> element: {digest(description)}")
    return CliTexts(texts)


class CliTexts(Mapping):
    """The texts the CLI wrote, by id, checked against CLI_TEXT. Its repr and str show each id's
    placeholder, so a log or a message that prints the mapping shows no text."""

    def __init__(self, texts: Mapping[str, str]):
        self._texts = dict(texts)

    def __getitem__(self, cli_id: str) -> str:
        return self._texts[cli_id]

    def __iter__(self) -> Iterator[str]:
        return iter(self._texts)

    def __len__(self) -> int:
        return len(self._texts)

    def __repr__(self) -> str:
        return "CliTexts({" + ", ".join(f"{i!r}: {placeholder(i)!r}" for i in self._texts) + "})"


# --- The run ---

def read_texts(copilot: Path, protected: Iterable[Path] = (), write_cache: bool = True) -> CliTexts:
    """The CLI's texts, from the cache or from a capture with the executable `copilot`.
    `protected` are the folders the cache must not be in (the trusted root, --out); with
    `write_cache` false (--dry-run), no cache is written."""
    copilot = Path.cwd() / copilot  # the file meant, never one looked up on PATH; `..` kept
    protected = tuple(protected)  # used again before the write
    check_executable(copilot)
    path = cache_file(protected)
    cached = _read_cache(path, protected)
    if cached is not None:
        return cached
    texts = check_texts(capture(copilot))
    if write_cache:
        _write_cache(path, texts, protected)
    return texts


def _wanted() -> str:
    # What a message about the executable leads with: an error message is cut to 300
    # characters, and the path given, which may be long, comes last.
    return f"the Copilot CLI is `package/copilot` of {CLI_PACKAGE}@{CLI_VERSION}"


def _copy_checked(copilot: Path, dest: Path | None = None) -> None:
    """Refuse `copilot` unless it is a regular file with the pinned SHA-256, copying it to
    `dest` (a new file of mode 0700) if given. It is opened once and checked as opened, so the
    bytes hashed are the bytes copied, and a FIFO does not block. A message names the package
    and version to fetch, and the SHA-256 found, before the path."""
    sha256 = hashlib.sha256()
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        if os.path.isdir(copilot):  # Windows does not open a folder
            raise CopilotCliError(f"{_wanted()}; this is not a file: {copilot}")
        fd = os.open(copilot, flags)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):  # before open(), which refuses a folder
                raise CopilotCliError(f"{_wanted()}; this is not a file: {copilot}")
        except BaseException:
            os.close(fd)
            raise
        with open(fd, "rb") as f:
            with (open(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700), "wb")
                  if dest is not None else open(os.devnull, "wb")) as out:
                while chunk := f.read(1 << 20):
                    sha256.update(chunk)
                    out.write(chunk)
    except OSError as exc:
        raise CopilotCliError(f"{_wanted()}; this cannot be read ({exc.strerror}): "
                              f"{copilot}") from None
    if sha256.hexdigest() != CLI_SHA256:
        raise CopilotCliError(f"{_wanted()}; this file is not the pinned Copilot CLI, its "
                              f"SHA-256 is {sha256.hexdigest()}: {copilot}")


def check_executable(copilot: Path) -> None:
    """Refuse any file but the pinned CLI executable."""
    _copy_checked(copilot)


def capture(copilot: Path) -> dict:
    """Run a private copy of the executable `copilot` once on each probe tree and return the
    texts it wrote, by id, each the pinned one."""
    tools = {}
    for name in ("unshare", "ip", "git"):
        found = shutil.which(name)
        if found is None:
            raise CopilotCliError(f"reading the Copilot CLI's texts needs `{name}`, which is not "
                                  f"on PATH: the CLI runs only in a network namespace with only "
                                  f"loopback")
        tools[name] = os.path.abspath(found)  # a relative PATH entry, run from elsewhere
    try:
        made = subprocess.run([tools["unshare"], *UNSHARE, sys.executable, "-I", "-c", ""],
                              env=_path_only(), stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, errors="replace", timeout=SETUP_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise CopilotCliError(f"`unshare` ran past {SETUP_TIMEOUT} seconds") from None
    except OSError as exc:
        raise CopilotCliError(f"`unshare` could not be started: {exc.strerror}") from None
    if made.returncode != 0:
        said = made.stderr.strip()[-500:] or f"exit {made.returncode}"
        raise CopilotCliError(f"no user, network and PID namespace could be made "
                              f"(`unshare {' '.join(UNSHARE)}`), and the Copilot CLI runs only "
                              f"in one: {said}")
    texts = {}
    try:
        with tempfile.TemporaryDirectory(prefix="skillchecker-copilot-") as tmp:
            private = Path(tmp) / "copilot"
            _copy_checked(copilot, private)
            cli_cache = Path(tmp) / "cli-cache"  # the CLI unpacks itself here, once
            for probe, files in PROBES.items():
                try:
                    found = texts_of_requests(_run_probe(Path(tmp) / probe, files, private,
                                                         cli_cache, tools))
                    check_pinned(found)
                except CopilotCliError as exc:
                    raise CopilotCliError(f"{probe} probe: {exc}") from None
                texts.update(found)
    except OSError as exc:
        raise CopilotCliError(f"the capture's temporary files cannot be written: "
                              f"{exc.strerror}") from None
    return texts


def cli_env(base: Path, cli_cache: Path, url: str) -> dict:
    """The CLI's whole environment for a session below `base`: its own HOME and folders, offline,
    with the provider at `url`. Nothing of the caller's environment but PATH."""
    return {"PATH": os.environ.get("PATH", os.defpath), "TERM": "dumb",
            "HOME": str(base / "home"), "XDG_CACHE_HOME": str(cli_cache),
            "XDG_CONFIG_HOME": str(base / "config"), "XDG_STATE_HOME": str(base / "state"),
            "TMPDIR": str(base / "tmp"),
            "COPILOT_OFFLINE": "true", "COPILOT_AUTO_UPDATE": "false",
            "COPILOT_PROVIDER_BASE_URL": url, "COPILOT_MODEL": "capture-model",
            "COPILOT_PROVIDER_MAX_PROMPT_TOKENS": "200000",
            "COPILOT_PROVIDER_MAX_OUTPUT_TOKENS": "4096"}


def init_repo(repo: Path, home: Path, git: str = "git") -> None:
    """Make `repo` a git repository of its files, with no user or system git configuration,
    hooks or signing. Raises subprocess.CalledProcessError or subprocess.TimeoutExpired."""
    env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(home),
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    command = [git, "-c", "user.name=capture", "-c", "user.email=capture@example.com",
               "-c", f"core.hooksPath={os.devnull}", "-c", "commit.gpgSign=false",
               "-C", str(repo)]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "capture"]):
        subprocess.run([*command, *args], env=env, check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=SETUP_TIMEOUT)


def _path_only() -> dict:
    return {"PATH": os.environ.get("PATH", os.defpath)}


def _own_netns() -> str:
    """The network namespace this process is in; the CLI's must be another."""
    return os.readlink("/proc/self/ns/net")


# What the process inside the namespace reports, by stage.
_STAGES = {"namespace": "the capture is not in a new network namespace",
           "loopback": "loopback could not be brought up in the network namespace ({status})",
           "interfaces": "the network namespace holds an interface other than loopback",
           "start": "the Copilot CLI could not be started: {status}",
           "timeout": "the Copilot CLI ran past {timeout} seconds"}


def _run_probe(base: Path, files: dict, copilot: Path, cli_cache: Path, tools: dict) -> list:
    """Every request the CLI sent in a session at the probe tree's `repo/`, run once."""
    for rel, text in files.items():
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        (base / rel).write_text(text, encoding="utf-8", newline="")
    for folder in ("home", "tmp", "repo"):
        (base / folder).mkdir(exist_ok=True)
    try:
        init_repo(base / "repo", base / "home", tools["git"])
    except subprocess.CalledProcessError as exc:
        raise CopilotCliError(f"git could not make the probe's repository (exit "
                              f"{exc.returncode})") from None
    except subprocess.TimeoutExpired:
        raise CopilotCliError(f"git ran past {SETUP_TIMEOUT} seconds") from None
    config = {"ip": tools["ip"], "copilot": str(copilot), "start": str(base / "repo"),
              "env": cli_env(base, cli_cache, ""), "timeout": TIMEOUT,
              "setup_timeout": SETUP_TIMEOUT, "outside": _own_netns()}
    # The process inside reads its configuration from stdin and writes its report to stdout,
    # requests included: they stay in memory. Its stderr is not read, as it may quote a request.
    try:
        # The process inside stops the CLI after TIMEOUT seconds; this bounds the rest, and
        # killing `unshare` kills every process inside.
        run = subprocess.run([tools["unshare"], *UNSHARE, sys.executable, "-I",
                              str(Path(__file__).resolve()), "--inside"],
                             input=json.dumps(config), env=_path_only(), cwd=base,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             encoding="utf-8", errors="replace",
                             timeout=TIMEOUT + SETUP_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise CopilotCliError(f"the capture ran past {TIMEOUT + SETUP_TIMEOUT} seconds") from None
    try:
        report = json.loads(run.stdout) if run.returncode == 0 else None
    except ValueError:
        report = None
    if not isinstance(report, dict):
        raise CopilotCliError(f"the capture did not start (exit {run.returncode})")
    if report["stage"] in _STAGES:
        raise CopilotCliError(_STAGES[report["stage"]].format(timeout=TIMEOUT,
                                                              status=report["status"]))
    if report["status"] != 0:
        raise CopilotCliError(f"the Copilot CLI exited {report['status']}")
    return report["requests"]


def provider(record: Callable[[int, dict], None]) -> type:
    """The stand-in provider's request handler: OpenAI chat completions, streamed, one text
    answer. Every request, whatever its method, is recorded under its own number before its body
    is read, as {method, path, body: None}, then again with its body once read whole."""
    numbers = itertools.count(1)
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            pass

        def record(self) -> bytes:
            with lock:
                number = next(numbers)
            entry = {"method": self.command, "path": self.path, "body": None}
            record(number, entry)  # before the body: a cut request stays visible
            if "Transfer-Encoding" in self.headers:
                return b""  # only Content-Length framing is read; the record keeps no body
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length)
            if len(raw) == length:
                record(number, {**entry, "body": raw.decode("utf-8", "replace")})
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
            try:
                model = json.loads(raw).get("model", "stub")
            except (ValueError, AttributeError):
                return self.answer_404()
            chunk = {"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": model}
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

    return Handler


def _in_namespace() -> None:
    """The process inside the namespaces, the first of its PID namespace: check that the network
    namespace is a new one, bring loopback up, check that it is the only interface, serve the
    stand-in provider on 127.0.0.1, run the CLI with its output discarded, and report the stage
    reached, the CLI's exit status and the requests on stdout. When it exits, the kernel kills
    every other process of the PID namespace: whatever the CLI started, in any session."""
    config = json.loads(sys.stdin.read())

    def report(stage: str, status: int | str | None = None,
               requests: Iterable = ()) -> NoReturn:
        sys.stdout.write(json.dumps({"stage": stage, "status": status,
                                     "requests": list(requests)}))
        sys.exit(0)

    if _own_netns() == config["outside"]:
        report("namespace")
    try:
        up = subprocess.run([config["ip"], "link", "set", "lo", "up"], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            timeout=config["setup_timeout"])
    except subprocess.TimeoutExpired:
        report("loopback", f"ran past {config['setup_timeout']} seconds")
    if up.returncode != 0:
        report("loopback", f"exit {up.returncode}")
    if [name for _, name in socket.if_nameindex()] != ["lo"]:
        report("interfaces")
    recorded: dict = {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), provider(recorded.__setitem__))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = {**config["env"],
           "COPILOT_PROVIDER_BASE_URL": f"http://127.0.0.1:{server.server_address[1]}/v1"}
    try:
        cli = subprocess.Popen([config["copilot"], "--no-auto-update", "-p", "Say hello."],
                               cwd=config["start"], env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        report("start", exc.strerror)
    try:
        status = cli.wait(timeout=config["timeout"])
    except subprocess.TimeoutExpired:
        report("timeout")
    report("done", status, (recorded[n] for n in sorted(recorded)))


# --- The cache ---

def cache_file(protected: Iterable[Path] = ()) -> Path:
    """$XDG_CACHE_HOME/skillchecker/copilot/<CLI_SHA256>.json, or below ~/.cache when
    XDG_CACHE_HOME is unset or not absolute. Refused when a symbolic link is on the path, or
    when it is inside one of the `protected` folders."""
    base = os.environ.get("XDG_CACHE_HOME", "")
    if not os.path.isabs(base):
        home = os.path.expanduser("~")  # an empty HOME gives "/"
        if not os.path.isabs(home) or os.environ.get("HOME") == "":
            raise CopilotCliError("no cache directory: XDG_CACHE_HOME is not an absolute path "
                                  "and HOME is not set")
        base = os.path.join(home, ".cache")
    path = Path(os.path.abspath(os.path.join(base, "skillchecker", "copilot",
                                             f"{CLI_SHA256}.json")))
    _check_cache_path(path, protected)
    return path


def _check_cache_path(path: Path, protected: Iterable[Path]) -> None:
    # The reason and the folder to change come before the cache path, which is long: an error
    # message is cut to 300 characters.
    for part in (path, *path.parents):
        if os.path.islink(part):
            raise CopilotCliError(f"the cache path has a symbolic link on it, {part}: {path}")
    for folder in protected:
        # Both real: no link is on the path, but Windows may spell a folder two ways.
        if _contains(os.path.realpath(folder), os.path.realpath(path)):
            raise CopilotCliError(f"the cache path is inside {folder}; set XDG_CACHE_HOME to a "
                                  f"directory outside it: {path}")


def _contains(folder: str, path: str) -> bool:
    # files.inside, which this module cannot import: it also runs as a script.
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


# Whether the OS can open a folder relative to another without following a link, which the
# cache needs (Linux, macOS); elsewhere, Windows included, the cache is neither read nor written.
ANCHORED = (os.name == "posix" and hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
            and {os.open, os.mkdir, os.stat, os.rename, os.unlink} <= os.supports_dir_fd)
# How _open_folder opens a folder: O_PATH, where there is one, needs no right to list it.
FOLDER = (os.O_RDONLY | getattr(os, "O_PATH", 0) | getattr(os, "O_CLOEXEC", 0)
          | os.O_DIRECTORY | os.O_NOFOLLOW) if ANCHORED else 0


def _identity(path: Path) -> tuple[int, int] | None:
    """(st_dev, st_ino) of the file `path` names, links followed; None when it is missing. Any
    other failure raises its OSError: a folder that cannot be told is not taken as absent."""
    try:
        info = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return info.st_dev, info.st_ino


def _open_child(fd: int, name: str, mode: int | None) -> int | None:
    """The folder `name` in the open folder `fd`, opened without following a link. When it is
    missing: made with `mode` (umask applied), or None when `mode` is None."""
    try:
        return os.open(name, FOLDER, dir_fd=fd)
    except FileNotFoundError:
        if mode is None:
            return None
    try:
        os.mkdir(name, mode, dir_fd=fd)
    except FileExistsError:
        pass  # made meanwhile: opened, and so checked, as any other
    return os.open(name, FOLDER, dir_fd=fd)


def _open_folder(path: Path, protected: Iterable[Path], create: bool) -> int | None:
    """A descriptor of the folder of the cache file `path`, opened one folder at a time from
    the top, each by its name in the one opened before and without following a link, so the
    calls made with it act on the folders checked here, whatever their names lead to later.
    Missing folders are made when `create` is true, as Path.mkdir(mode=0o700, parents=True)
    makes them; else the result is None. A link on the path, or a folder that is one of the
    `protected` folders, raises CopilotCliError as _check_cache_path does; any other failure
    raises its OSError. POSIX only."""
    kept = {i: folder for folder in protected if (i := _identity(folder)) is not None}
    names = path.parent.parts[1:]

    def check(fd: int) -> None:
        info = os.fstat(fd)
        folder = kept.get((info.st_dev, info.st_ino))
        if folder is not None:
            raise CopilotCliError(f"the cache path is inside {folder}; set XDG_CACHE_HOME to a "
                                  f"directory outside it: {path}")
    fd = os.open(path.anchor, FOLDER)
    try:
        check(fd)
        for i, name in enumerate(names, start=1):
            mode = (0o700 if i == len(names) else 0o777) if create else None
            try:
                child = _open_child(fd, name, mode)
            except OSError as exc:
                # A link fails with ENOTDIR on Linux (O_DIRECTORY), ELOOP on macOS and EMLINK
                # on FreeBSD.
                if exc.errno in (errno.ENOTDIR, errno.ELOOP, errno.EMLINK) and stat.S_ISLNK(
                        os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                    raise CopilotCliError(f"the cache path has a symbolic link on it, "
                                          f"{Path(path.anchor, *names[:i])}: {path}") from None
                raise
            parent, fd = fd, child  # from here the handler owns the child, if any
            os.close(parent)
            if fd is None:
                return None
            check(fd)
    except BaseException:
        if fd is not None:
            os.close(fd)
        raise
    return fd


def _read_cache(path: Path, protected: Iterable[Path]) -> CliTexts | None:
    """The cached texts, or None when the file is missing, unreadable, malformed, too large, not
    a regular file private to this user, or off its pins: they are captured anew. Only POSIX
    systems read it, where its privacy can be checked and its folders opened as _open_folder
    opens them (ANCHORED); the capture runs on Linux only. A link on a folder of its path, or a
    protected folder, raises CopilotCliError, as _open_folder does."""
    if not ANCHORED:
        return None
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        folder = _open_folder(path, protected, create=False)
        if folder is None:
            return None
        try:
            fd = os.open(path.name, flags, dir_fd=folder)
        finally:
            os.close(folder)
        with open(fd, "rb") as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() \
                    or info.st_mode & 0o077:
                return None
            raw = f.read(CACHE_LIMIT + 1)
        if len(raw) > CACHE_LIMIT:
            return None
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("cli_sha256") != CLI_SHA256:
        return None
    texts = data.get("texts")
    if not isinstance(texts, dict) or not all(isinstance(t, str) for t in texts.values()):
        return None
    try:
        return check_texts(texts)
    except CopilotCliError:
        return None


def _write_cache(path: Path, texts: CliTexts, protected: Iterable[Path]) -> None:
    """Write the texts to a temporary file of mode 0600 beside `path`, then rename it. The
    folders are opened and checked as _open_folder does, and the file is made, renamed and
    cleaned up in the folder opened, so a name changed after the check does not move it.
    Only where the cache is read (ANCHORED)."""
    if not ANCHORED:
        return
    try:
        _check_cache_path(path, protected)  # a protected folder not made yet is known by name
        folder = _open_folder(path, protected, create=True)
        assert folder is not None  # made when missing
        try:
            tmp = f".{os.urandom(8).hex()}.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                         | os.O_CLOEXEC, 0o600, dir_fd=folder)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump({"cli_sha256": CLI_SHA256, "texts": dict(texts)}, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path.name, src_dir_fd=folder, dst_dir_fd=folder)
            except BaseException:
                try:
                    os.unlink(tmp, dir_fd=folder)
                except OSError:
                    pass
                raise
        finally:
            os.close(folder)
    except OSError as exc:
        raise CopilotCliError(f"cannot write the cache ({exc.strerror}): {path}") from None


if __name__ == "__main__" and sys.argv[1:] == ["--inside"]:
    _in_namespace()
