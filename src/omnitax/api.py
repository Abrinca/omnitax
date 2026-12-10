"""Where a taxonomy lives: ``open`` a file, ``connect`` to a server (or the file or server the
environment names), ``taxonomies`` of a file.  ``httpx`` is imported only when a server is used."""

from __future__ import annotations

import os
import shutil
import tempfile
import weakref
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .core import Taxonomy, _discard
from .paths import default_socket_path
from .sqlite import SqliteStore, list_taxonomies


def open(
    path: str | os.PathLike[str],
    taxonomy: str | None = None,
    *,
    overlay: str | os.PathLike[str] | Any | None = None,
) -> Taxonomy:
    """A taxonomy of a SQLite file: ``"ncbi"`` (its newest version), ``"gtdb:232"``, or no name
    when the file holds just one.  With ``overlay`` (an overlay SQLite file, a JSON overlay file or an
    :class:`~omnitax.overlay.Overlay`), mounts the overlay live on top of the read-only base file without
    modifying or rebuilding it.  See :meth:`Taxonomy.save` and ``omnitax build``."""
    base = SqliteStore(path, taxonomy)
    if overlay is None:
        return Taxonomy(base)
    from .overlay import Overlay, is_sqlite_file, read_overlay_json, write_overlay
    from .overlay_store import OverlayStore

    if not isinstance(overlay, Overlay) and Path(overlay).is_file() and is_sqlite_file(Path(overlay)):
        try:
            return Taxonomy(OverlayStore(base, overlay))
        except BaseException:
            base.close()
            raise
    # JSON overlay file or in-memory Overlay: materialise into a tiny temporary overlay SQLite file,
    # keeping the real source file (or none, for an in-memory Overlay) for provenance.
    directory = tempfile.mkdtemp(prefix="omnitax-ov-", dir=os.environ.get("OMNITAX_TMPDIR") or None)
    ov_file = Path(directory) / "overlay.sqlite"
    store = None
    try:
        ov = overlay if isinstance(overlay, Overlay) else read_overlay_json(overlay)
        write_overlay(ov_file, ov)
        store = OverlayStore(base, ov_file, provenance_files=ov.files)
    except BaseException:
        base.close()
        shutil.rmtree(directory, ignore_errors=True)
        raise
    tax = Taxonomy(store)
    tax._owned = weakref.finalize(store, _discard, ov_file, directory)
    return tax


def taxonomies(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """What a file holds: ``label``, ``kind``, ``version``, ``nodes``, ``links``, ``built``, ..."""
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
    overlay: str | os.PathLike[str] | Any | None = None,
    timeout: float | None = None,
    retries: int = 0,
    headers: Mapping[str, str] | None = None,
    prefix: str = "",
) -> Taxonomy:
    """A taxonomy from a file (``db``), a server on a URL or a Unix socket; none given: what the
    environment says (see :func:`resolve_address`).  ``taxonomy`` (default ``$OMNITAX_TAXONOMY``)
    names it as in :func:`open`.  ``overlay`` mounts an overlay SQLite or JSON file live over ``db`` (local files only;
    for a server, mount overlays with ``omnitax serve --overlay``).  ``retries`` is how often a 429 or 503 is retried (after its ``Retry-After`` if it has one).  ``headers`` are sent with every request to a server (see :class:`omnitax.client.Client`), and ``prefix`` is the path the server's routes are mounted under (``"/taxonomy"``)."""
    kind, where = resolve_address(url, socket, db)
    taxonomy = taxonomy or os.environ.get("OMNITAX_TAXONOMY") or None
    if kind == "db":
        return open(where, taxonomy, overlay=overlay)
    if overlay is not None:
        raise ValueError("overlay= is only supported for local taxonomy files (--db); mount overlays on a server with `omnitax serve --overlay`")
    from .remote import RemoteStore

    client = client_for(kind, where, timeout=timeout, retries=retries, headers=headers, prefix=prefix)
    try:
        return Taxonomy(RemoteStore(client, taxonomy))
    except BaseException:
        client.close()
        raise
