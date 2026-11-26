"""The transport (``omnitax.client``): base URLs, path prefixes, retries, connection errors."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from omnitax import cli
from omnitax.client import Client, ClientError, normalize_base_url


@pytest.fixture()
def recording_server():
    """A tiny HTTP server recording request paths; returns ``(port, paths)``."""
    paths: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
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
    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("https://api.example.org/omnitax", "https://api.example.org/omnitax"),
            ("https://api.example.org/omnitax/", "https://api.example.org/omnitax"),  # no trailing slash
            ("http://example.org/", "http://example.org"),
            ("127.0.0.1:8765", "http://127.0.0.1:8765"),  # a bare host gets http
            ("example.org/omnitax", "http://example.org/omnitax"),
        ],
    )
    def test_valid_urls(self, url: str, expected: str) -> None:
        assert normalize_base_url(url) == expected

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
        with Client(f"http://127.0.0.1:{port}/omnitax") as client:
            assert client.get("taxonomies") == {"path": "/omnitax/taxonomies"}
        assert paths == ["/omnitax/taxonomies"]


def test_exactly_one_address() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        Client()
    with pytest.raises(ValueError, match="exactly one"):
        Client("http://example.org", socket="/tmp/x.sock")


@pytest.mark.parametrize(
    "flags",
    [
        ("--url", "http://example.org", "--socket", "/tmp/x.sock"),
        ("--url", "http://example.org", "--tcp", "127.0.0.1:8765"),
        ("--db", "/tmp/t.sqlite", "--url", "http://localhost:1"),
    ],
)
def test_address_flags_are_mutually_exclusive(flags: tuple[str, ...]) -> None:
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
        client = Client("http://example.test", retries=retries)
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

    @pytest.mark.parametrize(("status", "retries"), [(503, 0), (400, 3)])  # off by default; other errors are never retried
    def test_not_retried(self, status, retries, monkeypatch) -> None:
        sleeps: list[float] = []
        client, calls = self._client([httpx.Response(status, json={"error": "x"})], retries, sleeps, monkeypatch)
        with pytest.raises(ClientError):
            client.get("taxonomies")
        assert len(calls) == 1 and sleeps == []


def test_a_connection_error_is_a_client_error_also_when_streaming() -> None:
    with Client("http://127.0.0.1:1") as client:
        with pytest.raises(ClientError, match="cannot talk to omnitax"):
            client.get("taxonomies")
        with pytest.raises(ClientError, match="cannot talk to omnitax"):
            list(client.lines("rows/nodes"))


class TestHeaders:
    @staticmethod
    def _client(monkeypatch, replies, **kwargs):
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return replies[min(len(calls), len(replies)) - 1]

        real = httpx.Client
        monkeypatch.setattr("omnitax.client.httpx.Client", lambda **kw: real(**{**kw, "transport": httpx.MockTransport(handler)}))
        monkeypatch.setattr("omnitax.client.time.sleep", lambda s: None)
        return Client("http://example.test", **kwargs), calls

    def test_sent_with_every_request_including_streams_and_retries(self, monkeypatch) -> None:
        busy = httpx.Response(503, json={})
        client, calls = self._client(monkeypatch, [busy, httpx.Response(200, json={"a": 1}), httpx.Response(200, text='{"b": 2}\n')], retries=1, headers={"Authorization": "Bearer s3cret"})
        assert client.get("x") == {"a": 1} and list(client.lines("y")) == [{"b": 2}]
        assert len(calls) == 3 and all(c.headers["authorization"] == "Bearer s3cret" for c in calls)  # the retry too
        assert calls[0].headers["user-agent"].startswith("omnitax/")

    def test_a_default_is_replaced_whatever_the_case(self, monkeypatch) -> None:
        client, calls = self._client(monkeypatch, [httpx.Response(200, json={})], headers={"USER-AGENT": "app/1"})
        client.get("x")
        assert calls[0].headers.get_list("user-agent") == ["app/1"]

    def test_values_stay_out_of_errors_and_reprs(self, monkeypatch) -> None:
        client, _ = self._client(monkeypatch, [httpx.Response(500, json={"error": "bad"})], headers={"X-Token": "s3cret"})
        with pytest.raises(ClientError) as raised:
            client.get("x")
        assert "s3cret" not in str(raised.value) + repr(client) + repr(client._client)


def test_header_option_is_parsed_and_malformed_ones_are_refused(capsys) -> None:
    from omnitax import cli

    args = cli.build_parser().parse_args(["list", "--header", "X-A: 1", "--header", "Authorization:Bearer a:b"])
    assert dict(args.header) == {"X-A": "1", "Authorization": "Bearer a:b"}
    for bad in ("nocolon-s3cret", ": s3cret", "bad name: s3cret"):
        with pytest.raises(SystemExit):
            cli.build_parser().parse_args(["list", "--header", bad])
        assert "s3cret" not in capsys.readouterr().err
