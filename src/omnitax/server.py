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
import sqlite3
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from itertools import batched
from pathlib import Path
from typing import Any

import anyio.to_thread
from starlette.applications import Starlette
from starlette.concurrency import iterate_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from . import __version__
from .overlay import OverlayError, is_sqlite_file
from .overlay_store import OverlayStore
from .sqlite import FileChanged, LayoutError, SqliteStore, StaleFile, TaxonomyGone, _identity, list_taxonomies, pick
from .store import API_VERSION, to_wire

log = logging.getLogger("uvicorn.error")

#: Largest request body, in bytes (a thousand ids is far less).
MAX_BODY = 1 << 20
#: Most ids, keys or names per request; the client splits bigger batches.
MAX_BATCH = 1000


class RequestError(Exception):
    """A request to refuse: ``str(error)`` is the message, ``status`` the code."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status

    def response(self) -> JSONResponse:
        return JSONResponse({"error": str(self)}, status_code=self.status)


def _refusal(error: Exception) -> RequestError | None:
    """The response to an error of the stores, or ``None`` for one that is a bug (a ``500``): an argument a store refuses is a ``400``,
    a file that cannot be read now a ``503`` (missing, not of this layout, in WAL mode or with a side file beside it, replaced twice while a call opened its connection, or a disk error), a taxonomy that is gone a ``404``."""
    if isinstance(error, RequestError):
        return error
    if isinstance(error, TaxonomyGone):
        return RequestError(str(error), 404)  # (it was there when the request was routed)
    if isinstance(error, FileChanged | FileNotFoundError | LayoutError | StaleFile | OverlayError):
        return RequestError(f"the taxonomy file cannot be read now: {error}", 503)
    if isinstance(error, sqlite3.Error):  # what SQLite says of the file (a disk error, a corrupt file): said as it is
        return RequestError(f"the taxonomy file cannot be read now: {error}", 503)
    if isinstance(error, ValueError):
        return RequestError(str(error))
    return None


def answers_errors(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Turn what ``handler`` raises into its response (see :func:`_refusal`; anything else is the server's ``500``)."""

    @functools.wraps(handler)
    async def wrapper(request: Request) -> Any:
        try:
            return await handler(request)
        except Exception as error:
            if (refusal := _refusal(error)) is None:
                raise
            return refusal.response()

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
    if not isinstance(value, str) or not (value or empty):
        raise RequestError(f"{what} must be a string")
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
    """The taxonomies of a file, opened on demand (optionally with live overlay SQLite files mounted over specific taxonomies).
    A store follows its file by itself (a taxonomy replaced or added, a file renamed over it, an overlay file replaced);
    the catalog forgets the stores of taxonomies that are gone.  ``list`` and ``store`` read the file: call them off the event loop."""

    def __init__(self, path: str | os.PathLike[str], export: bool = True, overlays: dict[str, str | os.PathLike[str]] | None = None) -> None:
        self.path, self.export = Path(path), export
        self.overlays: dict[str, Path] = {label: Path(p) for label, p in (overlays or {}).items()}
        self._stores: dict[str, SqliteStore | OverlayStore] = {}
        self._lock = threading.Lock()
        self._seen = _identity(self.path)
        entries = self._raw_entries()
        self._resolved_overlays(entries, strict=True)
        for ov_path in self.overlays.values():
            if ov_path.is_file() and not is_sqlite_file(ov_path):
                raise OverlayError(f"{ov_path} is not an overlay SQLite file (convert JSON overlays first with 'omnitax overlay import')")
        self.list()  # fails now when the file is missing or not an omnitax file (or an overlay is invalid)

    def _resolved_overlays(self, entries: list[dict[str, Any]], *, strict: bool = False) -> dict[str, Path]:
        resolved: dict[str, Path] = {}
        for key, ov_path in self.overlays.items():
            try:
                target = pick(entries, key)["label"]
            except KeyError:
                if strict:
                    raise KeyError(f"no taxonomy {key!r} in {self.path} for --overlay (there is: {', '.join(e['label'] for e in entries) or 'none'})") from None
                continue
            if target in resolved:
                raise ValueError(f"--overlay targets {target!r} twice")
            resolved[target] = ov_path
        return resolved

    def _raw_entries(self) -> list[dict[str, Any]]:
        return list_taxonomies(self.path)

    def _get_store(self, entries: list[dict[str, Any]], entry: dict[str, Any], resolved: dict[str, Path] | None = None) -> SqliteStore | OverlayStore:
        found = entry["label"]
        active = self._resolved_overlays(entries) if resolved is None else resolved
        ov = active.get(found)
        with self._lock:
            if (now := _identity(self.path)) != self._seen:  # a build replaced the file: every store lets go of the old one now, not at its next request (an idle one would pin it)
                self._seen = now
                for store in self._stores.values():
                    store.close()
            present = {e["label"] for e in entries}
            for gone in [name for name in self._stores if name not in present or getattr(self._stores[name], "overlay_path", None) != active.get(name)]:
                self._stores.pop(gone).close()
            if found not in self._stores:
                try:
                    base = SqliteStore(self.path, found)
                except KeyError as error:  # gone between the listing and now
                    raise RequestError(error.args[0], 404) from None
                if ov is not None:
                    if ov.is_file() and not is_sqlite_file(ov):
                        base.close()
                        raise OverlayError(f"{ov} is not an overlay SQLite file (convert JSON overlays first with 'omnitax overlay import')")
                    try:
                        self._stores[found] = OverlayStore(base, ov)
                    except BaseException:
                        base.close()
                        raise
                else:
                    self._stores[found] = base
            return self._stores[found]

    def list(self) -> list[dict[str, Any]]:
        entries = self._raw_entries()
        if not self.overlays:
            return entries
        resolved = self._resolved_overlays(entries)
        out: list[dict[str, Any]] = []
        for entry in entries:
            if entry["label"] not in resolved:
                out.append(entry)
                continue
            store = self._get_store(entries, entry, resolved)
            ranks = dict(store.ranks)
            name_classes = dict(store.name_classes)
            sources = {label: {"kind": s.kind, "links": s.links, "provenance": dict(s.provenance)} for label, s in store.link_sources.items()}
            out.append({
                **entry,
                "nodes": sum(ranks.values()),
                "names": sum(name_classes.values()),
                "links": sum(s["links"] for s in sources.values()),
                "ranks": ranks,
                "name_classes": name_classes,
                "link_sources": sources,
                "provenance": dict(store.provenance),
            })
        return out

    def store(self, label: str) -> SqliteStore | OverlayStore:
        entries = self._raw_entries()
        try:
            entry = pick(entries, label)
        except KeyError as error:
            raise RequestError(error.args[0], 404) from None
        return self._get_store(entries, dict(entry))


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


def _aliases(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"aliases": store.aliases(_strings(body, "ids"))}


def _roots(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"roots": [to_wire(r) for r in store.roots()]}


def _children(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"children": {i: [to_wire(r) for r in recs] for i, recs in store.children(_strings(body, "ids")).items()}}


def _names(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"names": store.names(_strings(body, "ids"))}


def _within(body: dict[str, Any]) -> list[str] | None:
    within = body.get("within")
    if within is None or within == []:
        return None
    if isinstance(within, list):
        if len(within) > MAX_BATCH:
            raise RequestError(f"at most {MAX_BATCH} 'within' ids per request")
        return [_text(v, "every one of 'within'", empty=True) for v in within]
    return [_text(within, "'within'", empty=True)]


def _search(store: SqliteStore, body: dict[str, Any]) -> Any:
    """What a request may be (JSON types) is checked here; the rules of a search are the store's (it answers ``ValueError``: a ``400``)."""
    text, rank, match, limit = body.get("text"), body.get("rank"), body.get("match", "prefix"), body.get("limit", 10)
    if not isinstance(text, str) or not isinstance(rank, str | None) or not isinstance(match, str):
        raise RequestError("'text', 'rank' and 'match' must be strings")
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise RequestError("'limit' must be an integer")
    classes = None if body.get("classes") in (None, []) else _strings(body, "classes")  # an empty list is no filter, as in a store
    hits = store.search(text, rank, match, limit, classes, _within(body))
    return {"hits": [[*to_wire(hit.rec), hit.name, hit.name_class] for hit in hits]}


def _by_name(store: SqliteStore, body: dict[str, Any]) -> Any:
    within = _within(body)
    answer: dict[str, Any] = {"hits": {t: [[*to_wire(h.rec), h.name, h.name_class] for h in hits] for t, hits in store.by_name(_strings(body, "texts"), within).items()}}
    if within is not None:
        answer["within"] = within
    return answer


def _links(store: SqliteStore, body: dict[str, Any]) -> Any:
    return {"links": store.links(_text(body.get("kind"), "'kind'"), _strings(body, "bases"), _flag(body, "attrs"))}


def _lines(items: Iterable[Any], wire: Callable[[Any], Any]) -> Iterator[bytes]:
    """Newline-delimited JSON, one value per line, a thousand lines to a chunk (the response hops to a thread for each one)."""
    for batch in batched(items, 1000):
        yield b"".join(json.dumps(wire(item), separators=(",", ":")).encode() + b"\n" for item in batch)


async def _stream(make: Callable[[], Iterable[Any]], wire: Callable[[Any], Any]) -> StreamingResponse:
    """A streamed response of the items ``make`` gives.  The first chunk is made before the status is sent, so a file that cannot be read is a ``503``
    and not a stream that stops; the rest is made as the client takes it, each chunk on whichever thread is free (the stream's connection is its own)."""

    def start() -> tuple[Iterator[bytes], bytes | None]:
        lines = _lines(make(), wire)
        return lines, next(lines, None)

    lines, first = await anyio.to_thread.run_sync(start)

    async def body() -> AsyncIterator[bytes]:
        try:
            if first is not None:
                yield first
            async for chunk in iterate_in_threadpool(lines):
                yield chunk
        finally:
            lines.close()  # (the connection goes back when the client leaves early, too)

    return StreamingResponse(body(), media_type="application/x-ndjson")


def taxonomy_routes(catalog: Catalog) -> list[Route]:
    """The routes serving the taxonomies of ``catalog``.  Whatever reads the file runs in a thread, never on the event loop (``/health`` answers while a request waits for the disk)."""

    def post(name: str, call: Callable[[SqliteStore, dict[str, Any]], Any]) -> Route:
        @answers_errors
        async def handler(request: Request) -> JSONResponse:
            body, label = await _body(request), request.path_params["taxonomy"]
            return JSONResponse(await anyio.to_thread.run_sync(lambda: call(catalog.store(label), body)))

        return Route(f"/{{taxonomy}}/{name}", handler, methods=["POST"])

    @answers_errors
    async def listing(request: Request) -> JSONResponse:
        entries = await anyio.to_thread.run_sync(catalog.list)
        return JSONResponse({"api_version": API_VERSION, "max_batch": MAX_BATCH, "taxonomies": entries})

    @answers_errors
    async def meta(request: Request) -> JSONResponse:
        label = request.path_params["taxonomy"]
        return JSONResponse(await anyio.to_thread.run_sync(lambda: catalog.store(label).meta))

    @answers_errors
    async def rows(request: Request) -> StreamingResponse:
        """``rows/{nodes,names,aliases,links}`` of a taxonomy, streamed."""
        part, label = request.path_params["part"], _exported(request)
        if part not in ("nodes", "names", "aliases", "links"):
            raise RequestError("the parts are nodes, names, aliases and links", 404)
        return await _stream(lambda: getattr(catalog.store(label).rows(), part), to_wire if part == "nodes" else list)

    @answers_errors
    async def subtree(request: Request) -> StreamingResponse:
        """``subtree?id=``: a node and everything below it, in pre-order, each with whether it is a leaf, streamed."""
        id, label = _text(request.query_params.get("id"), "'id'"), _exported(request)
        return await _stream(lambda: catalog.store(label).subtree(id), lambda item: [*to_wire(item[0]), item[1]])

    @answers_errors
    async def links_under(request: Request) -> StreamingResponse:
        """``links_under?id=``: ``[key, node id, source]`` of the links at and below a node, of every kind, streamed at any size (``translate`` needs
        them, so ``--no-export`` does not refuse it)."""
        id, label = _text(request.query_params.get("id"), "'id'"), request.path_params["taxonomy"]
        return await _stream(lambda: catalog.store(label).links_under(id), list)

    @answers_errors
    async def of_rank(request: Request) -> StreamingResponse:
        """``rank/{rank}``: the nodes of a rank, streamed."""
        rank, label = request.path_params["rank"], _exported(request)
        return await _stream(lambda: catalog.store(label).of_rank(rank), to_wire)

    def _exported(request: Request) -> str:
        """The label of the taxonomy asked for, if this server exports whole taxonomies."""
        if not catalog.export:
            raise RequestError("this server does not export whole taxonomies", 403)
        return request.path_params["taxonomy"]

    return [
        Route("/taxonomies", listing, methods=["GET"]),
        Route("/{taxonomy}/rows/{part}", rows, methods=["GET"]),
        Route("/{taxonomy}/rank/{rank}", of_rank, methods=["GET"]),
        Route("/{taxonomy}/subtree", subtree, methods=["GET"]),
        Route("/{taxonomy}/links_under", links_under, methods=["GET"]),
        Route("/{taxonomy}/meta", meta, methods=["GET"]),
        post("nodes", _nodes),
        post("ancestors", _ancestors),
        post("aliases", _aliases),
        post("roots", _roots),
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
    "/{taxonomy}/{nodes,ancestors,aliases,roots,children,names,search,by_name,links}",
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
