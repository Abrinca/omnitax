"""Where a taxonomy lives: ``open`` a file, ``connect`` to a server (or the file or server the
environment names), ``taxonomies`` of a file.  ``httpx`` is imported only when a server is used."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from .core import Taxonomy
from .paths import default_socket_path
from .sqlite import SqliteStore, list_taxonomies


def _wrap(store: Any) -> Taxonomy:
    return Taxonomy(store, store.kind, store.version or None, store.provenance)


def open(path: str | os.PathLike[str], taxonomy: str | None = None) -> Taxonomy:
    """A taxonomy of a SQLite file: ``"ncbi"`` (its newest version), ``"gtdb:232"``, or no name
    when the file holds just one.  See :meth:`Taxonomy.save` and ``omnitax build``."""
    return _wrap(SqliteStore(path, taxonomy))


def taxonomies(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """What a file holds: ``label``, ``kind``, ``version``, ``nodes``, ``genomes``, ``built``, ..."""
    return list_taxonomies(path)


def resolve_address(url: str | None = None, socket: str | os.PathLike[str] | None = None, db: str | os.PathLike[str] | None = None) -> tuple[str, str]:
    """``("db" | "url" | "socket", where)``: the one argument given, else ``$OMNITAX_DB``,
    ``$OMNITAX_URL``, ``$OMNITAX_SOCKET`` (the first that is not empty), else the default socket."""
    if sum(x is not None for x in (url, socket, db)) > 1:
        raise ValueError("give at most one of db, url and socket")
    for kind, value in (("db", db), ("url", url), ("socket", socket)):
        if value is not None:
            return kind, str(value)
    for kind, name in (("db", "OMNITAX_DB"), ("url", "OMNITAX_URL"), ("socket", "OMNITAX_SOCKET")):
        if os.environ.get(name):
            return kind, os.environ[name]
    return "socket", str(default_socket_path())


def client_for(kind: str, where: str, *, timeout: float | None = None, retries: int = 0, headers: Mapping[str, str] | None = None, prefix: str = ""):
    """The client of a server address (``kind`` ``"url"`` or ``"socket"``, as :func:`resolve_address` says)."""
    from .client import Client

    return Client(**{kind: where}, timeout=timeout, retries=retries, headers=headers, prefix=prefix)


def connect(
    *,
    url: str | None = None,
    socket: str | os.PathLike[str] | None = None,
    db: str | os.PathLike[str] | None = None,
    taxonomy: str | None = None,
    timeout: float | None = None,
    retries: int = 0,
    headers: Mapping[str, str] | None = None,
    prefix: str = "",
) -> Taxonomy:
    """A taxonomy from a file (``db``), a server on a URL or a Unix socket; none given: what the
    environment says (see :func:`resolve_address`).  ``taxonomy`` (default ``$OMNITAX_TAXONOMY``)
    names it as in :func:`open`.  ``retries`` is how often a 429 or 503 is retried after its ``Retry-After``.  ``headers`` are sent with every request to a server (see :class:`omnitax.client.Client`), and ``prefix`` is the path the server's routes are mounted under (``"/taxonomy"``)."""
    kind, where = resolve_address(url, socket, db)
    taxonomy = taxonomy or os.environ.get("OMNITAX_TAXONOMY") or None
    if kind == "db":
        return open(where, taxonomy)
    from .remote import RemoteStore

    client = client_for(kind, where, timeout=timeout, retries=retries, headers=headers, prefix=prefix)
    try:
        return _wrap(RemoteStore(client, taxonomy))
    except BaseException:
        client.close()
        raise
