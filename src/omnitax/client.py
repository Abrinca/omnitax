"""HTTP transport to a running ``omnitax serve``: what :class:`omnitax.remote.RemoteStore` needs.

Connects to a Unix socket or to an ``http://`` / ``https://`` base URL (with or
without a path prefix), retries 429/503 and talks JSON.
``httpx`` is imported here, so a machine that only reads a taxonomy file never
loads it.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlsplit, urlunsplit

import httpx

from . import __version__

#: Statuses that are retried (a proxy that limits requests, or an unavailable file): after the ``Retry-After`` the response gives, if it gives one.
RETRY_STATUSES = frozenset({429, 503})

#: Longest wait between two attempts, in seconds.
MAX_RETRY_DELAY = 30.0


def normalize_prefix(prefix: str) -> str:
    """A path prefix as ``/a/b`` (no trailing slash; ``""`` for none)."""
    text = prefix.strip().strip("/")
    if any(c in text for c in "?#") or "://" in text:
        raise ValueError(f"a prefix is a path such as /taxonomy, not {prefix!r}")
    return f"/{text}" if text else ""


def normalize_base_url(url: str) -> str:
    """Validate a base URL and strip its trailing slash.

    Accepts ``http://`` and ``https://`` URLs, with or without a path prefix
    (e.g. ``https://api.example.org/omnitax``).  A bare ``host:port`` gets
    ``http://`` prepended.
    """
    text = url.strip()
    if not text:
        raise ValueError("empty server URL")
    if "://" not in text:
        text = "http://" + text
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https"):
        raise ValueError(
            f"unsupported URL scheme {parts.scheme!r}; use http:// or https://"
        )
    if not parts.hostname:
        raise ValueError(f"server URL has no host: {url!r}")
    try:
        _ = parts.port
    except ValueError as error:
        raise ValueError(f"invalid port in server URL {url!r}") from error
    if parts.query or parts.fragment:
        raise ValueError("server URL must not contain a query or fragment")
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


class ClientError(RuntimeError):
    """Any failure talking to the server, including HTTP 4xx/5xx replies."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class BadRequest(ClientError, ValueError):
    """A ``400``: the server refused the arguments (also a ``ValueError``, as a store at hand refuses them)."""


class NotFound(ClientError, KeyError):
    """A ``404``: no such taxonomy (also a ``KeyError``, as a store at hand says)."""

    __str__ = Exception.__str__  # (a KeyError shows its message in quotes)


class Client:
    """A small synchronous JSON client for the server at ``url`` (``http://host:port``, optionally
    with a path prefix; ``https://`` certificates are verified) or on a Unix ``socket``: give
    exactly one.  ``timeout`` is the read timeout in seconds (default: none, a big batch can be
    slow); ``retries`` is how often a 429 or 503 is retried (after its ``Retry-After`` if it has one).  ``prefix`` is the path the routes are mounted under (``/taxonomy``): on a URL it comes after the URL's own path
    (``https://host/api`` with ``/taxonomy`` is ``https://host/api/taxonomy``), on a socket after nothing.  ``headers`` are sent with
    every request (streams and retries too), replacing a default of the same name (``User-Agent``; names are
    case-insensitive).  They are for whatever sits in front of the server (a token, proxy credentials); omnitax does
    nothing with them and keeps their values out of its messages."""

    def __init__(
        self,
        url: str | None = None,
        *,
        socket: str | os.PathLike[str] | None = None,
        timeout: float | None = None,
        retries: int = 0,
        headers: Mapping[str, str] | None = None,
        prefix: str = "",
    ) -> None:
        if (socket is None) == (url is None):
            raise ValueError("exactly one of url and socket is required")
        self.socket = Path(socket) if socket is not None else None
        self.url = normalize_base_url(url) if url is not None else None
        self.retries = max(0, retries)
        sent = httpx.Headers({"user-agent": f"omnitax/{__version__}"})
        sent.update(headers or {})
        transport = httpx.HTTPTransport(uds=str(self.socket)) if self.socket else None
        # The trailing slash matters: httpx keeps the path prefix only when request paths are relative.
        self.prefix = normalize_prefix(prefix)
        self._client = httpx.Client(
            transport=transport,
            base_url=f"{self.url or 'http://omnitax.local'}{self.prefix}/",
            timeout=httpx.Timeout(timeout, connect=30.0),
            headers=sent,
        )

    def _send(self, method: str, path: str, *, stream: bool = False, **kwargs: Any) -> httpx.Response:
        request = self._client.build_request(method, path, **kwargs)
        for attempt in range(self.retries + 1):
            try:
                response = self._client.send(request, stream=stream)
            except httpx.HTTPError as error:
                raise ClientError(self._connection_message(error)) from error
            if response.status_code not in RETRY_STATUSES or attempt == self.retries:
                break
            response.close()
            time.sleep(_retry_delay(response, attempt))
        if response.status_code >= 400:
            response.read()
            response.close()
            raise {400: BadRequest, 404: NotFound}.get(response.status_code, ClientError)(_error_message(response), response.status_code)
        return response

    def _connection_message(self, error: httpx.HTTPError) -> str:
        return f"cannot talk to omnitax {'on ' + str(self.socket) if self.socket else 'at ' + str(self.url)}: {error}"

    # -- calls ------------------------------------------------------------
    def get(self, path: str) -> Any:
        return self._send("GET", path).json()

    def post(self, path: str, payload: Mapping[str, Any]) -> Any:
        return self._send("POST", path, json=dict(payload)).json()

    def lines(self, path: str) -> Iterator[Any]:
        """The JSON records of a newline-delimited stream, as they arrive."""
        response = self._send("GET", path, stream=True)
        try:
            for line in response.iter_lines():
                if line:
                    yield json.loads(line)
        except httpx.HTTPError as error:
            raise ClientError(self._connection_message(error)) from error
        finally:
            response.close()

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    """Seconds to wait before retry ``attempt + 1``: ``Retry-After``, but at
    least 1, 2, 4... s, and at most :data:`MAX_RETRY_DELAY`."""
    try:
        advised = float(response.headers.get("retry-after", 0))
    except ValueError:  # an HTTP date: not worth parsing
        advised = 0.0
    return min(MAX_RETRY_DELAY, max(advised, 2.0**attempt))


def _error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError):
        payload = None
    if isinstance(payload, Mapping) and "error" in payload:
        return f"server error ({response.status_code}): {payload['error']}"
    text = response.text.strip()
    return f"server error ({response.status_code}): {text or response.reason_phrase}"
