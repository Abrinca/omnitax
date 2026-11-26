"""The transport (``omnitax.client``): base URLs, address precedence, path prefixes,
retries and the token."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from omnitax import api, cli
from omnitax.client import Client, ClientError, connect, normalize_base_url


@pytest.fixture()
def recording_server():
    """A tiny HTTP server recording request paths; returns ``(port, paths)``."""
    paths: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib naming
            paths.append(self.path)
            body = json.dumps({"path": self.path}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        yield server.server_address[1], paths
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class TestNormalizeBaseUrl:
    def test_http_and_https(self) -> None:
        assert normalize_base_url("http://127.0.0.1:8765") == "http://127.0.0.1:8765"
        assert (
            normalize_base_url("https://api.example.org/omnitax")
            == "https://api.example.org/omnitax"
        )

    def test_path_prefix_keeps_trailing_slash_off(self) -> None:
        assert (
            normalize_base_url("https://api.example.org/omnitax/")
            == "https://api.example.org/omnitax"
        )
        assert normalize_base_url("http://example.org/") == "http://example.org"

    def test_bare_host_and_port_gets_http(self) -> None:
        assert normalize_base_url("127.0.0.1:8765") == "http://127.0.0.1:8765"
        assert (
            normalize_base_url("example.org/omnitax") == "http://example.org/omnitax"
        )

    @pytest.mark.parametrize(
        "url",
        ["", "ftp://example.org", "http://", "https://example.org/?x=1", "http://h/#x"],
    )
    def test_invalid_urls(self, url: str) -> None:
        with pytest.raises(ValueError):
            normalize_base_url(url)


class TestPathPrefix:
    def test_prefix_is_kept_for_requests(self, recording_server) -> None:
        port, paths = recording_server
        with connect(url=f"http://127.0.0.1:{port}/omnitax") as client:
            assert client.get("taxonomies") == {"path": "/omnitax/taxonomies"}
        assert paths == ["/omnitax/taxonomies"]


class TestCliAddressPrecedence:
    @staticmethod
    def _client(*argv: str) -> Client:
        args = cli.build_parser().parse_args(["lookup", "562", *argv])
        kind, where = api.resolve_address(args.url or args.tcp, args.socket, args.db)
        return api.client_for(kind, where, retries=args.retries)

    def test_env_url(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OMNITAX_URL", "http://env.example:1234/prefix")
        with self._client() as client:
            assert client.base_url == "http://env.example:1234/prefix"

    def test_url_flag_beats_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OMNITAX_URL", "http://env.example:1234")
        with self._client("--url", "https://flag.example/omnitax") as client:
            assert client.base_url == "https://flag.example/omnitax"
            assert client.socket_path is None

    def test_socket_flag_beats_env_url(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OMNITAX_URL", "http://env.example:1234")
        with self._client("--socket", "/tmp/x.sock") as client:
            assert client.socket_path is not None
            assert client.base_url is None

    @pytest.mark.parametrize(
        "flags",
        [
            ("--url", "http://example.org", "--socket", "/tmp/x.sock"),
            ("--url", "http://example.org", "--tcp", "127.0.0.1:8765"),
        ],
    )
    def test_address_flags_are_mutually_exclusive(self, flags: tuple[str, ...]) -> None:
        with pytest.raises(SystemExit) as caught:
            cli.build_parser().parse_args(["lookup", "562", *flags])
        assert caught.value.code == 2


class TestRetries:
    @staticmethod
    def _client(replies: list[httpx.Response], retries: int, sleeps: list[float], monkeypatch):
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return replies[min(len(calls), len(replies)) - 1]

        monkeypatch.setattr("omnitax.client.time.sleep", sleeps.append)
        client = Client(base_url="http://example.test", retries=retries)
        client._client = httpx.Client(
            transport=httpx.MockTransport(handler), base_url="http://example.test/"
        )
        return client, calls

    def test_retries_503_after_retry_after_then_succeeds(self, monkeypatch) -> None:
        busy = httpx.Response(503, json={"error": "busy"}, headers={"Retry-After": "3"})
        ok = httpx.Response(200, json={"service": "omnitax"})
        sleeps: list[float] = []
        client, calls = self._client([busy, busy, ok], 2, sleeps, monkeypatch)
        assert client.get("taxonomies") == {"service": "omnitax"}
        assert len(calls) == 3
        assert sleeps == [3.0, 3.0]

    def test_gives_up_after_the_retries(self, monkeypatch) -> None:
        limited = httpx.Response(429, json={"error": "slow down"})
        sleeps: list[float] = []
        client, calls = self._client([limited], 2, sleeps, monkeypatch)
        with pytest.raises(ClientError, match="slow down") as raised:
            client.get("taxonomies")
        assert raised.value.status_code == 429
        assert len(calls) == 3
        assert sleeps == [1.0, 2.0]  # exponential without a Retry-After

    def test_delay_is_capped(self, monkeypatch) -> None:
        huge = httpx.Response(503, json={"error": "busy"}, headers={"Retry-After": "9999"})
        sleeps: list[float] = []
        client, _ = self._client([huge, httpx.Response(200, json={})], 1, sleeps, monkeypatch)
        client.get("taxonomies")
        assert sleeps == [30.0]

    def test_default_does_not_retry(self, monkeypatch) -> None:
        sleeps: list[float] = []
        client, calls = self._client(
            [httpx.Response(503, json={"error": "busy"})], 0, sleeps, monkeypatch
        )
        with pytest.raises(ClientError):
            client.get("taxonomies")
        assert len(calls) == 1 and sleeps == []

    def test_other_errors_are_not_retried(self, monkeypatch) -> None:
        sleeps: list[float] = []
        client, calls = self._client(
            [httpx.Response(400, json={"error": "bad"})], 3, sleeps, monkeypatch
        )
        with pytest.raises(ClientError):
            client.get("taxonomies")
        assert len(calls) == 1 and sleeps == []

    def test_cli_flag(self) -> None:
        with TestCliAddressPrecedence._client("--retries", "4") as client:
            assert client.retries == 4
        with TestCliAddressPrecedence._client() as client:
            assert client.retries == 0


def test_token_is_sent_as_bearer_header() -> None:
    client = Client(base_url="https://example.org", token="s" * 20)
    assert client._client.headers["authorization"] == "Bearer " + "s" * 20
    assert "authorization" not in Client(base_url="https://example.org")._client.headers


def test_token_is_refused_over_plain_http_to_a_remote_host() -> None:
    with pytest.raises(ValueError, match="plain http"):
        Client(base_url="http://example.org", token="s" * 20)
    Client(base_url="http://localhost:8080", token="s" * 20)


class TestTokenVerdict:
    def _client(self, replies: list[httpx.Response]):
        client = Client(base_url="https://example.test", token="s" * 20)
        client._client = httpx.Client(
            transport=httpx.MockTransport(lambda request: replies.pop(0)),
            base_url="https://example.test/",
        )
        return client

    def test_warns_once_when_the_server_rejects_the_token(self) -> None:
        import warnings

        from omnitax.client import TokenWarning

        client = self._client(
            [httpx.Response(200, json={}, headers={"x-token-valid": "false"})] * 3
        )
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            client.get("taxonomies")
            client.get("taxonomies")
            client.get("taxonomies")
        assert [w.category for w in caught] == [TokenWarning]
        assert "does not accept this access token" in str(caught[0].message)
        assert client.token_valid is False

    def test_valid_token_is_silent_and_a_later_rejection_warns_again(self) -> None:
        import warnings

        client = self._client(
            [
                httpx.Response(200, json={}, headers={"x-token-valid": "true"}),
                httpx.Response(200, json={}, headers={"x-token-valid": "false"}),
            ]
        )
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            client.get("taxonomies")
            assert client.token_valid is True and not caught
            client.get("taxonomies")
        assert len(caught) == 1

    def test_no_header_means_nothing_is_known(self) -> None:
        client = self._client([httpx.Response(200, json={})])
        client.get("taxonomies")
        assert client.token_valid is None

    def test_a_401_names_the_token_requirement(self) -> None:
        client = self._client(
            [httpx.Response(401, json={"error": "this server requires an access token: send ..."})]
        )
        with pytest.raises(ClientError, match="requires an access token") as raised:
            client.get("taxonomies")
        assert raised.value.status_code == 401
