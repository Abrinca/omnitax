"""The endpoints of ``omnitax serve``, and a small standalone app around them.

One file serves every taxonomy in it.  The endpoints are the batched primitives of
:class:`omnitax.store.Store` (``nodes``, ``ancestors``, ``children``, ``names``, ``search``,
``links``, ``links_under``), ``meta``, and ``rank`` and ``rows`` to stream, so
:class:`omnitax.remote.RemoteStore` gets the same answers from a server as
:class:`omnitax.sqlite.SqliteStore` from the file, and every algorithm runs in the client.
Records travel as ``[id, parent, rank, name, attrs]`` (see :func:`omnitax.store.to_wire`);
``/taxonomies`` and ``/`` tell the ``api_version`` (:data:`omnitax.store.API_VERSION`).

There is no authentication and no rate limit: a server that is not on a trusted machine
belongs behind a reverse proxy (see ``docs/commands/serve.md``).

:func:`taxonomy_routes` can be mounted into any Starlette app (``Mount("/taxonomy",
routes=taxonomy_routes(catalog))``); :func:`create_app` builds the standalone app with ``/``,
``/health`` and these routes.  Running it is :mod:`omnitax._serve`.

This module needs the ``server`` extra (``starlette``, ``anyio``; ``uvicorn`` to run it).
"""

from __future__ import annotations

import functools
import json
import logging
import os
import time
from collections.abc import Callable, Iterable, Iterator
from itertools import batched
from pathlib import Path
from typing import Any

import anyio.to_thread
from starlette.applications import Starlette
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from . import __version__
from .sqlite import SqliteStore, list_taxonomies, pick
from .store import API_VERSION, MATCHES, MAX_QUERY, to_wire

log = logging.getLogger("uvicorn.error")

#: Largest request body, in bytes (a thousand ids is far less).
MAX_BODY = 1 << 20
#: Most ids, keys or names per request; the client splits bigger batches.
MAX_BATCH = 1000
#: Most hits of a search.
MAX_SEARCH = 100


class RequestError(Exception):
    """A request to refuse: ``str(error)`` is the message, ``status`` the code."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status

    def response(self) -> JSONResponse:
        return JSONResponse({"error": str(self)}, status_code=self.status)


def answers_errors(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Turn a :class:`RequestError` raised by ``handler`` into its response."""

    @functools.wraps(handler)
    async def wrapper(request: Request) -> Any:
        try:
            return await handler(request)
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
    if not isinstance(value, str) or len(value) > MAX_QUERY or not (value or empty):
        raise RequestError(f"{what} must be a short string")
    return value


def _strings(body: dict[str, Any], key: str) -> list[str]:
    values = body.get(key)
    if not isinstance(values, list) or not values:
        raise RequestError(f"{key!r} must be a non-empty list")
    if len(values) > MAX_BATCH:
        raise RequestError(f"at most {MAX_BATCH} {key} per request")
    return [_text(v, f"every one of {key!r}") for v in values]


# -- the taxonomies of a file -----------------------------------------------


class Catalog:
    """The taxonomies of a file, opened on demand (and found again when the file changes)."""

    def __init__(self, path: str | os.PathLike[str], export: bool = True) -> None:
        self.path, self.export = Path(path), export
        self._stores: dict[tuple[int, str], SqliteStore] = {}
        self.list()  # fails now when the file is missing or not an omnitax file

    def list(self) -> list[dict[str, Any]]:
        return list_taxonomies(self.path)

    def store(self, label: str) -> SqliteStore:
        try:
            entry = pick(self.list(), label)
        except KeyError as error:
            raise RequestError(error.args[0], 404) from None
        key = (entry["id"], entry["built"])  # a replaced file may reuse row ids
        if key not in self._stores:
            self._stores[key] = SqliteStore(self.path, entry["label"])
        return self._stores[key]


def _nodes(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"nodes": {i: to_wire(r) for i, r in store.nodes(_strings(body, "ids")).items()}}


def _flag(body: dict[str, Any], name: str) -> bool:
    """A true or false field of a request, true when absent."""
    value = body.get(name, True)
    if not isinstance(value, bool):
        raise RequestError(f"{name!r} must be true or false")
    return value


def _ancestors(store: SqliteStore, body: dict[str, Any]) -> Any:
    attrs = _flag(body, "attrs")
    lineages = store.ancestors(_strings(body, "ids"), attrs)  # every node once: lineages share most of theirs
    return {
        "lineages": {i: [r.id for r in chain] for i, chain in lineages.items()},
        "nodes": {r.id: to_wire(r, attrs) for chain in lineages.values() for r in chain},
    }


def _children(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"children": {i: [to_wire(r) for r in recs] for i, recs in store.children(_strings(body, "ids")).items()}}


def _names(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"names": store.names(_strings(body, "ids"))}


def _search(store: SqliteStore, body: dict[str, Any]) -> Any:
    text, rank, match, limit = body.get("text"), body.get("rank"), body.get("match", "prefix"), body.get("limit", 10)
    if not isinstance(text, str) or not isinstance(rank, str | None):
        raise RequestError("'text' and 'rank' must be strings")
    if match not in MATCHES or not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise RequestError(f"'match' is one of {', '.join(MATCHES)} and 'limit' a positive integer")
    classes = body.get("classes")
    if classes is not None:
        classes = _strings(body, "classes")
    if (rank is not None and rank not in store.ranks) or any(c not in store.name_classes for c in classes or ()):
        raise RequestError(f"unknown rank or name class (there are ranks {', '.join(store.ranks)} and name classes {', '.join(store.name_classes)})")
    within = body.get("within")
    if within is not None:
        if not (found := store.nodes([_text(within, "'within'")])):
            raise RequestError(f"no node {within!r} to search within")
        within = next(iter(found.values())).id
    hits = store.search(_text(text, "'text'", empty=True), rank, match, min(limit, MAX_SEARCH), classes, within)
    return {"hits": [[*to_wire(hit.rec), hit.name, hit.name_class] for hit in hits]}


def _by_name(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"hits": {t: [[*to_wire(h.rec), h.name, h.name_class] for h in hits] for t, hits in store.by_name(_strings(body, "texts")).items()}}


def _links(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"links": store.links(_text(body.get("kind"), "'kind'"), _strings(body, "bases"), _flag(body, "attrs"))}


def _ndjson(items: Iterable[Any], wire: Callable[[Any], Any]) -> StreamingResponse:
    """Newline-delimited JSON, one value per line."""

    def lines() -> Iterator[bytes]:
        for batch in batched(items, 1000):  # a chunk at a time: the response hops to a thread for each one
            yield b"".join(json.dumps(wire(item), separators=(",", ":")).encode() + b"\n" for item in batch)

    return StreamingResponse(lines(), media_type="application/x-ndjson")


def taxonomy_routes(catalog: Catalog) -> list[Route]:
    """The routes serving the taxonomies of ``catalog``."""

    def post(name: str, call: Callable[[SqliteStore, dict[str, Any]], Any]) -> Route:
        @answers_errors
        async def handler(request: Request) -> JSONResponse:
            body = await _body(request)
            store = catalog.store(request.path_params["taxonomy"])
            try:
                return JSONResponse(await anyio.to_thread.run_sync(call, store, body))
            except ValueError as error:  # e.g. fuzzy search on a taxonomy saved without its index
                raise RequestError(str(error)) from None

        return Route(f"/{{taxonomy}}/{name}", handler, methods=["POST"])

    @answers_errors
    async def listing(request: Request) -> JSONResponse:
        entries = await anyio.to_thread.run_sync(catalog.list)
        return JSONResponse({"api_version": API_VERSION, "max_batch": MAX_BATCH, "taxonomies": entries})

    @answers_errors
    async def meta(request: Request) -> JSONResponse:
        store = catalog.store(request.path_params["taxonomy"])
        return JSONResponse(await anyio.to_thread.run_sync(lambda: store.meta))

    @answers_errors
    async def rows(request: Request) -> StreamingResponse:
        """``rows/{nodes,names,aliases,links}`` of a taxonomy, streamed."""
        store, part = _exported(request), request.path_params["part"]
        if part not in ("nodes", "names", "aliases", "links"):
            raise RequestError("the parts are nodes, names, aliases and links", 404)
        return _ndjson(getattr(store.rows(), part), to_wire if part == "nodes" else list)

    @answers_errors
    async def subtree(request: Request) -> StreamingResponse:
        """``subtree?id=``: a node and everything below it, in pre-order, each with whether it is a leaf, streamed."""
        id = _text(request.query_params.get("id"), "'id'")
        return _ndjson(_exported(request).subtree(id), lambda item: [*to_wire(item[0]), item[1]])

    @answers_errors
    async def links_under(request: Request) -> StreamingResponse:
        """``links_under?id=``: ``[key, node id, source]`` of the links at and below a node, of every kind, streamed at any size (``translate`` needs
        them, so ``--no-export`` does not refuse it)."""
        id = _text(request.query_params.get("id"), "'id'")
        return _ndjson(catalog.store(request.path_params["taxonomy"]).links_under(id), list)

    @answers_errors
    async def of_rank(request: Request) -> StreamingResponse:
        """``rank/{rank}``: the nodes of a rank, streamed."""
        return _ndjson(_exported(request).of_rank(request.path_params["rank"]), to_wire)

    def _exported(request: Request) -> SqliteStore:
        if not catalog.export:
            raise RequestError("this server does not export whole taxonomies", 403)
        return catalog.store(request.path_params["taxonomy"])

    return [
        Route("/taxonomies", listing, methods=["GET"]),
        Route("/{taxonomy}/rows/{part}", rows, methods=["GET"]),
        Route("/{taxonomy}/rank/{rank}", of_rank, methods=["GET"]),
        Route("/{taxonomy}/subtree", subtree, methods=["GET"]),
        Route("/{taxonomy}/links_under", links_under, methods=["GET"]),
        Route("/{taxonomy}/meta", meta, methods=["GET"]),
        post("nodes", _nodes),
        post("ancestors", _ancestors),
        post("children", _children),
        post("names", _names),
        post("search", _search),
        post("by_name", _by_name),
        post("links", _links),
    ]


# -- the standalone app -------------------------------------------------------


def _json_http_error(request: Request, error: Exception) -> JSONResponse:
    if isinstance(error, StarletteHTTPException):
        return JSONResponse({"error": str(error.detail)}, status_code=error.status_code)
    log.exception("unhandled error")
    return JSONResponse({"error": "internal server error"}, status_code=500)


ENDPOINTS = [
    "/health",
    "/taxonomies",
    "/{taxonomy}/{nodes,ancestors,children,names,search,by_name,links}",
    "/{taxonomy}/{meta,rank/RANK,subtree?id=ID,links_under?id=ID,rows/{nodes,names,aliases,links}}",
]


def create_app(catalog: Catalog | str | os.PathLike[str]) -> Starlette:
    """The standalone app of ``omnitax serve``: ``catalog`` is a file of taxonomies (or a :class:`Catalog`)."""
    catalog = catalog if isinstance(catalog, Catalog) else Catalog(catalog)
    started = time.monotonic()

    async def root(request: Request) -> JSONResponse:
        return JSONResponse({"service": "omnitax", "version": __version__, "api_version": API_VERSION, "endpoints": ENDPOINTS})

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "version": __version__, "uptime_seconds": round(time.monotonic() - started, 1)})

    return Starlette(
        routes=[Route("/", root, methods=["GET"]), Route("/health", health, methods=["GET"]), *taxonomy_routes(catalog)],
        exception_handlers={StarletteHTTPException: _json_http_error, Exception: _json_http_error},
    )
