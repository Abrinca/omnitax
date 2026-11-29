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
def http_server(tarball):  # noqa: C901
    """A server of one file, ``/new_taxdump.tar.gz``, that notes the ``Range`` of every GET.  ``state`` makes it misbehave: ``etag`` (the validator;
    ``None``: none), ``data`` (the file now), ``fail`` (statuses to answer first), ``cut`` (the first answer ends after that many bytes),
    ``encoding`` (a ``Content-Encoding`` header on the answers)."""
    state: dict = {"data": tarball.read_bytes(), "etag": '"v1"', "fail": [], "cut": None, "encoding": None}
    requests: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def _head(self, status: int, body: bytes, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("content-length", str(len(body)))
            if state["etag"]:
                self.send_header("etag", state["etag"])
            if state["encoding"]:
                self.send_header("content-encoding", state["encoding"])
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()

        def do_HEAD(self) -> None:
            if self.path != "/new_taxdump.tar.gz":
                self.send_error(404)
                return
            self._head(200, state["data"])

        def do_GET(self) -> None:
            data = state["data"]
            requests.append(self.headers.get("Range"))
            if self.path != "/new_taxdump.tar.gz":
                self.send_error(404)
                return
            if state["fail"]:
                self.send_error(state["fail"].pop(0))
                return
            start = 0
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes=") and self.headers.get("If-Range", state["etag"]) == state["etag"]:  # a changed file is sent whole
                start = int(rng[6:].split("-")[0])
            if start >= len(data) > 0 and rng:
                self.send_error(416)
                return
            body = data[start:]
            if start:
                self._head(206, body, {"content-range": f"bytes {start}-{len(data) - 1}/{len(data)}"})
            else:
                self._head(200, body)
            if (cut := state["cut"]) is not None:  # the connection drops in the middle of the body
                state["cut"] = None
                self.wfile.write(body[:cut])
                self.wfile.flush()
                self.close_connection = True
                return
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/new_taxdump.tar.gz", state["data"], requests, state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_download(http_server, tmp_path) -> None:
    url, data, _, _ = http_server
    seen: list[tuple[str, int, int | None]] = []
    got = download(url, tmp_path / "d.tar.gz", lambda *a: seen.append(a))
    target = got.path
    assert got.size == len(data) and got.sha256 == hashlib.sha256(data).hexdigest() and got.md5 == hashlib.md5(data).hexdigest()  # hashed on the way
    assert target.read_bytes() == data and not (tmp_path / "d.tar.gz.part").exists()
    assert seen and seen[-1] == ("d.tar.gz", len(data), len(data))


def test_a_partial_file_is_resumed(http_server, tmp_path) -> None:
    url, data, requests, _ = http_server
    (tmp_path / "d.tar.gz.part").write_bytes(data[:100])
    (tmp_path / "d.tar.gz.part.validator").write_text('"v1"')  # what the server said of the file the part is of
    download(url, tmp_path / "d.tar.gz")
    assert (tmp_path / "d.tar.gz").read_bytes() == data
    assert requests == ["bytes=100-"] and sorted(p.name for p in tmp_path.iterdir()) == ["d.tar.gz"]  # nothing is left beside it


def test_a_partial_file_that_does_not_fit_starts_over(http_server, tmp_path) -> None:
    url, data, _, _ = http_server
    (tmp_path / "d.tar.gz.part").write_bytes(data + b"too long")  # the server answers 206 at a wrong offset or 200
    (tmp_path / "d.tar.gz.part.validator").write_text('"v1"')
    download(url, tmp_path / "d.tar.gz")
    assert (tmp_path / "d.tar.gz").read_bytes() == data


def test_a_partial_file_of_a_file_that_changed_is_not_mixed_in(http_server, tmp_path) -> None:
    url, data, requests, _ = http_server
    (tmp_path / "d.tar.gz.part").write_bytes(bytes(100))  # the first 100 bytes of the file when it was another one
    (tmp_path / "d.tar.gz.part.validator").write_text('"v0"')
    got = download(url, tmp_path / "d.tar.gz")
    assert (tmp_path / "d.tar.gz").read_bytes() == data and got.sha256 == hashlib.sha256(data).hexdigest()  # the server sent it whole: If-Range did not match
    assert requests == ["bytes=100-"]


def test_a_partial_file_that_cannot_be_validated_is_dropped(http_server, tmp_path) -> None:
    url, data, requests, _ = http_server
    (tmp_path / "d.tar.gz.part").write_bytes(bytes(100))  # no validator beside it: it may be a part of anything
    download(url, tmp_path / "d.tar.gz")
    assert (tmp_path / "d.tar.gz").read_bytes() == data and requests == [None]


def test_a_server_without_validators_never_resumes(http_server, tmp_path, monkeypatch) -> None:
    from omnitax import _download

    monkeypatch.setattr(_download, "RETRY_DELAY", 0)
    url, data, requests, state = http_server
    state["etag"], state["cut"] = None, 100  # the first answer is cut; the part cannot be told to be of the same file, so the retry starts over
    download(url, tmp_path / "d.tar.gz")
    assert (tmp_path / "d.tar.gz").read_bytes() == data and requests == [None, None]


def test_a_content_encoding_is_not_undone(http_server, tmp_path) -> None:
    import gzip

    url, _, _, state = http_server
    packed = gzip.compress(b"a taxonomy\n" * 100)
    state["data"], state["encoding"] = packed, "gzip"
    got = download(url, tmp_path / "d.gz")
    assert (tmp_path / "d.gz").read_bytes() == packed and got.size == len(packed) and got.sha256 == hashlib.sha256(packed).hexdigest()


def test_connection_errors_and_5xx_are_tried_again(http_server, tmp_path, monkeypatch) -> None:
    from omnitax import _download

    monkeypatch.setattr(_download, "RETRY_DELAY", 0)
    url, data, requests, state = http_server
    state["fail"] = [503, 500]
    download(url, tmp_path / "a.gz")
    assert (tmp_path / "a.gz").read_bytes() == data and len(requests) == 3
    requests.clear()
    state["cut"] = 100  # the connection drops in the middle of the body
    download(url, tmp_path / "b.gz")
    assert (tmp_path / "b.gz").read_bytes() == data and len(requests) == 2
    state["fail"] = [503] * 10
    with pytest.raises(DownloadError, match="503"):  # not for ever
        download(url, tmp_path / "c.gz")
    state["fail"] = [404]
    requests.clear()
    with pytest.raises(DownloadError, match="404"):  # and not for what will not change
        download(url, tmp_path / "d.gz")
    assert len(requests) == 1


def test_stream_lines_reads_a_big_file_without_keeping_it(http_server, tmp_path) -> None:
    url, _, _, state = http_server
    text = b"#header\r\nGCF_1\tx\nGCF_2\ty\n\nlast without newline"
    state["data"] = text
    record: list[dict] = []
    lines = list(loaders._stream_lines(url, record.append))
    assert lines == ["#header", "GCF_1\tx", "GCF_2\ty", "", "last without newline"]
    assert record == [{"source": url, "size": len(text), "sha256": hashlib.sha256(text).hexdigest(), "verified": None}]  # recorded when the last line is read
    state["data"] = b"caf\xe9\n"  # not UTF-8
    with pytest.raises(ValueError, match="not UTF-8"):
        list(loaders._stream_lines(url, record.append))
    with pytest.raises(DownloadError, match="could not download"):
        list(loaders._stream_lines(url.replace("new_taxdump", "missing"), record.append))
    assert len(record) == 1


def test_a_url_with_a_query_is_named_by_its_path_and_recorded_without_the_query(tmp_path, monkeypatch) -> None:
    from omnitax import _download

    data = b"x"
    monkeypatch.setattr(_download, "download", lambda url, destination, progress: (destination.write_bytes(data), _download.Download(destination, 1, hashlib.sha256(data).hexdigest(), "0"))[1])
    record: list[dict] = []
    got = loaders._fetch("https://example.org/files/metadata.tsv.gz?token=SECRET#frag", tmp_path, None, record.append, keep=True)
    assert got == tmp_path / "metadata.tsv.gz"  # (so that it is read as gzip)
    assert record[0]["source"] == "https://example.org/files/metadata.tsv.gz" and "SECRET" not in str(record)
    record.clear()
    loaders._fetch("https://example.org/files/metadata.tsv.gz?token=OTHER", tmp_path, None, record.append)  # found in the cache
    assert record[0]["source"] == "https://example.org/files/metadata.tsv.gz"


def test_a_missing_file_fails(http_server, tmp_path) -> None:
    url, _, _, _ = http_server
    with pytest.raises(DownloadError, match="could not download"):
        download(url.replace("new_taxdump", "missing"), tmp_path / "b")
    assert not (tmp_path / "b").exists()


def test_load_downloads_the_current_taxdump(http_server, tmp_path, monkeypatch) -> None:
    url, _, requests, _ = http_server
    monkeypatch.setattr(loaders, "NCBI_TAXDUMP", url)
    tax = omnitax.load("ncbi")
    assert tax["562"].name == "Escherichia coli" and [f["source"] for f in tax.provenance["files"]] == [url]
    cached = omnitax.load("ncbi", cache_dir=tmp_path / "cache")  # kept ...
    assert [p.name for p in (tmp_path / "cache").iterdir()] == ["new_taxdump.tar.gz"]
    before = len(requests)
    assert omnitax.load("ncbi", cache_dir=tmp_path / "cache")["562"].name == cached["562"].name
    assert len(requests) == before  # ... and reused


def test_urls_replace_the_default_sources(http_server, tmp_path) -> None:
    url, _, _, _ = http_server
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


# -- NCBI dates and GTDB link files are checked before the first download -------------------------


def _main(capsys, *argv: str) -> tuple[int, str]:
    from omnitax import cli

    code = cli.main(list(argv))
    return code, capsys.readouterr().err


def test_ncbi_dates_that_cannot_be_dumps_are_refused_without_any_request(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(loaders, "NCBI_ARCHIVE", "http://127.0.0.1:1/")  # a request would be an error of another kind
    monkeypatch.setattr(loaders, "NCBI_TAXDUMP", "http://127.0.0.1:1/new_taxdump.tar.gz")
    loaders.ncbi_dates.cache_clear()
    for date, message in (("2018-11-01", "archive begins on 2018-12-01"), ("2999-01-01", "has not come"), ("2019-02-30", "a date"), ("2019-2-1", "a date"), ("march", "a date")):
        code, err = _main(capsys, "build", "-q", "-o", str(tmp_path / "t.sqlite"), f"ncbi:{date}")
        assert code == 1 and message in err and "127.0.0.1" not in err and not (tmp_path / "t.sqlite").exists(), (date, err)


def test_every_ncbi_date_is_checked_before_anything_is_built(site, tmp_path, capsys) -> None:
    from conftest import DATA

    out = tmp_path / "t.sqlite"
    code, err = _main(capsys, "build", "-q", "-o", str(out), f"--file=custom={DATA / 'custom.tsv'}", "custom:first", "ncbi:2019-02-01", "ncbi:2019-03-15")
    assert code == 1 and "nearest 2019-02-01 and 2019-04-01" in err and "current dump is of 2026-11-26" in err
    assert not out.exists()  # the custom taxonomy before it was not built
    assert _main(capsys, "build", "-q", "-o", str(out), "ncbi:2019-02-01", "ncbi:2026-11-26")[0] == 0  # the archive, and the day of the current dump


def test_builds_from_files_ask_nothing_of_the_network(tarball, tmp_path, monkeypatch, capsys) -> None:
    import httpx
    from conftest import DATA, DUMP_DAY

    def refuse(*args, **kwargs):
        raise AssertionError(f"a request was made: {args}")

    monkeypatch.setattr(httpx, "get", refuse)
    monkeypatch.setattr(httpx, "head", refuse)
    monkeypatch.setattr(httpx, "stream", refuse)
    monkeypatch.setattr(loaders, "NCBI_ARCHIVE", "http://127.0.0.1:1/")
    loaders.ncbi_dates.cache_clear()
    out = tmp_path / "t.sqlite"
    gtdb = [f"--file=gtdb-links={DATA / 'gtdb' / f'{k}_metadata_r232.tsv'}" for k in ("bac120", "ar53")]
    for version in ("current", DUMP_DAY, "mine"):
        assert _main(capsys, "build", "-q", "-o", str(out), f"--file=ncbi={tarball}", *gtdb, f"ncbi:{version}+gtdb:232")[0] == 0
    assert _main(capsys, "build", "-q", "-o", str(out), f"--file=ncbi={tarball}", *gtdb, "ncbi+gtdb:mine")[0] == 0  # a label of the links: they are given


def test_the_metadata_of_ncbi_gtdb_can_be_downloaded_from_given_urls(site, tmp_path, capsys) -> None:
    from conftest import DATA

    base = loaders.NCBI_ARCHIVE.rsplit("/archive/", 1)[0]
    urls = []
    for kind in ("bac120", "ar53"):
        data = (DATA / "gtdb" / f"{kind}_metadata_r232.tsv").read_bytes()
        site[f"/gtdb/{kind}_metadata_r232.tsv"] = (data, {})
        urls.append(f"{base}/gtdb/{kind}_metadata_r232.tsv")
    out = tmp_path / "t.sqlite"
    build = ["build", "-q", "-o", str(out), f"--file=ncbi={DATA / 'ncbi'}"]
    assert _main(capsys, *build, *(f"--source-url=gtdb-links={u}" for u in urls), "ncbi:current+gtdb:232")[0] == 0
    ncbi = omnitax.open(out, "ncbi:current")
    assert ncbi.link("GCF_000005845.2").taxon.id == "83333" and ncbi.stats()["links"] == 6
    recorded = ncbi.store.link_sources["gtdb:232"].provenance["files"]
    assert [f["source"] for f in recorded] == urls and all(f["sha256"] and f["verified"] is None for f in recorded)  # recorded under their URLs, as other downloads are
    assert _main(capsys, *build, f"--source-url=gtdb-links={urls[0]}", "ncbi:current+gtdb:mine")[0] == 0  # one file, a label: they are your files
    code, err = _main(capsys, *build, f"--source-url=gtdb-links={urls[0]}", f"--file=gtdb-links={DATA / 'gtdb'}", "ncbi:current+gtdb:232")
    assert code == 1 and "gtdb-links: give --file or --source-url, not both" in err
    code, err = _main(capsys, *build, f"--source-url=gtdb-links={urls[0]}.missing", "ncbi:current+gtdb:232")
    assert code == 1 and "could not download" in err
