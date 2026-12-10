"""Overlays: changes to a taxonomy, kept as a small SQLite database (with JSON export and import).

An overlay says how nodes *should be*, not what to do: a new id adds a node, an existing id changes it, so applying it twice, or its rows in
another order, gives the same taxonomy.  An overlay lives in its own small SQLite file (never touching the base taxonomy file) and can be
mounted live on a base taxonomy (:func:`omnitax.open`, ``omnitax serve --overlay``), exported to or imported from JSON (:func:`export_json`,
:func:`import_json` — only the overlay is exported, never the base taxonomy), or materialised into a single SQLite file (:meth:`Taxonomy.save`,
``omnitax build --overlay``).

See ``docs/guides/overlays.md``.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from itertools import chain
from pathlib import Path
from typing import Any, NamedTuple

from .links import link_id, link_key, split_key
from .names import normalize
from .schema import OVERLAY_LAYOUT, OVERLAY_SEARCH, OVERLAY_TABLES
from .store import EMPTY, GENOME, MAX_ALIAS_HOPS, Link, Rec, Rows

log = logging.getLogger("omnitax")

_MAX_PROBLEMS = 20
_SQLITE_MAGIC = b"SQLite format 3\x00"
_ERROR, _NOTADB = 1, 26

_NODE_KEYS = ("id", "parent", "rank", "name", "parent_name")
_LINK_KEYS = ("key", "node", "kind", "name", "source")
_JSON_TOP_KEYS = frozenset(("nodes", "links", "remove", "uninformative"))
_JSON_NODE_KEYS = frozenset((*_NODE_KEYS, "attrs"))
_JSON_LINK_KEYS = frozenset((*_LINK_KEYS, "attrs"))


class OverlayError(ValueError):
    """An overlay that cannot be read or applied: every problem found, with where each row is."""


class OverlayNode(NamedTuple):
    id: str
    parent: str | None  # "": not given (leave existing parent unchanged); None: a root
    rank: str
    name: str
    parent_name: str
    attrs: dict[str, Any]
    where: str


class OverlayLink(NamedTuple):
    key: str
    node: str
    kind: str
    name: str
    source: str
    attrs: dict[str, Any]
    where: str


class Overlay(NamedTuple):
    nodes: tuple[OverlayNode, ...]
    links: tuple[OverlayLink, ...]
    remove: tuple[tuple[str, str], ...]  # (id, where)
    uninformative: tuple[tuple[str, str], ...]  # (id, where): nodes whose members say nothing, added to the taxonomy's own (``meta["uninformative"]``)
    files: tuple[Path, ...]


def _default_source(kind: str) -> str:
    return "overlay" if kind == GENOME else f"overlay/{kind}"


def _id_str(value: Any, where: str, what: str) -> str:
    if value is None or isinstance(value, bool) or not isinstance(value, str | int) or not str(value).strip():
        raise OverlayError(f"{where}: {what}")
    return str(value).strip()


def _opt_str(row: Mapping[str, Any], key: str, where: str, default: str = "") -> str:
    val = row.get(key)
    if val is None:
        return default
    if not isinstance(val, str):
        raise OverlayError(f"{where}: {key} must be a string")
    return val or default


def _node(row: Mapping[str, Any], where: str, *, strict_json: bool = False) -> OverlayNode:
    """A node of ``{column: value}``; ``parent`` omitted or ``""`` leaves an existing parent unchanged, ``None`` makes a root."""
    if not isinstance(row, Mapping):
        raise OverlayError(f"{where}: expected a JSON object")
    if strict_json and (extra := sorted(set(row) - _JSON_NODE_KEYS)):
        raise OverlayError(f"{where}: unknown node field(s): {', '.join(extra)}")
    nid = _id_str(row.get("id"), where, "no id")
    parent = row.get("parent", "")
    if parent is not None and (isinstance(parent, bool) or not isinstance(parent, str | int)):
        raise OverlayError(f"{where}: parent must be a string or null")
    rank = _opt_str(row, "rank", where)
    name = _opt_str(row, "name", where)
    parent_name = _opt_str(row, "parent_name", where)
    if strict_json:
        raw_attrs = row.get("attrs", {})
        if not isinstance(raw_attrs, Mapping):
            raise OverlayError(f"{where}: attrs must be a JSON object")
        attrs = dict(raw_attrs)
    else:
        extras = {k: v for k, v in row.items() if k not in _NODE_KEYS}
        attrs = dict(extras["attrs"]) if list(extras) == ["attrs"] and isinstance(extras["attrs"], Mapping) else extras
    return OverlayNode(nid, parent if parent is None else str(parent).strip(), rank, name, parent_name, attrs, where)


def _link(row: Mapping[str, Any], where: str, *, strict_json: bool = False) -> OverlayLink:
    if not isinstance(row, Mapping):
        raise OverlayError(f"{where}: expected a JSON object")
    if strict_json and (extra := sorted(set(row) - _JSON_LINK_KEYS)):
        raise OverlayError(f"{where}: unknown link field(s): {', '.join(extra)}")
    key = _id_str(row.get("key"), where, "a link needs a key and a node")
    node = _id_str(row.get("node"), where, "a link needs a key and a node")
    kind = _opt_str(row, "kind", where, GENOME)
    name = _opt_str(row, "name", where)
    source = _opt_str(row, "source", where, _default_source(kind))
    if strict_json:
        raw_attrs = row.get("attrs", {})
        if not isinstance(raw_attrs, Mapping):
            raise OverlayError(f"{where}: attrs must be a JSON object")
        attrs = dict(raw_attrs)
    else:
        extras = {k: v for k, v in row.items() if k not in _LINK_KEYS}
        attrs = dict(extras["attrs"]) if list(extras) == ["attrs"] and isinstance(extras["attrs"], Mapping) else extras
    return OverlayLink(key, node, kind, name, source, attrs, where)


def _overlay(
    nodes: list[OverlayNode],
    links: list[OverlayLink],
    remove: list[tuple[str, str]],
    uninformative: list[tuple[str, str]],
    files: Sequence[Path],
) -> Overlay:
    for what, ids in (
        ("a node", [n.id for n in nodes]),
        ("a link", [(link_key(link.kind, link.key), link.source) for link in links]),
        ("a removal", [i for i, _ in remove]),
        ("an uninformative node", [i for i, _ in uninformative]),
    ):
        if twice := sorted(str(i) for i, n in Counter(ids).items() if n > 1):
            raise OverlayError(f"{what} is listed twice in the overlay: {', '.join(twice[:5])}")
    if both := sorted({n.id for n in nodes} & {i for i, _ in remove}):
        raise OverlayError(f"a node is both in nodes and removed: {', '.join(both[:5])} (an overlay says how nodes should be: either they are, or they are not)")
    return Overlay(tuple(nodes), tuple(links), tuple(remove), tuple(uninformative), tuple(files))


def from_data(
    nodes: Iterable[Mapping[str, Any]] = (),
    links: Iterable[Mapping[str, Any]] = (),
    remove: Iterable[str] = (),
    uninformative: Iterable[str] = (),
) -> Overlay:
    """An overlay of Python data: mappings for nodes and links (extra keys, or ``attrs``, become attributes), and ids to remove or mark uninformative."""
    return _overlay(
        [_node(r, f"nodes[{i}]") for i, r in enumerate(nodes)],
        [_link(r, f"links[{i}]") for i, r in enumerate(links)],
        [(str(i), f"remove[{n}]") for n, i in enumerate(remove)],
        [(str(i), f"uninformative[{n}]") for n, i in enumerate(uninformative)],
        (),
    )


# -- JSON export and import (only the overlay, never the base taxonomy) ------


def to_dict(overlay: Overlay) -> dict[str, Any]:
    """``overlay`` as a plain JSON-serialisable dictionary (only the overlay itself)."""
    nodes: list[dict[str, Any]] = []
    for n in overlay.nodes:
        item: dict[str, Any] = {"id": n.id}
        if n.parent != "":
            item["parent"] = n.parent
        if n.rank:
            item["rank"] = n.rank
        if n.name:
            item["name"] = n.name
        if n.parent_name:
            item["parent_name"] = n.parent_name
        if n.attrs:
            item["attrs"] = dict(n.attrs)
        nodes.append(item)
    links: list[dict[str, Any]] = []
    for link in overlay.links:
        item = {"key": link.key, "node": link.node}
        if link.kind != GENOME:
            item["kind"] = link.kind
        if link.name:
            item["name"] = link.name
        if link.source != _default_source(link.kind):
            item["source"] = link.source
        if link.attrs:
            item["attrs"] = dict(link.attrs)
        links.append(item)
    return {
        "nodes": nodes,
        "links": links,
        "remove": [i for i, _ in overlay.remove],
        "uninformative": [i for i, _ in overlay.uninformative],
    }


def to_json(overlay: Overlay, *, indent: int = 2) -> str:
    """``overlay`` formatted as UTF-8 JSON (only the overlay itself)."""
    return json.dumps(to_dict(overlay), indent=indent, ensure_ascii=False) + "\n"


def from_dict(data: Mapping[str, Any], where: str = "<json>", files: Sequence[Path] = ()) -> Overlay:
    """Parse an overlay from a JSON-decoded mapping."""
    if not isinstance(data, Mapping):
        raise OverlayError(f"{where}: an overlay JSON document must be a JSON object")
    if extra := sorted(set(data) - _JSON_TOP_KEYS):
        raise OverlayError(f"{where}: unknown top-level field(s): {', '.join(extra)}")
    for key in ("nodes", "links", "remove", "uninformative"):
        if key in data and not isinstance(data[key], list):
            raise OverlayError(f"{where}: {key!r} must be a JSON array")
    nodes = [_node(r, f"{where}:nodes[{i}]", strict_json=True) for i, r in enumerate(data.get("nodes", ()))]
    links = [_link(r, f"{where}:links[{i}]", strict_json=True) for i, r in enumerate(data.get("links", ()))]
    remove: list[tuple[str, str]] = []
    for i, item in enumerate(data.get("remove", ())):
        if item is None or not isinstance(item, str | int) or isinstance(item, bool) or not str(item).strip():
            raise OverlayError(f"{where}:remove[{i}]: expected a non-empty node id")
        remove.append((str(item).strip(), f"{where}:remove[{i}]"))
    uninformative: list[tuple[str, str]] = []
    for i, item in enumerate(data.get("uninformative", ())):
        if item is None or not isinstance(item, str | int) or isinstance(item, bool) or not str(item).strip():
            raise OverlayError(f"{where}:uninformative[{i}]: expected a non-empty node id")
        uninformative.append((str(item).strip(), f"{where}:uninformative[{i}]"))
    return _overlay(nodes, links, remove, uninformative, files)


def from_json(text: str, where: str = "<json>", files: Sequence[Path] = ()) -> Overlay:
    """Parse an overlay from a JSON string."""
    try:
        data = json.loads(text)
    except ValueError as error:
        raise OverlayError(f"{where} is not valid JSON: {error}") from error
    return from_dict(data, where=where, files=files)


def read_overlay_json(path: str | os.PathLike[str]) -> Overlay:
    """Read an overlay from a UTF-8 JSON file (a byte order mark is ignored)."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise OverlayError(f"{p} is not UTF-8 text: {error}") from error
    except OSError as error:
        raise OverlayError(f"cannot read overlay {p}: {error}") from error
    return from_json(text, where=p.name, files=(p,))


# -- SQLite overlay files ----------------------------------------------------


def is_sqlite_file(path: Path) -> bool:
    """Whether ``path`` starts with SQLite's file header."""
    try:
        with open(path, "rb") as file:
            return file.read(len(_SQLITE_MAGIC)) == _SQLITE_MAGIC
    except OSError:
        return False


def open_overlay_db(path: str | os.PathLike[str]) -> sqlite3.Connection:
    """A read-only connection to an overlay SQLite file, checked for stale side files and :data:`OVERLAY_LAYOUT`."""
    from .sqlite import LayoutError, check_file

    p = Path(path)
    check_file(p)
    db = sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False, isolation_level=None)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        db.execute("SELECT 1 FROM overlay_node LIMIT 1")
    except sqlite3.Error as error:
        code = getattr(error, "sqlite_errorcode", 0) & 0xFF
        if code == _NOTADB or (code == _ERROR and "no such table" in str(error)):
            version = None
        else:
            db.close()
            failure = type(error)(f"{p}: {error}")
            failure.sqlite_errorcode = getattr(error, "sqlite_errorcode", 0)  # type: ignore[attr-defined]
            raise failure from error
    if version != OVERLAY_LAYOUT:
        db.close()
        raise LayoutError(p, version, OVERLAY_LAYOUT)
    return db


def read_overlay_sqlite(path: str | os.PathLike[str]) -> Overlay:
    """Read an overlay from an overlay SQLite file."""
    p = Path(path)
    db = open_overlay_db(p)
    try:
        nodes = [
            OverlayNode(id, parent if parent_set else "", rank, name, parent_name, json.loads(attrs) if attrs else {}, f"{p.name}:node:{id}")
            for id, parent, parent_set, rank, name, parent_name, attrs in db.execute(
                "SELECT id, parent, parent_set, rank, name, parent_name, attrs FROM overlay_node ORDER BY id"
            )
        ]
        links = [
            OverlayLink(key, node, kind, name, source, json.loads(attrs) if attrs else {}, f"{p.name}:link:{source}:{key}")
            for key, source, node, kind, name, attrs in db.execute(
                "SELECT key, source, node, kind, name, attrs FROM overlay_link ORDER BY seq"
            )
        ]
        remove = [(id, f"{p.name}:remove:{id}") for (id,) in db.execute("SELECT id FROM overlay_remove ORDER BY id")]
        uninformative = [(id, f"{p.name}:uninformative:{id}") for (id,) in db.execute("SELECT id FROM overlay_uninformative ORDER BY id")]
    finally:
        db.close()
    return _overlay(nodes, links, remove, uninformative, (p,))


def read_overlay(path: str | os.PathLike[str]) -> Overlay:
    """Read an overlay from an overlay SQLite file or a JSON overlay file."""
    p = Path(path)
    if not p.is_file():
        raise OverlayError(f"{p} is not an overlay file (expected an overlay SQLite or JSON file)")
    if is_sqlite_file(p):
        return read_overlay_sqlite(p)
    return read_overlay_json(p)


def write_overlay(path: str | os.PathLike[str], overlay: Overlay) -> Path:
    """Write ``overlay`` to a small SQLite file (atomically, rollback-journal mode, with FTS5 and trigram indexes)."""
    from .dbwrite import _run, aside

    target = Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with aside(target) as part:
        db = sqlite3.connect(part, isolation_level=None)
        try:
            db.execute("PRAGMA synchronous = OFF")
            db.execute("BEGIN")
            _run(db, OVERLAY_TABLES)
            db.executemany(
                "INSERT INTO overlay_node VALUES (?,?,?,?,?,?,?)",
                [
                    (
                        n.id,
                        None if n.parent in ("", None) else n.parent,
                        0 if n.parent == "" else 1,
                        n.rank,
                        n.name,
                        n.parent_name,
                        json.dumps(n.attrs, separators=(",", ":"), sort_keys=True) if n.attrs else "{}",
                    )
                    for n in overlay.nodes
                ],
            )
            db.executemany(
                "INSERT INTO overlay_link VALUES (?,?,?,?,?,?,?,?)",
                [
                    (
                        norm := link_key(link.kind, link.key),
                        link.source,
                        split_key(link.kind, norm)[0],
                        link.node,
                        link.kind,
                        link.name,
                        json.dumps(link.attrs, separators=(",", ":"), sort_keys=True) if link.attrs else "{}",
                        seq,
                    )
                    for seq, link in enumerate(overlay.links, 1)
                ],
            )
            db.executemany("INSERT INTO overlay_remove VALUES (?)", [(i,) for i, _ in overlay.remove])
            db.executemany("INSERT INTO overlay_uninformative VALUES (?)", [(i,) for i, _ in overlay.uninformative])
            db.executemany(
                "INSERT INTO overlay_name (node, name, lc, fallback) VALUES (?,?,?,?)",
                [(n.id, label := (n.name or n.id), normalize(label), int(not n.name)) for n in overlay.nodes],
            )
            _run(db, OVERLAY_SEARCH)
            db.execute(f"PRAGMA user_version = {OVERLAY_LAYOUT}")
            db.execute("COMMIT")
            db.execute("PRAGMA synchronous = FULL")
        except BaseException:
            db.close()
            raise
        db.close()
    return target


def _validate_against_base(base: Any, overlay: Overlay) -> None:
    """Validate ``overlay`` against ``base`` (a :class:`Taxonomy` or :class:`SqliteStore`) before committing changes."""
    from .overlay_store import validate_overlay
    from .sqlite import SqliteStore

    store = base.store if hasattr(base, "store") else base
    if isinstance(store, SqliteStore):
        validate_overlay(store, overlay)
    else:
        kinds = {label: source.kind for label, source in store.link_sources.items()}
        apply_overlay(store.rows(), overlay, kinds)


def update_overlay(
    path: str | os.PathLike[str],
    *,
    nodes: Iterable[Mapping[str, Any]] = (),
    links: Iterable[Mapping[str, Any]] = (),
    remove: Iterable[str] = (),
    uninformative: Iterable[str] = (),
    drop_nodes: Iterable[str] = (),
    drop_links: Iterable[tuple[str, str] | str] = (),
    drop_remove: Iterable[str] = (),
    drop_uninformative: Iterable[str] = (),
    base: Any = None,
) -> Overlay:
    """Incrementally update an overlay SQLite file (creating it if it does not exist), atomically.

    Upserts ``nodes`` (by id), ``links`` (by normalised key and source), ``remove`` and ``uninformative``; drops any listed in
    ``drop_nodes``, ``drop_links`` (``(key, source)`` pairs, or bare ``key`` across all sources), ``drop_remove`` and
    ``drop_uninformative``.  If ``base`` (a :class:`Taxonomy` or :class:`SqliteStore`) is given, the resulting overlay is
    validated against it before anything is written.
    """
    p = Path(path)
    existing = read_overlay_sqlite(p) if p.exists() else Overlay((), (), (), (), ())

    dropped_nodes = {str(i) for i in drop_nodes}
    dropped_remove = {str(i) for i in drop_remove}
    dropped_uninf = {str(i) for i in drop_uninformative}
    dropped_link_pairs: set[tuple[str, str]] = set()
    dropped_link_keys: set[str] = set()
    for item in drop_links:
        if isinstance(item, str):
            dropped_link_keys.add(item)
        else:
            dropped_link_pairs.add((str(item[0]), str(item[1])))

    node_map: dict[str, OverlayNode] = {n.id: n for n in existing.nodes if n.id not in dropped_nodes}
    for i, row in enumerate(nodes):
        parsed = _node(row, f"nodes[{i}]")
        node_map[parsed.id] = parsed

    link_map: dict[tuple[str, str], OverlayLink] = {}
    drop_by_kind: dict[str, tuple[set[str], set[tuple[str, str]]]] = {}
    for link in existing.links:
        if link.kind not in drop_by_kind:
            drop_by_kind[link.kind] = (
                {link_key(link.kind, k) for k in dropped_link_keys},
                {(link_key(link.kind, k), s) for k, s in dropped_link_pairs},
            )
        drop_keys_norm, drop_pairs_norm = drop_by_kind[link.kind]
        norm = link_key(link.kind, link.key)
        if (norm, link.source) in drop_pairs_norm or norm in drop_keys_norm:
            continue
        link_map[(norm, link.source)] = link
    for i, row in enumerate(links):
        parsed_link = _link(row, f"links[{i}]")
        norm = link_key(parsed_link.kind, parsed_link.key)
        link_map[(norm, parsed_link.source)] = parsed_link

    remove_map: dict[str, str] = {i: where for i, where in existing.remove if i not in dropped_remove}
    for i, item in enumerate(remove):
        remove_map[str(item)] = f"remove[{i}]"

    uninf_map: dict[str, str] = {i: where for i, where in existing.uninformative if i not in dropped_uninf}
    for i, item in enumerate(uninformative):
        uninf_map[str(item)] = f"uninformative[{i}]"

    updated = _overlay(list(node_map.values()), list(link_map.values()), list(remove_map.items()), list(uninf_map.items()), (p,))
    if base is not None:
        _validate_against_base(base, updated)
    write_overlay(p, updated)
    return updated


def export_json(source: str | os.PathLike[str] | Overlay | Any, path: str | os.PathLike[str] | None = None, *, indent: int = 2) -> str:
    """Export **only the overlay** to JSON text (and write it atomically to ``path`` when given).

    ``source`` is an overlay SQLite file, an :class:`Overlay`, or a :class:`Taxonomy` opened with a live overlay (a plain taxonomy without an
    overlay is refused: only the overlay is exported).
    """
    if isinstance(source, Overlay):
        overlay = source
    elif isinstance(source, str | os.PathLike):
        overlay = read_overlay(source)
    elif hasattr(source, "store") and getattr(source.store, "overlay_path", None) is not None:
        overlay = read_overlay_sqlite(source.store.overlay_path)
    else:
        raise OverlayError("only an overlay (SQLite overlay file, Overlay object, or overlaid Taxonomy) can be exported to JSON")
    text = to_json(overlay, indent=indent)
    if path is not None:
        from .dbwrite import aside

        target = Path(path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        with aside(target) as part:
            part.write_text(text, encoding="utf-8")
    return text


def import_json(json_path: str | os.PathLike[str], sqlite_path: str | os.PathLike[str], *, base: Any = None) -> Overlay:
    """Import a JSON overlay file into an overlay SQLite file (atomically).

    If ``base`` (a :class:`Taxonomy` or :class:`SqliteStore`) is given, the overlay is validated against it before anything is written.
    """
    overlay = read_overlay_json(json_path)
    if base is not None:
        _validate_against_base(base, overlay)
    write_overlay(sqlite_path, overlay)
    return overlay


def materialize(
    base_db: str | os.PathLike[str],
    overlay: str | os.PathLike[str] | Overlay,
    output_db: str | os.PathLike[str],
    taxonomy: str | None = None,
    *,
    fuzzy: bool = True,
) -> dict[str, Any]:
    """Materialise ``overlay`` (an overlay SQLite file, JSON file or :class:`Overlay`) onto ``taxonomy`` of ``base_db``
    into ``output_db``, then atomically hot-swap ``output_db``.

    The overlay is validated before anything is copied or written.  If ``base_db`` holds other taxonomies besides the
    selected one, they are copied into the staged ``output_db`` so ``output_db`` stays a complete database; if ``base_db``
    holds only that taxonomy (and ``output_db`` has no other taxonomies), a fresh compact file is written directly.
    ``base_db`` is untouched unless ``output_db`` points to the same file.
    """
    from . import api
    from .dbwrite import write_taxonomy
    from .sqlite import _open, list_taxonomies

    src, dst = Path(base_db).resolve(), Path(output_db).resolve()
    dst_exists = dst.exists() and dst.stat().st_size > 0
    if dst_exists and dst != src:
        _open(dst).close()  # refuse to overwrite a non-omnitax or stale file
    with api.open(src, taxonomy, overlay=overlay) as tax:
        base_entries = list_taxonomies(src)
        label = f"{tax.kind}:{tax.version}" if tax.version else tax.kind
        seed: Path | bool | None
        if not dst_exists:
            seed = src if len(base_entries) > 1 else False
        elif {e["label"] for e in list_taxonomies(dst)} <= {label}:
            seed = False
        else:
            seed = None
        return write_taxonomy(dst, tax.store.rows(), tax.kind, tax.version, tax._whole_provenance(), fuzzy=fuzzy, seed=seed)


# -- Validation and materialised application on Rows -------------------------


class _Check:
    """What is wrong with an overlay, found before anything is built."""

    def __init__(self) -> None:
        self.problems: list[str] = []

    def add(self, where: str, text: str) -> None:
        self.problems.append(f"{where}: {text}")

    def raise_any(self) -> None:
        if self.problems:
            more = len(self.problems) - _MAX_PROBLEMS
            raise OverlayError("the overlay cannot be applied:\n  " + "\n  ".join(self.problems[:_MAX_PROBLEMS]) + (f"\n  ... and {more} more" if more > 0 else ""))


def _followed(id: str, is_node: Callable[[str], bool], aliases: Mapping[str, str | None]) -> str | None:
    """``id`` itself if it is a node, else the node it was merged into (through merges), else ``None``."""
    for _ in range(MAX_ALIAS_HOPS + 1):
        if is_node(id):
            return id
        if aliases.get(id) is None:
            return None
        id = aliases[id]  # type: ignore[assignment]
    return None


class _Apply:
    """One overlay on the nodes and aliases of a taxonomy: stages every change, checks them all, and only then lets them through."""

    def __init__(self, rows: Rows, overlay: Overlay, kinds: Mapping[str, str] = {}) -> None:
        self.rows, self.overlay, self.check = rows, overlay, _Check()
        self.kinds = dict(kinds)  # the kind of the keys of each link source the base has
        self.nodes = {rec.id: rec for rec in rows.nodes}
        self.aliases = list(rows.aliases)
        self.alias_of = dict(self.aliases)
        self.numbers = 2 * sum(i.isascii() and i.isdigit() for i in self.nodes) > len(self.nodes)  # the ids of this taxonomy are numbers (NCBI): new ones are not
        self.removed: set[str] = set()
        self.changed: list[tuple[str, str, str]] = []  # (where, id, what) of the nodes of the taxonomy the overlay changes
        for id, where in overlay.remove:
            if id in self.nodes:
                self.removed.add(id)
            else:
                log.warning("%s: %s is no node (removed already?)", where, id)
        self.new = {n.id for n in overlay.nodes if n.id not in self.nodes}
        self.added = {n.id: n.name or n.id for n in overlay.nodes if n.id in self.new}

    def _target(self, id: str, *, include_removed: bool = False) -> str | None:
        return _followed(id, lambda i: i in self.nodes or i in self.new or (include_removed and i in self.removed), self.alias_of)

    def parent(self, row: OverlayNode) -> str | None:
        """The node ``row`` hangs from: its parent, or the node the parent was merged into; ``None`` (and a problem) when there is none."""
        parent = row.parent
        assert parent is not None
        found = self._target(parent, include_removed=True)
        if parent in self.removed or found in self.removed:
            self.check.add(row.where, f"the parent {parent} is removed by the overlay")
            return None
        if found is None:
            self.check.add(row.where, f"the parent {parent} is {'deleted' if parent in self.alias_of else 'unknown'}")
            return None
        if found != parent:
            log.info("%s: the parent %s was merged into %s", row.where, parent, found)
        called = self.added[found] if found in self.new else self.nodes[found].name  # (a node added by the overlay is called what its row says)
        if row.parent_name and called != row.parent_name:
            self.check.add(row.where, f"the parent {found} is called {called!r} here, not {row.parent_name!r} (was the id reused?)")
        return found

    def add(self, row: OverlayNode) -> Rec:
        if row.id in self.alias_of:
            self.check.add(row.where, f"the id {row.id} is a {'merged' if self.alias_of[row.id] else 'deleted'} id of this taxonomy")
        elif self.numbers and row.id.isascii() and row.id.isdigit():
            self.check.add(row.where, f"the new id {row.id} is a number, which are NCBI's: use an id of your own such as <slug>:{row.id}")
        if row.parent == "":
            self.check.add(row.where, f"the new node {row.id} needs a parent")
        return Rec(row.id, self.parent(row) if row.parent else None, row.rank or "no rank", row.name or row.id, row.attrs or EMPTY)

    def change(self, row: OverlayNode, old: Rec) -> Rec:
        before = None if old.parent in (None, old.id) else old.parent
        parent = self.parent(row) if row.parent else before if row.parent == "" else None
        rec = Rec(row.id, parent, row.rank or old.rank, row.name or old.name, {**old.attrs, **row.attrs} if row.attrs else old.attrs)
        changes = [f"{what} {a!r} -> {b!r}" for what, a, b in (("parent", before, parent), ("rank", old.rank, rec.rank), ("name", old.name, rec.name)) if a != b]
        changes += [f"{k} {old.attrs.get(k)!r} -> {v!r}" for k, v in row.attrs.items() if old.attrs.get(k) != v]
        if changes:
            self.changed.append((row.where, row.id, "; ".join(changes)))
        return rec

    def cycles(self, staged: Iterable[str]) -> None:
        """No node the overlay added or changed may be its own ancestor."""
        staged_set = set(staged)
        for id in staged_set:
            seen, at = set(), id
            while at in self.nodes and at not in self.removed and self.nodes[at].parent is not None:
                if at in seen:
                    self.check.add(next(n.where for n in self.overlay.nodes if n.id == id), f"{id} would be its own ancestor")
                    break
                seen.add(at)
                nxt = self.nodes[at].parent
                if nxt == at and at not in staged_set:  # an untouched base root (NCBI's 1 -> 1)
                    break
                at = nxt  # type: ignore[assignment]

    def orphans(self) -> None:
        """A node that is removed must not leave children behind: they are removed too, or given another parent (nothing moves silently)."""
        left = [rec.id for rec in self.nodes.values() if rec.parent in self.removed and rec.id not in self.removed]
        if left:
            more = "..." if len(left) > 5 else ""
            self.check.add(self.overlay.remove[0][1], f"removing a node leaves its children without a parent: {', '.join(left[:5])}{more} (remove them too, or give them another parent in nodes)")

    def links(self) -> list[Link]:
        found: list[Link] = []
        kinds = self.kinds
        for link in self.overlay.links:
            node = self._target(link.node)
            if node is None:
                removed = link.node in self.removed or self._target(link.node, include_removed=True) in self.removed
                why = "removed" if removed else "deleted" if link.node in self.alias_of else "unknown"
                self.check.add(link.where, f"the node {link.node} of the link {link.key} is {why}")
            else:
                if node != link.node:
                    log.info("%s: the node %s of the link %s was merged into %s", link.where, link.node, link.key, node)
                found.append(Link(link.key, node, link.name or None, link.source, link.kind, link.attrs or None))
            if kinds.setdefault(link.source, link.kind) != link.kind:
                self.check.add(link.where, f"the source {link.source} has links of two kinds ({kinds[link.source]}, {link.kind}): give them a source each")
        return found

    def report_changes(self) -> None:
        """One warning for all the nodes of the taxonomy the overlay changes (a few examples; every one at DEBUG)."""
        if self.changed:
            examples = "; ".join(f"{id}: {what}" for _, id, what in self.changed[:3])
            log.warning("the overlay changes %s of the taxonomy's own nodes (%s%s)", f"{len(self.changed):,}", examples, ", ..." if len(self.changed) > 3 else "")
            for where, id, what in self.changed:
                log.debug("%s: the overlay changes the node %s of the taxonomy: %s", where, id, what)

    def meta(self) -> Mapping[str, object]:
        """The taxonomy's metadata with the overlay's uninformative nodes added to its own (they must be nodes, merged ids are followed)."""
        if not self.overlay.uninformative and not self.removed:
            return self.rows.meta
        found = [i for i in self.rows.meta.get("uninformative", ()) if i in self.nodes]  # type: ignore[attr-defined]
        for id, where in self.overlay.uninformative:
            node = self._target(id)
            if node is None:
                removed = id in self.removed or self._target(id, include_removed=True) in self.removed
                why = "removed" if removed else "deleted" if id in self.alias_of else "unknown"
                self.check.add(where, f"the uninformative node {id} is {why}")
            elif node not in found:
                found.append(node)
        return {**self.rows.meta, "uninformative": found} if found or "uninformative" in self.rows.meta else self.rows.meta

    def run(self) -> Rows:
        staged = {row.id: self.add(row) if row.id in self.new else self.change(row, self.nodes[row.id]) for row in self.overlay.nodes}
        self.nodes.update(staged)
        self.cycles(staged)
        self.orphans()
        for id in self.removed:
            del self.nodes[id]
        links = self.links()
        meta = self.meta()
        self.check.raise_any()
        self.report_changes()
        replaced = {link_id(link) for link in links}
        base = self.rows.links if not replaced else (row for row in self.rows.links if link_id(row) not in replaced)
        names = self.rows.names if not self.removed else (n for n in self.rows.names if n[0] not in self.removed)
        aliases = [(old, None if new in self.removed else new) for old, new in self.aliases]  # the merged ids of a removed node are deleted
        return Rows(list(self.nodes.values()), names, aliases, chain(base, links), meta)


def apply_overlay(rows: Rows, overlay: Overlay, kinds: Mapping[str, str] = {}) -> Rows:
    """``rows`` with the ``overlay`` applied.  Everything that can be wrong (see :class:`OverlayError`) is found first, with the base's nodes
    and aliases in memory; the names and links of the base stay streams.  Changes to nodes the base has are logged as warnings.  ``kinds``: the
    kind of the keys of each link source of the base, when known (a link of another kind under such a source is an error)."""
    return _Apply(rows, overlay, kinds).run()


def overlay_entries(overlay: Overlay) -> list[dict]:
    """The files of an overlay as entries of ``Taxonomy.provenance["files"]``, told from the source files by ``"role": "overlay"``."""
    from ._download import hash_file

    entries = []
    for path in overlay.files:
        size, sha, _ = hash_file(path)
        entries.append({"source": str(path.resolve()), "size": size, "sha256": sha, "verified": None, "role": "overlay"})
    return entries


def apply_all(
    rows: Rows,
    overlays: Iterable[str | os.PathLike[str] | Overlay],
    kinds: dict[str, str] | None = None,
) -> tuple[Rows, list[dict]]:
    """``rows`` with each of ``overlays`` applied in turn (an overlay SQLite file, JSON file, or :class:`Overlay`), and the entries for their files."""
    entries: list[dict] = []
    kinds = {} if kinds is None else kinds
    for item in overlays:
        overlay = item if isinstance(item, Overlay) else read_overlay(item)
        rows = apply_overlay(rows, overlay, kinds)
        kinds.update((link.source, link.kind) for link in overlay.links)
        entries += overlay_entries(overlay)
    return rows, entries
