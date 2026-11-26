"""The taxdump download (``omnitax._download``), against a local HTTP server."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import omnitax
from omnitax import _download, loaders
from omnitax._download import DownloadError, download_urls, remote_size


@pytest.fixture()
def http_server(tarball):
    data = tarball.read_bytes()
    requests: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def _head(self, status: int, body: bytes, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("content-length", str(len(body)))
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()

        def do_HEAD(self) -> None:  # noqa: N802
            if self.path != "/new_taxdump.tar.gz":
                self.send_error(404)
                return
            self._head(200, data)

        def do_GET(self) -> None:  # noqa: N802
            requests.append(self.headers.get("Range"))
            if self.path != "/new_taxdump.tar.gz":
                self.send_error(404)
                return
            start = 0
            if (rng := self.headers.get("Range")) and rng.startswith("bytes="):
                start = int(rng[6:].split("-")[0])
            if start:
                body = data[start:]
                self._head(206, body, {"content-range": f"bytes {start}-{len(data) - 1}/{len(data)}"})
            else:
                body = data
                self._head(200, body)
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/new_taxdump.tar.gz", data, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_remote_size_and_download(http_server, tmp_path) -> None:
    url, data, _ = http_server
    assert remote_size(url) == len(data)
    seen: list[tuple[str, int, int | None]] = []
    target = download_urls([url], tmp_path / "d.tar.gz", expected_size=len(data), progress=lambda *a: seen.append(a))
    assert target.read_bytes() == data and not (tmp_path / "d.tar.gz.part").exists()
    assert seen and seen[-1] == ("d.tar.gz", len(data), len(data))


def test_a_partial_file_is_resumed(http_server, tmp_path) -> None:
    url, data, requests = http_server
    (tmp_path / "d.tar.gz.part").write_bytes(data[:100])
    download_urls([url], tmp_path / "d.tar.gz", expected_size=len(data))
    assert (tmp_path / "d.tar.gz").read_bytes() == data
    assert requests == ["bytes=100-"]


def test_a_wrong_size_or_a_missing_file_fails_on_every_mirror(http_server, tmp_path) -> None:
    url, data, _ = http_server
    with pytest.raises(DownloadError, match="expected"):
        download_urls([url], tmp_path / "a", expected_size=len(data) + 1)
    with pytest.raises(DownloadError, match="could not download"):
        download_urls([url.replace("new_taxdump", "missing")], tmp_path / "b")
    with pytest.raises(DownloadError):
        remote_size(url.replace("new_taxdump", "missing"))
    with pytest.raises(ValueError):
        download_urls([], tmp_path / "c")
    assert not (tmp_path / "a").exists() and not (tmp_path / "b").exists()


def test_load_downloads_the_current_taxdump(http_server, tmp_path, monkeypatch) -> None:
    url, _, requests = http_server
    monkeypatch.setattr(loaders, "NCBI_TAXDUMP", url)
    tax = omnitax.load("ncbi")
    assert tax["562"].name == "Escherichia coli" and tax.sources == (url,)
    cached = omnitax.load("ncbi", cache_dir=tmp_path / "cache")  # kept ...
    assert [p.name for p in (tmp_path / "cache").iterdir()] == ["new_taxdump.tar.gz"]
    before = len(requests)
    assert omnitax.load("ncbi", cache_dir=tmp_path / "cache")["562"].name == cached["562"].name
    assert len(requests) == before  # ... and reused
    assert _download.CHUNK_SIZE > 0


def test_urls_replace_the_default_sources(http_server, tmp_path) -> None:
    url, _, requests = http_server
    tax = omnitax.load("ncbi", "my-mirror", urls=[url])
    assert tax["562"].name == "Escherichia coli" and tax.version == "my-mirror" and tax.sources == (url,)
    with pytest.raises(ValueError, match="not both"):
        omnitax.load("ncbi", files=[tmp_path], urls=[url])
