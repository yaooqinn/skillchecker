"""A model client: one endpoint, one model, one call per (system text, user text)."""
import os
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from .transport import (KEY_IN_CHOSEN, Attempts, BaseURL, Keyring, LLMError, Policy, SetupError,
                        Transport, check_variable_name, header_variable)
from .wire import ANTHROPIC_VERSION, CAP_FIELDS, PATHS, Outcome, Wire, read_reply, request_body

DEFAULT_MAX_OUTPUT_TOKENS = 8192

# A label goes into attempt records, so it holds nothing to escape.
_LABEL = re.compile(r"[a-z0-9-]{1,32}", re.ASCII)


@dataclass(frozen=True)
class Endpoint:
    """No error or repr shows the label or the key variable's name: a key typed into either by
    mistake can have its shape."""
    name: str = field(repr=False)  # the label, such as openai
    wire: Wire
    base_url: BaseURL
    key_variable: str | None = field(repr=False)  # None: the endpoint takes no key
    cap_field: str | None = None  # declared for openai-chat only; the other wires have one

    def __post_init__(self):
        if not _LABEL.fullmatch(self.name):
            raise SetupError("an endpoint label is 1 to 32 of a-z, 0-9 and '-'")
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
    """Calls one model on one endpoint. The key and, for Anthropic, the workspace id are read
    from the environment here, so a missing one fails before any call."""

    def __init__(self, endpoint: Endpoint, model: str, keyring: Keyring, attempts: Attempts,
                 policy: Policy = Policy(), max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
                 sleep: Callable[[float], None] = time.sleep):
        if max_output_tokens < 1:
            raise SetupError("the output cap must be at least 1")
        self.endpoint = endpoint
        self.model = model
        self.max_output_tokens = max_output_tokens
        self._keyring = keyring
        self._key = None if endpoint.key_variable is None else keyring.load(endpoint.key_variable)
        self._headers = {}
        if endpoint.wire is Wire.ANTHROPIC:
            self._headers["anthropic-version"] = ANTHROPIC_VERSION
            if "ANTHROPIC_WORKSPACE_ID" in os.environ:
                self._headers["anthropic-workspace-id"] = header_variable(
                    "ANTHROPIC_WORKSPACE_ID", "environment variable ANTHROPIC_WORKSPACE_ID")
        # These go into the request and attempt records, and the host into errors and the
        # proxy's CONNECT, as they are; the URL is checked in the one form that is sent. The
        # transport checks them again before each attempt, for keys loaded since. Raised
        # here, where no local variable holds the workspace id.
        if keyring.holds_key(endpoint.name, model, endpoint.base_url.url,
                             *self._headers.values()):
            raise SetupError(KEY_IN_CHOSEN)
        self._transport = Transport(endpoint.base_url, keyring, attempts, policy, sleep)

    def __repr__(self) -> str:
        # The host only, checked against the keys loaded by now: the URL's path can be
        # private, and the label can be a key.
        host = self._keyring.redact(self.endpoint.base_url.host)
        return f"Client({self.endpoint.wire.value},{host})"

    def call(self, system: str, user: str) -> Outcome:
        """One call: an Outcome, or ProtocolError, TransportError or RequestCeiling. The
        Outcome holds the reply as received; see the transport module on scrubbing."""
        body = request_body(self.endpoint.wire, self.model, system, user, self.endpoint.cap,
                            self.max_output_tokens)
        result = self._send(body)
        if isinstance(result, LLMError):
            raise result
        return result

    def _send(self, body: dict) -> Outcome | LLMError:
        """The outcome, or the error to raise. The error is rebuilt here and raised by the
        caller, outside the except block, so neither its chain nor a traceback's local
        variables reach the transport's or the parser's frames, which hold the reply."""
        try:
            return read_reply(self.endpoint.wire, self._transport.post(
                PATHS[self.endpoint.wire], self._headers, body, self.endpoint.name, self.model,
                self._key))
        except LLMError as exc:
            # No message holds text the server chose; scrubbing is a second defence.
            return type(exc)(self._keyring.clean(exc))
