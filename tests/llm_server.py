"""Local stand-ins for model providers: an HTTP(S) server on 127.0.0.1 that records each
request and plays scripted replies, CONNECT proxies that refuse or open every tunnel, and test
certificates made with the openssl command."""
import http.server
import json
import shutil
import socket
import ssl
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import pytest

REPLIES = Path(__file__).resolve().parent / "fixtures" / "llm"

needs_openssl = pytest.mark.skipif(shutil.which("openssl") is None,
                                   reason="making test certificates needs the openssl command")


def recorded(name: str) -> dict:
    """A recorded provider reply from tests/fixtures/llm, such as 'anthropic/answer'."""
    return json.loads((REPLIES / f"{name}.json").read_text(encoding="utf-8"))


@dataclass
class Reply:
    status: int = 200
    body: bytes | dict = b""
    headers: dict = field(default_factory=lambda: {"Content-Type": "application/json"})
    reason: str | None = None
    drip: float = 0.0  # seconds between body bytes, for a slow body


@dataclass
class Request:
    method: str
    path: str
    headers: dict  # names lower-cased
    body: bytes

    def json(self):
        return json.loads(self.body)


class Server:
    """Plays `replies` in order, one per request; a request with no reply left gets a 418,
    which no client retries. With `answer`, each reply is `answer(request)` instead, for
    requests that arrive in any order."""

    def __init__(self, replies: Iterable[Reply] = (), tls: ssl.SSLContext | None = None,
                 answer: Callable[[Request], Reply] | None = None):
        self.replies = list(replies)
        self.requests: list[Request] = []
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                request = Request(self.command, self.path,
                                  {k.lower(): v for k, v in self.headers.items()},
                                  self.rfile.read(length))
                server.requests.append(request)
                if answer is not None:
                    reply = answer(request)
                else:
                    reply = server.replies.pop(0) if server.replies else Reply(418, b"unexpected")
                body = reply.body if isinstance(reply.body, bytes) else json.dumps(
                    reply.body).encode()
                self.send_response(reply.status, reply.reason)
                for name, value in reply.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    if reply.drip:
                        for i in range(len(body)):
                            self.wfile.write(body[i:i + 1])
                            self.wfile.flush()
                            time.sleep(reply.drip)
                    else:
                        self.wfile.write(body)
                except OSError:
                    pass  # the client gave up on a slow body

            do_GET = do_POST

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        if tls:
            self.httpd.socket = tls.wrap_socket(self.httpd.socket, server_side=True)
        self.scheme = "https" if tls else "http"

    @property
    def port(self) -> int:
        return self.httpd.server_address[1]

    @property
    def url(self) -> str:
        return f"{self.scheme}://127.0.0.1:{self.port}"

    def __enter__(self):
        threading.Thread(target=self.httpd.serve_forever, args=(0.01,), daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class RawServer:
    """A TCP server on 127.0.0.1 for replies http.server cannot send, such as a status line
    and headers that arrive slowly, or a body cut short. Each connection's request head (and
    a body of the Content-Length it declares) is read, then `serve(connection)` writes the
    reply."""

    def __init__(self, serve, tls: ssl.SSLContext | None = None):
        self._serve = serve
        self._tls = tls
        self.connections = 0
        self._stop = threading.Event()
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen()
        self._sock.settimeout(0.01)
        self.port = self._sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"

    def _accept(self):
        while not self._stop.is_set():
            try:
                connection, _ = self._sock.accept()
            except OSError:  # a timeout, or the socket closed on exit
                continue
            self.connections += 1
            threading.Thread(target=self._handle, args=(connection,), daemon=True).start()

    def _handle(self, connection):
        with connection:
            try:
                connection.settimeout(10)
                if self._tls:
                    connection = self._tls.wrap_socket(connection, server_side=True)
                head = b""
                while b"\r\n\r\n" not in head:
                    chunk = connection.recv(65536)
                    if not chunk:
                        return
                    head += chunk
                head, _, body = head.partition(b"\r\n\r\n")
                length = 0
                for line in head.split(b"\r\n")[1:]:
                    name, _, value = line.partition(b":")
                    if name.strip().lower() == b"content-length":
                        length = int(value)
                while len(body) < length:
                    chunk = connection.recv(65536)
                    if not chunk:  # the client closed the connection early
                        return
                    body += chunk
                self._serve(connection)
            except OSError:
                pass  # the client closed the connection

    def __enter__(self):
        threading.Thread(target=self._accept, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._sock.close()


def drip(connection, data: bytes, gap: float) -> None:
    """Send `data` one byte at a time, `gap` seconds apart."""
    for i in range(len(data)):
        connection.sendall(data[i:i + 1])
        time.sleep(gap)


class RefusingProxy:
    """An HTTP proxy that records each CONNECT request and refuses it with `status`, `headers`
    and `reason`."""

    def __init__(self, status: int = 403, headers: dict | None = None, reason: str | None = None):
        self.requests: list[Request] = []
        proxy = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_CONNECT(self):
                proxy.requests.append(Request(
                    self.command, self.path, {k.lower(): v for k, v in self.headers.items()},
                    b""))
                self.send_response(status, reason)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def __enter__(self):
        threading.Thread(target=self.httpd.serve_forever, args=(0.01,), daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class TunnelProxy:
    """An HTTP proxy that records each CONNECT request, answers it with `status` and then
    relays bytes to 127.0.0.1:`port`, whatever host the request names."""

    def __init__(self, status: int, port: int):
        self.requests: list[Request] = []
        proxy = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_CONNECT(self):
                proxy.requests.append(Request(
                    self.command, self.path, {k.lower(): v for k, v in self.headers.items()},
                    b""))
                self.send_response(status)
                self.end_headers()
                with socket.create_connection(("127.0.0.1", port)) as upstream:
                    back = threading.Thread(target=_pipe, args=(upstream, self.connection),
                                            daemon=True)
                    back.start()
                    _pipe(self.connection, upstream)
                    back.join(10)
                self.close_connection = True

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def __enter__(self):
        threading.Thread(target=self.httpd.serve_forever, args=(0.01,), daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def _pipe(source: socket.socket, target: socket.socket) -> None:
    """Copy bytes from `source` to `target` until `source` ends, then end `target`'s side."""
    try:
        while data := source.recv(65536):
            target.sendall(data)
    except OSError:
        pass
    try:
        target.shutdown(socket.SHUT_WR)
    except OSError:
        pass


_CA = """[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = skillchecker test CA
[ext]
basicConstraints = critical,CA:TRUE
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid:always
"""
_LEAF = """[req]
distinguished_name = dn
prompt = no
[dn]
CN = localhost
[ext]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = DNS:localhost, DNS:api.example.test
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
"""


@dataclass(frozen=True)
class Certs:
    ca: Path  # the CA certificate a client must trust
    # Serves a certificate for DNS names localhost and api.example.test (reached through a
    # TunnelProxy) only, signed by `ca`.
    server: ssl.SSLContext


def make_certs(directory: Path) -> Certs:
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=directory, check=True, capture_output=True)

    (directory / "ca.cnf").write_text(_CA)
    (directory / "leaf.cnf").write_text(_LEAF)
    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-config", "ca.cnf",
            "-keyout", "ca.key", "-out", "ca.pem")
    openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-config", "leaf.cnf",
            "-keyout", "leaf.key", "-out", "leaf.csr")
    openssl("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
            "-set_serial", "2", "-days", "2", "-extfile", "leaf.cnf", "-extensions", "ext",
            "-out", "leaf.pem")
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(directory / "leaf.pem", directory / "leaf.key")
    return Certs(directory / "ca.pem", server)
