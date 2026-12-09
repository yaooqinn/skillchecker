"""The three wire formats: request bodies, and reading a reply envelope into an outcome.

A reply's terminal status is read first. Only the status that means "answered" has its text
parsed; a truncated reply is never parsed, even when its text is valid JSON. A status outside
the outcome table, or a body that is not the provider's envelope, is a ProtocolError. No tools
are offered, so a reply that calls one, or holds any other tool activity, is a ProtocolError
too, whatever its status says.

An Outcome holds the reply as received, keys included if the server echoed one: whoever writes
it to a file or to the output scrubs it there. Its repr shows lengths, not the text. A
ProtocolError message names the field and never quotes its value, which the server chose.
"""
import json
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any, Generic, TypeVar

from .transport import ProtocolError

ANTHROPIC_VERSION = "2026-10-21"


class Wire(Enum):
    OPENAI_RESPONSES = "openai-responses"
    OPENAI_CHAT = "openai-chat"
    ANTHROPIC = "anthropic"


# The output cap fields each wire takes. openai-chat has no default: the endpoint declares
# max_tokens or max_completion_tokens.
CAP_FIELDS = {
    Wire.OPENAI_RESPONSES: ("max_output_tokens",),
    Wire.OPENAI_CHAT: ("max_tokens", "max_completion_tokens"),
    Wire.ANTHROPIC: ("max_tokens",),
}

PATHS = {
    Wire.OPENAI_RESPONSES: "/responses",
    Wire.OPENAI_CHAT: "/chat/completions",
    Wire.ANTHROPIC: "/messages",
}


class Kind(Enum):
    ANSWER = "answer"
    PARSE = "no answer: parse"
    TRUNCATED = "no answer: truncated"
    REFUSAL = "no answer: refusal"


@dataclass(frozen=True)
class Usage:
    input_tokens: int | None  # None: the reply did not say, which is not zero
    output_tokens: int | None


# Context windows hold millions of tokens, not billions; and a run's sum of such counts stays far
# below what json.dumps writes. A reply that counts more gives unknown usage.
MAX_TOKENS = 10**9


T = TypeVar("T")


@dataclass(frozen=True)
class Outcome(Generic[T]):
    kind: Kind
    text: str  # the reply text, or the refusal text; empty if the reply had none
    value: T | None  # what the caller's parser read from the text; set exactly when an answer
    usage: Usage
    model: str | None  # the model the reply names
    # A refusal the provider gave by its HTTP status, with no reply: so no text, usage or model.
    by_status: bool = False

    def __post_init__(self):
        if (self.kind is Kind.ANSWER) != (self.value is not None):
            raise ValueError("an outcome has a value exactly when it is an answer")
        if self.by_status and (self.kind is not Kind.REFUSAL or self.text
                               or self.model is not None or self.usage != Usage(None, None)):
            raise ValueError("an outcome by status is a refusal with no reply")

    def __repr__(self) -> str:
        # The text, the value and the model are the server's: an echoed key can be among them.
        value = "None" if self.value is None else "<parsed>"
        model = "None" if self.model is None else f"<{len(self.model)} chars>"
        return (f"Outcome(kind={self.kind}, text=<{len(self.text)} chars>, value={value}, "
                f"usage={self.usage!r}, model={model}, by_status={self.by_status})")


def request_body(wire: Wire, model: str, system: str, user: str, cap_field: str,
                 max_output_tokens: int) -> dict:
    """No sampling, seed, thinking or tools field: the model runs with its provider defaults."""
    if wire is Wire.OPENAI_RESPONSES:
        body = {"model": model, "instructions": system, "input": user, "store": False}
    elif wire is Wire.OPENAI_CHAT:
        body = {"model": model, "messages": [{"role": "system", "content": system},
                                             {"role": "user", "content": user}]}
    else:
        body = {"model": model, "system": system, "messages": [{"role": "user", "content": user}]}
    body[cap_field] = max_output_tokens
    return body


def json_reply(text: str) -> object | None:
    """The JSON value of a reply text, optionally inside one Markdown code fence, with no name
    repeated in an object; None for anything else."""
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        # The opening line may carry an info string such as json; the closing fence is on a
        # line of its own.
        info, newline, rest = text[3:-3].partition("\n")
        if not newline or "`" in info or (rest and not rest.endswith("\n")):
            return None
        text = rest.strip()
    try:
        return json.loads(text, object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError):
        return None


def parse_skills(text: str) -> tuple[str, ...] | None:
    """The skill names in a reply of exactly {"skills": [...]}, optionally inside one Markdown
    code fence; None for anything else."""
    value = json_reply(text)
    if not isinstance(value, dict) or list(value) != ["skills"]:
        return None
    skills = value["skills"]
    if not isinstance(skills, list) or not all(isinstance(s, str) for s in skills):
        return None
    return tuple(skills)


def _unique_keys(pairs: list) -> dict:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("a key repeats")
    return dict(pairs)


def read_reply(wire: Wire, envelope: object, parse: Callable[[str], T | None]) -> Outcome[T]:
    """The outcome of one provider reply envelope (parsed JSON). `parse` reads the text of an
    answer; text it returns None for is no answer: parse. A parser that raises is a
    ProtocolError with fixed text: its message, such as int()'s, can quote the reply."""
    if not isinstance(envelope, dict):
        raise ProtocolError("reply is not a JSON object")
    kind, text = _READERS[wire](envelope)
    usage = envelope.get("usage")
    if usage is not None and not isinstance(usage, dict):
        raise ProtocolError("reply field 'usage' is not an object")
    usage = _usage(wire, usage or {})
    model = envelope.get("model") if isinstance(envelope.get("model"), str) else None
    value, failed = None, False
    if kind is Kind.ANSWER:
        try:
            value = parse(text)
        except Exception:
            failed = True
    if failed:  # raised outside the except block, so it does not chain to the parser's error
        raise ProtocolError("the reply parser failed")
    if kind is Kind.ANSWER and value is None:
        kind = Kind.PARSE
    return Outcome(kind, text, value, usage, model)


def _usage(wire: Wire, usage: dict) -> Usage:
    if wire is Wire.OPENAI_CHAT:
        return Usage(_count(usage, "prompt_tokens"), _count(usage, "completion_tokens"))
    prompt = _count(usage, "input_tokens")
    if wire is Wire.ANTHROPIC:
        # The Messages reference: "Total input tokens in a request is the summation of
        # input_tokens, cache_creation_input_tokens, and cache_read_input_tokens." A cache count
        # that is null or absent is none: the request asks for no caching.
        cached = sum(_count(usage, field) or 0 for field in (
            "cache_creation_input_tokens", "cache_read_input_tokens"))
        prompt = None if prompt is None else prompt + cached
    return Usage(prompt, _count(usage, "output_tokens"))


def _count(usage: dict, field: str) -> int | None:
    """The count, or None when the reply gives none or one above MAX_TOKENS: a sum of such
    counts could exceed what json.dumps writes, and the report would be lost."""
    value = usage.get(field)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ProtocolError(f"reply usage field {field!r} is not a count")
    return value if value <= MAX_TOKENS else None


def _unexpected(what: str, value: object) -> ProtocolError:
    """An unexpected status, reason or type, by its length or JSON type only: a key the
    server echoes there would be shown escaped, in a form no scrubber recognises."""
    shape = f"{len(value)} chars" if isinstance(value, str) else (
        "absent" if value is None else type(value).__name__)
    return ProtocolError(f"unexpected {what} ({shape})")


def _field(obj: dict, name: str, kind: type) -> Any:
    value = obj.get(name)
    if not isinstance(value, kind):
        raise ProtocolError(f"reply field {name!r} is missing or not a {kind.__name__}")
    return value


def _type(obj: object) -> str:
    """The type of an output item, content part or content block, which must be an object."""
    if not isinstance(obj, dict) or not isinstance(obj.get("type"), str):
        raise ProtocolError("reply holds an item that is not an object with a type")
    return obj["type"]


def _responses(env: dict) -> tuple[Kind, str]:
    status = _field(env, "status", str)
    messages, unfinished, refusal, text = _responses_text(env)
    if status == "incomplete":
        details = env.get("incomplete_details")
        reason = details.get("reason") if isinstance(details, dict) else None
        if reason == "max_output_tokens":
            return Kind.TRUNCATED, text
        if reason == "content_filter":
            return Kind.REFUSAL, text if refusal is None else refusal
        raise _unexpected("Responses incomplete reason", reason)
    if status != "completed":
        raise _unexpected("Responses status", status)
    if not messages:
        raise ProtocolError("completed Responses reply holds no message")
    if unfinished:
        raise ProtocolError("completed Responses reply holds a message that is not complete")
    if refusal is not None:
        return Kind.REFUSAL, refusal
    return Kind.ANSWER, text


def _responses_text(env: dict) -> tuple[int, bool, str | None, str]:
    """(message items, whether one has a status other than completed, refusal text or None,
    joined output_text) over every output item of type message that is not intermediate
    commentary (phase "commentary"). Reasoning items are skipped. Any other item, such as a
    tool call (function_call, web_search_call, ...) or a request to approve an MCP tool, a
    message not from the assistant, or one whose phase is not "final_answer", null or absent,
    is a ProtocolError."""
    messages, unfinished, texts, refusals = 0, False, [], []
    for item in _field(env, "output", list):
        kind = _type(item)
        if kind == "reasoning":
            continue
        if kind != "message":
            raise _unexpected("Responses output item type", kind)
        if item.get("role") != "assistant":
            raise ProtocolError("Responses reply holds a message not from the assistant")
        phase = item.get("phase")
        if phase == "commentary":
            continue
        if phase not in (None, "final_answer"):
            raise _unexpected("Responses message phase", phase)
        messages += 1
        unfinished |= item.get("status") != "completed"
        for part in _field(item, "content", list):
            kind = _type(part)
            if kind == "output_text":
                texts.append(_field(part, "text", str))
            elif kind == "refusal":
                refusals.append(_field(part, "refusal", str))
            else:
                raise _unexpected("Responses content part type", kind)
    return messages, unfinished, ("".join(refusals) if refusals else None), "".join(texts)


COMPLETION = "chat.completion"  # the object a chat reply that is not streamed has, if any


def _chat(env: dict) -> tuple[Kind, str]:
    choices = _field(env, "choices", list)
    # A hosted provider answered some calls with HTTP 200 and no choice, and no field that says
    # why: a refusal of this call, if the reply is a completion that names its model, so the
    # model check still applies. The request asks for one choice (n is 1 by default), so any
    # other count is not its reply.
    if not choices:
        if not isinstance(env.get("model"), str) or env.get("object", COMPLETION) != COMPLETION:
            raise ProtocolError("chat reply holds no choice and is not a completion that names "
                                "its model")
        return Kind.REFUSAL, ""
    if len(choices) != 1 or not isinstance(choices[0], dict):
        raise ProtocolError("chat reply does not hold exactly one choice")
    choice = choices[0]
    message = _field(choice, "message", dict)
    if message.get("role") != "assistant":
        raise ProtocolError("chat reply message is not from the assistant")
    content = message.get("content")  # null when the model refused
    if content is not None and not isinstance(content, str):
        raise ProtocolError("chat reply content is not a string")
    refusal = message.get("refusal")
    if refusal is not None and not isinstance(refusal, str):
        raise ProtocolError("chat reply refusal is not a string")
    # Checked before the finish reason, which a server can set to stop with a call pending.
    # vLLM sends an empty tool_calls list on every reply.
    for name in ("tool_calls", "function_call"):
        if message.get(name) not in (None, []):
            raise ProtocolError(f"chat reply holds {name}")
    reason = choice.get("finish_reason")
    if reason == "stop":
        if refusal is not None:  # an empty refusal is still one; null is none
            return Kind.REFUSAL, refusal
        if content is None:
            raise ProtocolError("chat reply has neither content nor a refusal")
        return Kind.ANSWER, content
    if reason == "length":
        return Kind.TRUNCATED, content or ""
    if reason == "content_filter":
        return Kind.REFUSAL, refusal if refusal is not None else content or ""
    raise _unexpected("chat finish_reason", reason)


def _anthropic(env: dict) -> tuple[Kind, str]:
    if "type" in env and env["type"] != "message":
        raise _unexpected("Messages reply type", env["type"])
    if env.get("role") != "assistant":
        raise ProtocolError("Messages reply is not from the assistant")
    reason = env.get("stop_reason")
    texts = []
    for block in _field(env, "content", list):
        kind = _type(block)
        if kind == "text":
            texts.append(_field(block, "text", str))
        elif kind not in ("thinking", "redacted_thinking"):
            # Such as tool_use, server_tool_use or web_search_tool_result: tool activity, or
            # content this request does not ask for.
            raise _unexpected("Messages content block type", kind)
    text = "".join(texts)  # thinking blocks are skipped
    if reason == "end_turn":
        return Kind.ANSWER, text
    if reason in ("max_tokens", "model_context_window_exceeded"):
        return Kind.TRUNCATED, text
    if reason == "refusal":
        return Kind.REFUSAL, text
    raise _unexpected("Messages stop_reason", reason)


_READERS = {Wire.OPENAI_RESPONSES: _responses, Wire.OPENAI_CHAT: _chat,
            Wire.ANTHROPIC: _anthropic}
