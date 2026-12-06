"""HTTP for model calls, on the standard library only.

Rules: a base URL is https, or http to a loopback address, with no user name, password,
query or fragment. TLS checks the certificate and the host name. A redirect fails the call,
because urllib would copy the Authorization header to the new host. A remote endpoint uses
the https proxy from the environment, which must be an http:// URL; a loopback endpoint uses
none. Each attempt is bounded by wall clock and each socket operation by a timeout. Only
connection errors, timeouts and HTTP 408, 429, 500, 502, 503, 504 and 529 are retried; a TLS
error never is. Every attempt is counted and logged before it is sent.

Keys come only from environment variables. Every error message passes the keyring's
scrubber, which replaces each loaded key with '***'.
"""
import email.utils
import http.client
import ipaddress
import json
import os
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
        # A '?' or '#' with nothing after it leaves no query or fragment to see.
        if "?" in text or "#" in text:
            raise SetupError(f"{text}: an endpoint URL takes no query or fragment")
        parts = urlsplit(text)
        if "@" in parts.netloc:
            raise SetupError(f"endpoint URL for host {parts.hostname}: a user name or password "
                             "is not allowed in it")
        try:
            parts.port
        except ValueError:
            raise SetupError(f"{text}: bad port") from None
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise SetupError(f"{text}: an endpoint URL is https://HOST/... or http:// to a "
                             "loopback address")
        loopback = _is_loopback(parts.hostname)
        if parts.scheme == "http" and not loopback:
            raise SetupError(f"{text}: http:// is allowed only for localhost, 127.0.0.0/8 and "
                             "::1; use https://")
        return cls(text.rstrip("/"), parts.hostname, loopback)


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


class Keyring:
    """Loads keys from environment variables and scrubs every loaded key from text."""

    def __init__(self):
        self._values: list[str] = []
        self._lock = threading.Lock()

    def load(self, variable: str) -> Secret:
        value = os.environ.get(variable)
        if value is None:
            raise SetupError(f"environment variable {variable} is not set")
        if not value:
            raise SetupError(f"environment variable {variable} is empty")
        # Visible ASCII only: http.client quotes a bad header value in its error.
        if not all("!" <= c <= "~" for c in value):
            raise SetupError(f"environment variable {variable} holds a character that an HTTP "
                             "header cannot carry")
        with self._lock:
            if value not in self._values:
                self._values.append(value)
                # Longest first, so a key that contains another is replaced whole.
                self._values.sort(key=len, reverse=True)
        return Secret(value)

    def scrub(self, text: str) -> str:
        for value in self._values:
            text = text.replace(value, "***")
        return text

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


def _proxy_handler(base: BaseURL) -> urllib.request.ProxyHandler:
    if base.loopback:
        return urllib.request.ProxyHandler({})
    proxy = urllib.request.getproxies().get("https")
    if proxy and urlsplit(proxy).scheme != "http":
        # Not quoted: a proxy URL can hold a password.
        raise SetupError("the https proxy setting must be an http:// URL")
    return urllib.request.ProxyHandler()


def _retry_after(value: str | None) -> float | None:
    """Seconds to wait from a Retry-After header, in seconds or as an HTTP date."""
    if value is None:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        return None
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
            _proxy_handler(base),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
            _NoRedirect())

    def __repr__(self) -> str:
        return f"Transport({self.base.url!r})"

    def post(self, path: str, headers: dict[str, str], body: dict, endpoint: str,
             model: str) -> object:
        """Send `body` to base URL + `path`, retrying what may be retried. `headers` may hold a
        key; it never reaches an error message."""
        url = self.base.url + path
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {**headers, "Content-Type": "application/json"}
        last, number = None, 0
        for number in range(1, self.policy.retries + 2):
            self._attempts.claim(Attempt(endpoint, self.base.host, model, number))
            try:
                return self._attempt(urllib.request.Request(url, data, headers, method="POST"))
            except _Retry as exc:
                last = exc
                wait = exc.retry_after
                if wait is not None and wait > self.policy.max_wait:
                    raise TransportError(f"POST {url}: {exc}; Retry-After asks for {wait:.0f} "
                                         f"seconds, more than {self.policy.max_wait:g}") from None
                if number <= self.policy.retries:
                    self._sleep(wait if wait is not None else 2.0 ** (number - 1))
        raise TransportError(f"POST {url}: {last}; gave up after {number} attempts") from None

    def _attempt(self, request: urllib.request.Request) -> object:
        url = request.full_url
        policy = self.policy
        deadline = time.monotonic() + policy.call_deadline
        try:
            response = self._opener.open(request, timeout=min(policy.timeout,
                                                              policy.call_deadline))
        except urllib.error.HTTPError as exc:
            raise self._status_error(url, exc) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, ssl.SSLError):
                raise TransportError(f"POST {url}: TLS error: {self._text(exc.reason)}") from None
            raise _Retry(f"connection error: {self._text(exc.reason)}") from None
        except ssl.SSLError as exc:
            raise TransportError(f"POST {url}: TLS error: {self._text(exc)}") from None
        except (OSError, http.client.HTTPException) as exc:
            raise _Retry(f"connection error: {self._text(exc)}") from None
        with response:
            if response.status != 200:
                raise ProtocolError(f"POST {url}: HTTP {response.status} is not a reply")
            kind = response.headers.get_content_type()
            if kind != "application/json":
                # A text/event-stream (SSE) reply is never read: it may not end.
                raise ProtocolError(f"POST {url}: reply Content-Type is {self._text(kind)}, "
                                    "not application/json")
            body = self._read(response, MAX_REPLY_BYTES, deadline)
        if len(body) > MAX_REPLY_BYTES:
            raise ProtocolError(f"POST {url}: reply body is over 4 MiB")
        try:
            return json.loads(body)
        except ValueError:  # JSONDecodeError and UnicodeDecodeError
            raise ProtocolError(f"POST {url}: reply body is not JSON") from None

    def _read(self, response, limit: int, deadline: float) -> bytes:
        """Up to `limit` + 1 bytes, so a caller can tell an over-long body. Past the
        deadline, the attempt is a timeout."""
        chunks, size = [], 0
        try:
            while size <= limit:
                # read1 returns what one socket read gives, so a slow body cannot hold the
                # loop past the deadline by more than one socket timeout.
                chunk = response.read1(min(_CHUNK, limit + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if time.monotonic() > deadline:
                    raise _Retry(f"call deadline of {self.policy.call_deadline:g} seconds "
                                 "passed")
        except ssl.SSLError as exc:
            raise TransportError(f"TLS error: {self._text(exc)}") from None
        except (OSError, http.client.HTTPException) as exc:
            raise _Retry(f"connection error: {self._text(exc)}") from None
        return b"".join(chunks)

    def _status_error(self, url: str, exc: urllib.error.HTTPError) -> Exception:
        status = exc.code
        try:
            body = self._read(exc, MAX_ERROR_BYTES, time.monotonic() + self.policy.call_deadline)
        except _Retry:
            body = b""
        finally:
            exc.close()
        if len(body) > MAX_ERROR_BYTES:
            return ProtocolError(f"POST {url}: HTTP {status} error body is over 64 KiB")
        # The reason phrase is not quoted: the server chooses it.
        detail = self._text(body.decode("utf-8", "replace"))[:ERROR_TEXT_CHARS]
        if 300 <= status < 400:
            return TransportError(f"POST {url}: HTTP {status} redirect refused")
        if status in RETRY_STATUSES:
            return _Retry(f"HTTP {status}: {detail}", _retry_after(exc.headers.get("Retry-After")))
        return TransportError(f"POST {url}: HTTP {status}: {detail}")

    def _text(self, value: object) -> str:
        return self._keyring.scrub(str(value))
