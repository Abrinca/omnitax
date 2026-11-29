"""Downloading a source file: a resumable ``httpx`` transfer.

Only what ``omnitax build`` needs.  The transfer goes to ``<destination>.part``, resumes with
HTTP ``Range`` and ``If-Range`` (the ``ETag`` or ``Last-Modified`` is kept in ``<destination>.part.validator``), is tried again a few times
after connection errors and ``5xx``, and is renamed once the size matches the ``Content-Length`` of the server.
``httpx`` is imported here, so a machine that only reads a taxonomy file never loads it.
"""

from __future__ import annotations

import hashlib
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import httpx

#: Chunk size for streaming transfers.
CHUNK_SIZE = 1024 * 1024
#: Tries after the first one for a connection error or a 5xx answer, and the wait before the first (it doubles).
RETRIES = 3
RETRY_DELAY = 1.0

ProgressCallback = Callable[[str, int, int | None], None]


class DownloadError(RuntimeError):
    """A transfer failed or produced the wrong file size."""


def _range_start(response: httpx.Response) -> int | None:
    """Where a ``206`` response starts: ``Content-Range: bytes 100-999/1000`` is 100."""
    try:
        return int(response.headers["Content-Range"].split(None, 1)[1].split("-", 1)[0])
    except (KeyError, IndexError, ValueError):
        return None


class Download(NamedTuple):
    """A file downloaded: where it is, its ``size`` and its checksums, computed as it arrived."""

    path: Path
    size: int
    sha256: str
    md5: str


def _hashed(path: Path | None = None) -> tuple[int, Any, Any]:
    """``(size, sha256, md5)`` hashers that have read ``path`` (none: fresh ones)."""
    sha, md5, size = hashlib.sha256(), hashlib.md5(usedforsecurity=False), 0
    if path:
        with open(path, "rb") as handle:
            while chunk := handle.read(CHUNK_SIZE):
                sha.update(chunk)
                md5.update(chunk)
                size += len(chunk)
    return size, sha, md5


def hash_file(path: Path) -> tuple[int, str, str]:
    """``(size, sha256, md5)`` of a file that was not downloaded (a cached or a local one): one pass over it."""
    size, sha, md5 = _hashed(path)
    return size, sha.hexdigest(), md5.hexdigest()


def _validator(response: httpx.Response) -> str:
    """What tells that a resumed transfer is of the same file: the strong ``ETag``, else ``Last-Modified`` (empty: neither)."""
    tag = response.headers.get("ETag", "")
    return tag if tag and not tag.startswith("W/") else response.headers.get("Last-Modified", "")


def _attempt(client: httpx.Client, url: str, partial: Path, progress: ProgressCallback | None) -> tuple[int, Any, Any, int | None]:
    """One transfer into ``partial``, resuming what is there when the server confirms it is still the same file (``If-Range`` with the validator kept
    next to it; without one the partial file is dropped).  ``(size, sha256, md5, expected size)``."""
    sidecar = partial.with_name(partial.name + ".validator")
    offset = partial.stat().st_size if partial.exists() else 0
    validator = sidecar.read_text().strip() if sidecar.exists() else ""
    if offset and not validator:  # cannot be told from a part of another file
        partial.unlink()
        offset = 0
    # identity: the bytes are saved as served (a .gz stays a .gz) and their number is the Content-Length
    headers = {"Accept-Encoding": "identity", **({"Range": f"bytes={offset}-", "If-Range": validator} if offset else {})}
    with client.stream("GET", url, headers=headers) as response:
        resumed = bool(offset) and response.status_code == 206
        if response.status_code == 416 or (resumed and _range_start(response) != offset):
            partial.unlink(missing_ok=True)
            sidecar.unlink(missing_ok=True)
            return _attempt(client, url, partial, progress)  # from the start
        response.raise_for_status()
        if not resumed:  # a new file (or the server says the old one changed: 200 to a ranged request)
            if validator_now := _validator(response):
                sidecar.write_text(validator_now)
            else:
                sidecar.unlink(missing_ok=True)
        done, sha, md5 = _hashed(partial if resumed else None)  # a resumed file is read once, for what is there already
        length = response.headers.get("Content-Length")
        total = done + int(length) if length and length.isascii() and length.isdigit() else None
        with open(partial, "ab" if resumed else "wb") as handle:
            for chunk in response.iter_raw(CHUNK_SIZE):
                handle.write(chunk)
                sha.update(chunk)
                md5.update(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(partial.name.removesuffix(".part"), done, total)
    return done, sha, md5, total


def download(url: str, destination: Path, progress: ProgressCallback | None = None) -> Download:
    """Download ``url`` into ``destination`` through ``destination.part``.  An interrupted transfer is resumed (read once, to be hashed) if the
    server says the file is the same (``If-Range``), else it starts over; connection errors and ``5xx`` answers are tried again ``RETRIES``
    times, resuming.  The bytes are those the server holds (no ``Content-Encoding`` is undone).  The checksums are those of the whole file."""
    partial = destination.with_name(destination.name + ".part")
    partial.parent.mkdir(parents=True, exist_ok=True)
    try:
        with httpx.Client(timeout=httpx.Timeout(None, connect=30.0), follow_redirects=True) as client:
            for attempt in range(RETRIES + 1):
                try:
                    done, sha, md5, total = _attempt(client, url, partial, progress)
                    break
                except (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError, httpx.HTTPStatusError) as error:
                    if attempt == RETRIES or (isinstance(error, httpx.HTTPStatusError) and error.response.status_code < 500):
                        raise
                    time.sleep(RETRY_DELAY * 2**attempt)
    except (httpx.HTTPError, OSError) as error:
        raise DownloadError(f"could not download {url}: {error}") from error
    if total is not None and done != total:
        partial.unlink(missing_ok=True)
        partial.with_name(partial.name + ".validator").unlink(missing_ok=True)
        raise DownloadError(f"could not download {url}: expected {total} bytes, got {done}")
    partial.replace(destination)
    partial.with_name(partial.name + ".validator").unlink(missing_ok=True)
    return Download(destination, done, sha.hexdigest(), md5.hexdigest())


class ProgressPrinter:
    """Callable progress reporter: rewrites one line per whole percent."""

    def __init__(self, stream: object = None) -> None:
        self.stream = stream if stream is not None else sys.stderr
        self._last: dict[str, int] = {}

    def __call__(self, name: str, done: int, total: int | None) -> None:
        if total:
            percent = int(done * 100 / total)
            if percent == self._last.get(name) and done < total:
                return
            self._last[name] = percent
            print(
                f"\r{name}: {percent:3d}% ({done / 1e6:.1f}/{total / 1e6:.1f} MB)",
                end="\n" if done >= total else "",
                file=self.stream,
                flush=True,
            )
        else:
            print(
                f"\r{name}: {done / 1e6:.1f} MB",
                end="",
                file=self.stream,
                flush=True,
            )
