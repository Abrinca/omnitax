"""Downloading the NCBI taxdump: a resumable ``httpx`` transfer.

Only what ``omnitax build`` needs.  The transfer goes to ``<destination>.part``,
resumes with HTTP ``Range`` and is renamed after the size matches.  ``httpx`` is
imported here, so a machine that only reads a taxonomy file never loads it.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import httpx

#: Chunk size for streaming transfers.
CHUNK_SIZE = 1024 * 1024

ProgressCallback = Callable[[str, int, int | None], None]


class DownloadError(RuntimeError):
    """A transfer failed on every mirror, or produced the wrong file size."""


def _partial_path(destination: Path) -> Path:
    return destination.with_name(destination.name + ".part")


def _content_range_start(value: str) -> int | None:
    # "bytes 100-999/1000"
    try:
        range_part = value.split(None, 1)[1].split("/", 1)[0]
        return int(range_part.split("-", 1)[0])
    except (IndexError, ValueError):
        return None


def _download_httpx(
    url: str,
    partial: Path,
    *,
    name: str,
    expected_size: int | None,
    progress: ProgressCallback | None,
) -> None:
    """Stream ``url`` into ``partial``, resuming from what is already there.

    A resume that does not get a ``206`` with a ``Content-Range`` starting at
    the offset (a server that ignores ``Range`` sends ``200``) starts over
    from zero.
    """
    timeout = httpx.Timeout(None, connect=30.0)
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        for attempt in (0, 1):
            offset = partial.stat().st_size if partial.exists() else 0
            if expected_size is not None and offset > expected_size:
                partial.unlink()
                offset = 0
            if expected_size is not None and offset == expected_size:
                return

            headers = {"Range": f"bytes={offset}-"} if offset else {}
            with client.stream("GET", url, headers=headers) as response:
                if response.status_code == 416:
                    # The partial file does not fit the remote file; drop it
                    # and fetch from the start once.
                    partial.unlink(missing_ok=True)
                    if attempt == 0:
                        continue
                    raise DownloadError(
                        f"{name}: server rejected the resume request"
                    ) from None
                if offset and response.status_code == 206:
                    start = _content_range_start(
                        response.headers.get("Content-Range", "")
                    )
                    if start != offset:
                        partial.unlink(missing_ok=True)
                        if attempt == 0:
                            continue
                        raise DownloadError(
                            f"{name}: server did not resume at byte {offset}"
                        )
                    mode = "ab"
                else:
                    response.raise_for_status()
                    mode = "wb"
                    offset = 0

                header = response.headers.get("Content-Length")
                remaining = int(header) if header and header.isdigit() else None
                if expected_size is not None:
                    total: int | None = expected_size
                elif remaining is not None:
                    total = offset + remaining
                else:
                    total = None

                done = offset
                with open(partial, mode) as handle:
                    for chunk in response.iter_bytes(CHUNK_SIZE):
                        handle.write(chunk)
                        done += len(chunk)
                        if progress is not None:
                            progress(name, done, total)
                return


def download_urls(
    urls: Sequence[str],
    destination: Path,
    *,
    expected_size: int | None = None,
    progress: ProgressCallback | None = None,
) -> Path:
    """Download ``urls`` into ``destination``, trying mirrors in order.

    The transfer lands in ``destination.part`` and is renamed only after the
    size matches ``expected_size`` (when given).
    """
    if not urls:
        raise ValueError("no download URLs given")
    partial = _partial_path(destination)
    partial.parent.mkdir(parents=True, exist_ok=True)
    name = destination.name
    errors: list[str] = []
    for url in urls:
        try:
            _download_httpx(
                url,
                partial,
                name=name,
                expected_size=expected_size,
                progress=progress,
            )
        except (httpx.HTTPError, DownloadError, OSError) as error:
            errors.append(f"{url}: {error}")
            continue
        size = partial.stat().st_size if partial.exists() else 0
        if expected_size is not None and size != expected_size:
            partial.unlink(missing_ok=True)
            errors.append(f"{url}: expected {expected_size} bytes, got {size}")
            continue
        break
    else:
        raise DownloadError(
            f"could not download {name}:" + "".join(f"\n  {e}" for e in errors)
        )
    partial.replace(destination)
    return destination


def remote_size(url: str) -> int | None:
    """The ``Content-Length`` of ``url``, or ``None`` when the server omits it."""
    try:
        response = httpx.head(
            url,
            follow_redirects=True,
            timeout=30.0,
            headers={"Accept-Encoding": "identity"},
        )
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise DownloadError(f"{url}: {error}") from error
    value = response.headers.get("Content-Length")
    return int(value) if value and value.isdigit() else None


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
