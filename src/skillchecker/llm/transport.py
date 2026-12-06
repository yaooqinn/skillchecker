"""HTTP for model calls, on the standard library only.

Rules: a base URL is https, or http to a loopback address, with no user name, password,
query or fragment. TLS checks the certificate and the host name. A redirect fails the call,
because urllib would copy the Authorization header to the new host. A remote endpoint uses
the https proxy from the environment, which must be an http:// URL, unless NO_PROXY exempts
the host; a loopback endpoint uses none. Only connection errors, timeouts and HTTP 408, 429,
500, 502, 503, 504 and 529 are retried; a TLS error never is. Every attempt is counted and
logged before it is sent.

Deadlines: each socket operation has a timeout, and each attempt a wall-clock deadline. At
the deadline a watchdog shuts down the attempt's sockets, which ends a slow connect, proxy
tunnel, TLS handshake, status line, header or body; the attempt then counts as a timeout.
Only the name lookup is outside it: the system resolver bounds that.

Keys come only from environment variables and are kept in a Secret, which never prints, and
added to a request only as it is built. Every error text from a server or the system passes
the keyring's scrubber, which replaces each loaded key with '***', and is then cut to 300
characters. Errors are raised outside except blocks, so none chains to an exception that
holds unscrubbed text. Replies and Attempt records are returned as received: whoever writes
them to a file or to the output scrubs them there.
"""
import datetime
import email.utils
import functools
import http.client
import ipaddress
import json
import os
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit

RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504, 529})
MAX_REPLY_BYTES = 4 * 1024 * 1024
MAX_ERROR_BYTES = 64 * 1024
ERROR_TEXT_CHARS = 300
_CHUNK = 64 * 1024


class LLMError(Exception):
    """A model call that could not be made or did not give a usable reply."""


class SetupError(LLMError):
    """A bad endpoint URL, proxy or key, found before any call is sent."""


class ProtocolError(LLMError):
    """A reply that is not the provider's JSON envelope, or a status outside the outcome
    table. Never retried."""


class TransportError(LLMError):
    """A call that failed in transport: an HTTP error status, a TLS or connection error, or a
    timeout, after any retries."""


class RequestCeiling(LLMError):
    """The request ceiling is reached: no more attempts are sent."""


@dataclass(frozen=True)
class BaseURL:
    url: str  # without a trailing '/'
    host: str
    loopback: bool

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
        loopback = _is_loopback(parts.hostname)
        if parts.scheme == "http" and not loopback:
            raise SetupError(f"endpoint URL for host {parts.hostname}: http:// is allowed only "
                             "for localhost, 127.0.0.0/8 and ::1; use https://")
        return cls(text.rstrip("/"), parts.hostname, loopback)


def _visible_ascii(text: str) -> bool:
    return bool(text) and all("!" <= c <= "~" for c in text)


def _split(url: str):
    """urlsplit, with the port checked; None for a URL it cannot read. The ValueError is not
    kept: its message can quote the URL."""
    try:
        parts = urlsplit(url)
        parts.port
        return parts
    except ValueError:
        return None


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


def header_variable(variable: str) -> str:
    """The value of an environment variable that goes into an HTTP header. The error never
    quotes the value, which may be a key, and the frame that raises it does not hold it."""
    error = _header_variable_error(variable)
    if error is not None:
        raise SetupError(error)
    return os.environ[variable]


def _header_variable_error(variable: str) -> str | None:
    value = os.environ.get(variable)
    if value is None:
        return f"environment variable {variable} is not set"
    if not value:
        return f"environment variable {variable} is empty"
    # Visible ASCII only: http.client quotes a bad header value in its error.
    if not _visible_ascii(value):
        return (f"environment variable {variable} holds a character that an HTTP header "
                "cannot carry")
    return None


class Keyring:
    """Loads keys from environment variables and scrubs every loaded key from text."""

    def __init__(self):
        self._values: tuple[str, ...] = ()
        self._lock = threading.Lock()

    def load(self, variable: str) -> Secret:
        value = header_variable(variable)
        with self._lock:
            if value not in self._values:
                self._values += (value,)
        return Secret(value)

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
        """Server or system text for an error message: scrubbed, then cut to 300 characters."""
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


@dataclass(frozen=True)
class Policy:
    timeout: float = 300.0  # seconds, for each socket operation
    call_deadline: float = 600.0  # seconds of wall clock for each attempt
    retries: int = 3
    max_wait: float = 120.0  # the longest Retry-After that is honoured

    def __post_init__(self):
        if self.timeout <= 0 or self.call_deadline <= 0 or self.max_wait < 0:
            raise SetupError("timeouts and deadlines must be positive")
        if self.retries < 0:
            raise SetupError("retries must not be negative")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # build_opener drops its default redirect handler only for a subclass of it.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _Retry(Exception):
    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class _Watchdog:
    """Ends an attempt at its wall-clock deadline by shutting down every socket the attempt
    opened, which wakes a connect, handshake or read blocked on it. It holds a duplicate of
    each socket, so it never touches a descriptor that was closed and reused meanwhile."""

    def __init__(self, seconds: float):
        self._fired = False
        self._stopped = False
        self._sockets: list[socket.socket] = []
        self._lock = threading.Lock()
        self._timer = threading.Timer(seconds, self._fire)
        self._timer.daemon = True
        self._timer.start()

    def watch(self, sock: socket.socket) -> None:
        with self._lock:
            if self._stopped:
                return
            self._sockets.append(sock.dup())
            if self._fired:
                _shut(self._sockets[-1])

    def _fire(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self._fired = True
            for sock in self._sockets:
                _shut(sock)

    def stop(self) -> bool:
        """Stop watching. True if the deadline passed first."""
        self._timer.cancel()
        with self._lock:
            self._stopped = True
            for sock in self._sockets:
                sock.close()
            self._sockets.clear()
            return self._fired


def _shut(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:  # not connected yet, or already closed by the peer
        pass


def _connect(watchdog: _Watchdog, address, timeout, source_address=None) -> socket.socket:
    """socket.create_connection, but each socket is watched before it connects."""
    host, port = address
    error = OSError(f"no address found for {host}")
    for family, kind, proto, _, sockaddr in socket.getaddrinfo(host, port, 0,
                                                              socket.SOCK_STREAM):
        sock = socket.socket(family, kind, proto)
        try:
            watchdog.watch(sock)
            sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            error = exc
            sock.close()
    raise error


def _watched(connection_class, watchdog: _Watchdog):
    def make(*args, **kwargs):
        connection = connection_class(*args, **kwargs)
        # http.client opens every socket, the proxy's included, through this attribute.
        connection._create_connection = functools.partial(_connect, watchdog)
        return connection
    return make


class _Request(urllib.request.Request):
    """A POST that carries its attempt's watchdog, and the key, added only here."""

    def __init__(self, url: str, data: bytes, headers: dict, key: Secret | None,
                 watchdog: _Watchdog):
        super().__init__(url, data, headers, method="POST")
        if key is not None:
            self.add_header("Authorization", "Bearer " + key.reveal())
        self.watchdog = watchdog


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_watched(http.client.HTTPConnection, req.watchdog), req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_watched(http.client.HTTPSConnection, req.watchdog), req,
                            context=self._context)


def _proxy_handler(base: BaseURL) -> urllib.request.ProxyHandler:
    """No proxy for a loopback endpoint, or for a host NO_PROXY exempts, whatever the proxy
    setting holds; otherwise urllib's handler, once the https proxy is known to be an
    http:// URL with a host. The error never quotes the proxy URL: it can hold a password."""
    if base.loopback or urllib.request.proxy_bypass(urlsplit(base.url).netloc):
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
    return (parts is not None and parts.scheme == "http" and bool(parts.hostname)
            and parts.path in ("", "/"))


def _retry_after(value: str | None) -> float | None:
    """Seconds to wait from a Retry-After header, in ASCII digits or as an HTTP date."""
    if value is None:
        return None
    value = value.strip()
    if value.isascii() and value.isdigit():  # isdigit alone takes '\u00b2', which float rejects
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:  # the asctime form carries no zone; every HTTP date is GMT
        when = when.replace(tzinfo=datetime.timezone.utc)
    return max(0.0, when.timestamp() - time.time())


class Transport:
    """POSTs JSON to one base URL and returns the parsed JSON of a 200 reply."""

    def __init__(self, base: BaseURL, keyring: Keyring, attempts: Attempts,
                 policy: Policy = Policy(), sleep: Callable[[float], None] = time.sleep):
        self.base = base
        self._keyring = keyring
        self._attempts = attempts
        self.policy = policy
        self._sleep = sleep
        # Calls go through opener.open, never urlopen(context=...), which builds an opener
        # that follows redirects.
        self._opener = urllib.request.build_opener(
            _proxy_handler(base), _HTTPHandler(),
            _HTTPSHandler(context=ssl.create_default_context()), _NoRedirect())

    def __repr__(self) -> str:
        return f"Transport({self.base.url!r})"

    def post(self, path: str, headers: dict[str, str], body: dict, endpoint: str, model: str,
             key: Secret | None = None) -> object:
        """Send `body` to base URL + `path` with `key` as the bearer token, retrying what may
        be retried."""
        url = self.base.url + path
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {**headers, "Content-Type": "application/json"}
        policy = self.policy
        for number in range(1, policy.retries + 2):
            self._attempts.claim(Attempt(endpoint, self.base.host, model, number))
            try:
                return self._attempt(url, data, headers, key)
            except _Retry as exc:
                retry = exc
            # Raised outside the except block, so the error chains to nothing.
            wait = retry.retry_after
            if wait is not None and wait > policy.max_wait:
                raise TransportError(f"POST {url}: {retry}; Retry-After asks for {wait:.0f} "
                                     f"seconds, more than {policy.max_wait:g}")
            if number <= policy.retries:
                self._sleep(min(2.0 ** (number - 1) if wait is None else wait, policy.max_wait))
        raise TransportError(f"POST {url}: {retry}; gave up after {number} attempts")

    def _attempt(self, url: str, data: bytes, headers: dict, key: Secret | None) -> object:
        watchdog = _Watchdog(self.policy.call_deadline)
        try:
            result = self._exchange(_Request(url, data, headers, key, watchdog))
        finally:
            fired = watchdog.stop()
        if fired:  # whatever the cut-off socket made of the reply
            result = _Retry(f"call deadline of {self.policy.call_deadline:g} seconds passed")
        if isinstance(result, Exception):
            raise result
        return result

    def _exchange(self, request: _Request) -> object:
        """The parsed JSON of the reply, or the error to raise. Errors are returned, not
        raised, so none chains to the exception it was made from."""
        url = request.full_url
        policy = self.policy
        try:
            response = self._opener.open(request, timeout=min(policy.timeout,
                                                              policy.call_deadline))
        except urllib.error.HTTPError as exc:
            return self._status_error(url, exc)
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, ssl.SSLError):
                return TransportError(
                    f"POST {url}: TLS error: {self._keyring.clean(exc.reason)}")
            return _Retry(f"connection error: {self._keyring.clean(exc.reason)}")
        except ssl.SSLError as exc:  # raised while reading the status line, not wrapped
            return TransportError(f"POST {url}: TLS error: {self._keyring.clean(exc)}")
        except (OSError, http.client.HTTPException) as exc:
            return _Retry(f"connection error: {self._keyring.clean(exc)}")
        with response:
            if response.status != 200:
                return ProtocolError(f"POST {url}: HTTP {response.status} is not a reply")
            kind = response.headers.get_content_type()
            if kind != "application/json":
                # A text/event-stream (SSE) reply is never read: it may not end.
                return ProtocolError(f"POST {url}: reply Content-Type is "
                                     f"{self._keyring.clean(kind)}, not application/json")
            body = self._read(response, MAX_REPLY_BYTES)
        if isinstance(body, Exception):
            return body
        if len(body) > MAX_REPLY_BYTES:
            return ProtocolError(f"POST {url}: reply body is over 4 MiB")
        try:
            return json.loads(body)
        except (ValueError, RecursionError):  # also UnicodeDecodeError and deep nesting
            return ProtocolError(f"POST {url}: reply body is not JSON")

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
        except ssl.SSLError as exc:
            return TransportError(f"TLS error: {self._keyring.clean(exc)}")
        except (OSError, http.client.HTTPException) as exc:
            return _Retry(f"connection error: {self._keyring.clean(exc)}")
        if size <= limit and response.length:  # read1 gives b'' at an early close
            return _Retry("connection error: the connection closed before the whole body "
                          "arrived")
        return b"".join(chunks)

    def _status_error(self, url: str, exc: urllib.error.HTTPError) -> Exception:
        status = exc.code
        try:
            if 300 <= status < 400:  # its body does not matter
                return TransportError(f"POST {url}: HTTP {status} redirect refused")
            body = self._read(exc, MAX_ERROR_BYTES)
        finally:
            exc.close()
        # The status decides what happens; the body only explains it. The reason phrase is
        # not quoted: the server chooses it.
        if isinstance(body, Exception):
            detail = f"error body not read: {body}"
        else:
            detail = self._keyring.clean(body.decode("utf-8", "replace"))
        if status in RETRY_STATUSES:
            # Retried even when the body is over 64 KiB, such as a load balancer's error page:
            # only the first 64 KiB is read.
            return _Retry(f"HTTP {status}: {detail}",
                          _retry_after(exc.headers.get("Retry-After")))
        if not isinstance(body, Exception) and len(body) > MAX_ERROR_BYTES:
            return ProtocolError(f"POST {url}: HTTP {status} error body is over 64 KiB")
        return TransportError(f"POST {url}: HTTP {status}: {detail}")
