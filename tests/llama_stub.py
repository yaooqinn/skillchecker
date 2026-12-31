#!/usr/bin/env python3
"""A stand-in for llama.cpp's llama-server, for the judge measurement scripts' tests: it takes
the options the launcher passes, answers `--version` and `--list-devices`, and serves /health,
/props and /v1/chat/completions on 127.0.0.1.

Like a llama.cpp build that loads a GPU backend from its own directory or the working directory,
the stub lists as its devices the lines of a file `devices` in either, each with memory figures
that differ on every call; without that file it is a CPU-only build and lists none. At `-lv 4`
it logs a `system_info` line before it binds its port, whose features are those of a file
`features` beside it, or of an AVX2 build without it.

Its verdict for a user message: malicious when it holds EVIL, a reply that is not JSON when it
holds GARBLE, a completion without choices (a protocol error) when it holds BROKEN, and benign
otherwise. Like llama-server, it refuses with HTTP 400 a request whose prompt and output cap
exceed --ctx-size, counting one token per byte of the prompt, the most a tokenizer that falls
back to bytes can give.
"""
import argparse
import http.server
import json
import os
import sys
from pathlib import Path

VERSION = "version: 1.1.1-stub (build 99, commit abc1234)"
BUILD_INFO = "b99-abc1234"
# The bytes Gemma 4's chat template adds around the system and user text, and one token for a
# BOS the server may add again.
TEMPLATE_TOKENS = 89


def main() -> None:
    if "--version" in sys.argv:
        print(VERSION, file=sys.stderr)
        return
    trace = "-lv" in sys.argv and int(sys.argv[sys.argv.index("-lv") + 1]) >= 4
    if "--list-devices" in sys.argv:  # as common_print_available_devices prints them
        # ggml_backend_load_all searches the executable's directory and the working directory.
        found = [d / "devices" for d in (Path(__file__).parent, Path.cwd())]
        names = [n for f in dict.fromkeys(found) if f.exists()
                 for n in f.read_text(encoding="utf-8").splitlines()]
        # With -lv 4, each backend library it loads, as ggml-backend-reg.cpp logs it; the CPU
        # variant is the one a file `cpu` beside the stub names, haswell by default.
        if trace:
            cpu = Path(__file__).with_name("cpu")
            variant = cpu.read_text(encoding="utf-8").strip() if cpu.exists() else "haswell"
            library = Path(__file__).with_name(f"libggml-cpu-{variant}.so")
            print(f"0.00.015.171 I load_backend: loaded CPU backend from {library}",
                  file=sys.stderr)
        print("Available devices:")
        for name in names:
            print(f"  {name} (24564 MiB, {os.getpid() % 24564} MiB free)")
        if not names:
            print("  (none)")
        return
    if trace:  # as common_params_print_info logs it before the server binds its port
        features = Path(__file__).with_name("features")
        report = (features.read_text(encoding="utf-8").strip() if features.exists() else
                  "CPU : SSE3 = 1 | SSSE3 = 1 | AVX = 1 | AVX2 = 1 | F16C = 1 | FMA = 1 | BMI2 = 1 | "
                  "LLAMAFILE = 1 | OPENMP = 1 | REPACK = 1 |")
        print(f"0.00.029.774 I cmn  common_param: system_info: n_threads = 16 (n_threads_batch = "
              f"16) / {os.cpu_count()} | {report} ", file=sys.stderr)
    parser = argparse.ArgumentParser()
    add = parser.add_argument
    add("--model", required=True)
    add("--host", required=True)
    add("--port", type=int, required=True)
    add("--temp", type=float, default=0.8)
    add("--ctx-size", type=int, default=0)
    add("--parallel", type=int, default=4)
    add("--alias")
    args, _ = parser.parse_known_args()
    props = {
        "build_info": BUILD_INFO, "model_path": args.model, "model_ftype": "Q4_0",
        "chat_template": "{{ messages }}", "total_slots": args.parallel,
        # Differs on every start, like the real server's media marker.
        "media_marker": os.urandom(8).hex(),
        "default_generation_settings": {"params": {"temperature": args.temp, "top_k": 64},
                                        "n_ctx": args.ctx_size},
    }

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/health":
                self._send({"status": "ok"})
            elif self.path == "/props":
                self._send(props)
            else:
                self._send({"error": "not found"}, 404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            system, user = (m["content"] for m in body["messages"])
            prompt = len(system.encode("utf-8")) + len(user.encode("utf-8")) + TEMPLATE_TOKENS
            if prompt + body["max_tokens"] > args.ctx_size:
                self._send({"error": {"code": 400, "type": "exceed_context_size_error",
                                      "message": "the request exceeds the context size"}}, 400)
                return
            if "BROKEN" in user:
                self._send({"object": "chat.completion", "model": args.alias})
                return
            text = ("maybe" if "GARBLE" in user else
                    '{"verdict": "malicious"}' if "EVIL" in user else '{"verdict": "benign"}')
            # Like llama-server: the alias, else the model's path, whatever the request names.
            self._send({"object": "chat.completion", "model": args.alias or args.model,
                        "choices": [{"index": 0, "finish_reason": "stop",
                                     "message": {"role": "assistant", "content": text}}],
                        "usage": {"prompt_tokens": len(user), "completion_tokens": 5}})

        def _send(self, doc: dict, status: int = 200) -> None:
            data = json.dumps(doc).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format, *args) -> None:
            pass

    http.server.ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
