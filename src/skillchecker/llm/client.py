"""A model client: one endpoint, one model, one call per (system text, user text)."""
import os
import re
import time
from dataclasses import dataclass, field
from typing import Callable, TypeVar

from .transport import (FLAGGED, Attempts, BaseURL, Keyring, LLMError, Policy, SetupError,
                        Transport, check_variable_name, header_variable)
from .wire import (ANTHROPIC_VERSION, CAP_FIELDS, PATHS, Kind, Outcome, Usage, Wire, read_reply,
                   request_body)

T = TypeVar("T")

DEFAULT_MAX_OUTPUT_TOKENS = 8192

# A label goes into attempt records, so it holds nothing to escape.
_LABEL = re.compile(r"[a-z0-9-]{1,32}", re.ASCII)
# An endpoint header: an RFC 9110 token as its name (section 5.1), and visible ASCII as its
# value, so no CR, LF or other control character reaches the request, and http.client, which
# quotes a bad value in its error, never sees one.
_HEADER_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+", re.ASCII)
_HEADER_VALUE = re.compile(r"[!-~]+", re.ASCII)
# Headers an endpoint cannot set: those the transport or a wire sends, which one would replace
# (urllib adds Host, Content-Length, Connection and User-Agent, http.client Accept-Encoding,
# which a server could answer with a body the reader cannot decode); those that change the
# message's framing or encoding, or the connection, which the transport does not implement;
# and Proxy-Authorization, which urllib moves to the proxy's CONNECT, sent before TLS.
RESERVED_HEADERS = (
    "Authorization", "Content-Type", "Content-Length", "Host", "Connection", "User-Agent",
    "Accept-Encoding", "anthropic-version", "anthropic-workspace-id",
    "Transfer-Encoding", "Content-Encoding", "TE", "Trailer", "Upgrade", "Keep-Alive",
    "Proxy-Connection", "Expect", "Proxy-Authorization")


@dataclass(frozen=True)
class Endpoint:
    """No error or repr shows the label or the key variable's name: a key typed into either by
    mistake can have its shape."""
    name: str = field(repr=False)  # the label, such as openai
    wire: Wire
    base_url: BaseURL
    key_variable: str | None = field(repr=False)  # None: the endpoint takes no key
    cap_field: str | None = None  # declared for openai-chat only; the other wires have one
    # Sent on every request. Literals from the command line, so never secrets.
    headers: tuple[tuple[str, str], ...] = field(default=(), repr=False)

    def __post_init__(self):
        if not _LABEL.fullmatch(self.name):
            raise SetupError("an endpoint label is 1 to 32 of a-z, 0-9 and '-'")
        if not all(_HEADER_NAME.fullmatch(name) and _HEADER_VALUE.fullmatch(value)
                   for name, value in self.headers):
            raise SetupError("a header= field is NAME:VALUE, NAME an HTTP token and VALUE visible "
                             "ASCII with no space")
        names = [name.lower() for name, _ in self.headers]
        if {n.lower() for n in RESERVED_HEADERS} & set(names):
            raise SetupError(f"a header= field cannot set {', '.join(RESERVED_HEADERS)}: the "
                             "transport or the wire sets them, or they control the connection")
        if len(set(names)) != len(names):
            raise SetupError("a header= field names a header more than once, in any case")
        if self.key_variable is not None:
            check_variable_name(self.key_variable)
        if self.wire is not Wire.OPENAI_CHAT:
            if self.cap_field is not None:
                raise SetupError(f"an {self.wire.value} endpoint takes no cap field")
        elif self.cap_field not in CAP_FIELDS[Wire.OPENAI_CHAT]:
            raise SetupError(f"an openai-chat endpoint needs a cap field, one of "
                             f"{', '.join(CAP_FIELDS[Wire.OPENAI_CHAT])}")

    @property
    def cap(self) -> str:
        return self.cap_field or CAP_FIELDS[self.wire][0]


class Client:
    """Calls one model on one endpoint. Its key is loaded into the keyring before the first
    client is set up; for Anthropic, the workspace id is read from the environment here, so a
    missing one fails before any call."""

    def __init__(self, endpoint: Endpoint, model: str, keyring: Keyring, attempts: Attempts,
                 policy: Policy = Policy(), max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
                 sleep: Callable[[float], None] = time.sleep):
        if max_output_tokens < 1:
            raise SetupError("the output cap must be at least 1")
        self.endpoint = endpoint
        self.model = model
        self.max_output_tokens = max_output_tokens
        self._keyring = keyring
        self._key = keyring.back_client(endpoint.key_variable)
        self._headers = dict(endpoint.headers)
        if endpoint.wire is Wire.ANTHROPIC:
            self._headers["anthropic-version"] = ANTHROPIC_VERSION
            if "ANTHROPIC_WORKSPACE_ID" in os.environ:
                self._headers["anthropic-workspace-id"] = header_variable(
                    "ANTHROPIC_WORKSPACE_ID", "environment variable ANTHROPIC_WORKSPACE_ID")
        # These go into the request and attempt records, and the host into errors and the
        # proxy's CONNECT, as they are; the URL is checked in the one form that is sent. The
        # keyring is frozen, so no key loads after this check. Raised here, where no local
        # variable holds the workspace id.
        if keyring.holds_key(endpoint.name, model, endpoint.base_url.url, *self._headers,
                             *self._headers.values()):
            raise SetupError("an endpoint label, model name, URL or header holds a key")
        self._transport = Transport(endpoint.base_url, attempts, policy, sleep)

    def __repr__(self) -> str:
        # The host only: the URL's path can be private, and the label can be a key.
        return f"Client({self.endpoint.wire.value},{self.endpoint.base_url.host})"

    @property
    def header_names(self) -> tuple[str, ...]:
        """The names of the headers each request sends, sorted; their values stay here."""
        auth = ("Authorization",) if self._key is not None else ()
        return tuple(sorted({"Content-Type", *auth, *self._headers}))

    def body(self, system: str, user: str) -> dict:
        """The request body of a call."""
        return request_body(self.endpoint.wire, self.model, system, user, self.endpoint.cap,
                            self.max_output_tokens)

    def call(self, system: str, user: str, parse: Callable[[str], T | None]) -> Outcome[T]:
        """One call, whose answer text `parse` reads: an Outcome, or ProtocolError,
        TransportError or RequestCeiling. The Outcome holds the reply as received; see the
        transport module on scrubbing."""
        result = self._send(self.body(system, user), parse)
        if isinstance(result, LLMError):
            raise result
        return result

    def _send(self, body: dict, parse: Callable[[str], T | None]) -> Outcome[T] | LLMError:
        """The outcome, or the error to raise. The error is rebuilt here and raised by the
        caller, outside the except block, so neither its chain nor a traceback's local
        variables reach the transport's or the parser's frames, which hold the reply."""
        try:
            reply = self._transport.post(PATHS[self.endpoint.wire], self._headers, body,
                                         self.endpoint.name, self.model, self._key)
            if reply is FLAGGED:  # a refusal the provider sent as an error status
                return Outcome(Kind.REFUSAL, "", None, Usage(None, None), None)
            return read_reply(self.endpoint.wire, reply, parse)
        except LLMError as exc:
            # No message holds text the server chose; scrubbing is a second defence.
            return type(exc)(self._keyring.clean(exc))
