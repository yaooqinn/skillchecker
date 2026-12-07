"""Transport rules: URLs, TLS, redirects, proxies, retries, deadlines, size caps, the request
ceiling, keys, and secrets kept out of every error."""
import email.utils
import json
import os
import pickle
import socket
import time
import traceback

import pytest

from llm_server import (Certs, RawServer, RefusingProxy, Reply, Server, drip, make_certs,
                        needs_openssl, recorded)
from skillchecker.llm.client import Client, Endpoint
from skillchecker.llm.transport import (Attempts, BaseURL, Keyring, LLMError, Policy,
                                        ProtocolError, RequestCeiling, Secret, SetupError,
                                        TransportError)
from skillchecker.llm.wire import Kind, Wire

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
def test_the_call_deadline_bounds_slow_headers_over_tls(certs, monkeypatch):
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


@pytest.mark.parametrize("status", [403, 407])
def test_a_proxy_that_refuses_the_tunnel_with_a_status_not_retried_is_not_retried(monkeypatch,
                                                                                status):
    attempts, waits = Attempts(), []
    with RefusingProxy(status) as proxy:
        monkeypatch.setenv("HTTPS_PROXY", proxy.url)
        with pytest.raises(TransportError, match=f"proxy refused the tunnel with HTTP {status}"):
            call("https://api.example.test/v1", monkeypatch, attempts=attempts, waits=waits,
                 retries=3)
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


@pytest.mark.parametrize("no_proxy", ["api.example.test", "*", ".example.test"])
def test_a_proxy_that_no_proxy_bypasses_is_not_checked(monkeypatch, no_proxy):
    monkeypatch.setenv("HTTPS_PROXY", "socks5://127.0.0.1:1080")
    monkeypatch.setenv("NO_PROXY", no_proxy)
    with pytest.raises(TransportError, match="test guard"):  # direct, so the guard stops it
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


@pytest.mark.parametrize("value", [
    "\u00b2", "\u0663", "1.5", "-1", "soon", "",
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


def test_the_network_guard_stops_any_remote_connection(monkeypatch):
    with pytest.raises(OSError, match="test guard"):
        socket.create_connection(("api.openai.com", 443), timeout=1)
    with socket.socket() as s, pytest.raises(OSError, match="test guard"):
        s.connect_ex(("192.0.2.1", 443))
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
    big = Reply(400, b"x" * (64 * 1024 + 1))
    with Server([big, big]) as server:
        with pytest.raises(ProtocolError, match="64 KiB"):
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
def test_the_call_deadline_bounds_the_whole_attempt_by_wall_clock(monkeypatch, serve):
    attempts, waits = Attempts(), []
    started = time.monotonic()
    with RawServer(serve) as server:
        with pytest.raises(TransportError, match="deadline"):
            call(server.url + "/v1", monkeypatch, attempts=attempts, waits=waits, retries=1,
                 call_deadline=1.0, timeout=5)
    assert time.monotonic() - started < 3.5
    assert (attempts.sent, waits) == (2, [1])


@pytest.mark.parametrize("head, match", [
    (b"HTTP/1.1 400 Bad Request\r\n", "HTTP 400"),
    (b"HTTP/1.1 429 Too Many Requests\r\nRetry-After: 999\r\n", "Retry-After"),
], ids=["400", "429-retry-after-over-max-wait"])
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
        with pytest.raises(TransportError, match=match) as err:
            call(server.url + "/v1", monkeypatch, attempts=attempts, waits=waits, retries=1,
                 call_deadline=1.0, timeout=5)
    assert time.monotonic() - started < 3.5
    assert (server.connections, attempts.sent, waits) == (1, 1, [])
    assert "error body not read" in str(err.value)


def _slow_connect(monkeypatch, seconds: float) -> None:
    """Make each connect take `seconds` before it starts, as a slow network would."""
    connect = socket.socket.connect

    def slow(self, address):
        time.sleep(seconds)
        return connect(self, address)
    monkeypatch.setattr(socket.socket, "connect", slow)


@pytest.mark.parametrize("scheme", ["http", "https"], ids=["upload", "tls-handshake"])
def test_the_call_deadline_bounds_an_upload_or_a_handshake_after_a_slow_connect(monkeypatch,
                                                                              scheme):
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
            client.call("x" * (32 * 1024 * 1024), "user")
        elapsed = time.monotonic() - started
    assert elapsed < 2.8  # the deadline, and not 1.5 seconds of connect plus a fresh 2


def test_the_call_deadline_bounds_a_slow_proxy_tunnel(monkeypatch):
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


@pytest.mark.parametrize("status", [302, 400, 401, 429, 500])
def test_a_key_echoed_by_the_server_never_reaches_an_error(monkeypatch, capsys, caplog, status):
    caplog.set_level("DEBUG")
    headers = {"Content-Type": "application/json", "Location": f"http://127.0.0.1:1/{KEY}",
               "Retry-After": "999"}
    echo = Reply(status, f'{{"error": "bad key {KEY}"}}'.encode(), headers, reason=f"Bad {KEY}")
    logged = []
    with Server([echo] * 3) as server:
        client = make_client(server.url + "/v1", monkeypatch,
                             attempts=Attempts(log=logged.append), retries=2)
        with pytest.raises(TransportError) as err:
            client.call("system", "user")
    assert server.requests[0].headers["authorization"] == f"Bearer {KEY}"
    text = _everything_about(err.value)
    assert KEY not in text
    if status != 302:
        assert "bad key ***" in text
    captured = capsys.readouterr()
    for place in (captured.out, captured.err, caplog.text, repr(logged), repr(client)):
        assert KEY not in place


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
            client.call("system", "user")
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
    assert (outcome.skills, outcome.model) == (("release-notes",), KEY)
    assert (attempt.endpoint, attempt.model, attempt.number) == ("local", "test-model", 1)


def test_a_provider_error_body_is_cut_to_300_characters_after_scrubbing(monkeypatch):
    body = (KEY + "e" * 1000).encode()
    with Server([Reply(400, body)]) as server:
        with pytest.raises(TransportError) as err:
            call(server.url + "/v1", monkeypatch)
    message = str(err.value)
    assert KEY not in message
    assert "***" + "e" * 297 in message
    assert "e" * 298 not in message


@pytest.mark.parametrize("wire, envelope", [
    (Wire.OPENAI_RESPONSES, {"status": "odd " + KEY + "x" * 5000, "output": []}),
    (Wire.OPENAI_RESPONSES, {"status": "incomplete", "output": [],
                             "incomplete_details": {"reason": "odd " + KEY + "x" * 5000}}),
    (Wire.OPENAI_CHAT, {"choices": [{"finish_reason": "odd " + KEY + "x" * 5000,
                                     "message": {"content": "{}"}}]}),
    (Wire.ANTHROPIC, {"stop_reason": "odd " + KEY + "x" * 5000, "content": []}),
], ids=["responses-status", "responses-reason", "chat-finish-reason", "anthropic-stop-reason"])
def test_a_key_echoed_in_a_reply_status_never_reaches_an_error(monkeypatch, wire, envelope):
    with Server([Reply(body=envelope)]) as server:
        with pytest.raises(ProtocolError) as err:
            call(server.url + "/v1", monkeypatch, wire=wire)
    assert KEY not in _everything_about(err.value)
    assert "odd ***" in str(err.value)
    assert len(str(err.value)) <= 300


def test_the_key_is_not_in_the_clients_attributes_or_a_traceback_with_locals(monkeypatch):
    with socket.socket() as s:  # a port that nothing listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    client = make_client(f"http://127.0.0.1:{port}/v1", monkeypatch, retries=0)
    assert KEY not in repr(vars(client))
    with pytest.raises(TransportError) as err:
        client.call("system", "user")
    assert KEY not in _everything_about(err.value)


def test_keys_that_overlap_in_a_text_are_both_scrubbed(monkeypatch):
    monkeypatch.setenv("KEY_A", "sk-AAAA-SHARED-9999")
    monkeypatch.setenv("KEY_B", "SHARED-9999-omega")
    monkeypatch.setenv("KEY_C", "AAAA")
    keyring = Keyring()
    for name in ("KEY_A", "KEY_B", "KEY_C"):
        keyring.load(name)
    assert keyring.scrub("x sk-AAAA-SHARED-9999-omega y") == "x *** y"
    assert keyring.scrub("x SHARED-9999-omega-AAAA y") == "x ***-*** y"
    assert keyring.scrub("x sk-AAAA-SHARED-9999 y AAAA") == "x *** y ***"


def test_a_secret_cannot_be_pickled(monkeypatch):
    monkeypatch.setenv("TEST_LLM_KEY", KEY)
    secret = Keyring().load("TEST_LLM_KEY")
    with pytest.raises(TypeError):
        pickle.dumps(secret)


@pytest.mark.parametrize("policy", [
    {"timeout": 0}, {"timeout": -1}, {"call_deadline": 0}, {"max_wait": -1}, {"retries": -1}])
def test_a_policy_out_of_range_is_an_error(policy):
    with pytest.raises(SetupError):
        Policy(**policy)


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
