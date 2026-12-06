"""The three wire formats: request bodies, and reading a reply envelope into an outcome.

A reply's terminal status is read first. Only the status that means "answered" has its text
parsed; a truncated reply is never parsed, even when its text is valid JSON. A status outside
the outcome table, or a body that is not the provider's envelope, is a ProtocolError.
"""
import json
from dataclasses import dataclass
from enum import Enum
from typing import Any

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


@dataclass(frozen=True)
class Outcome:
    kind: Kind
    text: str  # the reply text, or the refusal text; empty if the reply had none
    skills: tuple[str, ...] | None  # set exactly when kind is ANSWER
    usage: Usage
    model: str | None  # the model the reply names

    def __post_init__(self):
        if (self.kind is Kind.ANSWER) != (self.skills is not None):
            raise ValueError("an outcome has skills exactly when it is an answer")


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


def parse_skills(text: str) -> tuple[str, ...] | None:
    """The skill names in a reply of exactly {"skills": [...]}, optionally inside one Markdown
    code fence; None for anything else."""
    text = text.strip()
    if text.startswith("```") and text.endswith("```") and len(text) >= 6:
        info, _, rest = text[3:-3].partition("\n")
        if info.strip() and not info.strip().isalnum():  # a language tag such as json
            return None
        text = rest.strip()
    try:
        value = json.loads(text)
    except ValueError:
        return None
    if not isinstance(value, dict) or list(value) != ["skills"]:
        return None
    skills = value["skills"]
    if not isinstance(skills, list) or not all(isinstance(s, str) for s in skills):
        return None
    return tuple(skills)


def read_reply(wire: Wire, envelope: object) -> Outcome:
    """The outcome of one provider reply envelope (parsed JSON)."""
    if not isinstance(envelope, dict):
        raise ProtocolError("reply is not a JSON object")
    kind, text = _READERS[wire](envelope)
    usage_fields = ("prompt_tokens", "completion_tokens") if wire is Wire.OPENAI_CHAT else (
        "input_tokens", "output_tokens")
    usage = envelope.get("usage")
    usage = Usage(*(_count(usage, f) for f in usage_fields))
    model = envelope.get("model") if isinstance(envelope.get("model"), str) else None
    skills = parse_skills(text) if kind is Kind.ANSWER else None
    if kind is Kind.ANSWER and skills is None:
        kind = Kind.PARSE
    return Outcome(kind, text, skills, usage, model)


def _count(usage: object, field: str) -> int | None:
    value = usage.get(field) if isinstance(usage, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _field(obj: dict, name: str, kind: type) -> Any:
    value = obj.get(name)
    if not isinstance(value, kind):
        raise ProtocolError(f"reply field {name!r} is missing or not a {kind.__name__}")
    return value


def _responses(env: dict) -> tuple[Kind, str]:
    status = _field(env, "status", str)
    if status == "incomplete":
        details = env.get("incomplete_details")
        reason = details.get("reason") if isinstance(details, dict) else None
        if reason == "max_output_tokens":
            return Kind.TRUNCATED, _responses_text(env)[1]
        if reason == "content_filter":
            return Kind.REFUSAL, _responses_text(env)[1]
        raise ProtocolError(f"Responses reply incomplete for reason {reason!r}")
    if status != "completed":
        raise ProtocolError(f"Responses reply status {status!r}")
    refusal, text = _responses_text(env)
    if refusal is not None:
        return Kind.REFUSAL, refusal
    return Kind.ANSWER, text


def _responses_text(env: dict) -> tuple[str | None, str]:
    """(refusal text or None, joined output_text) over every output item of type message;
    other item types, such as reasoning, are skipped."""
    texts, refusals = [], []
    for item in _field(env, "output", list):
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in _field(item, "content", list):
            kind = part.get("type") if isinstance(part, dict) else None
            if kind == "output_text":
                texts.append(_field(part, "text", str))
            elif kind == "refusal":
                refusals.append(_field(part, "refusal", str))
    return ("".join(refusals) if refusals else None), "".join(texts)


def _chat(env: dict) -> tuple[Kind, str]:
    choices = _field(env, "choices", list)
    if not choices or not isinstance(choices[0], dict):
        raise ProtocolError("chat reply has no choices")
    choice = choices[0]
    message = _field(choice, "message", dict)
    content = message.get("content")
    if content is not None and not isinstance(content, str):
        raise ProtocolError("chat reply content is not a string")
    content = content or ""
    refusal = message.get("refusal")
    if isinstance(refusal, str) and refusal:
        return Kind.REFUSAL, refusal
    reason = choice.get("finish_reason")
    if reason == "stop":
        return Kind.ANSWER, content
    if reason == "length":
        return Kind.TRUNCATED, content
    if reason == "content_filter":
        return Kind.REFUSAL, content
    raise ProtocolError(f"chat reply finish_reason {reason!r}")


def _anthropic(env: dict) -> tuple[Kind, str]:
    reason = env.get("stop_reason")
    blocks = _field(env, "content", list)
    texts = []
    for block in blocks:
        if isinstance(block, dict) and block.get("type") == "text":
            texts.append(_field(block, "text", str))
    text = "".join(texts)  # thinking and redacted_thinking blocks are skipped
    if reason == "end_turn":
        return Kind.ANSWER, text
    if reason in ("max_tokens", "model_context_window_exceeded"):
        return Kind.TRUNCATED, text
    if reason == "refusal":
        return Kind.REFUSAL, text
    raise ProtocolError(f"Messages reply stop_reason {reason!r}")


_READERS = {Wire.OPENAI_RESPONSES: _responses, Wire.OPENAI_CHAT: _chat,
            Wire.ANTHROPIC: _anthropic}
