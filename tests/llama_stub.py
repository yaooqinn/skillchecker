#!/usr/bin/env python3
"""A stand-in for llama.cpp's llama-server, for the judge measurement scripts' tests: it takes
the options the launcher passes, answers `--version`, and serves /health, /props and
/v1/chat/completions on 127.0.0.1.

Its verdict for a user message: malicious when it holds EVIL, a reply that is not JSON when it
holds GARBLE, and benign otherwise.
"""
import argparse
import http.server
import json
import os
import sys

VERSION = "version: 1.1.1-stub (build 99, commit abc1234)"
BUILD_INFO = "b99-abc1234"


def main() -> None:
    if "--version" in sys.argv:
        print(VERSION, file=sys.stderr)
        return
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
            user = body["messages"][1]["content"]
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
