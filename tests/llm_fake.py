"""A test-only fake model client: not shipped, and not a user option."""
import pytest

from skillchecker.llm.wire import Outcome, Wire, read_reply


class FakeClient:
    """Answers `call` from recorded provider replies, read by the real wire parser. A request
    the fixture does not hold fails the test: a fake that made up an answer would hide a
    caller that sends the wrong text."""

    def __init__(self, wire: Wire, replies: dict[tuple[str, str], dict]):
        self.wire = wire
        self.replies = replies  # (system text, user text) -> provider reply envelope
        self.calls: list[tuple[str, str]] = []

    def call(self, system: str, user: str, parse) -> Outcome:
        self.calls.append((system, user))
        if (system, user) not in self.replies:
            pytest.fail(f"the fake provider holds no reply for user text {user!r}")
        return read_reply(self.wire, self.replies[(system, user)], parse)

