"""HTTP for model calls, on the standard library only.

Rules: a base URL is https, or http to a loopback address, with no user name, password,
query or fragment. The host is lower-cased once, and that one form is checked, sent and
named. TLS checks the certificate and the host name. A redirect fails the call, because
urllib would copy the Authorization header to the new host. A remote endpoint uses
the https proxy from the environment, which must be an http:// URL with no user name or
password, unless NO_PROXY exempts the host; a loopback endpoint uses none. Any 2xx opens the
tunnel. Only connection errors, timeouts and HTTP 408, 429, 500, 502, 503, 504 and 529, from
the endpoint or from a proxy refusing the tunnel, are retried, after the reply's Retry-After if
it has one. A TLS error never is, nor another status, nor a reply whose status line, headers or
framing break HTTP or http.client's size limits: a Content-Length that is not one whole number,
a Transfer-Encoding other than one 'chunked', both together, a chunk-size line that is not
hexadecimal, chunk data not followed by CRLF, or a trailer section after the last chunk whose
lines are not HTTP fields ending in CRLF. Each attempt is counted and logged, then sent. An
error body is not read, but for HTTP 422 and 403, whose body can tell a refusal of the
request's content from an error (see FLAGGED_BY_STATUS); neither reply is retried either way.

Deadlines: each socket operation has a timeout, and each attempt a wall-clock deadline;
each is at most a day. Every connect, write, TLS handshake and read of the attempt waits at
most until the deadline, so a slow connect, upload, proxy tunnel, handshake, status line,
header or body ends there, and the attempt counts as a timeout. A wait given the time left
before the deadline that times out is the deadline, whatever the clock reads then: Windows
ends a wait up to one clock tick early. The name lookup is bounded by the system resolver.

Keys come only from environment variables, are at least 16 visible ASCII characters, and are
all loaded before the first client is set up; each is kept in a Secret, which never prints, and
added to a request only as it is built. An error message names what went wrong with safe
metadata only: the endpoint's host, an HTTP status, an exception type or errno name. It never
holds text the server or the system chose (an error body, a reason phrase, a header, an
exception's text): a key a server echoes there can come back escaped or cut, in a form no
scrubber recognises. Errors are raised outside except blocks, so none chains to an exception
that holds such text. An error names the endpoint's host, never its URL, whose path can be
private. Replies and Attempt records are returned as received: whoever writes them to a file
or to the output scrubs them there; their repr shows lengths, not the text.
"""
import datetime
import errno
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urlsplit

RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504, 529})
MAX_REPLY_BYTES = 4 * 1024 * 1024
# A provider that refuses a request for its content can answer with an error status. Such a
# reply is a refusal of that call, not an error, when its body is JSON whose "error" object
# marks it, by status: for HTTP 422, the code "cyber_policy", which OpenAI documents for
# "Safety systems blocked the request"; for HTTP 403, the code "forbidden" and a message that
# opens with the words below, colon included, as the GitHub Copilot API answers a text the
# model's provider refused, the provider's reason after the colon. That code names no cause, so
# the message decides. Only the body of such a status is read, up to MAX_FLAGGED_BYTES.
FLAGGED_BY_STATUS = {422: ("cyber_policy", None),
                     403: ("forbidden", "The model provider refused this request:")}
MAX_FLAGGED_BYTES = 64 * 1024
ERROR_TEXT_CHARS = 300
_CHUNK = 64 * 1024


class LLMError(Exception):
    """A model call that could not be made or did not give a usable reply."""


class SetupError(LLMError):
    """A bad endpoint URL, proxy or key, found before a request is sent."""


class ProtocolError(LLMError):
    """A reply that is not the provider's JSON envelope, or a status outside the outcome
    table. Never retried."""


class TransportError(LLMError):
    """A call that failed in transport: an HTTP error status, a TLS or connection error, or a
    timeout, after any retries."""


class BadRequest(TransportError):
    """HTTP 400 from the endpoint itself, not from a proxy: the provider rejected this request.
    Its body is not read. A command may record it as the call's outcome (Kind.REJECTED)."""


class RequestCeiling(LLMError):
    """The request ceiling is reached: no more attempts are sent."""


class Flagged:
    """What Transport.post returns for a reply that refuses the request's content with an error
    status (see FLAGGED_BY_STATUS). It holds nothing the server sent."""

    def __repr__(self) -> str:
        return "FLAGGED"


FLAGGED = Flagged()


@dataclass(frozen=True)
class BaseURL:
    """An endpoint URL rebuilt from its parts with the host lower-cased: the request, the
    proxy's CONNECT and the check for a key in the host all use that one form."""
    url: str = field(repr=False)  # without a trailing '/'; its path can be private
    host: str
    loopback: bool
    authority: str = field(repr=False)  # host[:port], as sent

    @classmethod
    def parse(cls, text: str) -> "BaseURL":
        """An error never quotes the URL: it may hold a password."""
        if not _visible_ascii(text):
            raise SetupError("an endpoint URL is visible ASCII, with no space")
        # A '?' or '#' with nothing after it leaves no query or fragment to see.
        if "?" in text or "#" in text:
            raise SetupError("an endpoint URL takes no query or fragment")
        parts = _split(text)
        if parts is None:
            raise SetupError("an endpoint URL has a bad host or port")
        if "@" in parts.netloc:
            raise SetupError("a user name or password is not allowed in an endpoint URL")
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise SetupError("an endpoint URL is https://HOST/... or http:// to a loopback "
                             "address")
        if not _shown_host(parts.hostname):
            raise SetupError("an endpoint host is a DNS name of a-z, 0-9, '-' and '_', or an "
                             "IP address")
        loopback = _is_loopback(parts.hostname)
        if parts.scheme == "http" and not loopback:
            raise SetupError("an endpoint URL is http:// only for localhost, 127.0.0.0/8 and "
                             "::1; use https://")
        # urlsplit lower-cases the scheme and hostname, but not the netloc, which holds no
        # user name or password here.
        authority = parts.netloc.lower()
        return cls(f"{parts.scheme}://{authority}{parts.path}".rstrip("/"), parts.hostname,
                   loopback, authority)


def _visible_ascii(text: str) -> bool:
    return bool(text) and all("!" <= c <= "~" for c in text)


def _split(url: str):
    """urlsplit, with the port and a bracketed host checked (Python before 3.11.4 does not
    check the host); None for a URL it cannot read. The ValueError is not kept: its message
    can quote the URL."""
    try:
        parts = urlsplit(url)
        parts.port
        if "[" in parts.netloc:
            ipaddress.IPv6Address(parts.hostname or "")
        return parts
    except ValueError:
        return None


# urlsplit lower-cases the host. Errors and reprs name it, so it holds nothing to escape.
_HOST = re.compile(r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)*\.?", re.ASCII)


def _shown_host(host: str) -> bool:
    if _HOST.fullmatch(host):
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return "%" not in host  # an IPv6 zone can be any text


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if address.version == 4:
        return address in ipaddress.ip_network("127.0.0.0/8")
    return address == ipaddress.IPv6Address("::1")


class Secret:
    """A key. It never prints: str, repr and format all give '***'."""
    __slots__ = ("_value",)

    def __init__(self, value: str):
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret('***')"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("a Secret cannot be pickled")


# A variable name a user chose is never shown: a key typed in by mistake can have this shape.
_VARIABLE = re.compile(r"[A-Z_][A-Z0-9_]{0,63}", re.ASCII)


def check_variable_name(variable: str) -> None:
    if not _VARIABLE.fullmatch(variable):
        raise SetupError("an environment variable name is A-Z, 0-9 and '_', not starting with "
                         "a digit")


def header_variable(variable: str, shown: str, key: bool = False) -> str:
    """The value of an environment variable that goes into an HTTP header. The error calls the
    variable `shown`, so a name the user chose need not appear; it never quotes the value,
    which may be a key, and the frame that raises it does not hold it. A `key` also meets the
    rules for keys."""
    check_variable_name(variable)
    error = _header_variable_error(variable, shown, key)
    if error is not None:
        raise SetupError(error)
    return os.environ[variable]


def _header_variable_error(variable: str, shown: str, key: bool) -> str | None:
    value = os.environ.get(variable)
    if value is None:
        return f"{shown} is not set"
    if not value:
        return f"{shown} is empty"
    # Visible ASCII only: http.client quotes a bad header value in its error.
    if not _visible_ascii(value):
        return f"{shown} holds a character that an HTTP header cannot carry"
    if key and len(value) < MIN_KEY_CHARS:
        return f"{shown} holds fewer than {MIN_KEY_CHARS} characters"
    if key and not any(c.isalpha() for c in value):  # visible ASCII, so an ASCII letter
        return f"{shown} holds no ASCII letter"
    return None


# Keys are high-entropy secrets: one this long is in no ordinary host name, label or model,
# and one with a letter is in no number.
MIN_KEY_CHARS = 16


class Keyring:
    """Loads keys from environment variables and scrubs every loaded key from text. Every key
    a run uses is loaded before the first client is set up; that client freezes the keyring,
    and a load after it is an error. So the keys a client checks its values against at setup
    are every key the run holds."""

    def __init__(self):
        self._keys: dict[str, Secret] = {}
        self._values: tuple[str, ...] = ()
        self._frozen = False
        self._lock = threading.Lock()

    def load(self, variable: str) -> Secret:
        with self._lock:
            if self._frozen:
                raise SetupError("keys are loaded before the first client is set up")
            if variable not in self._keys:
                value = header_variable(variable, "the key variable", key=True)
                self._keys[variable] = Secret(value)
                if value not in self._values:
                    self._values += (value,)
            return self._keys[variable]

    def back_client(self, variable: str | None) -> Secret | None:
        """Freezes the keyring, as a client is set up, and returns the key loaded from
        `variable`; None for an endpoint that takes no key."""
        with self._lock:
            self._frozen = True
        if variable is None:
            return None
        if variable not in self._keys:
            raise SetupError("an endpoint's key variable was not loaded before the first client "
                             "was set up")
        return self._keys[variable]

    def holds_key(self, *texts: str) -> bool:
        """Whether one of `texts` holds a loaded key, in any case. A caller raises its error
        itself: an exception raised here would keep the texts in this frame's locals."""
        return any(value.lower() in text.lower() for value in self._values for text in texts)

    def scrub(self, text: str) -> str:
        """`text` with every loaded key replaced by '***'. Two keys can overlap in a text, one
        starting inside the other, so the spans of all occurrences are merged first: replacing
        one key at a time would leave part of the other in view."""
        spans = []
        for value in self._values:
            start = text.find(value)
            while start != -1:
                spans.append((start, start + len(value)))
                start = text.find(value, start + 1)
        merged: list[list[int]] = []
        for start, stop in sorted(spans):
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], stop)
            else:
                merged.append([start, stop])
        pieces, done = [], 0
        for start, stop in merged:
            pieces += [text[done:start], "***"]
            done = stop
        return "".join(pieces) + text[done:]

    def clean(self, value: object) -> str:
        """An error message, scrubbed, then cut to 300 characters. Messages hold no server
        text; this is a second defence."""
        return self.scrub(str(value))[:ERROR_TEXT_CHARS]

    def __repr__(self) -> str:
        return f"Keyring({len(self._values)} keys)"


@dataclass(frozen=True)
class Attempt:
    """One HTTP request about to be sent. It holds no key and no body."""
    endpoint: str
    host: str
    model: str
    number: int  # 1 for the first attempt of a call, 2 for its first retry, ...

    def __repr__(self) -> str:
        # The labels come from the command line, and a mistyped one can be a key.
        return (f"Attempt(number={self.number}, host={self.host!r}, endpoint=<{len(self.endpoint)}"
                f" chars>, model=<{len(self.model)} chars>)")


class Attempts:
    """Counts the HTTP requests sent, retries included, and calls `log` before each send.
    With a `limit`, the attempt past it raises RequestCeiling and is not sent. If `log`
    raises, the request is not sent and not counted."""

    def __init__(self, limit: int | None = None, log: Callable[[Attempt], None] | None = None):
        if limit is not None and limit < 0:
            raise SetupError("the request ceiling must not be negative")
        self.limit = limit
        self._log = log
        self._sent = 0
        self._lock = threading.Lock()

    @property
    def sent(self) -> int:
        return self._sent

    def claim(self, attempt: Attempt) -> None:
        with self._lock:
            if self.limit is not None and self._sent >= self.limit:
                raise RequestCeiling(f"request ceiling of {self.limit} reached")
            if self._log is not None:
                self._log(attempt)
            self._sent += 1


# The longest wait: socket timeouts and sleep overflow well past it (1e10 seconds on Linux).
MAX_WAIT_SECONDS = 86400.0


@dataclass(frozen=True)
class Policy:
    timeout: float = 300.0  # seconds, for each socket operation
    call_deadline: float = 600.0  # seconds of wall clock for each attempt
    retries: int = 3
    max_wait: float = 120.0  # the longest Retry-After that is honoured

    def __post_init__(self):
        # Written so that NaN, which compares false with everything, fails it.
        if not (0 < self.timeout <= MAX_WAIT_SECONDS and 0 < self.call_deadline <= MAX_WAIT_SECONDS
                and 0 <= self.max_wait <= MAX_WAIT_SECONDS):
            raise SetupError(f"timeouts and deadlines must be more than 0, and the longest wait at "
                             f"least 0; each at most {MAX_WAIT_SECONDS:g} seconds")
        if self.retries < 0:
            raise SetupError("retries must not be negative")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Declines every redirect before urllib reads its Location: urllib's http_error_302
    parses the Location before it asks redirect_request, and a bad host there raises a
    ValueError that quotes it. The default error handler then raises the HTTPError.
    build_opener drops its default redirect handler only for a subclass of it."""

    def http_error_302(self, req, fp, code, msg, headers):
        return None

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


class _Retry(Exception):
    def __init__(self, message: str, retry_after: float | None = None,
                 status: int | None = None, timed_out_to_deadline: bool = False):
        super().__init__(message)
        self.retry_after = retry_after
        self.status = status  # the HTTP status that asked for the retry, if one did
        self.timed_out_to_deadline = timed_out_to_deadline  # see Transport._attempt


# The attempt running in this thread: `end`, its monotonic deadline; `timeout`, the timeout of
# each socket operation; and `to_deadline`, whether the last socket operation was given the
# time left before the deadline. A thread-local reaches the TLS socket, which ssl builds from
# the TCP socket.
_current = threading.local()


def _socket_timeout() -> float | None:
    """The timeout for the next socket operation: the per-operation timeout, or the time left
    before the attempt's deadline if that is shorter. TimeoutError once it has passed."""
    end = getattr(_current, "end", None)
    if end is None:
        return None
    left = end - time.monotonic()
    _current.to_deadline = left <= _current.timeout
    if left <= 0:
        raise TimeoutError("call deadline passed")
    return min(_current.timeout, left)


class _Bounded:
    """Each read and write waits at most until the attempt's deadline, so a status line,
    header or body that arrives a byte at a time, or an upload the server does not read, still
    ends there. http.client reads only via recv_into and writes via sendall; SSLSocket's
    sendall calls send."""

    def _bound(self) -> None:
        timeout = _socket_timeout()
        if timeout is not None:
            self.settimeout(timeout)

    def recv_into(self, *args, **kwargs):
        self._bound()
        return super().recv_into(*args, **kwargs)

    def send(self, *args, **kwargs):
        self._bound()
        return super().send(*args, **kwargs)

    def sendall(self, *args, **kwargs):
        self._bound()
        return super().sendall(*args, **kwargs)


class _Socket(_Bounded, socket.socket):
    pass


class _SSLSocket(_Bounded, ssl.SSLSocket):
    def do_handshake(self, *args, **kwargs):
        # The socket's timeout bounds the whole handshake, not each read of it.
        self._bound()
        return super().do_handshake(*args, **kwargs)


def _connect(address, timeout, source_address=None) -> socket.socket:
    """socket.create_connection, with a _Socket whose connect also ends at the deadline."""
    host, port = address
    error = OSError(f"no address found for {host}")
    for family, kind, proto, _, sockaddr in socket.getaddrinfo(host, port, 0,
                                                              socket.SOCK_STREAM):
        sock = _Socket(family, kind, proto)
        try:
            left = _socket_timeout()
            sock.settimeout(timeout if left is None else left)
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            error = exc
            sock.close()
            # A wait to the deadline that times out is the deadline, even if it ended early:
            # the next address would get only what the early end left over.
            if isinstance(exc, TimeoutError) and getattr(_current, "to_deadline", False):
                break
    raise error


_MAX_LINE = 65536  # http.client's limit on a line


_MAX_TRAILERS = 100  # as http.client bounds headers, and its newer releases trailers


class _BadChunk(http.client.HTTPException):
    """A complete chunk-size line that is not hexadecimal, chunk data not followed by CRLF, or
    a trailer section that breaks HTTP. Holds no text of the reply."""


# A chunk size, then any chunk extension, and CRLF (RFC 9112, section 7.1).
_CHUNK_SIZE = re.compile(rb"[0-9A-Fa-f]+[ \t]*(?:;[^\r\n]*)?\r\n")
# A field line: a token, ':', and a value of visible characters, obs-text, spaces and tabs
# (RFC 9110, section 5), then CRLF.
_FIELD_LINE = re.compile(rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]+:[\t\x20-\x7e\x80-\xff]*\r\n")


class _Response(http.client.HTTPResponse):
    """http.client reads a broken chunk and a connection closed inside one alike, as
    IncompleteRead: its int(line, 16) takes '-5', '0x5' and '1_0', and it drops the two bytes
    after chunk data unread. After the last chunk it reads the trailer section to the close
    or to a bare LF, so a reply cut short there succeeds. A broken chunk is answered the same
    way if sent again; a connection closed early may not be."""

    def _line(self, what: str) -> bytes:
        """A complete line ending in CRLF; IncompleteRead if the connection closes in it."""
        line = self.fp.readline(_MAX_LINE + 1)
        if len(line) > _MAX_LINE:
            raise http.client.LineTooLong(what)
        if not line.endswith(b"\n"):
            raise http.client.IncompleteRead(b"")
        if not line.endswith(b"\r\n"):
            raise _BadChunk(f"a {what} line does not end in CRLF")
        return line

    def _read_next_chunk_size(self):
        line = self._line("chunk-size")
        if not _CHUNK_SIZE.fullmatch(line):
            raise _BadChunk("the chunk-size line is not hexadecimal")
        return int(line.split(b";")[0], 16)

    def _read_and_discard_trailer(self):
        """Trailer field lines, then an empty line, each ending in CRLF (RFC 9112, section
        7.1). A complete line that is not a field fails at once: a close after it would
        otherwise read as a reply cut short, and be sent again."""
        for _ in range(_MAX_TRAILERS + 1):
            line = self._line("trailer")
            if line == b"\r\n":
                return
            if not _FIELD_LINE.fullmatch(line):
                raise _BadChunk("a trailer line is not an HTTP field")
        raise _BadChunk(f"more than {_MAX_TRAILERS} trailer lines")

    def _get_chunk_left(self):
        if self.chunk_left == 0:  # a chunk's data is read: its CRLF comes next
            if self._safe_read(2) != b"\r\n":  # IncompleteRead if the connection closes
                raise _BadChunk("chunk data is not followed by CRLF")
            self.chunk_left = None  # so http.client reads the next chunk-size line
        return super()._get_chunk_left()


class _HTTPConnection(http.client.HTTPConnection):
    response_class = _Response

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # http.client opens every socket, the proxy's included, through this attribute.
        self._create_connection = _connect


class _TunnelRefused(OSError):
    """A proxy's refusal of CONNECT, with its status and Retry-After. urllib wraps it, as any
    OSError, in a URLError."""

    def __init__(self, status: int, retry_after: str | None):
        super().__init__(f"the proxy refused the tunnel with HTTP {status}")
        self.status = status
        self.retry_after = retry_after


class _HTTPSConnection(http.client.HTTPSConnection):
    response_class = _Response

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect

    def _tunnel(self):
        """CONNECT through the proxy. http.client's own reads no header of a refusal before
        Python 3.12, so the proxy's Retry-After would be lost."""
        host = f"[{self._tunnel_host}]" if ":" in self._tunnel_host else self._tunnel_host
        target = f"{host}:{self._tunnel_port}"
        lines = [f"CONNECT {target} HTTP/1.1", f"Host: {target}"] + [
            f"{name}: {value}" for name, value in self._tunnel_headers.items()
            if name.lower() != "host"]
        self.send(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        response = self.response_class(self.sock, method="CONNECT")
        try:
            response.begin()
        finally:
            response.close()  # its file only: TLS runs over the socket next
        if not 200 <= response.status < 300:  # RFC 9110, section 9.3.6: any 2xx opens it
            self.close()
            raise _TunnelRefused(response.status, response.headers.get("Retry-After"))


class _Request(urllib.request.Request):
    """A POST that adds the key only as it is built."""

    def __init__(self, url: str, data: bytes, headers: dict, key: Secret | None):
        super().__init__(url, data, headers, method="POST")
        if key is not None:
            self.add_header("Authorization", "Bearer " + key.reveal())


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_HTTPConnection, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_HTTPSConnection, req, context=self._context)


def _proxy_handler(base: BaseURL) -> urllib.request.ProxyHandler:
    """No proxy for a loopback endpoint, or for a host NO_PROXY exempts, whatever the proxy
    setting holds; otherwise urllib's handler, once the https proxy is known to be an
    http:// URL with a host. The error never quotes the proxy URL: it can hold a password."""
    if base.loopback or urllib.request.proxy_bypass(base.authority):
        return urllib.request.ProxyHandler({})
    if not _usable_proxy(urllib.request.getproxies().get("https")):
        raise SetupError("the https proxy setting must be an http://HOST[:PORT] URL")
    return urllib.request.ProxyHandler()


def _usable_proxy(proxy: str | None) -> bool:
    if not proxy:
        return True
    # urllib reads a '?' or '#' into the port, and http.client then quotes it.
    if not _visible_ascii(proxy) or "?" in proxy or "#" in proxy:
        return False
    parts = _split(proxy)
    # A user name or password would go to the proxy in plain text, before the TLS tunnel.
    return (parts is not None and parts.scheme == "http" and bool(parts.hostname)
            and "@" not in parts.netloc and parts.path in ("", "/"))


def _framed(response: http.client.HTTPResponse) -> bool:
    """Whether http.client reads the body by the framing its head declares. It reads a body
    whose Content-Length int() does not take (such as one past int()'s digit limit) as
    ending at the close; and it looks only at the first Transfer-Encoding field, decoding
    it only if it is exactly 'chunked', and reads any other body as ending at the close."""
    lengths = [value.strip(" \t") for value in response.headers.get_all("Content-Length", [])]
    codings = response.headers.get_all("Transfer-Encoding", [])
    if codings:
        return not lengths and len(codings) == 1 and response.chunked
    if not lengths:
        return True  # the body ends at the close, as HTTP/1.1 allows
    value = lengths[0]
    return (len(set(lengths)) == 1 and value.isascii() and value.isdigit()
            and response.length is not None and response.length == int(value))


def _not_json(constant: str):
    """json.loads takes NaN, Infinity and -Infinity, which JSON does not have."""
    raise ValueError("not a JSON value")


def _unique_names(pairs: list) -> dict:
    if len({name for name, _ in pairs}) != len(pairs):
        raise ValueError("a name repeats")
    return dict(pairs)


# OpenSSL's reason codes, such as CERTIFICATE_VERIFY_FAILED.
_TLS_REASON = re.compile(r"[A-Z0-9_]{1,64}", re.ASCII)


def _tls_failure(exc: ssl.SSLError) -> str:
    """A TLS error by OpenSSL's reason code and verify code, never its text."""
    reason = exc.reason if isinstance(exc.reason, str) and _TLS_REASON.fullmatch(
        exc.reason) else type(exc).__name__
    code = getattr(exc, "verify_code", None)
    return f"TLS error {reason}" + (f" (verify code {code})" if isinstance(code, int) else "")


# The connection ended before the reply did: sent again, the request may be answered.
_CUT_SHORT = (http.client.RemoteDisconnected, http.client.IncompleteRead)


def _failure(exc: object) -> str:
    """An exception by its type and errno name, such as ConnectionRefusedError (ECONNREFUSED),
    never its text: http.client quotes the status line or header it could not read."""
    code = errno.errorcode.get(getattr(exc, "errno", None))
    return type(exc).__name__ + (f" ({code})" if code else "")


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTH = "(" + "|".join(_MONTHS) + ")"
_TIME = r"(\d\d):(\d\d):(\d\d)"
# The three forms of an HTTP date (RFC 9110, section 5.6.7), each in GMT.
_IMF_DATE = re.compile(rf"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), (\d\d) {_MONTH} (\d{{4}}) {_TIME} GMT",
                       re.ASCII)
_RFC850_DATE = re.compile(r"(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day, "
                          rf"(\d\d)-{_MONTH}-(\d\d) {_TIME} GMT", re.ASCII)
_ASCTIME_DATE = re.compile(rf"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) {_MONTH} ([ \d]\d) {_TIME} "
                           r"(\d{4})", re.ASCII)


def _http_date(value: str) -> datetime.datetime | None:
    """An HTTP date in one of its three forms, as UTC; None for anything else."""
    two_digit_year = False
    if match := _IMF_DATE.fullmatch(value):
        day, month, year, *clock = match.groups()
    elif match := _RFC850_DATE.fullmatch(value):
        day, month, year, *clock = match.groups()
        year, two_digit_year = 2000 + int(year), True
    elif match := _ASCTIME_DATE.fullmatch(value):
        month, day, *clock, year = match.groups()
    else:
        return None
    try:
        when = datetime.datetime(int(year), _MONTHS.index(month) + 1, int(day),
                                 *map(int, clock), tzinfo=datetime.timezone.utc)
    except ValueError:  # such as 31 Feb, or hour 25
        return None
    # RFC 9110: a two-digit year whose timestamp is more than 50 years ahead is in the past
    # century. The whole timestamp counts, not only the year; compared as fields, since 50
    # years on from 29 Feb may have no such day.
    now = datetime.datetime.now(datetime.timezone.utc)
    if two_digit_year and (when.year - 50, *when.timetuple()[1:6]) > now.timetuple()[:6]:
        when = when.replace(year=when.year - 100)  # 19yy and 20yy agree on leap years here
    return when


def _retry_after(value: str | None) -> float | None:
    """Seconds to wait from a Retry-After header, in ASCII digits or as an HTTP date."""
    if value is None:
        return None
    value = value.strip(" \t")  # HTTP's optional whitespace; str.strip takes Unicode spaces too
    if value.isascii() and value.isdigit():  # isdigit alone takes '\u00b2', which float rejects
        return float(value)
    when = _http_date(value)
    return None if when is None else max(0.0, when.timestamp() - time.time())


class Transport:
    """POSTs JSON to one base URL and returns the parsed JSON of a 200 reply."""

    def __init__(self, base: BaseURL, attempts: Attempts, policy: Policy = Policy(),
                 sleep: Callable[[float], None] = time.sleep):
        self.base = base
        self._attempts = attempts
        self.policy = policy
        self._sleep = sleep
        context = ssl.create_default_context()
        context.sslsocket_class = _SSLSocket
        # Calls go through opener.open, never urlopen(context=...), which builds an opener
        # that follows redirects.
        self._opener = urllib.request.build_opener(
            _proxy_handler(base), _HTTPHandler(), _HTTPSHandler(context=context), _NoRedirect())

    def __repr__(self) -> str:
        return f"Transport({self.base.host!r})"

    def post(self, path: str, headers: dict[str, str], body: dict, endpoint: str, model: str,
             key: Secret | None = None) -> object:
        """Send `body` to base URL + `path` with `key` as the bearer token, retrying what may
        be retried. The parsed JSON of a 200 reply, or FLAGGED."""
        url = self.base.url + path
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {**headers, "Content-Type": "application/json"}
        policy, where = self.policy, self._where
        backoff = 1.0
        for number in range(1, policy.retries + 2):
            self._attempts.claim(Attempt(endpoint, self.base.host, model, number))
            try:
                return self._attempt(url, data, headers, key)
            except _Retry as exc:
                retry = exc
            # Raised outside the except block, so the error chains to nothing.
            wait = retry.retry_after
            if wait is not None and wait > policy.max_wait:
                raise TransportError(f"{where}: {retry}; Retry-After asks for {wait:.0f} "
                                     f"seconds, more than {policy.max_wait:g}")
            if number <= policy.retries:
                self._sleep(min(backoff if wait is None else wait, policy.max_wait))
                # Doubled up to the cap, never past it: 2.0 ** 1024 does not fit in a float.
                backoff = min(backoff * 2, policy.max_wait)
        raise TransportError(f"{where}: {retry}; gave up after {number} attempts")

    @property
    def _where(self) -> str:
        return f"POST to {self.base.host}"

    def _attempt(self, url: str, data: bytes, headers: dict, key: Secret | None) -> object:
        _current.end = end = time.monotonic() + self.policy.call_deadline
        _current.timeout = self.policy.timeout
        _current.to_deadline = False
        try:
            result = self._exchange(_Request(url, data, headers, key))
        finally:
            _current.end = None
        # A connection error after the deadline is the deadline cutting a connect, write or
        # read short; so is a timeout of a socket wait given the time left before it, whatever
        # the clock reads now: Windows ends a wait by its clock tick, up to one tick (15.6 ms
        # by default) before the time given, and CPython raises TimeoutError without reading
        # the clock. An HTTP status already received decides on its own.
        if isinstance(result, _Retry) and result.status is None and (
                result.timed_out_to_deadline or time.monotonic() >= end):
            result = _Retry(f"call deadline of {self.policy.call_deadline:g} seconds passed")
        if isinstance(result, Exception):
            raise result
        return result

    def _exchange(self, request: _Request) -> object:
        """The parsed JSON of the reply, FLAGGED, or the error to raise. Errors are returned,
        not raised, so none chains to the exception it was made from."""
        where = self._where
        try:
            response = self._opener.open(request, timeout=self.policy.timeout)
        except urllib.error.HTTPError as exc:
            return self._status_error(exc)
        except urllib.error.URLError as exc:
            reason = exc.reason if isinstance(exc.reason, BaseException) else exc
            if isinstance(reason, _TunnelRefused):
                return self._by_status(reason.status, reason.retry_after, str(reason))
            return self._broken(reason)
        except (OSError, http.client.HTTPException) as exc:  # raised reading the reply head
            return self._broken(exc)
        with response:
            if response.status != 200:
                return ProtocolError(f"{where}: HTTP {response.status} is not a reply")
            kind = response.headers.get_content_type()
            if kind != "application/json":
                # A text/event-stream (SSE) reply is never read: it may not end.
                return ProtocolError(f"{where}: reply Content-Type is not application/json")
            if not _framed(response):
                return ProtocolError(f"{where}: reply framing headers break HTTP: a "
                                     "Content-Length that is not one whole number, a "
                                     "Transfer-Encoding other than one 'chunked', or both")
            body = self._read(response, MAX_REPLY_BYTES)
        if isinstance(body, Exception):
            return body
        if len(body) > MAX_REPLY_BYTES:
            return ProtocolError(f"{where}: reply body is over 4 MiB")
        try:
            # Decoded first: json.loads would take UTF-16 or UTF-32 bytes too.
            return json.loads(body.decode("utf-8"), parse_constant=_not_json)
        except (ValueError, RecursionError):  # also UnicodeDecodeError and deep nesting
            return ProtocolError(f"{where}: reply body is not UTF-8 JSON")

    def _read(self, response, limit: int) -> bytes | Exception:
        """Up to `limit` + 1 bytes, so a caller can tell an over-long body, or the error."""
        chunks, size = [], 0
        try:
            while size <= limit:
                chunk = response.read1(min(_CHUNK, limit + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
        except (OSError, http.client.HTTPException) as exc:
            return self._broken(exc)
        if size <= limit and response.length:  # read1 gives b'' at an early close
            return _Retry("connection error: the connection closed before the whole body "
                          "arrived")
        return b"".join(chunks)

    def _status_error(self, exc: urllib.error.HTTPError) -> Exception | Flagged:
        """The status decides what happens. The reason phrase is never quoted, and the body is
        never read but for a status in FLAGGED_BY_STATUS, to tell a refusal: the server chooses
        both."""
        mark = FLAGGED_BY_STATUS.get(exc.code)
        flagged = mark is not None and self._flagged(exc.fp, *mark)
        exc.close()
        if flagged:
            return FLAGGED
        status, where = exc.code, self._where
        if 300 <= status < 400:
            return TransportError(f"{where}: HTTP {status} redirect refused")
        if status == 400:
            return BadRequest(f"{where}: HTTP 400")
        return self._by_status(status, exc.headers.get("Retry-After"), f"HTTP {status}")

    def _flagged(self, response, code: str, opening: str | None) -> bool:
        """Whether an error reply's body is JSON whose "error" object has the code `code` and,
        unless `opening` is None, a message that starts with `opening`. A body that is larger
        than MAX_FLAGGED_BYTES, broken, cut short or not read before the call deadline is not:
        the status then decides, as for any other."""
        # A declared length over the cap rules a match out before a slow body is waited for.
        if not _framed(response) or (response.length or 0) > MAX_FLAGGED_BYTES:
            return False
        body = self._read(response, MAX_FLAGGED_BYTES)
        if not isinstance(body, bytes) or len(body) > MAX_FLAGGED_BYTES:
            return False
        try:
            # A name given twice is ambiguous, so no match; integers stay text, so a long one
            # elsewhere in the body does not trip int()'s digit limit.
            reply = json.loads(body.decode("utf-8"), parse_constant=_not_json,
                               parse_int=str, object_pairs_hook=_unique_names)
        except (ValueError, RecursionError):
            return False
        error = reply.get("error") if isinstance(reply, dict) else None
        if not isinstance(error, dict) or error.get("code") != code:
            return False
        message = error.get("message")
        return opening is None or isinstance(message, str) and message.startswith(opening)

    def _by_status(self, status: int, retry_after: str | None, message: str) -> Exception:
        """The status decides, from the endpoint or from a proxy refusing CONNECT: one that is
        retried waits for its Retry-After; any other, such as 403 or 407, fails the call."""
        if status in RETRY_STATUSES:
            return _Retry(message, _retry_after(retry_after), status)
        return TransportError(f"{self._where}: {message}")

    def _broken(self, exc: BaseException) -> Exception:
        """The error for an exception raised while sending or reading."""
        if isinstance(exc, ssl.SSLError):
            return TransportError(f"{self._where}: {_tls_failure(exc)}")
        if isinstance(exc, http.client.HTTPException) and not isinstance(exc, _CUT_SHORT):
            # A status line, header or chunk that breaks HTTP or http.client's size limits,
            # after the whole request went out: sending it again would be answered, and
            # billed, the same way.
            return ProtocolError(f"{self._where}: the reply breaks HTTP or a size limit "
                                 f"({type(exc).__name__})")
        return _Retry(f"connection error: {_failure(exc)}", timed_out_to_deadline=isinstance(
            exc, TimeoutError) and getattr(_current, "to_deadline", False))
