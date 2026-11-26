"""The endpoints of ``omnitax serve``, and a small standalone server around them.

One file serves every taxonomy in it.  The endpoints are the batched primitives of
:class:`omnitax.store.Store` (``nodes``, ``ancestors``, ``children``, ``names``, ``search``,
``genomes``, ``organisms``, ``genomes_under``), ``meta``, and ``rank`` and ``rows`` to stream, so :class:`omnitax.remote.RemoteStore`
gets the same answers from a server as :class:`omnitax.sqlite.SqliteStore` from the file, and
every algorithm runs in the client.  Records travel as ``[id, parent, rank, name, attrs]``.

:func:`taxonomy_routes` can be mounted into any Starlette app that keeps a :class:`Catalog` in
``app.state.catalog`` (``Mount("/taxonomy", routes=taxonomy_routes())``); :func:`create_app`
builds the standalone app with ``/``, ``/health`` and these routes.

This module needs the ``server`` extra (``starlette``, ``anyio``; ``uvicorn`` to run it).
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
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import anyio.to_thread
from starlette.applications import Starlette
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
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
from .sqlite import SqliteStore, list_taxonomies
from .core import MATCHES
from .store import NO_ATTRS, Rec, pick

log = logging.getLogger("uvicorn.error")

#: Largest request body, in bytes (a thousand ids is far less).
MAX_BODY = 1 << 20
#: Most ids, keys or names per request; the client splits bigger batches.
MAX_BATCH = 1000
#: Most hits of a search.
MAX_SEARCH = 100
#: Most genomes ``genomes_under`` answers (more is ``truncated``: translate locally instead).
MAX_GENOMES = 500_000

#: Paths the rate limit does not cover.
UNLIMITED = frozenset({"/", "/health"})


class RequestError(Exception):
    """A request to refuse: ``str(error)`` is the message, ``status`` the code."""

    def __init__(self, message: str, status: int = 400, headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.headers = headers

    def response(self) -> JSONResponse:
        return JSONResponse({"error": str(self)}, status_code=self.status, headers=self.headers)


def answers_errors(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Turn a :class:`RequestError` raised by ``handler`` into its response."""

    @functools.wraps(handler)
    async def wrapper(request: Request, *args: Any) -> Any:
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


def _text(value: Any, what: str, empty: bool = False) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or len(value) > 200 or not (value or empty):
        raise RequestError(f"{what} must be a short string")
    return value


def _strings(body: dict[str, Any], key: str) -> list[str]:
    values = body.get(key)
    if not isinstance(values, list) or not values:
        raise RequestError(f"{key!r} must be a non-empty list")
    if len(values) > MAX_BATCH:
        raise RequestError(f"at most {MAX_BATCH} {key} per request")
    return [_text(v, f"every one of {key!r}") for v in values]


def _wire(rec: Rec) -> list[Any]:
    return [rec.id, rec.parent, rec.rank, rec.name, dict(rec.attrs) or None]


# -- the taxonomies of a file -----------------------------------------------


class Catalog:
    """The taxonomies of a file, opened on demand (and found again when the file changes)."""

    def __init__(self, path: str | os.PathLike[str], export: bool = True) -> None:
        self.path, self.export = Path(path), export
        self._stores: dict[int, SqliteStore] = {}
        self.list()  # fails now when the file is missing or not an omnitax file

    def list(self) -> list[dict[str, Any]]:
        return list_taxonomies(self.path)

    def store(self, label: str) -> SqliteStore:
        try:
            entry = pick(self.list(), label)
        except KeyError as error:
            raise RequestError(error.args[0], 404) from None
        if entry["id"] not in self._stores:
            self._stores[entry["id"]] = SqliteStore(self.path, entry["label"])
        return self._stores[entry["id"]]


def _endpoint(call: Callable[[SqliteStore, dict[str, Any]], Any]) -> Callable[[Request], Any]:
    """A POST handler: ``call(store, body)`` runs in a worker thread, its result is the JSON answer."""

    @answers_errors
    async def handler(request: Request) -> JSONResponse:
        body = await _body(request)
        store = request.app.state.catalog.store(request.path_params["taxonomy"])
        try:
            return JSONResponse(await anyio.to_thread.run_sync(call, store, body))
        except ValueError as error:  # e.g. fuzzy search on a taxonomy saved without its index
            raise RequestError(str(error)) from None

    return handler


def _nodes(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"nodes": {i: _wire(r) for i, r in store.nodes(_strings(body, "ids")).items()}}


def _ancestors(store: SqliteStore, body: dict[str, Any]) -> Any:
    attrs = body.get("attrs", True)
    if not isinstance(attrs, bool):
        raise RequestError("'attrs' must be true or false")
    lineages = store.ancestors(_strings(body, "ids"), attrs)  # every node once: lineages share most of theirs
    return {
        "lineages": {i: [r.id for r in chain] for i, chain in lineages.items()},
        "nodes": {r.id: _wire(r) if attrs else _wire(r._replace(attrs=NO_ATTRS)) for chain in lineages.values() for r in chain},
    }


def _children(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"children": {i: [_wire(r) for r in recs] for i, recs in store.children(_strings(body, "ids")).items()}}


def _names(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"names": store.names(_strings(body, "ids"))}


def _search(store: SqliteStore, body: dict[str, Any]) -> Any:
    text, rank, match, limit = body.get("text"), body.get("rank"), body.get("match", "prefix"), body.get("limit", 10)
    if not isinstance(text, str) or not isinstance(rank, str | None):
        raise RequestError("'text' and 'rank' must be strings")
    if match not in MATCHES or not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise RequestError(f"'match' is one of {', '.join(MATCHES)} and 'limit' a positive integer")
    hits = store.search(_text(text, "'text'", empty=True), None if rank is None else _text(rank, "'rank'"), match, min(limit, MAX_SEARCH))
    return {"hits": [_wire(r) for r in hits]}


def _genomes(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"genomes": store.genomes(_strings(body, "keys"))}


def _genomes_under(store: SqliteStore, body: dict[str, Any]) -> Any:
    found = store.genomes_under(_text(body.get("id"), "'id'"))
    return {"genomes": dict(list(found.items())[:MAX_GENOMES]), "truncated": len(found) > MAX_GENOMES}


@answers_errors
async def _list(request: Request) -> JSONResponse:
    entries = await anyio.to_thread.run_sync(request.app.state.catalog.list)
    return JSONResponse({"max_batch": MAX_BATCH, "taxonomies": entries})


def _organisms(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"organisms": store.organisms(_strings(body, "keys"))}


@answers_errors
async def _meta(request: Request) -> JSONResponse:
    store = request.app.state.catalog.store(request.path_params["taxonomy"])
    return JSONResponse(await anyio.to_thread.run_sync(store.meta))


@answers_errors
async def _stream(request: Request) -> Any:
    """Newline-delimited JSON, one value per line: ``rows/{nodes,names,aliases,genomes}`` of a
    taxonomy, or ``rank/{rank}``, the nodes of a rank."""
    catalog: Catalog = request.app.state.catalog
    params = request.path_params
    if not catalog.export:
        raise RequestError("this server does not export whole taxonomies", 403)
    store = catalog.store(params["taxonomy"])
    if "rank" in params:
        stream = store.of_rank(params["rank"])
    elif params["part"] in ("nodes", "names", "aliases", "genomes"):
        stream = getattr(store.rows(), params["part"])
    else:
        raise RequestError("the parts are nodes, names, aliases and genomes", 404)

    def lines() -> Iterator[bytes]:
        for item in stream:
            yield json.dumps(_wire(item) if isinstance(item, Rec) else list(item), separators=(",", ":")).encode() + b"\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


def taxonomy_routes() -> list[Route]:
    post = lambda name, call: Route(f"/{{taxonomy}}/{name}", _endpoint(call), methods=["POST"])  # noqa: E731
    return [
        Route("/taxonomies", _list, methods=["GET"]),
        Route("/{taxonomy}/rows/{part}", _stream, methods=["GET"]),
        Route("/{taxonomy}/rank/{rank}", _stream, methods=["GET"]),
        Route("/{taxonomy}/meta", _meta, methods=["GET"]),
        post("nodes", _nodes),
        post("ancestors", _ancestors),
        post("children", _children),
        post("names", _names),
        post("search", _search),
        post("genomes", _genomes),
        post("organisms", _organisms),
        post("genomes_under", _genomes_under),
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
            "endpoints": ["/health", "/taxonomies", "/{taxonomy}/{nodes,ancestors,children,names,search,genomes,organisms,genomes_under}", "/{taxonomy}/{meta,rank/RANK,rows/{nodes,names,aliases,genomes}}"],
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
    """Answer 429 for requests (other than to ``exempt`` paths) that exceed the limiter, before reading the body.

    A request with a valid privileged bearer token (``privileged``: token
    digests) skips the limiter and is not counted.  The job queue limits still
    apply to it.
    """

    def __init__(
        self,
        app: Any,
        *,
        limiter: RateLimiter,
        exempt: frozenset[str] | set[str] = UNLIMITED,
        trusted: frozenset[str] | set[str] = frozenset(),
        privileged: tuple[bytes, ...] = (),
    ) -> None:
        self.app = app
        self.privileged = tuple(privileged)
        self.limiter = limiter
        self.exempt = frozenset(exempt)
        self.trusted = frozenset(trusted)

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") not in LIMITED_METHODS
            or scope.get("path") in self.exempt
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
    catalog: Catalog | str | os.PathLike[str],
    *,
    rate_limit: tuple[int, float] | None = None,
    trusted_proxies: tuple[str, ...] = (),
    privileged_tokens: tuple[bytes, ...] = (),
) -> Starlette:
    """The standalone app of ``omnitax serve``.

    ``catalog`` is a file of taxonomies (or a :class:`Catalog`).  ``rate_limit`` is
    ``(count, window_seconds)`` per client for the taxonomy endpoints;
    a bearer token whose SHA-256 digest is in ``privileged_tokens`` skips it.
    ``trusted_proxies`` are the peer addresses whose ``X-Forwarded-For`` is believed.
    """
    catalog = catalog if isinstance(catalog, Catalog) else Catalog(catalog)

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        yield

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
    app.state.catalog = catalog
    app.state.started = time.monotonic()
    # The last middleware added is the outermost.
    if rate_limit is not None:
        count, window = rate_limit
        app.add_middleware(
            RateLimitMiddleware,
            limiter=RateLimiter(count, window),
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
