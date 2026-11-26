"""Downloading a source file: a resumable ``httpx`` transfer.

Only what ``omnitax build`` needs.  The transfer goes to ``<destination>.part``, resumes with
HTTP ``Range`` and is renamed once the size matches the ``Content-Length`` of the server.
``httpx`` is imported here, so a machine that only reads a taxonomy file never loads it.
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import httpx

#: Chunk size for streaming transfers.
CHUNK_SIZE = 1024 * 1024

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


def download(url: str, destination: Path, progress: ProgressCallback | None = None) -> Download:
    """Download ``url`` into ``destination`` (through ``destination.part``, which an earlier
    interrupted transfer may have left: it is resumed, and read once to be hashed).  A server that ignores ``Range`` or
    does not fit the partial file starts the file over.  The checksums are those of the whole file."""
    partial = destination.with_name(destination.name + ".part")
    partial.parent.mkdir(parents=True, exist_ok=True)
    name = destination.name
    try:
        with httpx.Client(timeout=httpx.Timeout(None, connect=30.0), follow_redirects=True) as client:
            for _ in range(2):  # the second time from the start, when the partial file did not fit
                offset = partial.stat().st_size if partial.exists() else 0
                with client.stream("GET", url, headers={"Range": f"bytes={offset}-"} if offset else {}) as response:
                    resumed = bool(offset) and response.status_code == 206
                    if response.status_code == 416 or (resumed and _range_start(response) != offset):
                        partial.unlink(missing_ok=True)
                        continue
                    response.raise_for_status()
                    done, sha, md5 = _hashed(partial if resumed else None)  # a resumed file is read once, for what is there already
                    length = response.headers.get("Content-Length")
                    total = done + int(length) if length and length.isdigit() else None
                    with open(partial, "ab" if resumed else "wb") as handle:
                        for chunk in response.iter_bytes(CHUNK_SIZE):
                            handle.write(chunk)
                            sha.update(chunk)
                            md5.update(chunk)
                            done += len(chunk)
                            if progress is not None:
                                progress(name, done, total)
                    break
            else:
                raise DownloadError(f"{name}: the server rejected the resume request")
    except (httpx.HTTPError, OSError) as error:
        raise DownloadError(f"could not download {url}: {error}") from error
    if total is not None and done != total:
        partial.unlink(missing_ok=True)
        raise DownloadError(f"could not download {url}: expected {total} bytes, got {done}")
    partial.replace(destination)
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
