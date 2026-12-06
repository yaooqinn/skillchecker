"""A model client: one endpoint, one model, one call per (system text, user text)."""
import os
import time
from dataclasses import dataclass
from typing import Callable

from .transport import Attempts, BaseURL, Keyring, Policy, SetupError, Transport
from .wire import ANTHROPIC_VERSION, CAP_FIELDS, PATHS, Outcome, Wire, read_reply, request_body

DEFAULT_MAX_OUTPUT_TOKENS = 8192


@dataclass(frozen=True)
class Endpoint:
    name: str
    wire: Wire
    base_url: BaseURL
    key_variable: str | None  # None: the endpoint takes no key
    cap_field: str | None = None  # declared for openai-chat only; the other wires have one

    def __post_init__(self):
        if self.wire is not Wire.OPENAI_CHAT:
            if self.cap_field is not None:
                raise SetupError(f"endpoint {self.name}: {self.wire.value} takes no cap field")
        elif self.cap_field not in CAP_FIELDS[Wire.OPENAI_CHAT]:
            raise SetupError(f"endpoint {self.name}: openai-chat needs a cap field, one of "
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
        self._headers = {}
        if endpoint.key_variable is not None:
            self._headers["Authorization"] = "Bearer " + keyring.load(
                endpoint.key_variable).reveal()
        if endpoint.wire is Wire.ANTHROPIC:
            self._headers["anthropic-version"] = ANTHROPIC_VERSION
            workspace = os.environ.get("ANTHROPIC_WORKSPACE_ID")
            if workspace is not None:
                if not workspace:
                    raise SetupError("environment variable ANTHROPIC_WORKSPACE_ID is empty")
                self._headers["anthropic-workspace-id"] = workspace
        self._transport = Transport(endpoint.base_url, keyring, attempts, policy, sleep)

    def __repr__(self) -> str:
        return (f"Client({self.endpoint.name}={self.endpoint.wire.value},"
                f"{self.endpoint.base_url.url}, model={self.model!r})")

    def call(self, system: str, user: str) -> Outcome:
        """One call: an Outcome, or ProtocolError, TransportError or RequestCeiling."""
        body = request_body(self.endpoint.wire, self.model, system, user, self.endpoint.cap,
                            self.max_output_tokens)
        envelope = self._transport.post(PATHS[self.endpoint.wire], self._headers, body,
                                        self.endpoint.name, self.model)
        return read_reply(self.endpoint.wire, envelope)
