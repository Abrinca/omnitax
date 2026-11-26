"""The ``/taxonomy/*`` endpoints, and a small standalone server around them.

Each endpoint is one :class:`omnitax.taxdb.TaxDb` method: the JSON in the
request is the method's arguments and the JSON out is its result, so
:class:`omnitax.Taxonomy` gets the same answers from a server and from a file.
The calls are cheap (index lookups).

:func:`taxonomy_routes` can be mounted into any Starlette app that keeps a
:class:`~omnitax.taxdb.TaxDb` in ``app.state.taxdb``; :func:`create_app` builds a
standalone app (``omnitax serve``) with ``/``, ``/health`` and these routes.

This module needs the ``server`` extra (``starlette``, ``anyio``; ``uvicorn``
to run it).
"""

from __future__ import annotations

import functools
import json
import logging
import os
import signal
import socket
import stat
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import anyio.to_thread
from starlette.applications import Starlette
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import __version__
from .limits import (
    LIMITED_METHODS,
    TOKEN_VALID_HEADER,
    RateLimiter,
    bearer_token,
    client_identity,
    is_privileged,
)
from .paths import SOCKET_MODE
from .taxdb import MAX_BATCH, MAX_DESCENDANTS, MAX_SEARCH, TaxDb, TaxDbError

log = logging.getLogger("uvicorn.error")

#: Largest request body, in bytes (a thousand taxids or names is far less).
MAX_BODY = 1 << 20

#: Paths covered by ``--rate-limit``.
TAXONOMY_PATHS = frozenset(
    f"/taxonomy/{name}"
    for name in ("info", "nodes", "lineage", "names", "children", "lookup", "search")
)


class RequestError(Exception):
    """A request to refuse: ``str(error)`` is the message, ``status`` the code.

    Raised anywhere below a handler and answered once by :func:`answers_errors`.
    """

    def __init__(
        self, message: str, status: int = 400, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.headers = headers

    def response(self) -> JSONResponse:
        return JSONResponse(
            {"error": str(self)}, status_code=self.status, headers=self.headers
        )


def answers_errors(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Turn a :class:`RequestError` raised by ``handler`` into its response."""
    @functools.wraps(handler)
    async def wrapper(request: Request, *args: Any) -> JSONResponse:
        try:
            return await handler(request, *args)
        except RequestError as error:
            return error.response()

    return wrapper


async def _body(request: Request) -> dict[str, Any]:
    size = 0
    chunks: list[bytes] = []
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            raise RequestError(f"request body over {MAX_BODY} bytes", 413)
        chunks.append(chunk)
    try:
        body = json.loads(b"".join(chunks) or b"{}")
    except (ValueError, UnicodeDecodeError):
        raise RequestError("the body must be JSON") from None
    if not isinstance(body, dict):
        raise RequestError("the body must be a JSON object")
    return body


def _int_list(body: dict[str, Any], key: str) -> list[int]:
    values = body.get(key)
    if not isinstance(values, list) or not values:
        raise RequestError(f"{key!r} must be a non-empty list of taxids")
    if len(values) > MAX_BATCH:
        raise RequestError(f"at most {MAX_BATCH} {key} per request")
    if not all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in values):
        raise RequestError(f"{key!r} must hold positive integers")
    return values


def _optional_text(body: dict[str, Any], key: str) -> str | None:
    value = body.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 200:
        raise RequestError(f"{key!r} must be a short string")
    return value


def _limit(body: dict[str, Any], default: int, maximum: int) -> int:
    value = body.get("limit", default)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise RequestError("'limit' must be a positive integer")
    return min(value, maximum)


def _flag(body: dict[str, Any], key: str) -> bool:
    value = body.get(key, False)
    if not isinstance(value, bool):
        raise RequestError(f"{key!r} must be true or false")
    return value


async def _run(request: Request, call: Callable[[], Any]) -> JSONResponse:
    try:
        return JSONResponse(await anyio.to_thread.run_sync(call))
    except TaxDbError as error:
        raise RequestError(str(error), 503) from None


@answers_errors
async def _info(request: Request) -> JSONResponse:
    return await _run(request, request.app.state.taxdb.info)


@answers_errors
async def _nodes(request: Request) -> JSONResponse:
    taxids = _int_list(await _body(request), "taxids")
    db = request.app.state.taxdb
    return await _run(request, lambda: {"nodes": db.nodes(taxids)})


@answers_errors
async def _lineage(request: Request) -> JSONResponse:
    taxids = _int_list(await _body(request), "taxids")
    db = request.app.state.taxdb
    return await _run(request, lambda: {"lineages": db.lineage(taxids)})


@answers_errors
async def _names(request: Request) -> JSONResponse:
    taxids = _int_list(await _body(request), "taxids")
    db = request.app.state.taxdb
    return await _run(request, lambda: {"names": db.names(taxids)})


@answers_errors
async def _children(request: Request) -> JSONResponse:
    body = await _body(request)
    taxid = body.get("taxid")
    if not isinstance(taxid, int) or isinstance(taxid, bool) or taxid < 1:
        raise RequestError("'taxid' must be a positive integer")
    descendants = _flag(body, "descendants")
    rank = _optional_text(body, "rank")
    limit = _limit(body, MAX_DESCENDANTS, MAX_DESCENDANTS)
    db = request.app.state.taxdb
    return await _run(
        request,
        lambda: db.children(taxid, descendants=descendants, rank=rank, limit=limit),
    )


@answers_errors
async def _lookup(request: Request) -> JSONResponse:
    names = (await _body(request)).get("names")
    if not isinstance(names, list) or not names:
        raise RequestError("'names' must be a non-empty list of names")
    if len(names) > MAX_BATCH:
        raise RequestError(f"at most {MAX_BATCH} names per request")
    if not all(isinstance(n, str) and 0 < len(n) <= 200 for n in names):
        raise RequestError("'names' must hold non-empty strings of at most 200 characters")
    db = request.app.state.taxdb
    return await _run(request, lambda: {"results": db.lookup(names)})


@answers_errors
async def _search(request: Request) -> JSONResponse:
    body = await _body(request)
    query = body.get("query")
    if not isinstance(query, str) or not query.strip() or len(query) > 200:
        raise RequestError("'query' must be a non-empty string of at most 200 characters")
    fuzzy = _flag(body, "fuzzy")
    rank = _optional_text(body, "rank")
    limit = _limit(body, 20, MAX_SEARCH)
    db = request.app.state.taxdb
    return await _run(
        request,
        lambda: {"hits": db.search(query, fuzzy=fuzzy, rank=rank, limit=limit)},
    )


def taxonomy_routes() -> list[Route]:
    return [
        Route("/taxonomy/info", _info, methods=["GET"]),
        Route("/taxonomy/nodes", _nodes, methods=["POST"]),
        Route("/taxonomy/lineage", _lineage, methods=["POST"]),
        Route("/taxonomy/names", _names, methods=["POST"]),
        Route("/taxonomy/children", _children, methods=["POST"]),
        Route("/taxonomy/lookup", _lookup, methods=["POST"]),
        Route("/taxonomy/search", _search, methods=["POST"]),
    ]


# -- the standalone app -------------------------------------------------------


def _json_http_error(request: Request, error: Exception) -> JSONResponse:
    if isinstance(error, StarletteHTTPException):
        return JSONResponse({"error": str(error.detail)}, status_code=error.status_code)
    log.exception("unhandled error")
    return JSONResponse({"error": "internal server error"}, status_code=500)


async def _root(request: Request) -> JSONResponse:
    return JSONResponse(
        {
            "service": "omnitax",
            "version": __version__,
            "endpoints": ["/health", *sorted(TAXONOMY_PATHS)],
        }
    )


async def _health(request: Request) -> JSONResponse:
    started = request.app.state.started
    return JSONResponse(
        {"status": "ok", "version": __version__, "uptime_seconds": round(time.monotonic() - started, 1)}
    )


class TokenMiddleware:
    """Report whether a request's bearer token is valid.

    A request that carries a token gets ``X-Token-Valid: true|false`` on its
    response, whatever the status, so a client can warn about a mistyped or
    rotated-out token instead of seeing only a rate limit.
    """

    def __init__(self, app: Any, *, digests: tuple[bytes, ...]) -> None:
        self.app = app
        self.digests = tuple(digests)

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or bearer_token(scope) is None:
            await self.app(scope, receive, send)
            return
        valid = is_privileged(scope, self.digests)
        header = (TOKEN_VALID_HEADER.lower().encode(), b"true" if valid else b"false")

        async def send_with_verdict(message: dict) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", ()), header]}
            await send(message)

        await self.app(scope, receive, send_with_verdict)


class RateLimitMiddleware:
    """Answer 429 for requests to ``paths`` that exceed the limiter, before reading the body.

    A request with a valid privileged bearer token (``privileged``: token
    digests) skips the limiter and is not counted.  The job queue limits still
    apply to it.
    """

    def __init__(
        self,
        app: Any,
        *,
        limiter: RateLimiter,
        paths: frozenset[str] | set[str],
        trusted: frozenset[str] | set[str] = frozenset(),
        privileged: tuple[bytes, ...] = (),
    ) -> None:
        self.app = app
        self.privileged = tuple(privileged)
        self.limiter = limiter
        self.paths = frozenset(paths)
        self.trusted = frozenset(trusted)

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") not in LIMITED_METHODS
            or scope.get("path") not in self.paths
        ):
            await self.app(scope, receive, send)
            return
        if is_privileged(scope, self.privileged):
            await self.app(scope, receive, send)
            return
        key = client_identity(scope, self.trusted)
        retry = self.limiter.check(key)
        if retry is None:
            await self.app(scope, receive, send)
            return
        from starlette.responses import JSONResponse

        response = JSONResponse(
            {"error": f"rate limit exceeded; retry in {retry} s"},
            status_code=429,
            headers={"Retry-After": str(retry)},
        )
        await response(scope, receive, send)


def create_app(
    taxdb: TaxDb | str | os.PathLike[str],
    *,
    rate_limit: tuple[int, float] | None = None,
    trusted_proxies: tuple[str, ...] = (),
    privileged_tokens: tuple[bytes, ...] = (),
) -> Starlette:
    """The standalone app of ``omnitax serve``.

    ``taxdb`` is a taxonomy file (or an open :class:`TaxDb`).  ``rate_limit`` is
    ``(count, window_seconds)`` per client for the ``/taxonomy/*`` endpoints;
    a bearer token whose SHA-256 digest is in ``privileged_tokens`` skips it.
    ``trusted_proxies`` are the peer addresses whose ``X-Forwarded-For`` is believed.
    """
    db = taxdb if isinstance(taxdb, TaxDb) else TaxDb(taxdb)

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        try:
            yield
        finally:
            db.close()

    app = Starlette(
        routes=[
            Route("/", _root, methods=["GET"]),
            Route("/health", _health, methods=["GET"]),
            *taxonomy_routes(),
        ],
        exception_handlers={
            StarletteHTTPException: _json_http_error,
            Exception: _json_http_error,
        },
        lifespan=lifespan,
    )
    app.state.taxdb = db
    app.state.started = time.monotonic()
    # The last middleware added is the outermost.
    if rate_limit is not None:
        count, window = rate_limit
        app.add_middleware(
            RateLimitMiddleware,
            limiter=RateLimiter(count, window),
            paths=TAXONOMY_PATHS,
            trusted=frozenset(trusted_proxies),
            privileged=privileged_tokens,
        )
    if privileged_tokens:
        app.add_middleware(TokenMiddleware, digests=privileged_tokens)
    return app


# -- running it ---------------------------------------------------------------


def _socket_identity(path: Path) -> tuple[int, int] | None:
    """Return the ``(st_dev, st_ino)`` identity of ``path``, or ``None``."""
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _unlink_socket_if_owned(path: Path, identity: tuple[int, int] | None) -> None:
    """Unlink ``path`` only if it is still the socket this process bound."""
    if identity is None:
        return
    try:
        st = path.stat()
    except OSError:
        return
    if (st.st_dev, st.st_ino) != identity:
        return
    if not stat.S_ISSOCK(st.st_mode):
        return
    try:
        path.unlink()
    except OSError:
        pass


def prepare_unix_socket(path: Path) -> None:
    """Remove a stale socket file, refusing to steal a live one."""
    if not path.exists() and not path.is_symlink():
        return
    if not path.is_socket():
        raise RuntimeError(f"{path} exists and is not a socket; refusing to remove it")
    # A server that has just bound but not yet called listen() also gets
    # ECONNREFUSED.  Retry briefly before declaring the socket stale.
    last_refused = False
    for attempt in range(3):
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(1.0)
        try:
            probe.connect(str(path))
        except FileNotFoundError:
            return
        except ConnectionRefusedError:
            last_refused = True
            if attempt < 2:
                time.sleep(0.1)
                continue
        except OSError as error:
            raise RuntimeError(
                f"cannot check whether {path} is in use: {error}"
            ) from error
        else:
            raise RuntimeError(f"another server is already listening on {path}")
        finally:
            probe.close()
    if last_refused:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def bind_unix_socket(path: Path) -> socket.socket:
    """Bind a Unix socket ourselves, so its mode is ``SOCKET_MODE``.

    ``uvicorn.run(uds=...)`` forces ``0o666`` on the socket file, which is
    world-writable.  Binding here and handing uvicorn the descriptor instead
    keeps the stricter ``0o660``.
    """
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(str(path))
        os.chmod(path, SOCKET_MODE)
    except BaseException:
        sock.close()
        raise
    return sock


def bind_tcp_socket(host: str, port: int) -> socket.socket:
    """Bind a listening TCP socket (IPv6 when ``host`` is an IPv6 address)."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
    except BaseException:
        sock.close()
        raise
    return sock


def serve(
    app: Starlette,
    *,
    socket_path: Path | None = None,
    tcp: tuple[str, int] | None = None,
    log_level: str = "info",
) -> None:
    """Run ``app`` until interrupted, on a Unix socket, on ``host:port``, or on both."""
    if socket_path is None and tcp is None:
        raise ValueError("give a socket_path, a tcp address or both")
    import uvicorn

    sockets: list[socket.socket] = []
    socket_identity: tuple[int, int] | None = None
    try:
        if socket_path is not None:
            socket_path.parent.mkdir(parents=True, exist_ok=True)
            prepare_unix_socket(socket_path)
            sockets.append(bind_unix_socket(socket_path))
            socket_identity = _socket_identity(socket_path)
        if tcp is not None:
            sockets.append(bind_tcp_socket(*tcp))
    except BaseException:
        for sock in sockets:
            sock.close()
        if socket_path is not None:
            _unlink_socket_if_owned(socket_path, socket_identity)
        raise
    config = uvicorn.Config(
        app,
        log_level=log_level,
        access_log=False,
        # limits.client_identity() decides whom to trust; uvicorn must not
        # rewrite scope["client"] from X-Forwarded-For first.
        proxy_headers=False,
    )

    def cleanup() -> None:
        for sock in sockets:
            sock.close()
        if socket_path is not None:
            _unlink_socket_if_owned(socket_path, socket_identity)

    previous_sigterm = None
    if socket_path is not None and threading.current_thread() is threading.main_thread():
        # uvicorn re-raises SIGTERM after its graceful shutdown, which would
        # kill the process before the ``finally`` below runs.  Clean up first,
        # then terminate with the default action.
        def handle_sigterm(signum: int, frame: Any) -> None:
            cleanup()
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            os.kill(os.getpid(), signal.SIGTERM)

        previous_sigterm = signal.signal(signal.SIGTERM, handle_sigterm)

    try:
        uvicorn.Server(config).run(sockets=sockets)
    finally:
        cleanup()
        if previous_sigterm is not None:
            signal.signal(signal.SIGTERM, previous_sigterm)
