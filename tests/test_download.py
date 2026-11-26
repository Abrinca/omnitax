"""The taxdump download (``omnitax._download``), against a local HTTP server."""

from __future__ import annotations

import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import omnitax
from omnitax import loaders
from omnitax._download import DownloadError, download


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

        def do_HEAD(self) -> None:
            if self.path != "/new_taxdump.tar.gz":
                self.send_error(404)
                return
            self._head(200, data)

        def do_GET(self) -> None:
            requests.append(self.headers.get("Range"))
            if self.path != "/new_taxdump.tar.gz":
                self.send_error(404)
                return
            start = 0
            if (rng := self.headers.get("Range")) and rng.startswith("bytes="):
                start = int(rng[6:].split("-")[0])
            if start >= len(data) > 0 and rng:
                self.send_error(416)
                return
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


def test_download(http_server, tmp_path) -> None:
    url, data, _ = http_server
    seen: list[tuple[str, int, int | None]] = []
    got = download(url, tmp_path / "d.tar.gz", lambda *a: seen.append(a))
    target = got.path
    assert got.size == len(data) and got.sha256 == hashlib.sha256(data).hexdigest() and got.md5 == hashlib.md5(data).hexdigest()  # hashed on the way
    assert target.read_bytes() == data and not (tmp_path / "d.tar.gz.part").exists()
    assert seen and seen[-1] == ("d.tar.gz", len(data), len(data))


def test_a_partial_file_is_resumed(http_server, tmp_path) -> None:
    url, data, requests = http_server
    (tmp_path / "d.tar.gz.part").write_bytes(data[:100])
    download(url, tmp_path / "d.tar.gz")
    assert (tmp_path / "d.tar.gz").read_bytes() == data
    assert requests == ["bytes=100-"]


def test_a_partial_file_that_does_not_fit_starts_over(http_server, tmp_path) -> None:
    url, data, _ = http_server
    (tmp_path / "d.tar.gz.part").write_bytes(data + b"too long")  # the server answers 206 at a wrong offset or 200
    download(url, tmp_path / "d.tar.gz")
    assert (tmp_path / "d.tar.gz").read_bytes() == data


def test_a_missing_file_fails(http_server, tmp_path) -> None:
    url, _, _ = http_server
    with pytest.raises(DownloadError, match="could not download"):
        download(url.replace("new_taxdump", "missing"), tmp_path / "b")
    assert not (tmp_path / "b").exists()


def test_load_downloads_the_current_taxdump(http_server, tmp_path, monkeypatch) -> None:
    url, _, requests = http_server
    monkeypatch.setattr(loaders, "NCBI_TAXDUMP", url)
    tax = omnitax.load("ncbi")
    assert tax["562"].name == "Escherichia coli" and [f["source"] for f in tax.provenance["files"]] == [url]
    cached = omnitax.load("ncbi", cache_dir=tmp_path / "cache")  # kept ...
    assert [p.name for p in (tmp_path / "cache").iterdir()] == ["new_taxdump.tar.gz"]
    before = len(requests)
    assert omnitax.load("ncbi", cache_dir=tmp_path / "cache")["562"].name == cached["562"].name
    assert len(requests) == before  # ... and reused


def test_urls_replace_the_default_sources(http_server, tmp_path) -> None:
    url, _, _ = http_server
    tax = omnitax.load("ncbi", "my-mirror", urls=[url])
    assert tax["562"].name == "Escherichia coli" and tax.version == "my-mirror" and [f["source"] for f in tax.provenance["files"]] == [url]
    with pytest.raises(ValueError, match="not both"):
        omnitax.load("ncbi", files=[tmp_path], urls=[url])


# -- provenance and the versions of NCBI -----------------------------------------


@pytest.fixture()
def site(tarball, tmp_path, monkeypatch):
    """A stand-in for NCBI: the current dump with its ``.md5``, and an archive of monthly dumps (zips named by date)."""
    import zipfile

    from conftest import DATA

    data = tarball.read_bytes()
    files: dict[str, tuple[bytes, dict]] = {"/pub/new_taxdump.tar.gz": (data, {"Last-Modified": "Thu, 26 Nov 2026 14:42:57 GMT"}), "/pub/new_taxdump.tar.gz.md5": (f"{hashlib.md5(data).hexdigest()}  new_taxdump.tar.gz\n".encode(), {})}
    for date in ("2019-01-01", "2019-02-01", "2019-04-01"):
        zip_path = tmp_path / f"new_taxdump_{date}.zip"
        with zipfile.ZipFile(zip_path, "w") as archive:
            for f in (DATA / "ncbi").iterdir():
                archive.write(f, f.name)
        files[f"/archive/new_taxdump_{date}.zip"] = (zip_path.read_bytes(), {})
    files["/archive/"] = ("".join(f'<a href="new_taxdump_{d}.zip">new_taxdump_{d}.zip</a>' for d in ("2019-01-01", "2019-02-01", "2019-04-01")).encode(), {})

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path not in files:
                self.send_error(404)
                return
            body, headers = files[self.path]
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(body)

        do_HEAD = do_GET

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(loaders, "NCBI_TAXDUMP", f"{base}/pub/new_taxdump.tar.gz")
    monkeypatch.setattr(loaders, "NCBI_ARCHIVE", f"{base}/archive/")
    loaders.ncbi_dates.cache_clear()
    yield files
    loaders.ncbi_dates.cache_clear()
    server.shutdown()
    server.server_close()


def test_the_version_of_the_current_dump_is_its_date_and_every_file_is_recorded(site) -> None:
    from conftest import DUMP_DAY

    data = site["/pub/new_taxdump.tar.gz"][0]
    tax = omnitax.load("ncbi")
    assert tax.version == DUMP_DAY == omnitax.load("ncbi", "current").version == omnitax.load("ncbi", DUMP_DAY).version  # a date that is the current dump's
    assert tax.provenance["files"] == [{"source": loaders.NCBI_TAXDUMP, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "verified": "md5"}]


def test_a_download_that_is_not_the_published_file_fails(site, tmp_path) -> None:
    site["/pub/new_taxdump.tar.gz.md5"] = (b"0" * 32 + b"  new_taxdump.tar.gz\n", {})
    with pytest.raises(DownloadError, match="published"):
        omnitax.load("ncbi", cache_dir=tmp_path / "cache")
    assert list((tmp_path / "cache").iterdir()) == []  # nothing is kept


def test_the_archive_gives_the_dumps_of_the_first_of_each_month(site) -> None:
    tax = omnitax.load("ncbi", "2019-02-01")
    assert tax.version == "2019-02-01" and tax["562"].name == "Escherichia coli" and [f["source"] for f in tax.provenance["files"]] == [loaders.NCBI_ARCHIVE + "new_taxdump_2019-02-01.zip"]
    assert tax.provenance["files"][0]["verified"] is None  # the archive publishes no checksum
    with pytest.raises(ValueError, match=r"nearest 2019-02-01 and 2019-04-01.*current dump is of 2026-11-26"):
        omnitax.load("ncbi", "2019-03-15")
    with pytest.raises(ValueError, match="a date"):
        omnitax.load("ncbi", "march")


def test_local_files_are_recorded_and_dated_too(tarball, site, tmp_path) -> None:
    from conftest import DUMP_DAY

    tax = omnitax.load("ncbi", files=[tarball])
    assert tax.version == DUMP_DAY and tax.provenance["files"][0] == {"source": str(tarball.resolve()), "size": tarball.stat().st_size, "sha256": hashlib.sha256(tarball.read_bytes()).hexdigest(), "verified": None}
    zip_path = tmp_path / "new_taxdump_2019-01-01.zip"
    zip_path.write_bytes(site["/archive/new_taxdump_2019-01-01.zip"][0])
    assert omnitax.load("ncbi", files=[zip_path]).version == "2019-01-01"  # the date of an archive dump is in its name
    with pytest.raises(ValueError, match="dump is of 2026-11-26, not 2019-01-01"):
        omnitax.load("ncbi", "2019-01-01", files=[tarball])
    assert omnitax.load("ncbi", "mine", files=[tarball]).version == "mine"  # a label is a label


def test_a_file_of_a_url_is_recorded_under_its_url_whether_downloaded_or_cached(site, tmp_path) -> None:
    cache = tmp_path / "cache"
    first = omnitax.load("ncbi", cache_dir=cache).provenance["files"][0]
    again = omnitax.load("ncbi", cache_dir=cache).provenance["files"][0]  # found in the cache this time
    assert first["source"] == again["source"] == loaders.NCBI_TAXDUMP and first["path"] == again["path"] == str((cache / "new_taxdump.tar.gz").resolve())
    assert first["sha256"] == again["sha256"] and first["verified"] == "md5" and again["verified"] is None  # only a download is checked
    assert "path" not in omnitax.load("ncbi").provenance["files"][0]  # a download that is not kept has no path
