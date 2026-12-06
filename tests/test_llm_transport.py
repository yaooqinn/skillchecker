"""Transport rules: URLs, TLS, redirects, proxies, retries, deadlines, size caps, the request
ceiling, keys, and secrets kept out of every error."""
import email.utils
import socket
import time
import traceback

import pytest

from llm_server import Certs, RefusingProxy, Reply, Server, make_certs, needs_openssl, recorded
from skillchecker.llm.client import Client, Endpoint
from skillchecker.llm.transport import (Attempts, BaseURL, Keyring, Policy, ProtocolError,
                                        RequestCeiling, Secret, SetupError, TransportError)
from skillchecker.llm.wire import Kind, Wire

pytestmark = pytest.mark.usefixtures("no_network")

KEY = "sk-test-key-0123456789abcdef"
ANSWER = Reply(body=recorded("openai-responses/answer"))
PROXY_VARS = ["http_proxy", "https_proxy", "no_proxy", "all_proxy",
              "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY"]


@pytest.fixture(autouse=True)
def no_proxy_settings(monkeypatch):
    for name in PROXY_VARS:
        monkeypatch.delenv(name, raising=False)


def make_client(url: str, monkeypatch, *, attempts=None, waits=None, **policy) -> Client:
    monkeypatch.setenv("TEST_LLM_KEY", KEY)
    endpoint = Endpoint("local", Wire.OPENAI_RESPONSES, BaseURL.parse(url), "TEST_LLM_KEY", None)
    return Client(endpoint, "test-model", Keyring(), attempts or Attempts(),
                  policy=Policy(**policy), sleep=(waits if waits is not None else []).append)


def call(url: str, monkeypatch, **kwargs):
    return make_client(url, monkeypatch, **kwargs).call("system", "user")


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
    "https://api.example/v1?"])
def test_other_urls_are_an_error(url):
    with pytest.raises(SetupError):
        BaseURL.parse(url)


def test_a_url_with_a_password_is_an_error_that_does_not_quote_it():
    with pytest.raises(SetupError) as err:
        BaseURL.parse("https://user:hunter2-password@api.example/v1")
    assert "hunter2" not in str(err.value)
    with pytest.raises(SetupError):
        BaseURL.parse("https://user@api.example/v1")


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


def test_no_proxy_is_honoured_for_a_remote_endpoint(monkeypatch):
    with RefusingProxy() as proxy:
        monkeypatch.setenv("HTTPS_PROXY", proxy.url)
        monkeypatch.setenv("NO_PROXY", "api.example.test")
        with pytest.raises(TransportError):  # direct, so the network guard stops it
            call("https://api.example.test/v1", monkeypatch, retries=0)
    assert proxy.requests == []


@pytest.mark.parametrize("proxy", ["https://127.0.0.1:3128", "socks5://127.0.0.1:1080",
                                   "127.0.0.1:3128"])
def test_a_proxy_url_that_is_not_http_is_an_error_before_any_call(monkeypatch, proxy):
    monkeypatch.setenv("HTTPS_PROXY", proxy)
    with pytest.raises(SetupError, match="proxy"):
        make_client("https://api.example.test/v1", monkeypatch)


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
        with pytest.raises(TransportError, match=str(status)):
            call(server.url + "/v1", monkeypatch, waits=waits)
    assert len(server.requests) == 1
    assert waits == []


def test_retry_after_in_seconds_replaces_the_backoff(monkeypatch):
    waits = []
    busy = Reply(429, b"{}", headers={"Content-Type": "application/json", "Retry-After": "7"})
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


def test_the_network_guard_stops_any_remote_connection(monkeypatch):
    with pytest.raises(OSError, match="test guard"):
        socket.create_connection(("api.openai.com", 443), timeout=1)
    with pytest.raises(TransportError):
        call("https://api.openai.com/v1", monkeypatch, retries=0)


# Deadlines and size caps

def test_a_slow_body_past_the_call_deadline_is_closed_and_retried_as_a_timeout(monkeypatch):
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


def test_an_error_body_over_64_kib_is_a_protocol_error(monkeypatch):
    big = Reply(500, b"x" * (64 * 1024 + 1))
    with Server([big, big]) as server:
        with pytest.raises(ProtocolError, match="64 KiB"):
            call(server.url + "/v1", monkeypatch)
    assert len(server.requests) == 1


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
        assert client.call("system", "user").kind is Kind.ANSWER  # 3 attempts
        with pytest.raises(RequestCeiling):
            client.call("system", "user")
    assert len(server.requests) == attempts.sent == 3


# Keys and secrets

def test_a_missing_key_variable_is_an_error_that_names_it(monkeypatch):
    monkeypatch.delenv("NO_SUCH_LLM_KEY", raising=False)
    with pytest.raises(SetupError, match="NO_SUCH_LLM_KEY"):
        Keyring().load("NO_SUCH_LLM_KEY")


def test_an_empty_key_variable_is_an_error(monkeypatch):
    monkeypatch.setenv("TEST_LLM_KEY", "")
    with pytest.raises(SetupError, match="TEST_LLM_KEY"):
        Keyring().load("TEST_LLM_KEY")


@pytest.mark.parametrize("value", ["sk-SECRETPART\nx", "sk-SECRETPART x", "sk-SECRETPART-ü"])
def test_a_key_that_cannot_be_a_header_value_is_an_error_that_does_not_quote_it(monkeypatch,
                                                                                 value):
    monkeypatch.setenv("TEST_LLM_KEY", value)
    with pytest.raises(SetupError, match="TEST_LLM_KEY") as err:
        Keyring().load("TEST_LLM_KEY")
    assert "SECRETPART" not in _everything_about(err.value)


def _everything_about(exc: BaseException) -> str:
    return str(exc) + repr(exc) + "".join(traceback.format_exception(exc))


@pytest.mark.parametrize("status", [401, 500])
def test_a_key_echoed_by_the_server_never_reaches_an_error(monkeypatch, capsys, caplog, status):
    caplog.set_level("DEBUG")
    echo = Reply(status, f'{{"error": "bad key {KEY}"}}'.encode(), reason=f"Bad {KEY}")
    logged = []
    with Server([echo] * 3) as server:
        client = make_client(server.url + "/v1", monkeypatch,
                             attempts=Attempts(log=logged.append), retries=2)
        with pytest.raises(TransportError) as err:
            client.call("system", "user")
    assert server.requests[0].headers["authorization"] == f"Bearer {KEY}"
    text = _everything_about(err.value)
    assert KEY not in text
    assert "bad key ***" in text
    captured = capsys.readouterr()
    for place in (captured.out, captured.err, caplog.text, repr(logged), repr(client)):
        assert KEY not in place


def test_a_provider_error_body_is_cut_to_300_characters_after_scrubbing(monkeypatch):
    body = (KEY + "e" * 1000).encode()
    with Server([Reply(400, body)]) as server:
        with pytest.raises(TransportError) as err:
            call(server.url + "/v1", monkeypatch)
    message = str(err.value)
    assert KEY not in message
    assert "***" + "e" * 297 in message
    assert "e" * 298 not in message


def test_secrets_have_no_readable_repr(monkeypatch):
    monkeypatch.setenv("TEST_LLM_KEY", KEY)
    keyring = Keyring()
    secret = keyring.load("TEST_LLM_KEY")
    assert isinstance(secret, Secret)
    for text in (str(secret), repr(secret), repr(keyring), f"{secret}", repr([secret])):
        assert KEY not in text
    assert keyring.scrub(f"a {KEY} b") == "a *** b"
