"""Start llama.cpp's llama-server with the frozen command of the judge measurement, record what it
runs, check that it still runs it, and stop it.

    python bench/judge/llama.py start --llama-server BIN --model GGUF --model-sha256 HEX \\
        --record SERVER.json --log SERVER.log [--port 8080] [--threads 16]
    python bench/judge/llama.py check --record SERVER.json
    python bench/judge/llama.py stop --record SERVER.json

`start` checks the model file's SHA-256 before it starts anything, starts the server on
127.0.0.1 with an environment that holds only LD_LIBRARY_PATH (llama-server reads LLAMA_ARG_*
variables as settings), waits for /health, and writes the record: the URL, the process, its
command line and the identity. The identity is what decides a reply and holds no host path:
`llama-server --version`, and from GET /props the build, the model file's name and the SHA-256 of
the file the server loaded, its type, the SHA-256 of the chat template, the generation defaults
and the slots; the settings of the command line; the backend libraries and devices
`llama-server -lv 4 --list-devices` names, which tell a GPU or BLAS build, or another CPU
variant, from the CPU-only build of the same commit; and the features each backend's kernels
were compiled for, from the `system_info` line it logs at `-lv 4`, which tell apart builds that
link their CPU kernels in.
`check` reads them again and refuses any
difference, a server that is not running, or one whose command line is not the recorded one.

Linux only: the command line is read from /proc.
"""
import argparse
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HOST = "127.0.0.1"
# The context holds the largest eligible call, so the server refuses none for its size: at most
# one token per byte of the prompt (Gemma's tokenizer falls back to bytes), and the output cap.
# README.md, "The context size", has the arithmetic; measure.py checks it before each run.
# The open-model reference (frozen.json) ran with 68608, which held its rubric; this checkout's
# rubric needs more, so a run of it is not the reference.
CTX_SIZE = 69632
# The chat template's markup around the system and user text, 88 bytes in Gemma 4's template
# (SHA-256 6a1015c47ccfcfa67c3b772385bccee357a4d37c3cda37bd202e9047f391ab82), and one token for a
# BOS the server may add again.
TEMPLATE_TOKENS = 89
# The model name replies return: the server's default is the model's path on this host.
ALIAS = "gemma-4-26b-a4b"


class LlamaError(Exception):
    """The server could not start, or does not run what its record says."""


def settings(threads: int) -> list[str]:
    """The frozen command after the model, host and port. The server's sampling defaults would
    apply to every call (no request sends a sampling field), so the temperature is fixed here;
    Gemma 4's default thinking would spend the output tokens, so reasoning is off. One slot:
    calls run one at a time, each with the whole context. On CPU whatever the build: with no
    device to offload to, the model and its cache stay in host memory, and a GPU build places
    no layer by the free memory of its GPUs."""
    return ["--alias", ALIAS, "--threads", str(threads), "--threads-batch", str(threads), "--parallel", "1",
            "--ctx-size", str(CTX_SIZE), "--flash-attn", "on", "--temp", "0",
            "--reasoning", "off", "--no-webui", "--device", "none"]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=30) as reply:
        return json.load(reply)


def _environment(binary: Path) -> dict:
    """Only LD_LIBRARY_PATH: llama-server reads LLAMA_ARG_* variables as settings."""
    return {"LD_LIBRARY_PATH": str(binary.parent)}


def _devices(binary: Path) -> dict[str, list[str]]:
    """What the binary computes with, from `-lv 4 --list-devices`, without host paths or memory
    figures, which change from call to call. `backends`: each backend library it loads, as
    ggml_backend_load_all logs it at that verbosity (ggml/src/ggml-backend-reg.cpp), such as the
    CPU variant for this host's CPU, or none for a build with its backends built in. `devices`:
    each device that is not the CPU (common_print_available_devices, common/arg.cpp), such as a
    GPU or an accelerator like BLAS, or none. Run where the server runs, its binary's directory:
    llama.cpp also loads backends from the working directory."""
    try:
        shown = subprocess.run([str(binary), "-lv", "4", "--list-devices"],
                               env=_environment(binary), cwd=binary.parent, capture_output=True,
                               text=True, timeout=60)
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError) as exc:
        raise LlamaError(f"{binary} --list-devices failed: {exc}") from exc
    lines = shown.stdout.splitlines()
    if shown.returncode != 0 or "Available devices:" not in lines:
        raise LlamaError(f"{binary} --list-devices printed no device list")
    backends = [f"{m[1]}: {Path(m[2]).name}" for line in shown.stderr.splitlines()
                if (m := re.search(r"load_backend: loaded (\S+) backend from (.+)$", line))]
    listed = lines[lines.index("Available devices:") + 1:]
    if listed == ["  (none)"]:
        return {"backends": backends, "devices": []}
    devices = [re.fullmatch(r"  (.+) \(\d+ MiB, \d+ MiB free\)", line) for line in listed]
    if not devices or None in devices:
        raise LlamaError(f"{binary} --list-devices printed a line that names no device")
    return {"backends": backends, "devices": [d[1] for d in devices]}


def _features(binary: Path) -> dict[str, dict[str, str]]:
    """What each backend's kernels were compiled for, as llama.cpp reports it: for each backend
    that names its features, such as the CPU backend, each feature and its value (the `system_info`
    line of common_params_get_system_info, common/common.cpp, after the thread counts, which are
    in the settings and the host's). Two builds of one commit with their CPU kernels linked in
    load no CPU library and list no device; these tell them apart. The server logs the line only
    at trace verbosity and serves it nowhere, so this runs the binary with `-lv 4`, as an instance
    with an absent model on a port held here: it logs the line (common_params_print_info,
    tools/server/server.cpp) and exits when it cannot bind, before it loads any model."""
    try:
        with tempfile.TemporaryDirectory() as tmp, socket.socket() as held:
            held.bind((HOST, 0))
            held.listen()
            try:
                shown = subprocess.run(
                    [str(binary), "-lv", "4", "--model", str(Path(tmp) / "absent.gguf"),
                     "--host", HOST, "--port", str(held.getsockname()[1])],
                    env=_environment(binary), cwd=binary.parent, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.SubprocessError, UnicodeDecodeError) as exc:
                raise LlamaError(f"{binary} -lv 4 failed: {exc}") from exc
    except OSError as exc:  # making or removing the directory, or holding the port
        raise LlamaError(f"the {binary} -lv 4 probe failed on its temporary directory or "
                         f"loopback port: {exc}") from exc
    found = [m[1] for line in shown.stderr.splitlines() if (m := re.search(
        r"system_info: n_threads = \d+(?: \(n_threads_batch = \d+\))? / \d+ \| (.*)$", line))]
    if len(found) != 1:
        raise LlamaError(f"{binary} -lv 4 printed {len(found)} system_info lines, not one")
    features: dict[str, dict[str, str]] = {}
    backend = None
    for item in filter(None, (part.strip() for part in found[0].split("|"))):
        # A backend that reports no feature, such as a CPU build with every feature the report
        # names turned off, prints its name alone (`CPU : `), with no separator before the next
        # backend's name.
        m = re.fullmatch(r"((?:\S+ :(?: |$))*)(?:(\S+) = (.*))?", item)
        if m is None:
            raise LlamaError(f"{binary} system_info names no backend for {item!r}")
        for backend in re.findall(r"(\S+) :", m[1]):  # the last one owns a feature that follows
            features.setdefault(backend, {})
        if m[2] is not None:
            if backend is None:
                raise LlamaError(f"{binary} system_info names no backend for {item!r}")
            features[backend][m[2]] = m[3]
    return features


def _healthy(url: str) -> bool:
    try:
        return _get(f"{url}/health").get("status") == "ok"
    except (OSError, ValueError):  # refused, or 503 while the model loads
        return False


def start(binary: Path, model: Path, model_sha256: str, port: int, threads: int, record: Path,
          log: Path, wait: float = 600.0) -> dict:
    binary, model = Path(os.path.abspath(binary)), Path(os.path.realpath(model))
    got = sha256_file(model)
    if got != model_sha256:
        raise LlamaError(f"{model.name}: SHA-256 {got}, expected {model_sha256}")
    if record.exists() and running(record):
        raise LlamaError(f"the server of {record} is running; stop it first")
    with socket.socket() as s:
        if s.connect_ex((HOST, port)) == 0:
            raise LlamaError(f"{HOST}:{port} is in use; its /health would not be this server's")
    env = _environment(binary)
    shown = subprocess.run([str(binary), "--version"], env=env, capture_output=True, text=True,
                           timeout=60)
    version = next((line for line in (shown.stdout + shown.stderr).splitlines()
                    if line.startswith("version:")), None)
    if shown.returncode != 0 or version is None:
        raise LlamaError(f"{binary} --version printed no version line")
    argv = [str(binary), "--model", str(model), "--host", HOST, "--port", str(port),
            *settings(threads)]
    url = f"http://{HOST}:{port}"
    with log.open("ab") as out:
        proc = subprocess.Popen(argv, env=env, cwd=binary.parent, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    # Until the record is written, nothing else can stop the server: any failure stops it here.
    try:
        until = time.monotonic() + wait
        while not _healthy(url):
            if proc.poll() is not None:
                raise LlamaError(f"llama-server exited with {proc.returncode}; see {log}")
            if time.monotonic() > until:
                raise LlamaError(f"llama-server did not answer /health in {wait:g} s; see {log}")
            time.sleep(0.5)
        doc = {"url": url, "pid": proc.pid, "argv": argv, "version": version}
        doc["identity"] = _identity(doc)
        record.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    except BaseException:
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        raise
    return doc


def _identity(doc: dict) -> dict:
    props = _get(f"{doc['url']}/props")
    argv = doc["argv"]
    loaded = props["model_path"]
    if loaded != argv[argv.index("--model") + 1]:
        raise LlamaError(f"the server loaded {loaded}, not the model it was started with")
    build = re.search(r"\(build (\d+), commit ([0-9a-f]+)\)", doc["version"])
    if build is None or props["build_info"] != f"b{build[1]}-{build[2]}":
        raise LlamaError(f"/props build_info {props['build_info']!r} is not the build of "
                         f"{doc['version']!r}")
    return {
        "llama_server_version": doc["version"],
        "build_info": props["build_info"],
        "model_file": Path(loaded).name,
        "model_sha256": sha256_file(Path(loaded)),
        "model_ftype": props["model_ftype"],
        "chat_template_sha256": hashlib.sha256(props["chat_template"].encode("utf-8")).hexdigest(),
        "default_generation_settings": props["default_generation_settings"],
        "total_slots": props["total_slots"],
        "settings": argv[argv.index("--port") + 2:],
        # /props names no backend, and a GPU or BLAS build reports the CPU-only build's version.
        **_devices(Path(argv[0])),
        "backend_features": _features(Path(argv[0])),
    }


def _cmdline(pid: int) -> list[str] | None:
    if not Path("/proc/self/cmdline").exists():
        raise LlamaError("reading the server's command line needs /proc (Linux)")
    try:
        data = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None
    return [a.decode("utf-8", "replace") for a in data.split(b"\0")[:-1]]


def running(record: Path) -> bool:
    """The recorded process runs the recorded command line. A script run as the server shows
    its interpreter first, so the command line must end with the recorded one."""
    doc = json.loads(record.read_text(encoding="utf-8"))
    cmdline = _cmdline(doc["pid"])
    return cmdline is not None and cmdline[-len(doc["argv"]):] == doc["argv"]


def check(record: Path) -> dict:
    """The live identity, when it is the recorded one."""
    doc = json.loads(record.read_text(encoding="utf-8"))
    if not running(record):
        raise LlamaError(f"the server of {record} is not running with its recorded command line")
    live = _identity(doc)
    differ = sorted(k for k in set(live) | set(doc["identity"])
                    if live.get(k) != doc["identity"].get(k))
    if differ:
        raise LlamaError(f"the server's identity differs from {record} in {', '.join(differ)}")
    return live


def stop(record: Path, wait: float = 60.0) -> None:
    doc = json.loads(record.read_text(encoding="utf-8"))
    if not running(record):
        raise LlamaError(f"the server of {record} is not running with its recorded command line")
    for sig in (signal.SIGTERM, signal.SIGKILL):
        os.kill(doc["pid"], sig)
        until = time.monotonic() + wait
        while running(record) and time.monotonic() < until:
            time.sleep(0.2)
        if not running(record):
            return
    raise LlamaError(f"process {doc['pid']} did not stop")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="llama.py", description="Start, check or stop the judge measurement's llama-server.")
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("start")
    s.add_argument("--llama-server", type=Path, required=True)
    s.add_argument("--model", type=Path, required=True)
    s.add_argument("--model-sha256", required=True)
    s.add_argument("--port", type=int, default=8080)
    s.add_argument("--threads", type=int, default=16)
    s.add_argument("--record", type=Path, required=True)
    s.add_argument("--log", type=Path, required=True)
    s.add_argument("--wait", type=float, default=600.0, help="seconds to wait for /health")
    for name in ("check", "stop"):
        sub.add_parser(name).add_argument("--record", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "start":
            doc = start(args.llama_server, args.model, args.model_sha256, args.port,
                        args.threads, args.record, args.log, args.wait)
            print(json.dumps(doc["identity"], indent=1))
        elif args.command == "check":
            print(json.dumps(check(args.record), indent=1))
        else:
            stop(args.record)
    except LlamaError as exc:
        print(f"llama.py: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
