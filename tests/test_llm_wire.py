"""The three wire formats against a local server: request shape, and every call outcome."""
import json

import pytest

from llm_fake import FakeClient
from llm_server import Reply, Server, recorded
from skillchecker.llm.client import Client, Endpoint
from skillchecker.llm.transport import (Attempts, BaseURL, Keyring, Policy, ProtocolError,
                                        SetupError)
from skillchecker.llm.wire import Kind, Outcome, Usage, Wire, parse_skills
from test_llm_transport import _everything_about

KEY = "sk-test-key-0123456789abcdef"
SYSTEM = "## Skills\n<available_skills>\n  - release-notes: Draft notes\n</available_skills>"
USER = "Draft the notes for 2.3 from the merged PRs, résumé ✓"
CAP = {Wire.OPENAI_RESPONSES: None, Wire.OPENAI_CHAT: "max_tokens", Wire.ANTHROPIC: None}


def make_client(server: Server, wire: Wire, monkeypatch, *, cap=None, key_var="TEST_LLM_KEY",
                attempts=None, max_output_tokens=8192, retries=3, waits=None) -> Client:
    monkeypatch.setenv("TEST_LLM_KEY", KEY)
    endpoint = Endpoint("local", wire, BaseURL.parse(server.url + "/v1"), key_var,
                        cap or CAP[wire])
    keyring = Keyring()
    keyring.load("TEST_LLM_KEY")
    return Client(endpoint, "test-model", keyring, attempts or Attempts(),
                  policy=Policy(retries=retries), max_output_tokens=max_output_tokens,
                  sleep=(waits if waits is not None else []).append)


def call_with(wire: Wire, reply: Reply, monkeypatch, parse=parse_skills, **kwargs):
    with Server([reply]) as server:
        outcome = make_client(server, wire, monkeypatch, **kwargs).call(SYSTEM, USER, parse)
    return outcome, server.requests


# Request shape

@pytest.mark.parametrize("wire, cap, path, body", [
    (Wire.OPENAI_RESPONSES, None, "/v1/responses",
     {"model": "test-model", "instructions": SYSTEM, "input": USER, "store": False,
      "max_output_tokens": 8192}),
    (Wire.OPENAI_CHAT, "max_tokens", "/v1/chat/completions",
     {"model": "test-model", "messages": [{"role": "system", "content": SYSTEM},
                                          {"role": "user", "content": USER}],
      "max_tokens": 8192}),
    (Wire.OPENAI_CHAT, "max_completion_tokens", "/v1/chat/completions",
     {"model": "test-model", "messages": [{"role": "system", "content": SYSTEM},
                                          {"role": "user", "content": USER}],
      "max_completion_tokens": 8192}),
    (Wire.ANTHROPIC, None, "/v1/messages",
     {"model": "test-model", "system": SYSTEM, "messages": [{"role": "user", "content": USER}],
      "max_tokens": 8192}),
])
def test_each_wire_posts_utf8_json_with_the_cap_and_no_sampling_fields(monkeypatch, wire, cap,
                                                                        path, body):
    name = {Wire.OPENAI_RESPONSES: "openai-responses", Wire.OPENAI_CHAT: "openai-chat",
            Wire.ANTHROPIC: "anthropic"}[wire]
    monkeypatch.delenv("ANTHROPIC_WORKSPACE_ID", raising=False)
    _, requests = call_with(wire, Reply(body=recorded(f"{name}/answer")), monkeypatch, cap=cap)
    (request,) = requests
    assert (request.method, request.path) == ("POST", path)
    assert request.headers["content-type"] == "application/json"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    # The whole body: any sampling, seed, thinking or tools field would make it differ.
    assert json.loads(request.body.decode("utf-8")) == body
    if wire is Wire.ANTHROPIC:
        assert request.headers["anthropic-version"] == "2026-10-21"
    assert "anthropic-workspace-id" not in request.headers
    assert "x-api-key" not in request.headers


def test_the_output_cap_is_the_callers_value(monkeypatch):
    _, (request,) = call_with(Wire.ANTHROPIC, Reply(body=recorded("anthropic/answer")),
                              monkeypatch, max_output_tokens=512)
    assert request.json()["max_tokens"] == 512


def test_anthropic_sends_the_workspace_header_when_its_variable_is_set(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "wrkspc_01")
    _, (request,) = call_with(Wire.ANTHROPIC, Reply(body=recorded("anthropic/answer")),
                              monkeypatch)
    assert request.headers["anthropic-workspace-id"] == "wrkspc_01"


def test_an_empty_workspace_variable_is_an_error_before_any_call(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "")
    with Server([]) as server, pytest.raises(SetupError, match="ANTHROPIC_WORKSPACE_ID"):
        make_client(server, Wire.ANTHROPIC, monkeypatch)
    assert server.requests == []


@pytest.mark.parametrize("value", ["wrkspc_01\r\nX-Injected: 1", "wrkspc_\u00fc", "wrkspc 01"])
def test_a_workspace_id_that_cannot_be_a_header_value_is_an_error_before_any_call(monkeypatch,
                                                                                  value):
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", value)
    with Server([]) as server, pytest.raises(SetupError, match="ANTHROPIC_WORKSPACE_ID") as err:
        make_client(server, Wire.ANTHROPIC, monkeypatch)
    assert "wrkspc" not in str(err.value)
    assert server.requests == []


def test_an_endpoint_without_a_key_variable_sends_no_authorization(monkeypatch):
    _, (request,) = call_with(Wire.OPENAI_CHAT, Reply(body=recorded("openai-chat/answer")),
                              monkeypatch, key_var=None)
    assert "authorization" not in request.headers


def test_openai_chat_without_a_cap_field_is_an_error(monkeypatch):
    with pytest.raises(SetupError, match="cap"):
        Endpoint("local", Wire.OPENAI_CHAT, BaseURL.parse("http://127.0.0.1:1/v1"), None, None)


@pytest.mark.parametrize("wire, cap", [
    (Wire.OPENAI_RESPONSES, "max_tokens"), (Wire.ANTHROPIC, "max_tokens"),
    (Wire.OPENAI_CHAT, "max_output_tokens")])
def test_a_cap_field_the_wire_does_not_take_is_an_error(wire, cap):
    with pytest.raises(SetupError, match="cap"):
        Endpoint("local", wire, BaseURL.parse("http://127.0.0.1:1/v1"), None, cap)


# Outcomes: answer, and the "no answer" kinds

@pytest.mark.parametrize("fixture, model, usage", [
    # Reasoning items and thinking blocks are skipped; text parts are joined.
    ("openai-responses/answer", "gpt-6.2-astra-2026-11-20", Usage(1204, 236)),
    ("openai-chat/answer", "llama3:8b", Usage(19, 10)),
    ("anthropic/answer", "claude-opus-5-5-20261101", Usage(2095, 503)),
])
def test_an_answer_is_parsed_with_usage_and_the_returned_model(monkeypatch, fixture, model,
                                                                 usage):
    wire = Wire(fixture.split("/")[0])
    outcome, requests = call_with(wire, Reply(body=recorded(fixture)), monkeypatch)
    assert outcome.kind is Kind.ANSWER
    assert outcome.value == ("release-notes",)
    assert outcome.text == '{"skills": ["release-notes"]}'
    assert (outcome.model, outcome.usage) == (model, usage)
    assert len(requests) == 1


@pytest.mark.parametrize("cache, prompt", [
    ({"cache_creation_input_tokens": 30, "cache_read_input_tokens": 50}, 100),
    ({"cache_creation_input_tokens": None, "cache_read_input_tokens": 50}, 70),
    ({}, 20),
], ids=["both", "one-null", "absent"])
def test_anthropic_prompt_tokens_include_cache_tokens(monkeypatch, cache, prompt):
    envelope = recorded("anthropic/answer")
    envelope["usage"] = {"input_tokens": 20, "output_tokens": 7, **cache}
    outcome, _ = call_with(Wire.ANTHROPIC, Reply(body=envelope), monkeypatch)
    assert outcome.usage == Usage(prompt, 7)


def test_anthropic_cache_tokens_without_input_tokens_are_unknown(monkeypatch):
    envelope = recorded("anthropic/answer")
    envelope["usage"] = {"output_tokens": 7, "cache_read_input_tokens": 50}
    outcome, _ = call_with(Wire.ANTHROPIC, Reply(body=envelope), monkeypatch)
    assert outcome.usage == Usage(None, 7)


def test_usage_the_reply_does_not_carry_is_unknown_not_zero(monkeypatch):
    outcome, _ = call_with(Wire.OPENAI_CHAT, Reply(body=recorded("openai-chat/no-usage")),
                           monkeypatch)
    assert outcome.kind is Kind.ANSWER
    assert outcome.usage == Usage(None, None)


@pytest.mark.parametrize("fixture", [
    "openai-responses/incomplete-max-output-tokens",
    "openai-chat/length",
    "anthropic/max-tokens",
    "anthropic/model-context-window-exceeded",
])
def test_a_truncated_reply_is_never_parsed_even_when_it_is_valid_json(monkeypatch, fixture):
    outcome, requests = call_with(Wire(fixture.split("/")[0]), Reply(body=recorded(fixture)),
                                  monkeypatch)
    assert outcome.kind is Kind.TRUNCATED
    assert outcome.value is None
    assert len(requests) == 1  # not retried


@pytest.mark.parametrize("fixture, text", [
    ("openai-responses/refusal", "I can't help with that request."),
    # A filtered reply with no refusal part keeps the text it had.
    ("openai-responses/incomplete-content-filter", '{"skills": ['),
    ("openai-chat/refusal", "I can't help with that request."),
    ("openai-chat/content-filter", ""),
    ("anthropic/refusal", ""),
])
def test_a_refusal_is_its_own_outcome(monkeypatch, fixture, text):
    outcome, requests = call_with(Wire(fixture.split("/")[0]), Reply(body=recorded(fixture)),
                                  monkeypatch)
    assert outcome.kind is Kind.REFUSAL
    assert outcome.text == text  # the text that is stored
    assert outcome.value is None
    assert len(requests) == 1


def test_a_responses_commentary_message_is_not_part_of_the_answer(monkeypatch):
    envelope = recorded("openai-responses/answer")
    commentary = {"type": "message", "role": "assistant", "phase": "commentary", "content": [
        {"type": "output_text", "text": "Let me check the skills."},
        {"type": "refusal", "refusal": "Not this one."}]}
    envelope["output"].insert(1, commentary)
    outcome, _ = call_with(Wire.OPENAI_RESPONSES, Reply(body=envelope), monkeypatch)
    assert (outcome.kind, outcome.value) == (Kind.ANSWER, ("release-notes",))


@pytest.mark.parametrize("phase", ["final_answer", None, "absent"])
def test_a_responses_answer_message_phase_is_final_answer_null_or_absent(monkeypatch, phase):
    envelope = recorded("openai-responses/answer")
    if phase != "absent":
        envelope["output"][1]["phase"] = phase
    outcome, _ = call_with(Wire.OPENAI_RESPONSES, Reply(body=envelope), monkeypatch)
    assert (outcome.kind, outcome.value) == (Kind.ANSWER, ("release-notes",))


def test_an_anthropic_reply_without_a_type_is_read(monkeypatch):
    envelope = recorded("anthropic/answer")
    del envelope["type"]
    outcome, _ = call_with(Wire.ANTHROPIC, Reply(body=envelope), monkeypatch)
    assert (outcome.kind, outcome.value) == (Kind.ANSWER, ("release-notes",))


def test_anthropic_thinking_and_redacted_thinking_blocks_are_skipped(monkeypatch):
    envelope = recorded("anthropic/answer")
    envelope["content"].insert(1, {"type": "redacted_thinking", "data": "EmwKAhgBEgy3va3pzix"})
    outcome, _ = call_with(Wire.ANTHROPIC, Reply(body=envelope), monkeypatch)
    assert (outcome.kind, outcome.value) == (Kind.ANSWER, ("release-notes",))


def test_a_filtered_responses_reply_keeps_its_refusal_text(monkeypatch):
    envelope = recorded("openai-responses/incomplete-content-filter")
    envelope["output"][0]["content"] = [{"type": "refusal", "refusal": "I can't help."}]
    outcome, _ = call_with(Wire.OPENAI_RESPONSES, Reply(body=envelope), monkeypatch)
    assert (outcome.kind, outcome.text) == (Kind.REFUSAL, "I can't help.")


def test_a_chat_reply_cut_at_its_length_is_truncated_even_with_a_refusal(monkeypatch):
    envelope = recorded("openai-chat/length")
    envelope["choices"][0]["message"]["refusal"] = "I can't"
    outcome, _ = call_with(Wire.OPENAI_CHAT, Reply(body=envelope), monkeypatch)
    assert outcome.kind is Kind.TRUNCATED


def test_an_empty_chat_refusal_is_still_a_refusal(monkeypatch):
    envelope = recorded("openai-chat/answer")
    envelope["choices"][0]["message"]["refusal"] = ""  # set, though empty: not null
    outcome, _ = call_with(Wire.OPENAI_CHAT, Reply(body=envelope), monkeypatch)
    assert (outcome.kind, outcome.text, outcome.value) == (Kind.REFUSAL, "", None)


@pytest.mark.parametrize("kind, text, usage, model", [
    (Kind.PARSE, "", Usage(None, None), None), (Kind.REFUSAL, "no", Usage(None, None), None),
    (Kind.REFUSAL, "", Usage(0, 0), None), (Kind.REFUSAL, "", Usage(None, None), "")])
def test_only_a_refusal_with_no_reply_is_by_status(kind, text, usage, model):
    with pytest.raises(ValueError, match="by status"):
        Outcome(kind, text, None, usage, model, by_status=True)


def test_a_chat_reply_with_zero_choices_is_a_refusal_with_its_model_and_usage(monkeypatch):
    # The shape a hosted provider sent for some calls: HTTP 200, an empty choices list, and no
    # field that says why.
    # The reply names another model than the one asked for, which is kept as named.
    envelope = {"choices": [], "copilot_usage": {"total_nano_aiu": 0}, "created": 1765000000,
                "id": "chatcmpl-0", "model": "provider-model-7",
                "usage": {"prompt_tokens": 812, "completion_tokens": 0, "total_tokens": 812}}
    outcome, _ = call_with(Wire.OPENAI_CHAT, Reply(body=envelope), monkeypatch)
    assert (outcome.kind, outcome.text, outcome.value) == (Kind.REFUSAL, "", None)
    assert (outcome.model, outcome.usage) == ("provider-model-7", Usage(812, 0))


@pytest.mark.parametrize("field", [None, []], ids=["null", "empty-list"])
def test_a_chat_reply_with_no_tool_calls_listed_is_an_answer(monkeypatch, field):
    # vLLM sends "tool_calls": [] on every reply; OpenAI omits the field or sends null.
    envelope = recorded("openai-chat/answer")
    envelope["choices"][0]["message"].update(tool_calls=field, function_call=None)
    outcome, _ = call_with(Wire.OPENAI_CHAT, Reply(body=envelope), monkeypatch)
    assert outcome.kind is Kind.ANSWER


def test_a_model_name_that_is_not_a_string_is_not_recorded(monkeypatch):
    envelope = recorded("anthropic/answer")
    envelope["model"] = 7
    outcome, _ = call_with(Wire.ANTHROPIC, Reply(body=envelope), monkeypatch)
    assert (outcome.kind, outcome.model) == (Kind.ANSWER, None)


def test_a_reply_text_that_does_not_parse_is_a_no_answer(monkeypatch):
    envelope = recorded("openai-chat/answer")
    envelope["choices"][0]["message"]["content"] = 'Sure! {"skills": ["release-notes"]}'
    outcome, _ = call_with(Wire.OPENAI_CHAT, Reply(body=envelope), monkeypatch)
    assert outcome.kind is Kind.PARSE
    assert outcome.value is None
    assert outcome.text == 'Sure! {"skills": ["release-notes"]}'


def test_an_answer_is_read_by_the_parser_the_caller_gives(monkeypatch):
    envelope = recorded("openai-chat/answer")
    envelope["choices"][0]["message"]["content"] = '{"verdict": "benign"}'
    read = []

    def verdict(text: str) -> str:
        read.append(text)
        return json.loads(text)["verdict"]

    outcome, _ = call_with(Wire.OPENAI_CHAT, Reply(body=envelope), monkeypatch, parse=verdict)
    assert (outcome.kind, outcome.value) == (Kind.ANSWER, "benign")
    assert read == ['{"verdict": "benign"}']


@pytest.mark.parametrize("fixture", ["openai-chat/refusal", "openai-chat/length"])
def test_the_callers_parser_reads_no_refusal_or_truncated_reply(monkeypatch, fixture):
    read = []
    outcome, _ = call_with(Wire.OPENAI_CHAT, Reply(body=recorded(fixture)), monkeypatch,
                           parse=read.append)
    assert outcome.kind in (Kind.REFUSAL, Kind.TRUNCATED)
    assert read == []


def test_a_parser_that_raises_is_a_protocol_error_that_holds_no_reply_text(monkeypatch):
    # int() quotes the text it cannot read; here the text is a loaded key.
    envelope = recorded("openai-chat/answer")
    envelope["choices"][0]["message"]["content"] = KEY
    with Server([Reply(body=envelope)] * 2) as server:
        client = make_client(server, Wire.OPENAI_CHAT, monkeypatch)
        with pytest.raises(ProtocolError) as err:
            client.call(SYSTEM, USER, int)
    assert str(err.value) == "the reply parser failed"
    assert KEY not in _everything_about(err.value)
    assert len(server.requests) == 1  # not retried


@pytest.mark.parametrize("text, skills", [
    ('{"skills": ["a", "b"]}', ("a", "b")),
    ('{"skills": []}', ()),
    ('  \n{"skills": ["a"]}\n', ("a",)),
    ('```json\n{"skills": ["a"]}\n```', ("a",)),
    ('```\n{"skills": ["a"]}\n```\n', ("a",)),
    ('```json-lines\n{"skills": ["a"]}\n```', ("a",)),
    # Everything else is a parse failure.
    ('Sure: {"skills": ["a"]}', None),
    ('{"skills": ["a"]} Done.', None),
    ('```json\n{"skills": ["a"]}\n```\nDone.', None),
    ('```json\n```json\n{"skills": ["a"]}\n```\n```', None),
    ('{"skills": ["a"]', None),
    ('["a"]', None),
    ('{"skills": "a"}', None),
    ('{"skills": ["a", 1]}', None),
    ('{"skills": [null]}', None),
    ('{"skill": ["a"]}', None),
    ('{"skills": ["a"], "reason": "fits"}', None),
    ('{"skills": "a", "skills": ["a"]}', None),
    ('```json\n{"skills": ["a"]}```', None),
    ('```js`on\n{"skills": ["a"]}\n```', None),
    ("[" * 100000, None),
    ("", None),
])
def test_reply_text_parsing(text, skills):
    assert parse_skills(text) == skills


# Protocol errors: never retried, never an outcome

@pytest.mark.parametrize("fixture", [
    "openai-responses/failed",
    "openai-responses/in-progress",
    "openai-responses/queued",
    "openai-responses/incomplete-max-messages",
    "openai-chat/tool-calls",
    "anthropic/pause-turn",
    "anthropic/tool-use",
])
def test_a_status_outside_the_outcome_table_is_a_protocol_error(monkeypatch, fixture):
    with Server([Reply(body=recorded(fixture))] * 4) as server:
        client = make_client(server, Wire(fixture.split("/")[0]), monkeypatch)
        with pytest.raises(ProtocolError):
            client.call(SYSTEM, USER, parse_skills)
    assert len(server.requests) == 1


@pytest.mark.parametrize("reply", [
    # GitHub Models' retired endpoint answers any POST like this.
    Reply(body=b"OK\r\n", headers={"Content-Type": "text/plain"}),
    Reply(body=b'data: {"type": "response.created"}\n\n',
          headers={"Content-Type": "text/event-stream"}),
    Reply(body=b'{"skills": []}', headers={}),
    Reply(body=b"<html>gateway</html>", headers={"Content-Type": "application/json"}),
    Reply(body=b"\xff\xfe{}", headers={"Content-Type": "application/json"}),
    # A valid envelope, in UTF-16: json.loads would detect and accept it from bytes.
    Reply(body=json.dumps(recorded("openai-responses/answer")).encode("utf-16"),
          headers={"Content-Type": "application/json"}),
    Reply(body=b"[" * 100000, headers={"Content-Type": "application/json"}),
    # JSON has no NaN or infinities, though json.loads takes them.
    *[Reply(body=json.dumps(recorded("openai-responses/answer")).replace(
        '"created_at": 1796515200', f'"created_at": {constant}').encode())
      for constant in ("NaN", "Infinity", "-Infinity")],
    # A valid answer envelope does not make a wrong media type right.
    Reply(body=recorded("openai-responses/answer"), headers={"Content-Type": "text/plain"}),
    Reply(body=recorded("openai-responses/answer"), headers={}),
], ids=["text-plain-ok", "sse", "no-content-type", "not-json", "not-utf8", "utf-16",
        "deep-nesting", "nan", "infinity", "minus-infinity",
        "answer-as-text-plain", "answer-without-content-type"])
def test_a_200_that_is_not_json_is_a_protocol_error(monkeypatch, reply):
    with Server([reply] * 4) as server:
        client = make_client(server, Wire.OPENAI_RESPONSES, monkeypatch)
        with pytest.raises(ProtocolError):
            client.call(SYSTEM, USER, parse_skills)
    assert len(server.requests) == 1


MESSAGE = {"type": "message", "role": "assistant", "status": "completed"}


def _answer_message(**fields) -> dict:
    """The recorded Responses answer, with `fields` of its message set, or removed if None."""
    envelope = recorded("openai-responses/answer")
    _set(envelope["output"][1], fields)
    return envelope


def _chat_message(**fields) -> dict:
    envelope = recorded("openai-chat/answer")
    _set(envelope["choices"][0]["message"], fields)
    return envelope


def _set(target: dict, fields: dict) -> None:
    for name, value in fields.items():
        if value is None:
            del target[name]
        else:
            target[name] = value


@pytest.mark.parametrize("wire, body", [
    (Wire.OPENAI_RESPONSES, []),
    (Wire.OPENAI_RESPONSES, {"status": "completed"}),
    (Wire.OPENAI_RESPONSES, {"status": "completed", "output": [MESSAGE]}),
    (Wire.OPENAI_RESPONSES, {"status": "completed", "output": [
        {**MESSAGE, "content": [{"type": "output_text", "text": 7}]}]}),
    (Wire.OPENAI_CHAT, {"choices": [{"finish_reason": "stop"}]}),
    (Wire.OPENAI_CHAT, {"choices": [7]}),
    (Wire.OPENAI_CHAT, {"choices": {}}),
    # Chat: no choice is a refusal only in a completion that names its model.
    (Wire.OPENAI_CHAT, {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 0}}),
    (Wire.OPENAI_CHAT, {"choices": [], "model": 7}),
    (Wire.OPENAI_CHAT, {"choices": [], "model": "test-model", "object": "chat.completion.chunk"}),
    (Wire.OPENAI_CHAT, {"choices": [], "model": "test-model", "usage": {"prompt_tokens": -1}}),
    (Wire.OPENAI_CHAT, {"choices": [{"finish_reason": "stop",
                                     "message": {"role": "assistant", "content": 7}}]}),
    (Wire.ANTHROPIC, {"type": "message", "role": "assistant", "stop_reason": "end_turn"}),
    (Wire.ANTHROPIC, {"type": "message", "role": "assistant", "stop_reason": "end_turn",
                      "content": [{"type": "text"}]}),
    (Wire.ANTHROPIC, recorded("anthropic/overloaded-error")),
    # A completed Responses reply holds a message and no tool call.
    (Wire.OPENAI_RESPONSES, {"status": "completed", "output": []}),
    (Wire.OPENAI_RESPONSES, {"status": "completed", "output": [
        {"type": "reasoning", "summary": []}]}),
    (Wire.OPENAI_RESPONSES, {"status": "completed", "output": [
        {"type": "function_call", "name": "f", "arguments": "{}", "call_id": "c"}]}),
    (Wire.OPENAI_RESPONSES, {"status": "completed", "output": [
        {**MESSAGE, "content": [{"type": "output_text", "text": "{\"skills\": []}"}]},
        {"type": "web_search_call", "status": "completed"}]}),
    # Items and parts must be typed objects.
    (Wire.OPENAI_RESPONSES, {"status": "completed", "output": [7]}),
    (Wire.OPENAI_RESPONSES, {"status": "completed", "output": [{"content": []}]}),
    (Wire.OPENAI_RESPONSES, {"status": "completed", "output": [
        {**MESSAGE, "content": [7]}]}),
    (Wire.OPENAI_RESPONSES, {"status": "completed", "output": [
        {**MESSAGE, "content": [{"type": "input_image"}]}]}),
    # Chat: content null only with a refusal, and the finish reason decides first.
    (Wire.OPENAI_CHAT, {"choices": [{"finish_reason": "stop",
                                     "message": {"role": "assistant", "content": None}}]}),
    (Wire.OPENAI_CHAT, {"choices": [{"finish_reason": "stop", "message": {"role": "assistant"}}]}),
    (Wire.OPENAI_CHAT, {"choices": [{"finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": None, "refusal": "no"}}]}),
    (Wire.OPENAI_CHAT, {"choices": [{"finish_reason": "stop", "message": {
        "role": "assistant", "content": "{}", "refusal": 7}}]}),
    # Chat: a tool call is a protocol error whatever the finish reason says.
    *[(Wire.OPENAI_CHAT, {"choices": [{"finish_reason": reason, "message": {
        "role": "assistant", "content": '{"skills": []}', **call}}]})
      for reason in ("stop", "length", "content_filter")
      for call in ({"tool_calls": [{"id": "c", "type": "function",
                                    "function": {"name": "f", "arguments": "{}"}}]},
                   {"function_call": {"name": "f", "arguments": "{}"}})],
    # Responses: an item other than a message or reasoning, such as a request to approve
    # an MCP tool, is not part of a routing answer.
    (Wire.OPENAI_RESPONSES, {"status": "completed", "output": [
        {**MESSAGE, "content": [{"type": "output_text", "text": "{\"skills\": []}"}]},
        {"type": "mcp_approval_request", "id": "a", "name": "f", "arguments": "{}",
         "server_label": "s"}]}),
    (Wire.OPENAI_RESPONSES, {"status": "completed", "output": [
        {"type": "mcp_list_tools", "id": "l", "server_label": "s", "tools": []},
        {**MESSAGE, "content": [{"type": "output_text", "text": "{\"skills\": []}"}]}]}),
    # Responses: a completed reply whose answer message says it is not complete.
    *[(Wire.OPENAI_RESPONSES, {"status": "completed", "output": [
        {**MESSAGE, "status": status,
         "content": [{"type": "output_text", "text": "{\"skills\": []}"}]}]})
      for status in ("incomplete", "in_progress")],
    # Anthropic: blocks must be typed objects, and an answer holds no tool call.
    (Wire.ANTHROPIC, {"role": "assistant", "stop_reason": "end_turn", "content": [7]}),
    (Wire.ANTHROPIC, {"role": "assistant", "stop_reason": "end_turn",
                      "content": [{"text": "{}"}]}),
    (Wire.ANTHROPIC, {"role": "assistant", "stop_reason": "end_turn", "content": [
        {"type": "tool_use", "id": "t", "name": "f", "input": {}}]}),
    # Anthropic: an answer holds text and thinking blocks only; a tool result or a server
    # tool call is tool activity.
    *[(Wire.ANTHROPIC, {**recorded("anthropic/answer"), "content": [
        *recorded("anthropic/answer")["content"], block]})
      for block in ({"type": "web_search_tool_result", "tool_use_id": "s", "content": []},
                    {"type": "mcp_tool_result", "tool_use_id": "m", "content": []},
                    {"type": "server_tool_use", "id": "s", "name": "web_search", "input": {}},
                    {"type": "image", "source": {}})],
    # Chat: the request asks for one choice; a second, clean or calling a tool, is not ours.
    *[(Wire.OPENAI_CHAT, {**recorded("openai-chat/answer"), "choices": [
        recorded("openai-chat/answer")["choices"][0], second]})
      for second in (recorded("openai-chat/answer")["choices"][0],
                     recorded("openai-chat/tool-calls")["choices"][0])],
    # Every wire: the reply is from the assistant, and a Responses answer message says it is
    # completed.
    (Wire.OPENAI_RESPONSES, _answer_message(role="user")),
    (Wire.OPENAI_RESPONSES, _answer_message(role=None)),
    (Wire.OPENAI_RESPONSES, _answer_message(status=None)),
    (Wire.OPENAI_CHAT, _chat_message(role="user")),
    (Wire.OPENAI_CHAT, _chat_message(role=None)),
    (Wire.ANTHROPIC, {**recorded("anthropic/answer"), "role": "user"}),
    # Responses: a message that is not complete, even with a completed one after it.
    (Wire.OPENAI_RESPONSES, {**recorded("openai-responses/answer"), "output": [
        {**recorded("openai-responses/answer")["output"][1], "status": "incomplete"},
        recorded("openai-responses/answer")["output"][1]]}),
    # A discriminator the wire does not define: a Responses message phase other than
    # commentary, final_answer or none, and an Anthropic envelope type other than message.
    *[(Wire.OPENAI_RESPONSES, _answer_message(phase=phase))
      for phase in ("final", "FINAL_ANSWER", "", 7)],
    *[(Wire.ANTHROPIC, {**recorded("anthropic/answer"), "type": kind})
      for kind in ("error", "completion", None, 7)],
    # Usage the reply carries must be counts.
    (Wire.ANTHROPIC, {**recorded("anthropic/answer"), "usage": "lots"}),
    *[(Wire.ANTHROPIC, {**recorded("anthropic/answer"), "usage": {
        "input_tokens": 1, "output_tokens": 1, field: value}})
      for field in ("cache_creation_input_tokens", "cache_read_input_tokens")
      for value in (-1, "5", True)],
    (Wire.ANTHROPIC, {**recorded("anthropic/answer"),
                      "usage": {"input_tokens": -5, "output_tokens": 1}}),
    (Wire.ANTHROPIC, {**recorded("anthropic/answer"),
                      "usage": {"input_tokens": True, "output_tokens": 1}}),
    (Wire.OPENAI_CHAT, {**recorded("openai-chat/answer"),
                        "usage": {"prompt_tokens": "19", "completion_tokens": 10}}),
])
def test_json_that_is_not_the_providers_envelope_is_a_protocol_error(monkeypatch, wire, body):
    with Server([Reply(body=body)]) as server:
        with pytest.raises(ProtocolError):
            make_client(server, wire, monkeypatch).call(SYSTEM, USER, parse_skills)


def test_usage_set_to_null_is_unknown(monkeypatch):
    envelope = {**recorded("openai-chat/answer"), "usage": None}
    outcome, _ = call_with(Wire.OPENAI_CHAT, Reply(body=envelope), monkeypatch)
    assert outcome.usage == Usage(None, None)


# The fake provider

def test_the_fake_provider_answers_from_its_fixture_through_the_wire_parser():
    fake = FakeClient(Wire.ANTHROPIC, {(SYSTEM, USER): recorded("anthropic/answer")})
    outcome = fake.call(SYSTEM, USER, parse_skills)
    assert (outcome.kind, outcome.value) == (Kind.ANSWER, ("release-notes",))


def test_the_fake_provider_fails_on_a_request_its_fixture_does_not_hold():
    fake = FakeClient(Wire.ANTHROPIC, {(SYSTEM, USER): recorded("anthropic/answer")})
    with pytest.raises(pytest.fail.Exception, match="no reply"):
        fake.call(SYSTEM, "another request", parse_skills)
