"""Transport rules: URLs, TLS, redirects, proxies, retries, deadlines, size caps, the request
ceiling, keys, and secrets kept out of every error."""
import dataclasses
import datetime
import email.utils
import errno
import json
import math
import os
import pickle
import socket
import string
import sys
import time
import traceback
import urllib.parse

import pytest

from conftest import HAS_DIGIT_LIMIT
from helpers import needs_openssl
from llm_server import (Certs, RawServer, RefusingProxy, Reply, Server, TunnelProxy, drip,
                        make_certs, recorded)
from skillchecker.llm.client import Client, Endpoint
from skillchecker.llm.run import RunError, endpoints
from skillchecker.llm.transport import (Attempts, BadRequest, BaseURL, Keyring, LLMError, Policy,
                                        ProtocolError, RequestCeiling, Secret, SetupError,
                                        TransportError)
from skillchecker.llm.wire import Kind, Usage, Wire, parse_skills

KEY = "sk-test-key-0123456789abcdef"
ANSWER = Reply(body=recorded("openai-responses/answer"))
PROXY_VARS = ["http_proxy", "https_proxy", "no_proxy", "all_proxy",
              "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY"]


@pytest.fixture(autouse=True)
def no_proxy_settings(monkeypatch):
    for name in PROXY_VARS:
        monkeypatch.delenv(name, raising=False)


def make_client(url: str, monkeypatch, *, attempts=None, waits=None, wire=Wire.OPENAI_RESPONSES,
                **policy) -> Client:
    monkeypatch.setenv("TEST_LLM_KEY", KEY)
    cap = "max_tokens" if wire is Wire.OPENAI_CHAT else None
    endpoint = Endpoint("local", wire, BaseURL.parse(url), "TEST_LLM_KEY", cap)
    keyring = Keyring()
    keyring.load("TEST_LLM_KEY")
    return Client(endpoint, "test-model", keyring, attempts or Attempts(),
                  policy=Policy(**policy), sleep=(waits if waits is not None else []).append)


def call(url: str, monkeypatch, **kwargs):
    return make_client(url, monkeypatch, **kwargs).call("system", "user", parse_skills)


# Endpoint URLs

@pytest.mark.parametrize("url", [
    "https://api.openai.com/v1", "https://gpu-box.example:8000/v1/",
    "http://localhost:11434/v1", "http://127.0.0.1:8000/v1", "http://127.8.9.10/v1",
    "http://[::1]:8000/v1"])
def test_https_or_loopback_http_is_accepted(url):
    assert BaseURL.parse(url).url == url.rstrip("/")


@pytest.mark.parametrize("url", [
    "http://api.openai.com/v1", "http://10.0.0.1/v1", "http://localhost.example/v1",
    "http://127.1/v1", "http://[::ffff:127.0.0.1]/v1", "ftp://127.0.0.1/v1",
    "file:///etc/passwd", "api.openai.com/v1", "https:///v1", "https://host:99999/v1",
    "https://api.example/v1?api-version=1", "https://api.example/v1#x",
    "https://api.example/v1?",
    # Errors and reprs name the host, so it must hold nothing to escape.
    "https://api%2eexample/v1", "https://api!example/v1", "https://api'example/v1",
    "https://[fe80::1%25eth0]/v1"])
def test_other_urls_are_an_error(url):
    with pytest.raises(SetupError):
        BaseURL.parse(url)


@pytest.mark.parametrize("url", [
    "https://user@api.example/v1", "https://user:hunter2@api.example/v1",
    "https://user:hunter2@api.example/v1?x=1", "https://user:hunter2@api.example/v1#x",
    "user:hunter2@api.example/v1", "http://user:hunter2@localhost:99999/v1",
    "http://[hunter2]/v1", "https://[hunter2/v1", " https://user:hunter2@api.example/v1",
    "https://api.example/hunter2 /v1", "https://api.example/hunter2\n/v1"])
def test_a_bad_url_is_an_error_that_does_not_quote_it(url):
    with pytest.raises(SetupError) as err:
        BaseURL.parse(url)
    # Without locals: the caller passed the URL in, so its own frames hold it anyway.
    assert "hunter2" not in _everything_about(err.value, with_locals=False)


@pytest.mark.parametrize("label", ["", "OpenAI", "open_ai", "a:b", "a b", "x" * 33])
def test_an_endpoint_label_is_lower_case_letters_digits_and_dashes(label):
    url = BaseURL.parse("http://127.0.0.1:1/v1")
    assert Endpoint("vllm-2", Wire.OPENAI_RESPONSES, url, None).name == "vllm-2"
    with pytest.raises(SetupError, match="label"):
        Endpoint(label, Wire.OPENAI_RESPONSES, url, None)


@pytest.mark.parametrize("variable", ["openai_api_key", "1KEY", "KEY-A", ""])
def test_a_key_variable_name_is_upper_case(monkeypatch, variable):
    monkeypatch.setenv(variable or "UNUSED", KEY)
    with pytest.raises(SetupError, match="variable name"):
        Endpoint("local", Wire.OPENAI_RESPONSES, BaseURL.parse("http://127.0.0.1:1/v1"),
                 variable)


ENDPOINT = "local=openai-responses,http://127.0.0.1:1/v1"


def test_endpoint_headers_are_parsed_in_order():
    local = endpoints([ENDPOINT + ",key=TEST_LLM_KEY,header=Copilot-Integration-Id:"
                       "copilot-developer-cli,header=X-Tag:a=b:c"])["local"]
    assert local.headers == (("Copilot-Integration-Id", "copilot-developer-cli"),
                             ("X-Tag", "a=b:c"))


@pytest.mark.parametrize("header", [
    "X-Tag", ":v", "X Tag:v", "X(Tag):v", "X-Tag:", "X-Tag:a b", "X-Tag:a\rb", "X-Tag:a\nb",
    "X-Tag:a\tb", "X-Tag:caf\u00e9", "X-T\u00e4g:v",
], ids=["no-colon", "no-name", "space-in-name", "separator-in-name", "no-value",
        "space-in-value", "cr", "lf", "tab", "non-ascii-value", "non-ascii-name"])
def test_a_bad_endpoint_header_names_the_endpoint_and_quotes_nothing(header):
    with pytest.raises(RunError, match="endpoint 1: a header= field is") as err:
        endpoints([f"{ENDPOINT},header={header}"])
    assert header not in str(err.value) and "Tag" not in str(err.value)


@pytest.mark.parametrize("name", [
    "Authorization", "authorization", "CONTENT-TYPE", "Content-Length", "Host", "Connection",
    "user-agent", "Accept-Encoding", "Anthropic-Version", "anthropic-workspace-id",
    # Framing, encoding and connection controls the transport does not implement.
    "Transfer-Encoding", "content-encoding", "TE", "Trailer", "Upgrade", "Keep-Alive",
    "Proxy-Connection", "Expect",
    # urllib moves it to the proxy's CONNECT, sent in plain text before TLS.
    "proxy-Authorization"])
def test_an_endpoint_header_cannot_replace_or_repeat_one_the_transport_or_a_wire_sets(name):
    with pytest.raises(RunError, match="endpoint 1: .*the transport or the wire sets them"):
        endpoints([f"{ENDPOINT},header={name}:v"])


def test_an_endpoint_header_name_given_twice_in_any_case_is_an_error():
    with pytest.raises(RunError, match="endpoint 1: .*more than once"):
        endpoints([f"{ENDPOINT},header=X-Tag:a,header=x-tag:b"])


def test_endpoint_headers_are_sent_on_every_attempt_and_named_not_valued(monkeypatch):
    monkeypatch.setenv("TEST_LLM_KEY", KEY)
    endpoint = Endpoint("local", Wire.OPENAI_RESPONSES, BaseURL.parse("http://127.0.0.1:1/v1"),
                        "TEST_LLM_KEY", headers=(("Copilot-Integration-Id", "cli"),))
    keyring = Keyring()
    keyring.load("TEST_LLM_KEY")
    busy = Reply(503, b"{}")
    with Server([busy, ANSWER]) as server:
        client = Client(dataclasses.replace(endpoint, base_url=BaseURL.parse(server.url)),
                        "test-model", keyring, Attempts(), sleep=lambda seconds: None)
        assert client.call("system", "user", parse_skills).kind is Kind.ANSWER
    assert [r.headers.get("copilot-integration-id") for r in server.requests] == ["cli", "cli"]
    assert server.requests[1].headers["authorization"] == f"Bearer {KEY}"
    assert client.header_names == ("Authorization", "Content-Type", "Copilot-Integration-Id")
    assert "cli" not in repr(client.endpoint) + repr(client)


# TLS

@pytest.fixture(scope="module")
def certs(tmp_path_factory) -> Certs:
    if needs_openssl.args[0]:
        pytest.skip(needs_openssl.kwargs["reason"])
    return make_certs(tmp_path_factory.mktemp("certs"))


@needs_openssl
def test_tls_to_a_trusted_certificate_with_a_matching_name_works(certs, monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", str(certs.ca))
    with Server([ANSWER], tls=certs.server) as server:
        outcome = call(f"https://localhost:{server.port}/v1", monkeypatch)
    assert outcome.kind is Kind.ANSWER


@needs_openssl
def test_an_untrusted_certificate_fails_and_is_not_retried(certs, monkeypatch):
    attempts, waits = Attempts(), []
    with Server([ANSWER], tls=certs.server) as server:
        with pytest.raises(TransportError, match="TLS"):
            call(f"https://localhost:{server.port}/v1", monkeypatch, attempts=attempts,
                 waits=waits, retries=3)
    assert server.requests == []
    assert (attempts.sent, waits) == (1, [])


@needs_openssl
def test_a_certificate_for_another_name_fails_and_is_not_retried(certs, monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", str(certs.ca))
    attempts = Attempts()
    with Server([ANSWER], tls=certs.server) as server:  # the certificate names localhost only
        with pytest.raises(TransportError, match="TLS"):
            call(f"https://127.0.0.1:{server.port}/v1", monkeypatch, attempts=attempts)
    assert server.requests == []
    assert attempts.sent == 1


@needs_openssl
def test_the_call_deadline_bounds_slow_headers_over_tls(certs, monkeypatch, socket_waits):
    monkeypatch.setenv("SSL_CERT_FILE", str(certs.ca))
    # RawServer listens on 127.0.0.1 only, and on Windows a refused connect to ::1 (the first
    # address of localhost there) takes seconds of the deadline.
    lookup = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [
        address for address in lookup(*args, **kwargs) if address[0] == socket.AF_INET])
    with RawServer(_drip_headers, tls=certs.server) as server:
        started = time.monotonic()
        with pytest.raises(TransportError, match="deadline"):
            call(f"https://localhost:{server.port}/v1", monkeypatch, retries=0,
                 call_deadline=1.0, timeout=5)
    assert time.monotonic() - started < 3
    assert server.connections == 1


# Redirects

@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_is_refused_and_the_key_never_reaches_the_second_host(monkeypatch, status):
    with Server([ANSWER]) as other:
        with Server([Reply(status, b"", headers={"Location": other.url + "/v1/responses"})]
                    ) as first:
            with pytest.raises(TransportError, match=str(status)):
                call(first.url + "/v1", monkeypatch, retries=3)
    assert len(first.requests) == 1
    assert other.requests == []


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("location", ["http://[{key}]/v1", "http://[{key}/v1", "x-{key}:y"],
                         ids=["bracketed-host", "open-bracket", "other-scheme"])
def test_a_redirect_whose_location_cannot_be_read_is_refused_without_quoting_it(monkeypatch,
                                                                              status, location):
    with Server([Reply(status, b"", headers={"Location": location.format(key=KEY)})] * 4
                ) as server:
        with pytest.raises(TransportError, match=f"HTTP {status} redirect refused") as err:
            call(server.url + "/v1", monkeypatch, retries=3)
    assert KEY not in _everything_about(err.value)
    assert len(server.requests) == 1


# Proxies

def test_a_remote_endpoint_goes_through_the_https_proxy_with_connect(monkeypatch):
    with RefusingProxy() as proxy:
        monkeypatch.setenv("HTTPS_PROXY", proxy.url)
        with pytest.raises(TransportError):
            call("https://api.example.test/v1", monkeypatch, retries=0)
    (connect,) = proxy.requests
    assert connect.path == "api.example.test:443"
    # TLS runs end to end: the key would travel only inside the tunnel.
    assert "authorization" not in connect.headers


def test_the_tunnel_names_the_host_lower_cased_as_it_was_checked(monkeypatch):
    with RefusingProxy() as proxy:
        monkeypatch.setenv("HTTPS_PROXY", proxy.url)
        with pytest.raises(TransportError):
            call("https://API.Example.Test/v1", monkeypatch, retries=0)
    (connect,) = proxy.requests
    assert (connect.path, connect.headers["host"]) == ("api.example.test:443",) * 2


def test_a_key_in_the_endpoint_host_in_any_case_is_refused_before_any_connection(monkeypatch):
    key = f"sk-MiXeD-{CANARY}-9"
    with RefusingProxy() as proxy:
        monkeypatch.setenv("HTTPS_PROXY", proxy.url)
        with pytest.raises(SetupError, match="holds a key") as err:
            client = _echo_client(f"https://{key}.example.test/v1", key, monkeypatch, [])
            client.call("system", "user", parse_skills)
    assert proxy.requests == []
    assert _leaks(_everything_about(err.value, with_locals=False), key) == []


@needs_openssl
@pytest.mark.parametrize("status", [200, 204])
def test_a_proxy_tunnel_opened_with_any_2xx_carries_the_call(certs, monkeypatch, status):
    monkeypatch.setenv("SSL_CERT_FILE", str(certs.ca))
    with Server([ANSWER], tls=certs.server) as server, TunnelProxy(status, server.port) as proxy:
        monkeypatch.setenv("HTTPS_PROXY", proxy.url)
        outcome = call("https://api.example.test/v1", monkeypatch, retries=0)
    assert outcome.kind is Kind.ANSWER
    assert (len(proxy.requests), len(server.requests)) == (1, 1)


def test_no_proxy_is_honoured_for_a_remote_endpoint(monkeypatch):
    with RefusingProxy() as proxy:
        monkeypatch.setenv("HTTPS_PROXY", proxy.url)
        monkeypatch.setenv("NO_PROXY", "api.example.test")
        with pytest.raises(TransportError):  # direct, so the network guard stops it
            call("https://api.example.test/v1", monkeypatch, retries=0)
    assert proxy.requests == []


@pytest.mark.parametrize("proxy", [
    "https://127.0.0.1:3128", "socks5://127.0.0.1:1080", "127.0.0.1:3128",
    "socks5://user:hunter2@127.0.0.1:1080", "http://user:pw@127.0.0.1:3128?token=hunter2",
    "http://127.0.0.1:3128#hunter2", "http://[hunter2]:3128", "http://user:hunter2@[::1",
    "http://127.0.0.1:hunter2", "http://", "http://:3128",
    # Credentials would go to the proxy in plain text, before the TLS tunnel starts.
    "http://user:hunter2@127.0.0.1:3128", "http://hunter2@127.0.0.1:3128"])
def test_a_proxy_url_that_is_not_an_http_host_is_an_error_that_does_not_quote_it(monkeypatch,
                                                                                    proxy):
    monkeypatch.setenv("HTTPS_PROXY", proxy)
    with pytest.raises(SetupError, match="proxy") as err:
        make_client("https://api.example.test/v1", monkeypatch)
    assert "hunter2" not in _everything_about(err.value)


@pytest.mark.parametrize("status", [400, 403, 407])
def test_a_proxy_that_refuses_the_tunnel_with_a_status_not_retried_is_not_retried(monkeypatch,
                                                                                status):
    attempts, waits = Attempts(), []
    with RefusingProxy(status) as proxy:
        monkeypatch.setenv("HTTPS_PROXY", proxy.url)
        with pytest.raises(TransportError, match=f"proxy refused the tunnel with HTTP {status}") \
                as err:
            call("https://api.example.test/v1", monkeypatch, attempts=attempts, waits=waits,
                 retries=3)
    # A proxy's 400 is not the provider's rejection of the request: no command keeps it.
    assert not isinstance(err.value, BadRequest)
    assert len(proxy.requests) == attempts.sent == 1
    assert waits == []


def test_a_proxy_that_refuses_the_tunnel_with_a_retried_status_is_retried(monkeypatch):
    attempts, waits = Attempts(), []
    with RefusingProxy(503) as proxy:
        monkeypatch.setenv("HTTPS_PROXY", proxy.url)
        with pytest.raises(TransportError, match="503"):
            call("https://api.example.test/v1", monkeypatch, attempts=attempts, waits=waits,
                 retries=1)
    assert len(proxy.requests) == attempts.sent == 2
    assert waits == [1]


@pytest.mark.parametrize("retry_after, connects, waits, error", [
    ("3", 2, [3], "503"), ("999", 1, [], "Retry-After")], ids=["short", "over-max-wait"])
def test_a_proxy_refusal_honours_its_retry_after(monkeypatch, retry_after, connects, waits,
                                                 error):
    attempts, slept = Attempts(), []
    with RefusingProxy(503, {"Retry-After": retry_after}) as proxy:
        monkeypatch.setenv("HTTPS_PROXY", proxy.url)
        with pytest.raises(TransportError, match=error):
            call("https://api.example.test/v1", monkeypatch, attempts=attempts, waits=slept,
                 retries=1, max_wait=5)
    assert len(proxy.requests) == attempts.sent == connects
    assert slept == waits


@pytest.mark.parametrize("no_proxy", ["api.example.test", "*", ".example.test"])
def test_a_proxy_that_no_proxy_bypasses_is_not_checked(monkeypatch, no_proxy):
    monkeypatch.setenv("HTTPS_PROXY", "socks5://127.0.0.1:1080")
    monkeypatch.setenv("NO_PROXY", no_proxy)
    with pytest.raises(TransportError, match="connection error"):  # direct: the guard stops it
        call("https://api.example.test/v1", monkeypatch, retries=0)


def test_a_loopback_endpoint_ignores_proxy_settings(monkeypatch):
    with RefusingProxy() as proxy, Server([ANSWER]) as server:
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            monkeypatch.setenv(name, proxy.url)
        assert call(server.url + "/v1", monkeypatch).kind is Kind.ANSWER
    assert proxy.requests == []
    assert len(server.requests) == 1


# Retries

@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504, 529])
def test_a_retryable_status_is_retried_with_exponential_backoff(monkeypatch, status):
    error = Reply(status, recorded("anthropic/overloaded-error"))
    waits = []
    with Server([error, error, ANSWER]) as server:
        assert call(server.url + "/v1", monkeypatch, waits=waits).kind is Kind.ANSWER
    assert len(server.requests) == 3
    assert waits == [1, 2]


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 413, 422])
def test_another_status_is_not_retried(monkeypatch, status):
    waits = []
    with Server([Reply(status, b'{"error": {"message": "bad"}}'), ANSWER]) as server:
        with pytest.raises(TransportError, match=str(status)) as err:
            call(server.url + "/v1", monkeypatch, waits=waits)
    # Only the endpoint's 400 is a BadRequest, which security --judge keeps as the call's
    # outcome.
    assert isinstance(err.value, BadRequest) == (status == 400)
    assert len(server.requests) == 1
    assert waits == []


# The body of a 422 that a content filter sends: OpenAI's error object, with the code its API
# docs list for "Safety systems blocked the request".
FLAGGED = {"error": {"message": "This content was flagged for possible cybersecurity risk.",
                     "code": "cyber_policy"}}
CODE_ONLY = {"error": {"code": "cyber_policy"}}


def _padded(body: dict, size: int) -> bytes:
    """`body` as JSON, padded with spaces to `size` bytes."""
    data = json.dumps(body).encode()
    return data + b" " * (size - len(data))


@pytest.mark.parametrize("body", [FLAGGED, CODE_ONLY, _padded(CODE_ONLY, 64 * 1024)],
                         ids=["with-message", "code-only", "64-kib"])
@pytest.mark.parametrize("wire", list(Wire))
def test_a_422_for_content_flagged_by_a_cyber_policy_is_a_refusal_sent_once(monkeypatch, wire,
                                                                           body):
    waits = []
    with Server([Reply(422, body), ANSWER]) as server:
        outcome = call(server.url + "/v1", monkeypatch, waits=waits, wire=wire)
    assert (outcome.kind, outcome.text, outcome.value, outcome.model) == (
        Kind.REFUSAL, "", None, None)
    assert outcome.usage == Usage(None, None)
    assert len(server.requests) == 1 and waits == []


# The body of the GitHub Copilot API's 403 when the model's provider refused the request, as
# received (with Content-Type text/plain): the code alone is not a refusal's, the message is.
PROVIDER_REFUSED = (b'{"error":{"message":"The model provider refused this request: I\'m sorry, '
                    b'I can\'t help with that request.","code":"forbidden"}}\n')
TEXT_PLAIN = {"Content-Type": "text/plain; charset=utf-8"}


@pytest.mark.parametrize("body", [PROVIDER_REFUSED,
                                  _padded(json.loads(PROVIDER_REFUSED), 64 * 1024)],
                         ids=["as-received", "64-kib"])
@pytest.mark.parametrize("wire", list(Wire))
def test_a_403_whose_body_says_the_model_provider_refused_is_a_refusal_sent_once(monkeypatch,
                                                                                wire, body):
    waits = []
    with Server([Reply(403, body, TEXT_PLAIN), ANSWER]) as server:
        outcome = call(server.url + "/v1", monkeypatch, waits=waits, wire=wire)
    assert (outcome.kind, outcome.text, outcome.value, outcome.model) == (
        Kind.REFUSAL, "", None, None)
    assert outcome.usage == Usage(None, None)
    assert len(server.requests) == 1 and waits == []


@pytest.mark.parametrize("status, body", [
    (422, {"error": {**FLAGGED["error"], "code": "invalid_request_error"}}),
    (422, {"error": {"message": FLAGGED["error"]["message"]}}),
    (422, {"error": {"type": "cyber_policy"}}),
    (422, {"error": "cyber_policy"}),
    (422, {"code": "cyber_policy"}),
    (422, [FLAGGED]),
    (422, b"cyber_policy"),
    (422, _padded(CODE_ONLY, 64 * 1024 + 1)),
    # A name given twice is ambiguous: json.loads would keep the last.
    (422, b'{"error": {"code": "invalid_request_error", "code": "cyber_policy"}}'),
    (422, b'{"error": {"code": "cyber_policy", "code": "invalid_request_error"}}'),
    (422, b'{"error": {"code": "x"}, "error": {"code": "cyber_policy"}}'),
    (422, b'{"error": {"code": "cyber_policy"}, "error": {"code": "x"}}'),
    (400, FLAGGED), (403, FLAGGED), (500, FLAGGED),
    # A 403's refusal needs both its code and its message's opening words; another status
    # with that body is an error.
    (403, PROVIDER_REFUSED.replace(b'"forbidden"', b'"forbidden_request"')),
    (403, PROVIDER_REFUSED.replace(b"The model provider refused", b"The account refused")),
    (403, PROVIDER_REFUSED.replace(b'"The model', b'"Note: The model')),
    (403, PROVIDER_REFUSED.replace(b"this request:", b"this requester's credentials:")),
    (403, b'{"error":{"message":"The model provider refused this request","code":"forbidden"}}'),
    (403, b'{"error":{"code":"forbidden"}}'),
    (403, b'{"error":"forbidden"}'),
    (403, b"forbidden\n"),
    (403, b'{"error":{"message":"The model provider refused this request: no.","code":"other",'
          b'"code":"forbidden"}}'),
    (403, _padded(json.loads(PROVIDER_REFUSED), 64 * 1024 + 1)),
    (400, PROVIDER_REFUSED), (422, PROVIDER_REFUSED), (500, PROVIDER_REFUSED),
], ids=["other-code", "message-only", "type-not-code", "error-not-object", "code-outside-error",
        "not-an-object", "not-json", "over-64-kib", "code-twice", "code-twice-reversed",
        "error-twice", "error-twice-reversed", "400", "403", "500", "403-other-code",
        "403-other-message", "403-message-not-first", "403-requester", "403-no-reason",
        "403-code-only", "403-error-string",
        "403-text", "403-code-twice", "403-over-64-kib", "400-provider-refused",
        "422-provider-refused", "500-provider-refused"])
def test_any_other_error_status_or_body_stays_an_error(monkeypatch, status, body):
    replies = [Reply(status, body)] * 4 + [ANSWER]
    with Server(replies) as server:
        with pytest.raises(TransportError, match=f"HTTP {status}"):
            call(server.url + "/v1", monkeypatch)


@pytest.mark.parametrize("value", ["7", "7 \t"])  # HTTP's optional whitespace is SP and HTAB
def test_retry_after_in_seconds_replaces_the_backoff(monkeypatch, value):
    waits = []
    busy = Reply(429, b"{}", headers={"Content-Type": "application/json", "Retry-After": value})
    with Server([busy, ANSWER]) as server:
        assert call(server.url + "/v1", monkeypatch, waits=waits).kind is Kind.ANSWER
    assert waits == [7]


def test_retry_after_as_an_http_date_replaces_the_backoff(monkeypatch):
    waits = []
    when = email.utils.formatdate(time.time() + 30, usegmt=True)
    busy = Reply(429, b"{}", headers={"Content-Type": "application/json", "Retry-After": when})
    with Server([busy, ANSWER]) as server:
        assert call(server.url + "/v1", monkeypatch, waits=waits).kind is Kind.ANSWER
    (wait,) = waits
    assert 27 <= wait <= 30  # the date has whole seconds


@pytest.fixture
def local_time_not_utc():
    """Local time five hours behind UTC, where the platform can switch zones (not Windows)."""
    if not hasattr(time, "tzset"):
        yield
        return
    old = os.environ.get("TZ")
    os.environ["TZ"] = "EST+05"
    time.tzset()
    try:
        yield
    finally:
        if old is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = old
        time.tzset()


def test_retry_after_as_an_asctime_date_is_read_as_gmt(monkeypatch, local_time_not_utc):
    waits = []
    when = time.asctime(time.gmtime(time.time() + 30))  # such as 'Sun Nov  6 08:49:37 1994'
    busy = Reply(429, b"{}", headers={"Content-Type": "application/json", "Retry-After": when})
    with Server([busy, ANSWER]) as server:
        assert call(server.url + "/v1", monkeypatch, waits=waits).kind is Kind.ANSWER
    (wait,) = waits
    assert 27 <= wait <= 30


def test_retry_after_as_an_rfc_850_date_replaces_the_backoff(monkeypatch):
    waits = []
    when = time.strftime("%A, %d-%b-%y %H:%M:%S GMT", time.gmtime(time.time() + 30))
    busy = Reply(429, b"{}", headers={"Content-Type": "application/json", "Retry-After": when})
    with Server([busy, ANSWER]) as server:
        assert call(server.url + "/v1", monkeypatch, waits=waits).kind is Kind.ANSWER
    (wait,) = waits
    assert 27 <= wait <= 30


def test_an_rfc_850_date_over_50_years_ahead_is_in_the_past_century(monkeypatch):
    # RFC 9110 compares the whole timestamp: an hour past 50 years ahead, in the same year.
    ahead = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)
    if (ahead.month, ahead.day) == (2, 29):  # no such day 50 years on
        ahead += datetime.timedelta(days=1)
    when = ahead.strftime(f"Monday, %d-%b-{(ahead.year + 50) % 100:02d} %H:%M:%S GMT")
    waits = []
    busy = Reply(429, b"{}", headers={"Content-Type": "application/json", "Retry-After": when})
    with Server([busy, ANSWER]) as server:
        assert call(server.url + "/v1", monkeypatch, waits=waits).kind is Kind.ANSWER
    assert waits == [0]


@pytest.mark.parametrize("value", [
    "\u00b2", "\u0663", "1.5", "-1", "soon", "", "\u00a03\u00a0",
    # Not one of the three HTTP date formats: no weekday or zone, a numeric zone, a bad day.
    "01 Jan 2050 01:00:00", "Sat, 01 Jan 2050 01:00:00 +0000", "Mon, 31 Feb 2050 01:00:00 GMT",
    "Sat, 01 Jan 2050 01:00:00 GMT trailing"])
def test_a_retry_after_that_is_not_ascii_seconds_or_a_date_falls_back_to_the_backoff(
        monkeypatch, value):
    waits = []
    busy = Reply(503, b"{}", headers={"Content-Type": "application/json", "Retry-After": value})
    with Server([busy, ANSWER]) as server:
        assert call(server.url + "/v1", monkeypatch, waits=waits).kind is Kind.ANSWER
    assert waits == [1]


def test_the_backoff_is_capped_by_max_wait(monkeypatch):
    waits = []
    with Server([Reply(500, b"{}")] * 8 + [ANSWER]) as server:
        call(server.url + "/v1", monkeypatch, waits=waits, retries=8, max_wait=5)
    assert waits == [1, 2, 4, 5, 5, 5, 5, 5]


def test_a_long_run_of_retries_keeps_the_backoff_at_max_wait(monkeypatch):
    def refused(self, address):
        raise ConnectionRefusedError("refused")
    # Refused at once: a refused connect to loopback takes seconds on Windows.
    monkeypatch.setattr(socket.socket, "connect", refused)
    attempts, waits = Attempts(), []
    # 2.0 ** 1024 does not fit in a float: the backoff must stop growing before that.
    with pytest.raises(TransportError, match="1101 attempts"):
        call("http://127.0.0.1:1/v1", monkeypatch, attempts=attempts, waits=waits,
             retries=1100, max_wait=0)
    assert attempts.sent == 1101
    assert waits == [0] * 1100


def test_retry_after_in_the_past_waits_nothing(monkeypatch):
    waits = []
    when = email.utils.formatdate(time.time() - 60, usegmt=True)
    busy = Reply(503, b"{}", headers={"Content-Type": "application/json", "Retry-After": when})
    with Server([busy, ANSWER]) as server:
        call(server.url + "/v1", monkeypatch, waits=waits)
    assert waits == [0]


def test_retry_after_beyond_max_wait_fails_the_call(monkeypatch):
    waits = []
    busy = Reply(429, b"{}", headers={"Content-Type": "application/json", "Retry-After": "121"})
    with Server([busy, ANSWER]) as server:
        with pytest.raises(TransportError, match="Retry-After"):
            call(server.url + "/v1", monkeypatch, waits=waits, max_wait=120)
    assert len(server.requests) == 1
    assert waits == []


def test_a_call_out_of_retries_fails_after_retries_plus_one_attempts(monkeypatch):
    attempts, waits = Attempts(), []
    with Server([Reply(500, b"{}")] * 5) as server:
        with pytest.raises(TransportError, match="500"):
            call(server.url + "/v1", monkeypatch, attempts=attempts, waits=waits, retries=2)
    assert len(server.requests) == attempts.sent == 3
    assert waits == [1, 2]


def test_a_connection_error_is_retried(monkeypatch):
    with socket.socket() as s:  # a port that nothing listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    attempts, waits = Attempts(), []
    with pytest.raises(TransportError):
        call(f"http://127.0.0.1:{port}/v1", monkeypatch, attempts=attempts, waits=waits,
             retries=2)
    assert (attempts.sent, waits) == (3, [1, 2])


def test_a_connection_error_names_its_type_not_its_text(monkeypatch):
    def reset(self, address):
        raise ConnectionResetError(errno.ECONNRESET, "reset after the peer sent q7zcanary")
    monkeypatch.setattr(socket.socket, "connect", reset)
    with pytest.raises(TransportError, match="connection error: ConnectionResetError") as err:
        call("http://127.0.0.1:1/v1", monkeypatch, retries=0)
    assert "q7zcanary" not in str(err.value)


def test_the_network_guard_stops_any_remote_connection(monkeypatch):
    with pytest.raises(OSError, match="test guard"):
        socket.create_connection(("api.openai.com", 443), timeout=1)
    with socket.socket() as s, pytest.raises(OSError, match="test guard"):
        s.connect_ex(("192.0.2.1", 443))
    with pytest.raises(TransportError):
        call("https://api.openai.com/v1", monkeypatch, retries=0)


# Deadlines and size caps

TICK = 0.05  # seconds; Windows' default clock tick is 15.6 ms


@pytest.fixture(params=["on-time", "a-tick-early"])
def socket_waits(request, monkeypatch):
    """Windows ends a socket wait by its clock tick, so a wait can end up to one tick before
    the time it was given, as the monotonic clock reads it. The "a-tick-early" case makes every
    socket wait end so, on any system, with a tick long enough that the clock still reads
    before the deadline when the error reaches the transport."""
    if request.param == "a-tick-early":
        settimeout = socket.socket.settimeout

        def early(self, seconds):
            settimeout(self, seconds if not seconds else max(seconds - TICK, seconds / 2))
        monkeypatch.setattr(socket.socket, "settimeout", early)


def test_a_slow_body_past_the_call_deadline_is_closed_and_retried_as_a_timeout(monkeypatch,
                                                                               socket_waits):
    slow = Reply(body=b" " * 200 + b"{}", drip=0.05)  # 10 seconds of body
    attempts, waits = Attempts(), []
    started = time.monotonic()
    with Server([slow, slow]) as server:
        with pytest.raises(TransportError, match="deadline"):
            call(server.url + "/v1", monkeypatch, attempts=attempts, waits=waits, retries=1,
                 call_deadline=0.5, timeout=5)
    assert time.monotonic() - started < 5
    assert (attempts.sent, waits) == (2, [1])


def test_a_reply_body_over_4_mib_is_a_protocol_error(monkeypatch):
    big = Reply(body=b'{"pad": "' + b"x" * (4 * 1024 * 1024) + b'"}')
    with Server([big, big]) as server:
        with pytest.raises(ProtocolError, match="4 MiB"):
            call(server.url + "/v1", monkeypatch)
    assert len(server.requests) == 1


@pytest.mark.parametrize("status", [429, 503])
def test_a_retryable_status_with_an_error_body_over_64_kib_is_still_retried(monkeypatch, status):
    big = Reply(status, b"<html>" + b"x" * (1024 * 1024))
    waits = []
    with Server([big, ANSWER]) as server:
        assert call(server.url + "/v1", monkeypatch, waits=waits).kind is Kind.ANSWER
    assert len(server.requests) == 2
    assert waits == [1]


def test_a_redirect_is_refused_without_reading_its_body(monkeypatch):
    big = Reply(302, b"x" * (1024 * 1024), headers={"Location": "http://127.0.0.1:1/"})
    with Server([big]) as server:
        with pytest.raises(TransportError, match="redirect"):
            call(server.url + "/v1", monkeypatch)


@pytest.mark.parametrize("status", [201, 202, 204])
def test_a_2xx_other_than_200_is_a_protocol_error(monkeypatch, status):
    reply = Reply(status, b"" if status == 204 else recorded("openai-responses/answer"))
    with Server([reply] * 4) as server:
        with pytest.raises(ProtocolError, match=str(status)):
            call(server.url + "/v1", monkeypatch)
    assert len(server.requests) == 1


def test_a_reply_cut_short_of_its_content_length_is_a_connection_error(monkeypatch):
    body = json.dumps(recorded("openai-responses/answer")).encode()

    def serve(connection):
        connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                           b"Content-Length: %d\r\n\r\n" % (len(body) + 10) + body)

    with RawServer(serve) as server:
        with pytest.raises(TransportError, match="connection"):
            call(server.url + "/v1", monkeypatch, retries=0)


def _chunked(body: bytes, size: int = 100) -> bytes:
    """`body` in chunks of `size` bytes, the first with a chunk extension, and the last chunk."""
    pieces = [body[i:i + size] for i in range(0, len(body), size)]
    return b"".join(b"%x%s\r\n%s\r\n" % (len(piece), b";ext=1" if i == 0 else b"", piece)
                    for i, piece in enumerate(pieces)) + b"0\r\n\r\n"


CHUNKED_HEAD = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                b"Transfer-Encoding: chunked\r\n\r\n")


@pytest.mark.parametrize("trailer", [b"", b"X-Trailer: 1\r\n", b"X-Empty:\r\nX-Tab:\t\xe9 1\t\r\n"],
                         ids=["no-trailer", "trailer", "empty-and-obs-text-trailers"])
def test_a_chunked_reply_in_many_chunks_is_read_whole(monkeypatch, trailer):
    body = json.dumps(recorded("openai-responses/answer")).encode()
    with RawServer(lambda connection: connection.sendall(
            CHUNKED_HEAD + _chunked(body)[:-2] + trailer + b"\r\n")) as server:
        assert call(server.url + "/v1", monkeypatch).kind is Kind.ANSWER
    assert server.connections == 1


def _padded_answer(size: int) -> bytes:
    """The recorded answer, padded with JSON whitespace to `size` bytes."""
    body = json.dumps(recorded("openai-responses/answer")).encode()
    return body + b" " * (size - len(body))


@pytest.mark.parametrize("extra", [0, 1], ids=["4-mib", "one-byte-over"])
def test_the_size_cap_counts_the_decoded_body_of_a_chunked_reply(monkeypatch, extra):
    # In 4 KiB chunks the framing adds about 8 KiB: a 4 MiB body arrives as more than 4 MiB.
    body = _chunked(_padded_answer(4 * 1024 * 1024 + extra), 4096)
    attempts = Attempts()
    with RawServer(lambda connection: connection.sendall(CHUNKED_HEAD + body)) as server:
        if extra:
            with pytest.raises(ProtocolError, match="4 MiB"):
                call(server.url + "/v1", monkeypatch, attempts=attempts)
        else:
            assert call(server.url + "/v1", monkeypatch, attempts=attempts).kind is Kind.ANSWER
    assert (attempts.sent, server.connections) == (1, 1)


@pytest.mark.parametrize("size_line", [b"zz\r\n", b"-5\r\n", b"0x10\r\n", b"1_0\r\n", b"\r\n",
                                       b"64\n"],
                         ids=["not-hex", "negative", "0x-prefix", "underscore", "empty",
                              "no-cr"])
def test_a_chunk_size_that_is_not_hexadecimal_is_a_protocol_error_sent_once(monkeypatch,
                                                                            size_line):
    # The whole line arrived: sending the request again would be answered the same way.
    body = _chunked(json.dumps(recorded("openai-responses/answer")).encode())
    attempts = Attempts()
    with RawServer(lambda connection: connection.sendall(
            CHUNKED_HEAD + body[:body.index(b"\r\n") + 2 + 100 + 2] + size_line)) as server:
        with pytest.raises(ProtocolError, match="breaks HTTP"):
            call(server.url + "/v1", monkeypatch, attempts=attempts)
    assert (attempts.sent, server.connections) == (1, 1)


@pytest.mark.parametrize("end", [b"XX", b"\n\n", b"\r\r"])
def test_chunk_data_not_ended_by_crlf_is_a_protocol_error_sent_once(monkeypatch, end):
    body = _chunked(json.dumps(recorded("openai-responses/answer")).encode())
    data_end = body.index(b"\r\n") + 2 + 100  # the end of the first chunk's data
    attempts = Attempts()
    with RawServer(lambda connection: connection.sendall(
            CHUNKED_HEAD + body[:data_end] + end + body[data_end + 2:])) as server:
        with pytest.raises(ProtocolError, match="breaks HTTP"):
            call(server.url + "/v1", monkeypatch, attempts=attempts)
    assert (attempts.sent, server.connections) == (1, 1)


# The whole answer and the last chunk's size line, with no trailer section after them.
LAST_CHUNK = _chunked(json.dumps(recorded("openai-responses/answer")).encode())[:-2]


@pytest.mark.parametrize("cut", [
    b"64;ext=1\r\n" + b"x" * 10, b"64;ext=1\r\n" + b"x" * 100 + b"\r",
    b"64;ext=1\r\n" + b"x" * 100 + b"\r\n", b"6", LAST_CHUNK, LAST_CHUNK + b"\r",
    LAST_CHUNK + b"X-Trailer: 1", LAST_CHUNK + b"X-Trailer: 1\r\n"],
    ids=["in-a-chunk", "in-a-chunk-end", "before-a-size-line", "in-a-size-line",
         "after-the-last-chunk", "in-the-last-crlf", "in-a-trailer", "after-a-trailer"])
def test_a_chunked_reply_cut_short_is_a_connection_error_and_retried(monkeypatch, cut):
    attempts = Attempts()
    with RawServer(lambda connection: connection.sendall(CHUNKED_HEAD + cut)) as server:
        with pytest.raises(TransportError, match="connection error"):
            call(server.url + "/v1", monkeypatch, attempts=attempts, retries=1)
    assert (attempts.sent, server.connections) == (2, 2)


@pytest.mark.parametrize("end", [
    b"\n", b"X-Trailer: 1\n\r\n", b"X-Trailer: 1\r\n\n", b"X-Trailer: 1\r\n" * 101 + b"\r\n",
    b"not-a-field\r\n\r\n", b"not-a-field\r\n", b": 1\r\n\r\n", b"X Trailer: 1\r\n\r\n",
    b"X-Trailer: 1\rX-Other: 2\r\n\r\n", b"X-Trailer: \x001\r\n\r\n"],
    ids=["lf", "lf-after-a-trailer", "lf-at-the-end", "101-trailers", "not-a-field",
         "not-a-field-then-close", "no-name", "space-in-name", "bare-cr-in-value", "nul-in-value"])
def test_a_trailer_section_that_breaks_http_is_a_protocol_error_sent_once(monkeypatch, end):
    # The answer arrived whole, but so did a reply that is not HTTP: sent again, it would be
    # answered, and billed, the same way.
    attempts = Attempts()
    with RawServer(lambda connection: connection.sendall(CHUNKED_HEAD + LAST_CHUNK + end)
                   ) as server:
        with pytest.raises(ProtocolError, match="breaks HTTP"):
            call(server.url + "/v1", monkeypatch, attempts=attempts)
    assert (attempts.sent, server.connections) == (1, 1)


FRAMING = {
    "length-not-a-number": b"Content-Length: 12abc\r\n",
    "negative-length": b"Content-Length: -1\r\n",
    "two-lengths": b"Content-Length: 10\r\nContent-Length: 11\r\n",
    # http.client's int() takes at most 4300 digits; past that it reads to the close.
    "length-past-int-digits": b"Content-Length: " + b"1" * 5000 + b"\r\n",
    "length-and-chunked": b"Content-Length: 10\r\nTransfer-Encoding: chunked\r\n",
    # http.client looks only at the first Transfer-Encoding field, and only for 'chunked'.
    "chunked-twice": b"Transfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n",
    "chunked-then-identity": b"Transfer-Encoding: chunked\r\nTransfer-Encoding: identity\r\n",
    "chunked-chunked": b"Transfer-Encoding: chunked, chunked\r\n",
    "gzip": b"Transfer-Encoding: gzip\r\n",
    "chunked-and-space": b"Transfer-Encoding: chunked \r\n",
}


def _head_then_wait(head: bytes):
    """Serve `head` and no body until the client closes: a client that reads the body before
    it rejects the head waits for its socket timeout instead."""
    def serve(connection):
        connection.sendall(head)
        connection.recv(1)
    return serve


@pytest.mark.parametrize("wire", list(Wire))
@pytest.mark.parametrize("framing", [pytest.param(name, marks=pytest.mark.skipif(
    name == "length-past-int-digits" and not HAS_DIGIT_LIMIT,
    reason="this Python's int() has no digit limit")) for name in sorted(FRAMING)])
def test_a_reply_with_bad_framing_headers_is_a_protocol_error_before_its_body_is_read(
        monkeypatch, wire, framing, default_int_digit_limit):
    attempts = Attempts()
    with RawServer(_head_then_wait(_answer_head() + FRAMING[framing] + b"\r\n")) as server:
        started = time.monotonic()
        with pytest.raises(ProtocolError, match="framing"):
            call(server.url + "/v1", monkeypatch, attempts=attempts, wire=wire, timeout=5)
        assert time.monotonic() - started < 2.5  # not after a read of the body timed out
    assert (attempts.sent, server.connections) == (1, 1)


def test_a_422_refusal_with_a_number_past_the_int_digit_limit_is_still_a_refusal(
        monkeypatch, default_int_digit_limit):
    # Only error.code decides: a number elsewhere in the body, however long, does not.
    body = json.dumps({"id": 0, **CODE_ONLY}).encode().replace(b"0", b"1" * 4301)
    with Server([Reply(422, body)]) as server:
        assert call(server.url + "/v1", monkeypatch).kind is Kind.REFUSAL


@pytest.mark.parametrize("framing", [b"Content-Length: 65537\r\n", FRAMING["two-lengths"],
                                     FRAMING["length-and-chunked"]],
                         ids=["length-over-64-kib", "two-lengths", "length-and-chunked"])
def test_a_422_whose_head_rules_out_a_refusal_is_an_error_before_its_body_is_read(monkeypatch,
                                                                                 framing):
    head = b"HTTP/1.1 422 Unprocessable Content\r\nContent-Type: application/json\r\n"
    attempts = Attempts()
    with RawServer(_head_then_wait(head + framing + b"\r\n")) as server:
        started = time.monotonic()
        with pytest.raises(TransportError, match="HTTP 422"):
            call(server.url + "/v1", monkeypatch, attempts=attempts, timeout=5)
        assert time.monotonic() - started < 2.5  # not after a read of the body timed out
    assert (attempts.sent, server.connections) == (1, 1)


@pytest.mark.parametrize("head", [
    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nX-Pad: " + b"p" * 65536 + b"\r\n",
    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n" + b"X-Pad: p\r\n" * 101,
    b"HTTP/1.1 OK\r\n",
    b"HTTX/1.1 200 OK\r\n",
    b"HTTP/1.1 200 " + b"p" * 65536 + b"\r\n",
], ids=["long-header", "many-headers", "bad-status", "bad-version", "long-status-line"])
def test_a_reply_head_that_breaks_http_or_its_limits_is_not_sent_again(monkeypatch, head):
    # The request was sent whole and answered: sending it again would only bill it again.
    body = json.dumps(recorded("openai-responses/answer")).encode()
    with RawServer(lambda connection: connection.sendall(
            head + b"Content-Length: %d\r\n\r\n" % len(body) + body)) as server:
        with pytest.raises(ProtocolError):
            call(server.url + "/v1", monkeypatch, retries=1)
    assert server.connections == 1


def test_a_connection_closed_before_the_reply_is_retried(monkeypatch):
    with RawServer(lambda connection: None) as server:
        with pytest.raises(TransportError, match="connection error"):
            call(server.url + "/v1", monkeypatch, retries=1)
    assert server.connections == 2


def _answer_head() -> bytes:
    return b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"


def _drip_headers(connection):
    connection.sendall(_answer_head())
    drip(connection, b"X-Pad: " + b"p" * 300 + b"\r\n", 0.02)  # 6 seconds of headers


def _stall_before_eof(connection):
    # No Content-Length: the body ends when the connection closes, long after the deadline.
    connection.sendall(_answer_head() + b"\r\n")
    time.sleep(0.6)
    connection.sendall(json.dumps(recorded("openai-responses/answer")).encode())
    time.sleep(4)


@pytest.mark.parametrize("serve", [_drip_headers, _stall_before_eof],
                         ids=["slow-headers", "eof-after-deadline"])
def test_the_call_deadline_bounds_the_whole_attempt_by_wall_clock(monkeypatch, serve,
                                                                  socket_waits):
    attempts, waits = Attempts(), []
    started = time.monotonic()
    with RawServer(serve) as server:
        with pytest.raises(TransportError, match="deadline"):
            call(server.url + "/v1", monkeypatch, attempts=attempts, waits=waits, retries=1,
                 call_deadline=1.0, timeout=5)
    assert time.monotonic() - started < 3.5
    assert (attempts.sent, waits) == (2, [1])


def test_a_socket_timeout_shorter_than_the_time_left_is_not_the_deadline(monkeypatch,
                                                                         socket_waits):
    # The read was given the per-operation timeout, not the time left before the deadline, so
    # its timeout is a connection error, also when the wait ends early.
    with RawServer(_head_then_wait(b"")) as server:
        with pytest.raises(TransportError) as err:
            call(server.url + "/v1", monkeypatch, retries=0, call_deadline=5, timeout=0.05)
    assert "connection error: TimeoutError" in str(err.value)
    assert "deadline" not in str(err.value)


@pytest.mark.parametrize("head, match", [
    (b"HTTP/1.1 400 Bad Request\r\n", "HTTP 400"),
    (b"HTTP/1.1 422 Unprocessable Content\r\n", "HTTP 422"),
    (b"HTTP/1.1 429 Too Many Requests\r\nRetry-After: 999\r\n", "Retry-After"),
], ids=["400", "422-read-to-the-deadline", "429-retry-after-over-max-wait"])
def test_a_slow_error_body_does_not_change_what_its_status_decides(monkeypatch, head, match):
    answer = json.dumps(recorded("openai-responses/answer")).encode()
    served = []

    def serve(connection):
        served.append(1)
        if len(served) > 1:  # only a resent request gets here
            connection.sendall(_answer_head() + b"Content-Length: %d\r\n\r\n" % len(answer)
                               + answer)
            return
        connection.sendall(head + b"Content-Length: 300\r\n\r\n")
        drip(connection, b"e" * 300, 0.02)  # 6 seconds of an error body

    attempts, waits = Attempts(), []
    started = time.monotonic()
    with RawServer(serve) as server:
        with pytest.raises(TransportError, match=match):
            call(server.url + "/v1", monkeypatch, attempts=attempts, waits=waits, retries=1,
                 call_deadline=1.0, timeout=5)
    assert time.monotonic() - started < 3.5
    assert (server.connections, attempts.sent, waits) == (1, 1, [])


def _slow_connect(monkeypatch, seconds: float) -> None:
    """Make each connect take `seconds` before it starts, as a slow network would."""
    connect = socket.socket.connect

    def slow(self, address):
        time.sleep(seconds)
        return connect(self, address)
    monkeypatch.setattr(socket.socket, "connect", slow)


@pytest.mark.parametrize("scheme", ["http", "https"], ids=["upload", "tls-handshake"])
def test_the_call_deadline_bounds_an_upload_or_a_handshake_after_a_slow_connect(monkeypatch,
                                                                              scheme,
                                                                              socket_waits):
    # A listener that never accepts: the kernel takes the connection, then neither reads the
    # upload past its buffers nor answers a TLS hello.
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        client = make_client(f"{scheme}://127.0.0.1:{listener.getsockname()[1]}/v1",
                             monkeypatch, retries=0, call_deadline=2.0, timeout=30)
        _slow_connect(monkeypatch, 1.5)
        started = time.monotonic()
        with pytest.raises(TransportError, match="deadline"):
            client.call("x" * (32 * 1024 * 1024), "user", parse_skills)
        elapsed = time.monotonic() - started
    assert elapsed < 2.8  # the deadline, and not 1.5 seconds of connect plus a fresh 2


def test_the_call_deadline_bounds_a_slow_proxy_tunnel(monkeypatch, socket_waits):
    def serve(connection):
        drip(connection, b"HTTP/1.1 200 Connection established\r\nX-Pad: " + b"p" * 300,
             0.02)

    with RawServer(serve) as proxy:
        monkeypatch.setenv("HTTPS_PROXY", proxy.url)
        started = time.monotonic()
        with pytest.raises(TransportError, match="deadline"):
            call("https://api.example.test/v1", monkeypatch, retries=0, call_deadline=0.5,
                 timeout=5)
    assert time.monotonic() - started < 2.5
    assert proxy.connections == 1


@pytest.mark.parametrize("call_deadline, timeout, outcome, connects", [
    (0.2, 5, "deadline", 1), (5, 0.2, "answer", 2)], ids=["to-the-deadline", "per-operation"])
def test_a_connect_timeout_tries_the_next_address_only_before_the_deadline(
        monkeypatch, call_deadline, timeout, outcome, connects):
    # The first connect times out at once, as a wait can end before the time it was given. If
    # that wait was to the deadline, the deadline has passed: a second address would get only
    # what the early end left over.
    tried = []
    real_getaddrinfo, real_connect = socket.getaddrinfo, socket.socket.connect

    def first_times_out(self, address):
        tried.append(address)
        if len(tried) == 1:
            raise TimeoutError("timed out")
        return real_connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: real_getaddrinfo(
        *args, **kwargs) * 2)
    monkeypatch.setattr(socket.socket, "connect", first_times_out)
    with Server([ANSWER]) as server:
        if outcome == "deadline":
            with pytest.raises(TransportError, match="deadline"):
                call(server.url + "/v1", monkeypatch, retries=0, call_deadline=call_deadline,
                     timeout=timeout)
        else:
            assert call(server.url + "/v1", monkeypatch, retries=0, call_deadline=call_deadline,
                        timeout=timeout).kind is Kind.ANSWER
    assert len(tried) == connects


# Attempts: counted, logged before the send, and capped

def test_each_attempt_is_logged_before_it_is_sent(monkeypatch):
    seen = []
    with Server([Reply(500, b"{}"), ANSWER]) as server:
        def log(attempt):
            seen.append((attempt.number, len(server.requests)))
        call(server.url + "/v1", monkeypatch, attempts=Attempts(log=log))
    assert seen == [(1, 0), (2, 1)]


def test_a_failing_log_stops_the_send(monkeypatch):
    def log(attempt):
        raise OSError("disk full")
    attempts = Attempts(log=log)
    with Server([ANSWER]) as server:
        with pytest.raises(OSError, match="disk full"):
            call(server.url + "/v1", monkeypatch, attempts=attempts)
    assert server.requests == []
    assert attempts.sent == 0


def test_the_request_ceiling_counts_retries_and_stops_sending(monkeypatch):
    attempts = Attempts(limit=3)
    with Server([Reply(500, b"{}")] * 2 + [ANSWER] * 3) as server:
        client = make_client(server.url + "/v1", monkeypatch, attempts=attempts)
        assert client.call("system", "user", parse_skills).kind is Kind.ANSWER  # 3 attempts
        with pytest.raises(RequestCeiling):
            client.call("system", "user", parse_skills)
    assert len(server.requests) == attempts.sent == 3


# Keys and secrets

# A key variable's name comes from the command line, and a key typed there by mistake can
# look like a name, so no error shows it.

def test_a_missing_key_variable_is_an_error_that_does_not_name_it(monkeypatch):
    monkeypatch.delenv("NO_SUCH_LLM_KEY", raising=False)
    with pytest.raises(SetupError, match="key variable is not set") as err:
        Keyring().load("NO_SUCH_LLM_KEY")
    assert "NO_SUCH_LLM_KEY" not in f"{err.value!s} {err.value!r}"


def test_an_empty_key_variable_is_an_error_that_does_not_name_it(monkeypatch):
    monkeypatch.setenv("TEST_LLM_KEY", "")
    with pytest.raises(SetupError, match="key variable is empty") as err:
        Keyring().load("TEST_LLM_KEY")
    assert "TEST_LLM_KEY" not in f"{err.value!s} {err.value!r}"


@pytest.mark.parametrize("value", ["sk-SECRETPART\nx", "sk-SECRETPART x", "sk-SECRETPART-ü"])
def test_a_key_that_cannot_be_a_header_value_is_an_error_that_does_not_quote_it(monkeypatch,
                                                                                 value):
    monkeypatch.setenv("TEST_LLM_KEY", value)
    with pytest.raises(SetupError, match="key variable") as err:
        Keyring().load("TEST_LLM_KEY")
    assert "SECRETPART" not in _everything_about(err.value)
    assert "TEST_LLM_KEY" not in f"{err.value!s} {err.value!r}"


@pytest.mark.parametrize("value", ["LOCALHOST", "LOCALHOST-SECRE"], ids=["9", "15"])
def test_a_key_shorter_than_16_characters_is_an_error_that_does_not_quote_it(monkeypatch,
                                                                            value):
    # Keys are high-entropy secrets: a short one could be in an ordinary host, label or model.
    monkeypatch.setenv("TEST_LLM_KEY", value)
    with pytest.raises(SetupError, match="fewer than 16 characters") as err:
        Keyring().load("TEST_LLM_KEY")
    assert "TEST_LLM_KEY" not in f"{err.value!s} {err.value!r}"
    assert value not in _everything_about(err.value)


def test_a_key_of_16_characters_is_loaded(monkeypatch):
    monkeypatch.setenv("TEST_LLM_KEY", "LOCALHOST-SECRET")
    assert Keyring().load("TEST_LLM_KEY").reveal() == "LOCALHOST-SECRET"


def test_a_client_whose_key_was_not_loaded_is_an_error_that_does_not_name_it(monkeypatch):
    monkeypatch.setenv("TEST_LLM_KEY", KEY)
    endpoint = Endpoint("local", Wire.OPENAI_RESPONSES, BaseURL.parse("http://127.0.0.1:1/v1"),
                        "TEST_LLM_KEY")
    with pytest.raises(SetupError, match="not loaded") as err:
        Client(endpoint, "test-model", Keyring(), Attempts())
    assert "TEST_LLM_KEY" not in f"{err.value!s} {err.value!r}"


def _everything_about(exc: BaseException, with_locals: bool = True) -> str:
    """Every rendering of an exception a tool might show: str and repr of it and of every
    exception it chains to (suppressed or not), and its traceback, also with the local
    variables of each frame below the test's own (pytest --showlocals, rich tracebacks)."""
    texts, pending = [], [exc]
    while pending:
        each = pending.pop()
        texts += [str(each), repr(each)]
        pending += [e for e in (each.__cause__, each.__context__) if e is not None]
    texts += traceback.format_exception(type(exc), exc, exc.__traceback__)
    if with_locals:
        texts += traceback.TracebackException(type(exc), exc, exc.__traceback__.tb_next,
                                              capture_locals=True).format()
    return "".join(texts)


# No value the server chooses reaches an error, a repr or an attempt record

CANARY = "q7zcanary"
# Keys are visible ASCII. repr, JSON and URL encoding each escape a different set of
# punctuation, and repr picks its quote by the quotes the text holds: one key per mark, and
# one with every mark.
ECHO_KEYS = [f"sk-{CANARY}-{mark}x{mark}" for mark in string.punctuation] + [
    f"sk-{CANARY}-{string.punctuation}"]


def _leaks(text: str, key: str) -> list[str]:
    """The forms of `key` found in `text`, ignoring case. The canary also catches a part of
    the key, or any other escaping of it."""
    forms = {"raw": key, "repr": repr(key)[1:-1], "json": json.dumps(key)[1:-1],
             "url": urllib.parse.quote(key, safe=""), "url-path": urllib.parse.quote(key),
             "url-form": urllib.parse.quote_plus(key), "canary": CANARY}
    return [name for name, form in forms.items() if form.lower() in text.lower()]


def _echo(key: str) -> str:
    """What a hostile server sends back: the key, and a part of it that no scrubber can
    recognise, so a test passes only if no message holds the server's text at all."""
    return f"{key} {key[:-1]}"


def _edit(fixture: str, *changes) -> dict:
    envelope = recorded(fixture)
    for path, value in changes:
        *parents, last = path
        target = envelope
        for step in parents:
            target = target[step]
        target[last] = value
    return envelope


def _echo_envelopes(key: str) -> dict[str, tuple[Wire, dict]]:
    """A 200 reply per field of an envelope, holding the key in that field."""
    key = _echo(key)
    r, c, a = "openai-responses/answer", "openai-chat/answer", "anthropic/answer"
    return {
        "responses-status": (Wire.OPENAI_RESPONSES, _edit(r, (["status"], key))),
        "responses-reason": (Wire.OPENAI_RESPONSES, _edit(
            r, (["status"], "incomplete"), (["incomplete_details"], {"reason": key}))),
        "responses-item-type": (Wire.OPENAI_RESPONSES, _edit(r, (["output", 0, "type"], key))),
        "responses-part-type": (Wire.OPENAI_RESPONSES, _edit(
            r, (["output", 1, "content", 0, "type"], key))),
        "responses-role": (Wire.OPENAI_RESPONSES, _edit(r, (["output", 1, "role"], key))),
        "responses-message-status": (Wire.OPENAI_RESPONSES, _edit(
            r, (["output", 1, "status"], key))),
        "responses-usage": (Wire.OPENAI_RESPONSES, _edit(r, (["usage", "input_tokens"], key))),
        "responses-model-and-text": (Wire.OPENAI_RESPONSES, _edit(
            r, (["model"], key), (["output", 1, "content", 0, "text"], key))),
        "chat-finish-reason": (Wire.OPENAI_CHAT, _edit(c, (["choices", 0, "finish_reason"], key))),
        "chat-role": (Wire.OPENAI_CHAT, _edit(c, (["choices", 0, "message", "role"], key))),
        "chat-content": (Wire.OPENAI_CHAT, _edit(c, (["choices", 0, "message", "content"], key))),
        "anthropic-stop-reason": (Wire.ANTHROPIC, _edit(a, (["stop_reason"], key))),
        "anthropic-block-type": (Wire.ANTHROPIC, _edit(a, (["content", 0, "type"], key))),
        "anthropic-role": (Wire.ANTHROPIC, _edit(a, (["role"], key))),
    }


def _echo_replies(key: str) -> dict[str, list[Reply]]:
    """HTTP replies holding the key in the reason phrase, headers and body: one list per call,
    two replies where the first is retried."""
    key = _echo(key)
    headers = {"Content-Type": "application/json", "X-Echo": key, "Location": key,
               "Retry-After": key}
    body = {"error": {"message": f"bad key {key}", "type": key}}
    return {
        **{f"http-{status}": [Reply(status, body, headers, reason=key)] * (
            2 if status in (429, 500) else 1) for status in (400, 401, 422, 429, 500, 201)},
        "http-422-flagged": [Reply(422, {"error": {**body["error"], "code": "cyber_policy"}},
                                   headers, reason=key)],
        "redirect": [Reply(302, body, {**headers, "Location": f"http://127.0.0.1:1/{key}"},
                           reason=key)],
        "content-type": [Reply(200, body, {"Content-Type": f"text/{key}"})],
        "not-json": [Reply(200, key.encode())],
    }


def _echo_raw(key: str) -> dict[str, bytes]:
    """Replies http.server cannot send: a bad status line, a bad chunk size, oversized
    headers."""
    ok = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
    k = _echo(key).encode()
    return {
        "status-line": b"HTTP/1.1 OK " + k + b"\r\n\r\n",
        "version": k + b" 200 OK\r\n\r\n",
        "chunk-size": ok + b"Transfer-Encoding: chunked\r\n\r\n" + k + b"\r\n",
        "long-header": ok + b"X-Echo: " + k + b"p" * 70000 + b"\r\n\r\n",
        "many-headers": ok + b"".join(b"X-%d: %s\r\n" % (i, k) for i in range(120)) + b"\r\n",
    }


def _echo_client(url: str, key: str, monkeypatch, logged: list, wire=Wire.OPENAI_RESPONSES,
                 retries=0, label="local", variable="TEST_LLM_KEY", model="test-model",
                 cap="the wire's", header_name=None, header_value=None) -> Client:
    monkeypatch.setenv("TEST_LLM_KEY", key)
    if cap == "the wire's":
        cap = "max_tokens" if wire is Wire.OPENAI_CHAT else None
    headers = () if header_name is header_value is None else (
        (header_name or "X-Tag", header_value or "v"),)
    endpoint = Endpoint(label, wire, BaseURL.parse(url), variable, cap, headers)
    keyring = Keyring()
    keyring.load("TEST_LLM_KEY")
    return Client(endpoint, model, keyring, Attempts(log=logged.append),
                  policy=Policy(retries=retries, max_wait=5), sleep=lambda seconds: None)


def _shown(client, logged, result, capsys, caplog, with_locals=True) -> str:
    """Everything a run can show or log about a call: the error (str, repr, chain, traceback
    with locals) or the outcome's repr, the client's and endpoint's reprs, each attempt record
    as a repr and as a JSON line, and captured output and logs."""
    texts = [repr(client), repr(client.endpoint)] if client is not None else []
    for attempt in logged:
        texts += [repr(attempt), str(attempt), json.dumps(dataclasses.asdict(attempt))]
    if isinstance(result, BaseException):
        texts.append(_everything_about(result, with_locals))
    else:
        texts += [repr(result), str(result)]
    captured = capsys.readouterr()
    texts += [captured.out, captured.err, caplog.text]
    caplog.clear()
    return "\n".join(texts)


def _run(client: Client):
    try:
        return client.call("system", "user", parse_skills)
    except LLMError as exc:
        return exc


def _check(found: dict, key: str, text: str, where: str) -> None:
    if leaks := _leaks(text, key):
        found.setdefault(where, []).append((key, leaks))


ECHO_SERVER_CASES = sorted({*_echo_envelopes("k"), *_echo_replies("k")})


@pytest.mark.parametrize("case", ECHO_SERVER_CASES)
def test_a_key_the_server_echoes_in_any_field_never_shows(monkeypatch, capsys, caplog, case):
    caplog.set_level("DEBUG")
    found = {}
    for key in ECHO_KEYS:
        envelopes = _echo_envelopes(key)
        wire, replies = (envelopes[case][0], [Reply(body=envelopes[case][1])]) if (
            case in envelopes) else (Wire.OPENAI_RESPONSES, _echo_replies(key)[case])
        logged = []
        with Server(replies) as server:
            client = _echo_client(server.url + "/v1", key, monkeypatch, logged, wire,
                                  retries=len(replies) - 1)
            result = _run(client)
        assert server.requests[0].headers["authorization"] == f"Bearer {key}"
        _check(found, key, _shown(client, logged, result, capsys, caplog), case)
    assert found == {}


@pytest.mark.parametrize("case", sorted(_echo_raw("k")))
def test_a_key_in_a_malformed_reply_never_shows(monkeypatch, capsys, caplog, case):
    caplog.set_level("DEBUG")
    found, pending = {}, []

    def serve(connection):
        connection.sendall(pending.pop(0))

    with RawServer(serve) as server:
        for key in ECHO_KEYS:
            pending.append(_echo_raw(key)[case])
            logged = []
            client = _echo_client(server.url + "/v1", key, monkeypatch, logged)
            result = _run(client)
            pending.clear()
            _check(found, key, _shown(client, logged, result, capsys, caplog), case)
    assert found == {}


@pytest.mark.parametrize("status", [403, 503])
def test_a_key_a_proxy_echoes_never_shows(monkeypatch, capsys, caplog, status):
    found = {}
    for key in ECHO_KEYS:
        logged = []
        echo = _echo(key)
        with RefusingProxy(status, {"Retry-After": echo, "X-Echo": echo}, reason=echo) as proxy:
            monkeypatch.setenv("HTTPS_PROXY", proxy.url)
            client = _echo_client("https://api.example.test/v1", key, monkeypatch, logged)
            result = _run(client)
        _check(found, key, _shown(client, logged, result, capsys, caplog), str(status))
    assert found == {}


# A key that fits a label (lower case) or a variable name (upper case) passes the shape checks,
# so only an error and a repr that never show the field keep it out of view.
TYPED_KEYS = ECHO_KEYS + [f"sk-{CANARY}-lower-case-1", f"SK{CANARY.upper()}0123ABCD"]


@pytest.mark.parametrize("field, settings", [
    ("label", {}), ("variable", {}), ("model", {}), ("header_name", {}), ("header_value", {}),
    ("label", {"wire": Wire.OPENAI_CHAT, "cap": None}),
    ("label", {"wire": Wire.ANTHROPIC, "cap": "max_tokens"}),
], ids=["label", "variable", "model", "header-name", "header-value", "label-missing-cap",
        "label-unwanted-cap"])
def test_a_key_typed_as_a_label_never_shows(monkeypatch, capsys, caplog, field, settings):
    found = {}
    for key in TYPED_KEYS:
        logged = []
        client = result = None
        try:
            client = _echo_client("http://127.0.0.1:1/v1", key, monkeypatch, logged,
                                  **settings, **{field: key})
        except SetupError as exc:
            result = exc
        if client is not None:  # set up anyway: then no call may show it either
            result = _run(client)
        # Without locals: the caller's own frames hold the label it passed in.
        _check(found, key, _shown(client, logged, result, capsys, caplog, False), field)
    assert found == {}


LATER_KEY = f"sk-{CANARY}-later-1"  # lower case, so it fits an endpoint label


@pytest.mark.parametrize("whose", ["own", "another-endpoints"])
@pytest.mark.parametrize("field", ["label", "model", "url-path", "workspace-id", "header-name",
                                   "header-value"])
def test_a_value_holding_a_loaded_key_is_refused_at_setup(monkeypatch, field, whose):
    # Every key is loaded before the first client, so the check sees another endpoint's too.
    keyring = Keyring()
    monkeypatch.setenv("TEST_LLM_KEY", LATER_KEY if whose == "own" else KEY)
    keyring.load("TEST_LLM_KEY")
    if whose == "another-endpoints":
        monkeypatch.setenv("LATER_LLM_KEY", LATER_KEY)
        keyring.load("LATER_LLM_KEY")
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", LATER_KEY if field == "workspace-id" else "w")
    endpoint = Endpoint(LATER_KEY if field == "label" else "local", Wire.ANTHROPIC,
                        BaseURL.parse("http://127.0.0.1:1/v1" + (
                            f"/{LATER_KEY}" if field == "url-path" else "")), "TEST_LLM_KEY",
                        headers=(((LATER_KEY, "v"),) if field == "header-name" else
                                 (("X-Tag", LATER_KEY),) if field == "header-value" else ()))
    with pytest.raises(SetupError, match="holds a key") as err:
        Client(endpoint, LATER_KEY if field == "model" else "test-model", keyring, Attempts())
    # With locals, but for the model: Client's own frame holds the model the caller passed in.
    # The workspace id comes from the environment, so no frame of the caller holds it.
    assert _leaks(_everything_about(err.value, with_locals=field != "model"), LATER_KEY) == []


@pytest.mark.parametrize("variable", ["TEST_LLM_KEY", None], ids=["keyed", "keyless"])
def test_a_keyring_that_backs_a_client_refuses_to_load_another_key(monkeypatch, variable):
    # Loaded now, the key would be in the model this client checked at setup.
    monkeypatch.setenv("TEST_LLM_KEY", KEY)
    monkeypatch.setenv("LATER_LLM_KEY", LATER_KEY)
    keyring = Keyring()
    keyring.load("TEST_LLM_KEY")
    Client(Endpoint("local", Wire.OPENAI_RESPONSES, BaseURL.parse("http://127.0.0.1:1/v1"),
                    variable), LATER_KEY, keyring, Attempts())
    with pytest.raises(SetupError, match="before the first client"):
        keyring.load("LATER_LLM_KEY")
    assert not keyring.holds_key(LATER_KEY)


@pytest.mark.parametrize("where", ["attempt-log", "retry-sleep", "responder"])
def test_a_key_loaded_during_a_call_is_refused(monkeypatch, where):
    # The model is the later key: loaded before an attempt is sent, it would go out as the model.
    monkeypatch.setenv("TEST_LLM_KEY", KEY)
    monkeypatch.setenv("LATER_LLM_KEY", LATER_KEY)
    keyring, loads = Keyring(), []
    keyring.load("TEST_LLM_KEY")

    def load_later(*_):
        try:
            keyring.load("LATER_LLM_KEY")
            loads.append("loaded")
        except SetupError:
            loads.append("refused")

    answer = json.dumps(recorded("openai-responses/answer")).encode()

    def serve(connection):
        if where == "responder":
            load_later()
        reply = answer if server.connections > 1 else b"{}"
        connection.sendall(b"HTTP/1.1 %d X\r\nContent-Type: application/json\r\n"
                           b"Content-Length: %d\r\n\r\n%s" % (
                               200 if reply is answer else 500, len(reply), reply))

    with RawServer(serve) as server:
        endpoint = Endpoint("local", Wire.OPENAI_RESPONSES, BaseURL.parse(server.url + "/v1"),
                            "TEST_LLM_KEY")
        client = Client(endpoint, LATER_KEY, keyring,
                        Attempts(log=load_later if where == "attempt-log" else None),
                        policy=Policy(retries=1),
                        sleep=load_later if where == "retry-sleep" else lambda seconds: None)
        assert client.call("system", "user", parse_skills).kind is Kind.ANSWER
    assert loads and set(loads) == {"refused"}
    assert not keyring.holds_key(LATER_KEY)


PRIVATE_PATH = "/v1/private-tenant-7f3a"


@pytest.mark.parametrize("replies, retries", [
    ([Reply(400, b"{}")], 0),
    ([Reply(500, b"{}")] * 2, 1),
    ([Reply(429, b"{}", headers={"Retry-After": "999"})], 1),
    ([Reply(302, b"", headers={"Location": "http://127.0.0.1:1/"})], 0),
    ([Reply(body=b"not json")], 0),
    ([Reply(body=b"{}", headers={"Content-Type": "text/plain"})], 0),
], ids=["400", "out-of-retries", "retry-after-too-long", "redirect", "not-json", "text-plain"])
def test_errors_and_reprs_name_the_host_not_the_url_path(monkeypatch, replies, retries):
    with Server(replies) as server:
        client = make_client(server.url + PRIVATE_PATH, monkeypatch, retries=retries)
        with pytest.raises(LLMError) as err:
            client.call("system", "user", parse_skills)
    # Without locals: the caller's own frames hold the URL it passed in.
    text = _everything_about(err.value, with_locals=False)
    assert "private-tenant" not in text
    assert "127.0.0.1" in str(err.value)
    for shown in (repr(client), repr(client.endpoint), repr(client.endpoint.base_url)):
        assert "private-tenant" not in shown


def test_a_connection_error_names_the_host_not_the_url_path(monkeypatch):
    with socket.socket() as s:  # a port that nothing listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(TransportError) as err:
        call(f"http://127.0.0.1:{port}{PRIVATE_PATH}", monkeypatch, retries=0)
    assert "private-tenant" not in _everything_about(err.value, with_locals=False)


def test_endpoint_and_client_reprs_show_the_host_not_the_label_or_key_variable(monkeypatch):
    monkeypatch.setenv("MY_KEY_VAR", KEY)
    endpoint = Endpoint("my-label", Wire.OPENAI_CHAT, BaseURL.parse("http://127.0.0.1:1/v1"),
                        "MY_KEY_VAR", "max_tokens")
    keyring = Keyring()
    keyring.load("MY_KEY_VAR")
    client = Client(endpoint, "test-model", keyring, Attempts())
    for shown in (repr(endpoint), str(endpoint), repr(client), str(client)):
        assert "127.0.0.1" in shown
        for name in ("my-label", "MY_KEY_VAR"):
            assert name not in shown


def test_outcome_and_attempt_reprs_show_lengths_not_reply_text_or_labels(monkeypatch):
    envelope = recorded("openai-responses/answer")
    envelope["model"] = KEY  # a server that echoes the key as its model name
    logged = []
    with Server([Reply(body=envelope)]) as server:
        outcome = call(server.url + "/v1", monkeypatch, attempts=Attempts(log=logged.append))
    (attempt,) = logged
    for shown in (repr(outcome), str(outcome), repr(attempt), str(attempt)):
        for raw in (KEY, "release-notes", "test-model", "local"):
            assert raw not in shown
    # The raw values stay readable for scoring and for a writer that scrubs them.
    assert (outcome.value, outcome.model) == (("release-notes",), KEY)
    assert (attempt.endpoint, attempt.model, attempt.number) == ("local", "test-model", 1)


def test_the_key_is_not_in_the_clients_attributes_or_a_traceback_with_locals(monkeypatch):
    with socket.socket() as s:  # a port that nothing listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    client = make_client(f"http://127.0.0.1:{port}/v1", monkeypatch, retries=0)
    assert KEY not in repr(vars(client))
    with pytest.raises(TransportError) as err:
        client.call("system", "user", parse_skills)
    assert KEY not in _everything_about(err.value)


def test_keys_that_overlap_in_a_text_are_both_scrubbed(monkeypatch):
    monkeypatch.setenv("KEY_A", "prefix-key-SHARED-9999")
    monkeypatch.setenv("KEY_B", "SHARED-9999-omega-suffix")
    monkeypatch.setenv("KEY_C", "CCCCCCCCCCCCCCCC")
    keyring = Keyring()
    for name in ("KEY_A", "KEY_B", "KEY_C"):
        keyring.load(name)
    assert keyring.scrub("x prefix-key-SHARED-9999-omega-suffix y") == "x *** y"
    assert keyring.scrub("x SHARED-9999-omega-suffix-CCCCCCCCCCCCCCCC y") == "x ***-*** y"
    assert keyring.scrub("x prefix-key-SHARED-9999 y CCCCCCCCCCCCCCCC") == "x *** y ***"


def test_a_secret_cannot_be_pickled(monkeypatch):
    monkeypatch.setenv("TEST_LLM_KEY", KEY)
    secret = Keyring().load("TEST_LLM_KEY")
    with pytest.raises(TypeError):
        pickle.dumps(secret)


@pytest.mark.parametrize("policy", [
    {"timeout": 0}, {"timeout": -1}, {"call_deadline": 0}, {"max_wait": -1}, {"retries": -1},
    *[{field: value} for field in ("timeout", "call_deadline", "max_wait")
      for value in (math.nan, math.inf, 86400.001, 1e20)]])
def test_a_policy_out_of_range_is_an_error(policy):
    # A finite wait can still be too long for the socket and sleep calls: 1e20 seconds is an
    # OverflowError there.
    with pytest.raises(SetupError):
        Policy(**policy)


def test_waits_of_a_day_are_usable(monkeypatch):
    with Server([Reply(500, b"{}"), ANSWER]) as server:
        outcome = call(server.url + "/v1", monkeypatch, timeout=86400, call_deadline=86400,
                       max_wait=86400, waits=[])
    assert outcome.kind is Kind.ANSWER


def test_limits_out_of_range_are_an_error(monkeypatch):
    with pytest.raises(SetupError):
        Attempts(limit=-1)
    monkeypatch.setenv("TEST_LLM_KEY", KEY)
    endpoint = Endpoint("local", Wire.OPENAI_RESPONSES, BaseURL.parse("http://127.0.0.1:1/v1"),
                        "TEST_LLM_KEY", None)
    with pytest.raises(SetupError, match="output cap"):
        Client(endpoint, "m", Keyring(), Attempts(), max_output_tokens=0)


def test_secrets_have_no_readable_repr(monkeypatch):
    monkeypatch.setenv("TEST_LLM_KEY", KEY)
    keyring = Keyring()
    secret = keyring.load("TEST_LLM_KEY")
    assert isinstance(secret, Secret)
    for text in (str(secret), repr(secret), repr(keyring), f"{secret}", repr([secret])):
        assert KEY not in text
    assert keyring.scrub(f"a {KEY} b") == "a *** b"
