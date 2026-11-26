"""Downloading a source file: a resumable ``httpx`` transfer.

Only what ``omnitax build`` needs.  The transfer goes to ``<destination>.part``, resumes with
HTTP ``Range`` and is renamed once the size matches the ``Content-Length`` of the server.
``httpx`` is imported here, so a machine that only reads a taxonomy file never loads it.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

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


def download(url: str, destination: Path, progress: ProgressCallback | None = None) -> Path:
    """Download ``url`` into ``destination`` (through ``destination.part``, which an earlier
    interrupted transfer may have left: it is resumed).  A server that ignores ``Range`` or
    does not fit the partial file starts the file over."""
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
                    done = offset if resumed else 0
                    length = response.headers.get("Content-Length")
                    total = done + int(length) if length and length.isdigit() else None
                    with open(partial, "ab" if resumed else "wb") as handle:
                        for chunk in response.iter_bytes(CHUNK_SIZE):
                            handle.write(chunk)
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
    return destination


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
