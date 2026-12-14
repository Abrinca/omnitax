"""``SqliteStore``: a taxonomy of a file written by :mod:`omnitax.dbwrite`.

A file is never modified (a write makes a new file and renames it over the old one), so what a store reads from an inode is true for as long as it has it.  A store keeps
connections to its file in a small pool (a call borrows one, a stream keeps one until it ends: any thread may use any of them).  What it knows of its taxonomy (its
row id, the ids of its name classes and link sources, the range of its names, its caches) is a *view* of the file as an inode; a call first looks whether the path is still
that inode (device, inode number and modification time: a number can be reused after a file is deleted, the time then differs) and makes a new view if it is
another file, or says that the taxonomy is gone: a store (and so a server) follows its path to a new file without a restart, and a call or a stream that began on
the old file finishes on it, which is released when its last connection closes.  The fuzzy search is the word and trigram index of the first omnitax,
one per taxonomy: each query word is corrected against the vocabulary of all names,
then the names with those words are ranked by similarity to the whole query.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import sqlite3
import stat
import sys
import threading
import weakref
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from functools import cached_property
from itertools import batched
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .names import abbreviated, normalize, query_text
from .schema import LAYOUT
from .store import EMPTY, MATCHES, MAX_ALIAS_HOPS, MAX_DEPTH, MAX_QUERY, Hit, Link, LinkSource, Rec, Rows

CHUNK = 500  # ids per IN (...)
CACHED_NODES = 100_000  # records a view keeps for the next lineage that passes through them (a replaced file makes a new view)
CACHED_WORDS = 4096  # corrected query words a view remembers for the next keystroke
CAP_STARTS = 3000  # names that start with a text up to which they are all sorted (more: read in order of rank)
SMALL = 20_000  # nodes of a subtree or rank, or names of classes, up to which a query without a 3-letter word reads them all
TINY = 1500  # nodes/names up to which every non-fuzzy query reads them all in one pass
BLOOM_NODES = 60_000  # subtree size up to which FTS queries filter ``m.node`` through an in-memory Bloom/ephemeral set before probing ``node``
END = "\U0010ffff"  # sorts after every character
MAX_SEARCH = 100  # most hits of a search
MAX_SQL_SPANS = 32  # disjoint ``within`` spans inlined into SQL WHERE; larger sets filter ``n.lft`` in Python via bisect
IDLE_CONNECTIONS = 8  # connections a view keeps for the next call
_SELECT = "SELECT n.id, n.parent, n.rank, o.name, n.attrs, m.name, m.class, n.lft"
_OWN = "LEFT JOIN name o ON o.id = n.name"  # the node's own name
_HIT = f"{_SELECT} FROM name m JOIN node n ON n.taxonomy = m.taxonomy AND n.id = m.node {_OWN}"

FUZZY_CANDIDATES = 600  # names re-ranked per query
FUZZY_WORDS = 1000  # vocabulary words weighed per query word
FUZZY_QUERY_WORDS = 8  # words of a query that are corrected (the others must match as they are): a 200-character text must not cost 100 corrections
FUZZY_WORD_CUTOFF = 0.7  # lowest similarity of a corrected word
FUZZY_CUTOFF = 0.7  # lowest similarity of a hit
FUZZY_SHORT = 6  # words up to this length also try every single-character edit
SUBSTRING_WORDS = 2000  # vocabulary words a substring search may expand a word to
_LETTERS = "abcdefghijklmnopqrstuvwxyz0123456789"
_ERROR, _NOTADB = 1, 26  # SQLite's primary result codes


def _narrowing(text: str) -> list[str]:
    """The words of ``text`` that the trigram index can narrow the names by: three characters or more, not only digits (it has no such words)."""
    return [w for w in re.findall(r"[^\W_]+", text) if len(w) >= 3 and w.strip("0123456789")]


def _coalesce(intervals: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Sort and merge overlapping or adjacent ``(lo, hi)`` integer intervals."""
    ordered = sorted(intervals)
    if not ordered:
        return []
    merged = [ordered[0]]
    for lo, hi in ordered[1:]:
        p_lo, p_hi = merged[-1]
        if lo <= p_hi + 1:
            merged[-1] = (p_lo, max(p_hi, hi))
        else:
            merged.append((lo, hi))
    return merged


def _span_clause(spans: Sequence[tuple[int, int]]) -> str:
    """Balanced ``n.lft BETWEEN ? AND ?`` OR-tree for small span sets."""
    if len(spans) == 1:
        return "n.lft BETWEEN ? AND ?"
    mid = len(spans) // 2
    return f"({_span_clause(spans[:mid])} OR {_span_clause(spans[mid:])})"


def _in_spans(lft: int, spans: Sequence[tuple[int, int]]) -> bool:
    """Whether ``lft`` lies in any of the sorted disjoint ``(lo, hi)`` ``spans`` ($O(\\log S)$)."""
    i = bisect_right(spans, (lft, sys.maxsize)) - 1
    return i >= 0 and lft <= spans[i][1]


def _bloom_in(taxonomy: int, spans: Sequence[tuple[int, int]]) -> tuple[str, list[Any]]:
    """``m.node IN (...)`` clause over ``node_by_lft`` (single ``BETWEEN`` or ``json_each`` range join so multi-span scopes never scan the whole index)."""
    if len(spans) == 1:
        return "m.node IN (SELECT n.id FROM node n INDEXED BY node_by_lft WHERE n.taxonomy = ? AND n.lft BETWEEN ? AND ?)", [taxonomy, *spans[0]]
    return (
        "m.node IN (SELECT n.id FROM json_each(?) s CROSS JOIN node n INDEXED BY node_by_lft "
        "WHERE n.taxonomy = ? AND n.lft BETWEEN CAST(s.value->>0 AS INT) AND CAST(s.value->>1 AS INT))",
        [json.dumps(spans), taxonomy],
    )


class LayoutError(ValueError):
    """A file that is not an omnitax file of this version: ``path``, the ``layout`` found (``None``: not an omnitax file at all)
    and the layout ``expected``."""

    def __init__(self, path: str | os.PathLike[str], layout: int | None, expected: int = LAYOUT) -> None:
        layout = layout or None  # 0 is no layout: SQLite's default for any file that is not ours
        super().__init__(f"{path} is not an omnitax file of this version (layout {layout}, expected {expected})")
        self.path, self.layout, self.expected = Path(path), layout, expected


class TaxonomyGone(KeyError):
    """The file has no taxonomy of the store's label (any more)."""

    __str__ = Exception.__str__  # (a KeyError shows its message in quotes)


class FileChanged(RuntimeError):
    """The path was replaced by another file between a store's look at it and its connection (the call is made again on the new file)."""


class StaleFile(RuntimeError):
    """A file that omnitax does not read or write because SQLite would do something to it that nobody asked for (see :func:`check_file`)."""


#: What to do with a file in WAL mode or with a hot journal: one command, which needs no ``sqlite3`` program (it checkpoints a ``-wal`` and removes the side files).
CONVERT = """python -c "import sqlite3,sys; sqlite3.connect(sys.argv[1]).execute('PRAGMA journal_mode=DELETE')" """


def check_file(path: Path) -> None:
    """Refuse (``StaleFile``, with what to do) a ``path`` that SQLite would not leave as it is: a file in WAL mode (its header says so: the format version bytes at
    offset 18 and 19 are 2; 0.1.1 and older made them), a ``-journal`` beside it (a write that was interrupted) or a non-empty ``-wal`` beside it: opened read-write,
    SQLite rolls a journal back or replays a ``-wal`` into the file, and a ``-wal`` that belongs to another file than the one now at the path would put its pages
    into this one.  An empty ``-wal`` and a ``-shm`` are ignored by SQLite (they are what a reader leaves).  Only a look at the names and the header: nothing is
    opened with SQLite, so nothing is created beside the file."""
    wal, journal = path.with_name(path.name + "-wal"), path.with_name(path.name + "-journal")
    try:
        with open(path, "rb") as file:
            header = file.read(20)
    except FileNotFoundError:
        header = None
    left = journal if journal.exists() else wal if wal.exists() and wal.stat().st_size else None
    if header is None:
        if left:
            raise StaleFile(f"there is no file {path}, but {left} is beside it (left by omnitax 0.1.1 or older, or by another program): delete {wal}, {path.name + '-shm'} and {journal} and try again")
    elif header[18:20] == b"\x02\x02":
        raise StaleFile(f"{path} is in WAL mode: it was built by omnitax 0.1.1 or older, which this version does not read or write into. Convert it once (this checkpoints its -wal file and leaves one file): {CONVERT.strip()} {path}")
    elif left == journal:
        raise StaleFile(f"{left} is beside {path}: a write into it was interrupted (omnitax 0.1.1 or older, or another program). Roll it back once: {CONVERT.strip()} {path}")
    elif left:
        raise StaleFile(f"{left} is beside {path}, which is not in WAL mode: it was left by omnitax 0.1.1 or older, or by another program, and SQLite would replay it into this file. If {path} is complete as it is, delete {left} and {path.name + '-shm'}")


def _identity(path: Path) -> tuple[int, int, int]:
    """Which file ``path`` is now (device, inode, modification time: a file is never written after it is published, so the time tells a file from another that got the number of a deleted one)."""
    try:
        info = path.stat()
    except OSError as error:
        raise FileNotFoundError(f"taxonomy file {path} not found") from error
    if not stat.S_ISREG(info.st_mode):
        raise IsADirectoryError(f"{path} is not a file: a taxonomy file made by `omnitax build` is expected")
    return info.st_dev, info.st_ino, info.st_mtime_ns


def _open(path: Path) -> sqlite3.Connection:
    """A read-only connection to ``path``: a file is never written, only replaced, so nothing locks it and it needs no write access to the file or its directory."""
    check_file(path)
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False, isolation_level=None)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        db.execute("SELECT 1 FROM taxonomy LIMIT 1")
    except sqlite3.Error as error:
        code = getattr(error, "sqlite_errorcode", 0) & 0xFF
        if code == _NOTADB or (code == _ERROR and "no such table" in str(error)):
            version = None  # not an omnitax file
        else:
            db.close()
            failure = type(error)(f"{path}: {error}")  # what it is, with the file
            failure.sqlite_errorcode = getattr(error, "sqlite_errorcode", 0)  # type: ignore[attr-defined]
            raise failure from error
    if version != LAYOUT:
        db.close()
        raise LayoutError(path, version)
    db.execute("PRAGMA cache_size = -16384")  # up to 16 MB on demand (vs SQLite's 2 MB default)
    return db


_COLUMNS = ("id", "kind", "version", "provenance", "built", "fuzzy", "nodes", "names", "aliases", "links", "ranks", "name_from", "name_to")


def _entries(db: sqlite3.Connection, kind: str | None = None, version: str | None = None) -> list[dict[str, Any]]:
    """The entries of :func:`list_taxonomies` of a connection (``kind`` and ``version``: just that taxonomy)."""
    where, params = ("WHERE kind = ? AND version = ?", (kind, version)) if kind is not None else ("", ())
    mine = f"taxonomy IN (SELECT id FROM taxonomy {where})"
    sources: dict[int, dict] = {}
    for tid, label, source_kind, links, provenance in db.execute(f"SELECT taxonomy, label, kind, links, provenance FROM link_source WHERE {mine} ORDER BY id", params):
        sources.setdefault(tid, {})[label] = {"kind": source_kind, "links": links, "provenance": json.loads(provenance)}
    classes: dict[int, dict] = {}
    for tid, name, count in db.execute(f"SELECT taxonomy, name, count FROM name_class WHERE {mine} ORDER BY count DESC, id", params):
        classes.setdefault(tid, {})[name] = count
    return [
        {**dict(zip(_COLUMNS, r, strict=True)), "label": f"{r[1]}:{r[2]}" if r[2] else r[1], "provenance": json.loads(r[3]), "fuzzy": bool(r[5]), "ranks": json.loads(r[10]), "link_sources": sources.get(r[0], {}), "name_classes": classes.get(r[0], {})}
        for r in db.execute(f"SELECT {', '.join(_COLUMNS)} FROM taxonomy {where} ORDER BY kind, id", params).fetchall()
    ]


def list_taxonomies(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """The taxonomies of a file: id, label, kind, version, provenance (the omnitax that built it and the files its tree
    came from), built, fuzzy, nodes, names, aliases, links, ranks (``{rank: nodes}``), name_classes (``{class: names}``)
    and link_sources (``{label: {"kind", "links", "provenance"}}``, in the order they were built)."""
    path = Path(path)
    _identity(path)  # a missing file or a directory is said so
    db = _open(path)
    try:
        return _entries(db)
    finally:
        db.close()


def _version_key(version: str) -> tuple:
    return tuple(int(part) if part.isascii() and part.isdigit() else -1 for part in re.split(r"[._-]", version))


def pick(entries: Sequence[Mapping], label: str | None, where: str = "here") -> Mapping:
    """The entry (``kind``, ``version``) that ``label`` names: ``kind:version``, a bare ``kind``
    for its newest version (the highest number, else the last added), or no label when there is
    just one taxonomy."""
    kind, _, version = (label or "").partition(":")
    found = [e for e in entries if kind in ("", e["kind"]) and version in ("", e["version"])]
    if not found:
        have = ", ".join(e["label"] for e in entries) or "none"
        raise KeyError(f"no taxonomy {label!r} {where} (there is: {have})")
    if len(found) > 1 and not kind:
        raise KeyError(f"several taxonomies {where}, name one: " + ", ".join(e["label"] for e in found))
    return max(found, key=lambda e: (_version_key(e["version"]), e["id"]))  # ties: the one added last


def _fts_terms(text: str) -> str | None:
    """FTS5 ``MATCH`` expression for the words of ``text`` (the last word as a prefix when unfinished and long enough)."""
    tokens = re.findall(r"[^\W_]+", text)
    if not tokens:
        return None
    terms = [f'"{token}"' for token in tokens]
    if text[-1].isalnum():  # the last word is unfinished: its start is a term, unless it is short and others narrow the names (a short start matches thousands of terms)
        if len(tokens) == 1 or len(tokens[-1]) >= 3:
            terms[-1] += "*"
        else:
            terms.pop()
    return " AND ".join(terms)


def _similar_ratio(sm: difflib.SequenceMatcher, n: int, candidate: str, cutoff: float) -> float:
    """``sm.ratio()`` against ``candidate`` when it can reach ``cutoff``, else ``0.0`` (lossless length and multiset upper bounds)."""
    if 2 * min(n, len(candidate)) < cutoff * (n + len(candidate)):
        return 0.0
    sm.set_seq2(candidate)
    if sm.quick_ratio() < cutoff:
        return 0.0
    return sm.ratio()


def _word_hits(tid: int) -> str:
    """:data:`_HIT` starting from the word index, which yields the names in order of rank: ``CROSS JOIN`` keeps SQLite from
    starting at the names instead and matching the index once for each."""
    return _HIT.replace("name m", f"ft{tid} f CROSS JOIN name m ON m.id = f.rowid", 1).replace("JOIN node", "CROSS JOIN node")


_views: weakref.WeakSet[_View] = weakref.WeakSet()


def _close_all(connections: list[sqlite3.Connection]) -> None:
    while connections:
        connections.pop().close()


def disconnect(path: str | os.PathLike[str]) -> None:
    """Close the idle connections that stores keep to ``path`` (calls and streams that are running keep theirs until they end)."""
    for view in list(_views):
        if view.path == Path(path):
            view.close()


class _View:
    """One taxonomy of one file as it was when the view was made: the ids that the file gave it, and the connections and caches that go with
    them.  Everything that reads is a method of it; :class:`SqliteStore` makes a new one when the file or the taxonomy in it changes (and
    :meth:`retire` s the old: its calls and streams that are running finish on the file they started on)."""

    def __init__(self, path: Path, kind: str, version: str) -> None:
        self.path, self.kind, self.version, self.identity, self.retired = path, kind, version, _identity(path), False
        self._idle: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        _views.add(self)
        weakref.finalize(self, _close_all, self._idle)  # a store that is dropped without close() closes its connections too, so that none is found unclosed
        with self.conn() as db:
            found = _entries(db, kind, version)
            if not found:
                raise TaxonomyGone(f"no taxonomy {f'{kind}:{version}' if version else kind!r} in {path}")
            entry = found[0]
            self.id: int = entry["id"]
            self.provenance, self.fuzzy, self.ranks, self.name_classes = (entry[k] for k in ("provenance", "fuzzy", "ranks", "name_classes"))
            self.link_sources = {label: LinkSource(g["kind"], g["links"], g["provenance"]) for label, g in entry["link_sources"].items()}
            self._source_label = {i: label for i, label in db.execute("SELECT id, label FROM link_source WHERE taxonomy = ?", (self.id,))}
            self._source_ids = {label: i for i, label in self._source_label.items()}
            self._class_id = {name: i for i, name in db.execute("SELECT id, name FROM name_class WHERE taxonomy = ?", (self.id,))}
            self._class_name = {i: name for name, i in self._class_id.items()}
        self._name_ids = (entry["name_from"], entry["name_to"])  # the names of this taxonomy are these ids, in order of rank
        self._recs: dict[str, Rec] = {}
        self._words: dict[str, list[str]] = {}

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        """A connection to the file of this view for as long as the ``with`` lasts.  ``FileChanged`` if the path is another file by now (a connection that is
        open already is of the file of the view)."""
        with self._lock:
            db = self._idle.pop() if self._idle else None
        if db is None:
            db = _open(self.path)
            if _identity(self.path) != self.identity:
                db.close()
                raise FileChanged(f"{self.path} was replaced")
        try:
            yield db
        finally:
            with self._lock:
                keep = not self.retired and len(self._idle) < IDLE_CONNECTIONS
                if keep:
                    self._idle.append(db)
            if not keep:
                db.close()

    def close(self) -> None:
        with self._lock:
            _close_all(self._idle)

    def retire(self) -> None:
        self.retired = True
        self.close()

    def stream(self, sql: str, params: Sequence[Any] = ()) -> Iterator[tuple]:
        """The rows of ``sql``, on a connection that the stream keeps until it ends or is closed (whichever thread asks for the next row)."""
        with self.conn() as db:
            cursor = db.execute(sql, params)
            try:
                yield from cursor
            finally:
                cursor.close()

    @cached_property
    def _attrs(self) -> dict[int, Any]:
        """The attribute sets, each read when a record first needs it (NCBI has 24 000: reading them all costs
        60 ms, which the first search of a server would pay)."""

        class Sets(dict):
            def __missing__(sets, key: int) -> Any:
                with self.conn() as db:
                    row = db.execute("SELECT json FROM attrs WHERE taxonomy = ? AND id = ?", (self.id, key)).fetchone()
                sets[key] = value = MappingProxyType(json.loads(row[0]))
                return value

        return Sets()

    @cached_property
    def meta(self) -> Mapping[str, object]:
        with self.conn() as db:
            return json.loads(db.execute("SELECT meta FROM taxonomy WHERE id = ?", (self.id,)).fetchone()[0])

    def _rec(self, row: Sequence[Any]) -> Rec:
        return Rec(row[0], row[1], row[2], row[3] or "", self._attrs[row[4]] if row[4] else EMPTY)

    def _in(self, db: sqlite3.Connection, sql: str, keys: Iterable[Any]) -> Iterator[tuple]:
        """The rows of ``sql`` (``... WHERE taxonomy = ? AND col IN ({marks})``) for ``keys``, a chunk at a time."""
        for chunk in batched(keys, CHUNK):
            yield from db.execute(sql.format(marks=",".join("?" * len(chunk))), [self.id, *chunk])

    _NODE = "SELECT n.id, n.parent, n.rank, o.name, n.attrs FROM node n LEFT JOIN name o ON o.id = n.name"

    def _fetch(self, db: sqlite3.Connection, ids: Iterable[str]) -> dict[str, Rec]:
        """The records of ``ids`` (current ids): those fetched before come from the cache, which keeps the upper levels that every lineage passes through."""
        wanted = set(ids)
        cache = self._recs  # (another thread may replace it by an empty one: this one stays valid)
        found = {i: rec for i in wanted if (rec := cache.get(i)) is not None}
        if wanted - found.keys():
            fetched = {row[0]: self._rec(row) for row in self._in(db, f"{self._NODE} WHERE n.taxonomy = ? AND n.id IN ({{marks}})", wanted - found.keys())}
            if len(cache) > CACHED_NODES:
                self._recs = cache = {}
            cache.update(fetched)
            found |= fetched
        return found

    def nodes(self, db: sqlite3.Connection, ids: Sequence[str]) -> dict[str, Rec]:
        found: dict[str, Rec] = {}
        pending = {i: i for i in ids}  # asked -> id to look for (aliases are followed)
        for _ in range(MAX_ALIAS_HOPS + 1):
            recs = self._fetch(db, set(pending.values()))
            found.update((asked, recs[current]) for asked, current in pending.items() if current in recs)
            pending = {asked: current for asked, current in pending.items() if current not in recs}
            moved = dict(self._in(db, "SELECT old, new FROM alias WHERE taxonomy = ? AND new IS NOT NULL AND old IN ({marks})", set(pending.values())))
            pending = {asked: moved[current] for asked, current in pending.items() if current in moved}
            if not pending:
                break
        return found

    def aliases(self, db: sqlite3.Connection, ids: Sequence[str]) -> dict[str, str | None]:
        return dict(self._in(db, "SELECT old, new FROM alias WHERE taxonomy = ? AND old IN ({marks})", set(ids)))

    def ancestors(self, db: sqlite3.Connection, ids: Sequence[str], attrs: bool = True) -> dict[str, list[Rec]]:
        start = self.nodes(db, ids)
        known = {rec.id: rec for rec in start.values()}
        frontier = {r.parent for r in known.values() if r.parent} - known.keys()
        while frontier:  # one query per level of the tree, for all ids at once
            recs = self._fetch(db, frontier)
            known.update(recs)
            frontier = {r.parent for r in recs.values() if r.parent} - known.keys()
        if not attrs:  # as a remote store answers: the caller said it will not read them
            known = {i: rec._replace(attrs=EMPTY) for i, rec in known.items()}
        out = {}
        for asked, rec in start.items():
            chain = [known[rec.id]]
            while chain[-1].parent in known:  # (a tree has no cycles: this ends; the limit guards against a file that is not one)
                chain.append(known[chain[-1].parent])
                if len(chain) > MAX_DEPTH:
                    raise ValueError(f"{asked}: the lineage never ends (a cycle?)")
            out[asked] = chain[::-1]
        return out

    def roots(self, db: sqlite3.Connection) -> list[Rec]:
        return [self._rec(row) for row in db.execute(f"{self._NODE} WHERE n.taxonomy = ? AND n.parent IS NULL ORDER BY n.lft", (self.id,))]

    def children(self, db: sqlite3.Connection, ids: Sequence[str]) -> dict[str, list[Rec]]:
        start = self.nodes(db, ids)
        kids: dict[str, list[Rec]] = {}
        sql = "SELECT n.parent, n.id, n.parent, n.rank, o.name, n.attrs FROM node n INDEXED BY node_by_parent LEFT JOIN name o ON o.id = n.name WHERE n.taxonomy = ? AND n.parent IN ({marks})"
        for row in self._in(db, sql, sorted({rec.id for rec in start.values()})):
            kids.setdefault(row[0], []).append(self._rec(row[1:]))
        return {asked: kids[rec.id] for asked, rec in start.items() if rec.id in kids}

    def names(self, db: sqlite3.Connection, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        start = self.nodes(db, ids)
        names: dict[str, list[tuple[str, str]]] = {}
        for node, name, cls in self._in(db, "SELECT node, name, class FROM name WHERE taxonomy = ? AND node IN ({marks}) ORDER BY id", sorted({rec.id for rec in start.values()})):
            names.setdefault(node, []).append((name, self._class_name[cls]))
        return {asked: names.get(rec.id, []) for asked, rec in start.items()}

    _LINK_ATTRS = "(SELECT json FROM attrs a WHERE a.taxonomy = link.taxonomy AND a.id = link.attrs)"

    def links(self, db: sqlite3.Connection, kind: str, bases: Sequence[str], attrs: bool = True) -> dict[str, list[Link]]:
        ids = [self._source_ids[label] for label, s in self.link_sources.items() if s.kind == kind]
        found: dict[str, list[Link]] = {}
        sql = f"SELECT base, key, source, node, name, {self._LINK_ATTRS if attrs else 'NULL'} FROM link INDEXED BY link_by_base WHERE taxonomy = ? AND base IN ({{marks}}) AND source IN ({','.join(map(str, ids))}) ORDER BY key, source"
        for base, key, source, node, name, document in self._in(db, sql, bases) if ids else ():
            found.setdefault(base, []).append(Link(key, node, name, self._source_label[source], kind, json.loads(document) if document else None))
        return found

    def by_name(self, db: sqlite3.Connection, texts: Sequence[str], within: str | Sequence[str] | None = None) -> dict[str, list[Hit]]:
        spans = self._within_spans(db, within)
        by_lc: dict[str, list[str]] = {}
        for text in texts:
            if lc := normalize(text):
                by_lc.setdefault(lc, []).append(text)
        if not by_lc or spans == []:
            return {}
        sql = _HIT.replace("m.class", "m.class, m.lc", 1).replace("name m", "name m INDEXED BY name_by_lc", 1) + " WHERE m.taxonomy = ? AND m.lc IN ({marks}) ORDER BY m.id"
        found: dict[str, dict[str, Hit]] = {}
        for row in self._in(db, sql, by_lc):
            if spans is not None and (row[-1] is None or not _in_spans(row[-1], spans)):
                continue
            found.setdefault(row[7], {}).setdefault(row[0], Hit(self._rec(row), row[5], self._class_name[row[6]]))
        return {text: list(found[lc].values()) for lc, asked in by_lc.items() if lc in found for text in asked}

    # -- streams: each keeps a connection of its own until it ends ------------

    def of_rank(self, rank: str) -> Iterator[Rec]:
        for row in self.stream(f"{self._NODE} WHERE n.taxonomy = ? AND n.rank = ?", (self.id, rank)):
            yield self._rec(row)

    def _span(self, db: sqlite3.Connection, id: str) -> tuple[int, int] | None:
        """``(lft, rgt)`` of a node (a current id): its subtree is the nodes with ``lft`` between them."""
        return db.execute("SELECT lft, rgt FROM node WHERE taxonomy = ? AND id = ?", (self.id, id)).fetchone()

    def _spans(self, db: sqlite3.Connection, ids: Iterable[str]) -> dict[str, tuple[int, int]]:
        """``{id: (lft, rgt)}`` for current base node ids in batches."""
        return {row[0]: (row[1], row[2]) for row in self._in(db, "SELECT id, lft, rgt FROM node WHERE taxonomy = ? AND id IN ({marks})", set(ids)) if row[1] is not None}

    def subtree(self, id: str) -> Iterator[tuple[Rec, bool]]:
        with self.conn() as db:
            if not (start := self.nodes(db, [id])) or not (span := self._span(db, start[id].id)):
                return
        sql = "SELECT n.id, n.parent, n.rank, o.name, n.attrs, n.rgt = n.lft FROM node n INDEXED BY node_by_lft LEFT JOIN name o ON o.id = n.name WHERE n.taxonomy = ? AND n.lft BETWEEN ? AND ? ORDER BY n.lft"
        for row in self.stream(sql, (self.id, *span)):
            yield self._rec(row), bool(row[5])

    def links_under(self, id: str) -> Iterator[tuple[str, str, str]]:
        with self.conn() as db:
            if not (start := self.nodes(db, [id])) or not (span := self._span(db, start[id].id)):
                return
        sql = (
            "SELECT g.key, g.node, g.source FROM node n INDEXED BY node_by_lft CROSS JOIN link g INDEXED BY link_by_node ON g.taxonomy = n.taxonomy AND g.node = n.id "
            "WHERE n.taxonomy = ? AND n.lft BETWEEN ? AND ?"
        )
        for accession, node, source in self.stream(sql, (self.id, *span)):
            yield accession, node, self._source_label[source]

    def rows(self) -> Rows:
        def query(sql: str) -> Iterator[Any]:
            return self.stream(sql, (self.id,))

        return Rows(
            (self._rec(r) for r in query("SELECT n.id, n.parent, n.rank, o.name, n.attrs FROM node n LEFT JOIN name o ON o.id = n.name WHERE n.taxonomy = ? ORDER BY n.id")),
            ((node, name, self._class_name[cls]) for node, name, cls in query(f"SELECT node, name, class FROM name WHERE taxonomy = ? AND class != {self._class_id.get('name', -1)} ORDER BY id")),
            query("SELECT old, new FROM alias WHERE taxonomy = ?"),
            (Link(k, n, o, self._source_label[s], self.link_sources[self._source_label[s]].kind, json.loads(d) if d else None) for k, n, o, s, d in query(f"SELECT key, node, name, source, {self._LINK_ATTRS} FROM link WHERE taxonomy = ? ORDER BY seq")),
            self.meta,
        )

    # -- search -------------------------------------------------------------

    def _within_spans(self, db: sqlite3.Connection, within: str | Sequence[str] | None) -> list[tuple[int, int]] | None:
        """Sorted disjoint ``(lft, rgt)`` spans of ``within`` (aliases followed; ``None`` for no filter; ``[]`` when unnumbered)."""
        ids = [within] if isinstance(within, str) else list(within or ())
        if not ids:
            return None
        keys = list(dict.fromkeys(ids))
        current = self.nodes(db, keys)
        if bad := [k for k in keys if k not in current]:
            raise ValueError(f"no node {bad[0]!r} to search within")
        return _coalesce(self._spans(db, {rec.id for rec in current.values()}).values())

    def _checked(self, db: sqlite3.Connection, rank: str | None, classes: Sequence[str] | None, within: str | Sequence[str] | None) -> list[tuple[int, int]] | None:
        """The disjoint ``(lft, rgt)`` spans of ``within`` (``None`` for no ``within``), after checking that the rank, the classes and ``within`` exist."""
        for what, given, known in (("rank", [rank] if rank is not None else [], self.ranks), ("name class", classes or [], self.name_classes)):
            if bad := [g for g in given if g not in known]:
                raise ValueError(f"no {what} {', '.join(map(repr, bad))} (there are: {', '.join(known)})")
        return self._within_spans(db, within)

    def search(self, db: sqlite3.Connection, text: str, rank: str | None, match: str, limit: int, classes: Sequence[str] | None, within: str | Sequence[str] | None = None) -> list[Hit]:
        spans = self._checked(db, rank, classes, within)
        return [hit for _, _, hit in self._search_tiered(db, text, rank, match, limit, classes, spans)]

    def _search_scope(self, rank: str | None, classes: Sequence[str] | None, spans: Sequence[tuple[int, int]] | None) -> tuple[tuple[str, list], tuple[str, list]]:
        by_rank = ("AND m.rank = ?", [rank]) if rank else ("", [])
        if spans:
            by_rank = (f"{by_rank[0]} AND {_span_clause(spans)}", [*by_rank[1], *(x for pair in spans for x in pair)])
        by_class = (f"AND m.class IN ({','.join('?' * len(classes))})", [self._class_id.get(c, -1) for c in classes]) if classes else ("AND m.class != ?", [self._class_id.get("authority", -1)])
        scope = (f"{by_rank[0]} {by_class[0]}", [*by_rank[1], *by_class[1]])
        return scope, scope if classes else by_rank

    def _take_hits(
        self,
        db: sqlite3.Connection,
        found: dict[str, tuple[int, float, Hit]],
        limit: int,
        tier: int | None,
        sql: str | None,
        params: Sequence[Any],
        skip: Callable[[str, str], bool] | None,
        py_spans: Sequence[tuple[int, int]] | None,
    ) -> None:
        if not sql or len(found) >= limit:
            return
        for row in db.execute(sql, params):
            if py_spans is not None and (row[-1] is None or not _in_spans(row[-1], py_spans)):
                continue
            cls = self._class_name[row[6]]
            if skip is not None and skip(row[0], cls):
                continue
            if row[0] not in found:
                found[row[0]] = (row[8] if tier is None else tier, 0.0, Hit(self._rec(row), row[5], cls))
                if len(found) >= limit:
                    return

    def _search_tiered(
        self,
        db: sqlite3.Connection,
        text: str,
        rank: str | None,
        match: str,
        limit: int,
        classes: Sequence[str] | None,
        spans: Sequence[tuple[int, int]] | None,
        skip: Callable[[str, str], bool] | None = None,
    ) -> list[tuple[int, float, Hit]]:
        """Search returning ``(tier, fuzzy_score, Hit)``; supports multiple disjoint ``spans`` (from Delta-Interval Algebra) and a ``skip(node_id, name_class)`` predicate."""
        query = query_text(text)
        if not query or spans == []:
            return []
        found: dict[str, tuple[int, float, Hit]] = {}
        sql_spans = spans if spans is None or len(spans) <= MAX_SQL_SPANS else None
        py_spans = spans if spans is not None and sql_spans is None else None
        scope, exact = self._search_scope(rank, classes, sql_spans)

        def take(tier: int | None, sql: str | None, *params: Any, spans_filter: Sequence[tuple[int, int]] | None = py_spans) -> None:
            self._take_hits(db, found, limit, tier, sql, params, skip, spans_filter)

        if match != "fuzzy" and (small := self._small(query, rank, classes, spans)):
            take(None, *self._among(query, small, rank, classes, sql_spans, match), spans_filter=None if small[5] else py_spans)
            return list(found.values())
        take(0, f"{_HIT.replace('name m', 'name m INDEXED BY name_by_lc', 1)} WHERE m.taxonomy = ? AND m.lc = ? {exact[0]} ORDER BY m.id", self.id, query, *exact[1])
        if match != "exact" and len(found) < limit:
            self._prefix_tiers(db, query, found, limit, rank, classes, scope, spans, py_spans, skip)
            if len(found) < limit and (initial := abbreviated(query)):
                take(4, *self._through_words(initial[1], "substr(m.lc, 1, 1) = ? AND instr(m.lc, ?) = instr(m.lc, ' ') AND instr(m.lc, ' ') > 0", [initial[0], " " + initial[1]], rank, classes, spans))
        if match == "substring" and len(found) < limit:
            take(5, *self._substring(db, query, rank, classes, spans))
        if match == "fuzzy" and len(found) < limit:
            for score, hit in self._fuzzy_scored(db, query, rank, classes, spans, limit, skip, py_spans):
                found.setdefault(hit.rec.id, (6, score, hit))
        return list(found.values())[:limit]

    def _small(self, query: str, rank: str | None, classes: Sequence[str] | None, spans: Sequence[tuple[int, int]] | None) -> tuple[str, list, str, str, list, bool] | None:
        """``(cte, cte_params, from, condition, params, spans_driven)`` that read all the names of a subtree, of a rank, or of classes, when they are few: a
        tiny scope is always read in one pass; a medium one (up to ``SMALL``, such as Archaea) only when the query has no 3-letter word for the word index."""
        asked = list(classes or ())
        can_fts = "authority" not in asked and max(map(len, re.findall(r"[^\W_]+", query)), default=0) >= 3
        cap = min(SMALL, TINY) if can_fts else SMALL
        if spans and sum(hi - lo + 1 for lo, hi in spans) < cap:
            if len(spans) == 1:
                return "", [], "node n INDEXED BY node_by_lft CROSS JOIN name m INDEXED BY name_by_node ON m.taxonomy = n.taxonomy AND m.node = n.id", "n.lft BETWEEN ? AND ?", list(spans[0]), True
            cte = "WITH spans(lo, hi) AS (SELECT CAST(value->>0 AS INT), CAST(value->>1 AS INT) FROM json_each(?)) "
            source = "spans s CROSS JOIN node n INDEXED BY node_by_lft ON n.lft BETWEEN s.lo AND s.hi CROSS JOIN name m INDEXED BY name_by_node ON m.taxonomy = n.taxonomy AND m.node = n.id"
            return cte, [json.dumps(spans)], source, "1", [], True
        names = "name m INDEXED BY {} CROSS JOIN node n ON n.taxonomy = m.taxonomy AND n.id = m.node"
        if rank and self.ranks.get(rank, 0) <= cap:
            return "", [], names.format("name_by_rank"), "m.rank = ?", [rank], False
        if classes and sum(self.name_classes.get(c, 0) for c in classes) <= cap:
            return "", [], names.format("name_by_class"), f"m.class IN ({','.join('?' * len(classes))})", [self._class_id.get(c, -1) for c in classes], False
        return None

    def _among(self, query: str, small: tuple[str, list, str, str, list, bool], rank: str | None, classes: Sequence[str] | None, spans: Sequence[tuple[int, int]] | None, match: str) -> tuple:
        """All kinds of match in one query over the names ``small`` reads: each name gets the number of the first kind
        it matches (equal, starts with, has a word that starts with, is an abbreviation, contains) and they are sorted by it."""
        cte, cte_params, source, driver, driver_params, spans_driven = small
        _, where = self._search_scope(rank, classes, None if spans_driven else spans)
        authority = self._class_id.get("authority", -1)
        start_filter, start_param = ("", []) if classes else (" AND m.class != ?", [authority])
        no_authority = " AND m.class != ?"  # (the word and trigram indexes have no authorities: never found by a word inside, abbreviation or substring)
        kinds = [
            (0, "m.lc = ?", [query]),
            (1, f"m.lc >= ? AND m.lc <= ?{start_filter}", [query + " ", query + " " + END, *start_param]),
            (2, f"m.lc >= ? AND m.lc <= ?{start_filter}", [query, query + END, *start_param]),
            (3, f"instr(m.lc, ?) > 0{no_authority}", [" " + query, authority]),
        ]
        if match == "exact":
            kinds = kinds[:1]
        elif initial := abbreviated(query):
            kinds.append((4, f"substr(m.lc, 1, 1) = ? AND instr(m.lc, ?) = instr(m.lc, ' ') AND instr(m.lc, ' ') > 0{no_authority}", [initial[0], " " + initial[1], authority]))
        if match == "substring" and self.fuzzy and _narrowing(query):
            kinds.append((5, f"instr(m.lc, ?) > 0{no_authority}", [query, authority]))
        case = " ".join(f"WHEN {cond} THEN {tier}" for tier, cond, _ in kinds)
        case_params = [p for _, _, ps in kinds for p in ps]
        inner = f"SELECT n.id, n.parent, n.rank, n.name AS own, n.attrs, m.name AS mname, m.class AS mclass, m.id AS nid, CASE {case} END AS kind, n.lft"
        sql = (
            f"{cte}SELECT u.id, u.parent, u.rank, o.name, u.attrs, u.mname, u.mclass, u.nid, u.kind, u.lft "
            f"FROM ({inner} FROM {source} WHERE n.taxonomy = ? AND m.taxonomy = ? AND {driver} {where[0]}) u "
            "LEFT JOIN name o ON o.id = u.own WHERE u.kind IS NOT NULL ORDER BY u.kind, u.nid"
        )
        return sql, *cte_params, *case_params, self.id, self.id, *driver_params, *where[1]

    def _fts_sql(
        self,
        expression: str,
        condition: str,
        cond_params: Sequence[Any],
        rank: str | None,
        classes: Sequence[str] | None,
        spans: Sequence[tuple[int, int]] | None,
    ) -> tuple[str, list[Any]]:
        """SQL and parameters for an ``ft`` scan in rank order; medium ``spans`` filter ``m.node`` via a Bloom-filtered ``node_by_lft`` subquery before joining ``node``."""
        t = self.id
        extra = f"AND {condition}" if condition else ""
        if spans and sum(hi - lo + 1 for lo, hi in spans) <= BLOOM_NODES:
            name_scope, _ = self._search_scope(rank, classes, None)
            in_clause, in_params = _bloom_in(t, spans)
            sql = (
                "SELECT n.id, n.parent, n.rank, o.name, n.attrs, h.name, h.class, h.lc, n.lft FROM ("
                f"SELECT m.id, m.node, m.name, m.class, m.lc FROM ft{t} f CROSS JOIN name m ON m.id = f.rowid "
                f"WHERE ft{t} MATCH ? AND m.taxonomy = ? {extra} {name_scope[0]} AND {in_clause} "
                f"ORDER BY f.rowid) h CROSS JOIN node n ON n.taxonomy = ? AND n.id = h.node {_OWN}"
            )
            return sql, [expression, t, *cond_params, *name_scope[1], *in_params, t]
        sql_spans = spans if spans is None or len(spans) <= MAX_SQL_SPANS else None
        scope, _ = self._search_scope(rank, classes, sql_spans)
        sql = f"{_word_hits(t).replace('m.class', 'm.class, m.lc', 1)} WHERE ft{t} MATCH ? AND m.taxonomy = ? {extra} {scope[0]} ORDER BY f.rowid"
        return sql, [expression, t, *cond_params, *scope[1]]

    def _through_words(
        self,
        text: str,
        condition: str,
        params: list,
        rank: str | None,
        classes: Sequence[str] | None,
        spans: Sequence[tuple[int, int]] | None,
    ) -> tuple:
        """``(sql, params)``: the names that have all the words of ``text`` and meet ``condition``, in the order of rank, through the word index."""
        terms = _fts_terms(text)
        if not terms:
            return (None,)
        sql, bound = self._fts_sql(terms, condition, params, rank, classes, spans)
        return sql, *bound

    def _prefix_count(self, db: sqlite3.Connection, prefix: str) -> int:
        (count,) = db.execute(
            f"SELECT count(*) FROM (SELECT 1 FROM name m INDEXED BY name_by_lc WHERE m.taxonomy = ? AND m.lc >= ? AND m.lc <= ? LIMIT {CAP_STARTS})",
            (self.id, prefix, prefix + END),
        ).fetchone()
        return count

    def _lc_range(self, prefix: str, scope: tuple[str, list]) -> tuple[str, list[Any]]:
        return f"{_HIT.replace('name m', 'name m INDEXED BY name_by_lc', 1)} WHERE m.taxonomy = ? AND m.lc >= ? AND m.lc <= ? {scope[0]} ORDER BY m.id", [self.id, prefix, prefix + END, *scope[1]]

    def _starts_scan(self, prefix: str, scope: tuple[str, list], rank: str | None, asked: list[str]) -> tuple[str, list[Any]]:
        span = "m.lc >= ? AND m.lc <= ?"
        if asked == ["authority"]:
            return f"{_HIT.replace('name m', 'name m INDEXED BY name_by_class', 1).replace('JOIN node', 'CROSS JOIN node')} WHERE m.taxonomy = ? AND {span} {scope[0]} ORDER BY m.id", [self.id, prefix, prefix + END, *scope[1]]
        order, bounds = ("INDEXED BY name_by_rank", ()) if rank else ("NOT INDEXED", self._name_ids)
        return f"{_HIT.replace('name m', f'name m {order}', 1).replace('JOIN node', 'CROSS JOIN node')} WHERE m.taxonomy = ? AND {span} {scope[0]} {'' if rank else 'AND m.id BETWEEN ? AND ?'} ORDER BY m.id", [self.id, prefix, prefix + END, *scope[1], *bounds]

    def _fts_prefix_pass(
        self,
        db: sqlite3.Connection,
        query: str,
        tiers: tuple[int, ...],
        found: dict[str, tuple[int, float, Hit]],
        limit: int,
        rank: str | None,
        classes: Sequence[str] | None,
        spans: Sequence[tuple[int, int]] | None,
        py_spans: Sequence[tuple[int, int]] | None,
        skip: Callable[[str, str], bool] | None,
    ) -> None:
        """Scan the FTS postings of ``query`` at most once for ``tiers`` (``(1, 2, 3)`` or ``(2, 3)``), stopping early if the leading tier fills ``limit``."""
        terms = _fts_terms(query)
        if not terms or len(found) >= limit:
            return
        sql, params = self._fts_sql(terms, "", (), rank, classes, spans)
        top = tiers[0]
        later: dict[int, dict[str, tuple[int, float, Hit]]] = {t: {} for t in tiers[1:]}
        q_space, w_space = query + " ", " " + query
        cursor = db.execute(sql, params)
        try:
            for row in cursor:
                if py_spans is not None and (row[-1] is None or not _in_spans(row[-1], py_spans)):
                    continue
                cls = self._class_name[row[6]]
                if skip is not None and skip(row[0], cls):
                    continue
                lc = row[7]
                tier = 1 if top == 1 and lc.startswith(q_space) else 2 if lc.startswith(query) else 3 if w_space in lc else 0
                if tier == top:
                    if row[0] not in found:
                        found[row[0]] = (top, 0.0, Hit(self._rec(row), row[5], cls))
                        if len(found) >= limit:
                            return
                elif tier and row[0] not in found and row[0] not in later[tier] and len(later[tier]) < limit:
                    later[tier][row[0]] = (tier, 0.0, Hit(self._rec(row), row[5], cls))
        finally:
            cursor.close()
        for t in tiers[1:]:
            for nid, item in later[t].items():
                if len(found) >= limit:
                    return
                found.setdefault(nid, item)

    def _prefix_tiers(
        self,
        db: sqlite3.Connection,
        query: str,
        found: dict[str, tuple[int, float, Hit]],
        limit: int,
        rank: str | None,
        classes: Sequence[str] | None,
        scope: tuple[str, list],
        spans: Sequence[tuple[int, int]] | None,
        py_spans: Sequence[tuple[int, int]] | None,
        skip: Callable[[str, str], bool] | None,
    ) -> None:
        asked = list(classes or ())
        can_fts = "authority" not in asked and max(map(len, re.findall(r"[^\W_]+", query)), default=0) >= 3
        top_tier = 2 if query.endswith(" ") else 1
        if top_tier == 1 and self._prefix_count(db, query + " ") < CAP_STARTS:
            self._take_hits(db, found, limit, 1, *self._lc_range(query + " ", scope), skip, py_spans)
            top_tier = 2
        if len(found) >= limit:
            return
        if top_tier == 1:
            if can_fts:
                self._fts_prefix_pass(db, query, (1, 2, 3), found, limit, rank, classes, spans, py_spans, skip)
                return
            self._take_hits(db, found, limit, 1, *self._starts_scan(query + " ", scope, rank, asked), skip, py_spans)
        if len(found) >= limit:
            return
        if self._prefix_count(db, query) < CAP_STARTS:
            self._take_hits(db, found, limit, 2, *self._lc_range(query, scope), skip, py_spans)
        elif can_fts:
            self._fts_prefix_pass(db, query, (2, 3), found, limit, rank, classes, spans, py_spans, skip)
            return
        else:
            self._take_hits(db, found, limit, 2, *self._starts_scan(query, scope, rank, asked), skip, py_spans)
        if len(found) < limit:
            sql, *params = self._through_words(query, "instr(m.lc, ?) > 0", [" " + query], rank, classes, spans)
            self._take_hits(db, found, limit, 3, sql, params, skip, py_spans)

    def _substring(
        self,
        db: sqlite3.Connection,
        query: str,
        rank: str | None,
        classes: Sequence[str] | None,
        spans: Sequence[tuple[int, int]] | None,
    ) -> tuple:
        """Names that contain ``query``, through the trigram index of the vocabulary (the words that contain
        its longest word) and the word index (the names with those words), checked on the whole text.
        Without a word of three letters or more, or without the index, there is nothing to narrow
        the names by and nothing is scanned."""
        t = self.id
        words = _narrowing(query)
        if not words or not self.fuzzy:
            return (None,)
        found = [w for (w,) in db.execute(f"SELECT w FROM fw{t} WHERE id IN (SELECT rowid FROM fg{t} WHERE fg{t} MATCH ? LIMIT {SUBSTRING_WORDS})", (_phrases([max(words, key=len)]),))]
        if not found:
            return (None,)
        sql, params = self._fts_sql(_phrases(found), "instr(m.lc, ?) > 0", [query], rank, classes, spans)
        return sql, *params

    def _similar_words(self, db: sqlite3.Connection, word: str) -> list[str]:
        """The vocabulary words closest to ``word`` (itself first when it exists).  Candidates are
        the words sharing many trigrams, and those containing its left or right half whole
        (a single typo spoils at most one half); they are re-ranked by similarity."""
        cache = self._words
        if (cached := cache.get(word)) is not None:
            return cached
        n = len(word)
        exact = db.execute(f"SELECT w FROM fw{self.id} WHERE w = ?", (word,)).fetchone()
        grams = sorted({word[i : i + 3] for i in range(n - 2)})
        halves = {word[: (n + 1) // 2 + 1], word[max(0, n // 2 - 1) :]}
        t = self.id
        candidates = {
            w
            for (w,) in db.execute(f"SELECT w FROM fw{t} WHERE id IN (SELECT rowid FROM fg{t} WHERE fg{t} MATCH ? ORDER BY rank LIMIT ?)", (_phrases(grams), FUZZY_WORDS))
        }
        candidates.update(
            w
            for (w,) in db.execute(
                f"SELECT w FROM fw{t} WHERE id IN (SELECT rowid FROM fg{t} WHERE fg{t} MATCH ?) ORDER BY abs(length(w) - ?) LIMIT ?", (_phrases(halves), n, FUZZY_WORDS)
            )
        )
        if n <= FUZZY_SHORT:  # too few trigrams to find a typo in a short word: try every single edit
            for chunk in batched(_edits(word), CHUNK):
                candidates.update(w for (w,) in db.execute(f"SELECT w FROM fw{t} WHERE w IN ({','.join('?' * len(chunk))})", chunk))
        candidates.discard(word)
        sm = difflib.SequenceMatcher(None, word, "")
        scored = sorted(((r, w) for w in candidates if (r := _similar_ratio(sm, n, w, FUZZY_WORD_CUTOFF)) >= FUZZY_WORD_CUTOFF), reverse=True)
        result = ([word] if exact else []) + [w for _, w in scored[: 4 if exact else 5]]  # a typo's correction needs room next to the exact word
        if len(cache) >= CACHED_WORDS:
            self._words = cache = {}
        cache[word] = result
        return result

    def _fuzzy_candidates_sql(
        self,
        expression: str,
        text_len: int,
        rank: str | None,
        classes: Sequence[str] | None,
        spans: Sequence[tuple[int, int]] | None,
    ) -> tuple[str, list[Any]]:
        t = self.id
        if spans and sum(hi - lo + 1 for lo, hi in spans) <= BLOOM_NODES:
            name_scope, _ = self._search_scope(rank, classes, None)
            in_clause, in_params = _bloom_in(t, spans)
            sql = (
                "SELECT n.id, n.parent, n.rank, o.name, n.attrs, h.name, h.class, h.lc, n.lft FROM ("
                f"SELECT m.node, m.name, m.class, m.lc FROM (SELECT rowid FROM ft{t} WHERE ft{t} MATCH ?) f "
                f"JOIN name m ON m.id = f.rowid WHERE 1 {name_scope[0]} AND {in_clause} "
                f"ORDER BY abs(length(m.lc) - ?)) h CROSS JOIN node n ON n.taxonomy = ? AND n.id = h.node {_OWN}"
            )
            return sql, [expression, *name_scope[1], *in_params, text_len, t]
        sql_spans = spans if spans is None or len(spans) <= MAX_SQL_SPANS else None
        scope, _ = self._search_scope(rank, classes, sql_spans)
        sql = (
            "SELECT n.id, n.parent, n.rank, o.name, n.attrs, m.name, m.class, m.lc, n.lft "
            f"FROM (SELECT rowid FROM ft{t} WHERE ft{t} MATCH ?) f JOIN name m ON m.id = f.rowid "
            f"JOIN node n ON n.taxonomy = m.taxonomy AND n.id = m.node {_OWN} WHERE 1 {scope[0]} ORDER BY abs(length(m.lc) - ?)"
        )
        return sql, [expression, *scope[1], text_len]

    def _fuzzy_scored(
        self,
        db: sqlite3.Connection,
        text: str,
        rank: str | None,
        classes: Sequence[str] | None,
        spans: Sequence[tuple[int, int]] | None,
        limit: int,
        skip: Callable[[str, str], bool] | None = None,
        py_spans: Sequence[tuple[int, int]] | None = None,
    ) -> list[tuple[float, Hit]]:
        if not self.fuzzy:
            raise ValueError("this taxonomy has no fuzzy-search index; save it with fuzzy=True")
        words = re.findall(r"[^\W_]+", text)
        groups = [(self._similar_words(db, w) if len(w) >= 3 and i < FUZZY_QUERY_WORDS else []) or [w] for i, w in enumerate(words)]
        if not groups:
            return []
        rows: list[tuple] = []
        for joiner in (" AND ", " OR "):  # all words first; if that finds nothing, any of them
            expression = joiner.join(f"({_phrases(group)})" for group in groups)
            sql, params = self._fuzzy_candidates_sql(expression, len(text), rank, classes, spans)
            cursor = db.execute(sql, params)
            try:
                rows = []
                for r in cursor:
                    if py_spans is not None and (r[8] is None or not _in_spans(r[8], py_spans)):
                        continue
                    if skip is not None and skip(r[0], self._class_name[r[6]]):
                        continue
                    rows.append(r)
                    if len(rows) >= FUZZY_CANDIDATES:
                        break
            finally:
                cursor.close()
            if rows or len(groups) == 1:
                break
        ordered = " ".join(sorted(words))
        sm_raw = difflib.SequenceMatcher(None, text, "")
        sm_ord = difflib.SequenceMatcher(None, ordered, "")
        n_raw, n_ord = len(text), len(ordered)
        scored: dict[str, tuple[float, Hit]] = {}
        for row in rows:
            cls = self._class_name[row[6]]
            lc = row[7]
            best_so_far = scored.get(row[0], (FUZZY_CUTOFF, None))[0]
            score = max(  # the same words in another order count as well
                _similar_ratio(sm_raw, n_raw, lc, best_so_far),
                _similar_ratio(sm_ord, n_ord, " ".join(sorted(re.findall(r"[^\W_]+", lc))), best_so_far),
            )
            if score >= FUZZY_CUTOFF and score > scored.get(row[0], (0, None))[0]:
                scored[row[0]] = (score, Hit(self._rec(row), row[5], cls))
        return sorted(scored.values(), key=lambda s: -s[0])[:limit]


class SqliteStore:
    """A taxonomy of a file.  Thread safe.  What it says of itself (``ranks``, ``name_classes``, ``fuzzy``, ``provenance``, ``link_sources``, ``meta``) is
    what the file says now; ``kind`` and ``version`` are its name, which a file cannot change (a taxonomy that is gone is a ``KeyError``).
    A call fails with ``FileNotFoundError`` when the file is gone.  Nothing can lock a reader out: a file is never written, only replaced."""

    def __init__(self, path: str | os.PathLike[str], taxonomy: str | None = None) -> None:
        self.path = Path(path)
        entry = pick(list_taxonomies(self.path), taxonomy, f"in {self.path}")
        self.kind, self.version = entry["kind"], entry["version"]
        self._lock = threading.Lock()
        self._v: _View | None = None
        self._view()

    def _view(self) -> _View:
        """The view of the file as it is now: the current one while the path is the same file, else a new one (``KeyError`` when the taxonomy is gone)."""
        view = self._v
        if view is not None and _identity(self.path) == view.identity:
            return view
        with self._lock:
            if self._v is not view:  # another thread made the new one
                return self._v  # type: ignore[return-value]
            new = _View(self.path, self.kind, self.version)
            self._v = new
        if view is not None:
            view.retire()
        return new

    def _drop(self, view: _View | None) -> None:
        """Forget a view whose file the path no longer is (a connection was opened in the middle of a replacement): the next call makes a new one."""
        with self._lock:
            if view is not None and self._v is view:
                self._v = None
        if view is not None:
            view.retire()

    def _call(self, method: str, *args: Any) -> Any:
        for attempt in (0, 1):
            view = None
            try:
                view = self._view()
                with view.conn() as db:
                    return getattr(view, method)(db, *args)
            except FileChanged:
                self._drop(view)
                if attempt:
                    raise

    @property
    def id(self) -> int:
        return self._view().id

    @property
    def provenance(self) -> Mapping[str, object]:
        return self._view().provenance

    @property
    def fuzzy(self) -> bool:
        return self._view().fuzzy

    @property
    def link_sources(self) -> dict[str, LinkSource]:
        return self._view().link_sources

    @property
    def ranks(self) -> dict[str, int]:
        return self._view().ranks

    @property
    def name_classes(self) -> dict[str, int]:
        return self._view().name_classes

    @property
    def meta(self) -> Mapping[str, object]:
        return self._view().meta

    def close(self) -> None:
        """Let go of the file: close the connections that are idle (a stream that is running keeps its own and ends with it; a later call opens a new view)."""
        self._drop(self._v)

    def copy_to(self, path: str | os.PathLike[str], fuzzy: bool = False) -> None:
        """The file of a taxonomy that is alone in it, copied to a new ``path`` (``FileExistsError`` if there is one by now) like every file is written, aside and then
        renamed.  ``fuzzy`` adds the trigram index to the copy when the taxonomy has none: it is made of the
        word index's vocabulary, which every file has."""
        import shutil

        from .dbwrite import aside, trigram_index

        view, target = self._view(), Path(path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        with aside(target) as part:
            if target.exists():
                raise FileExistsError(f"{target} was made by another build while this one ran: its taxonomies are kept and this one is not written (write it again, into that file)")
            shutil.copyfile(self.path, part)
            if fuzzy and not view.fuzzy:
                db = sqlite3.connect(part, isolation_level=None)
                try:
                    db.execute("BEGIN")
                    trigram_index(db, view.id)
                    db.execute("UPDATE taxonomy SET fuzzy = 1 WHERE id = ?", (view.id,))
                    db.execute("COMMIT")
                finally:
                    db.close()

    def nodes(self, ids: Sequence[str]) -> dict[str, Rec]:
        return self._call("nodes", ids)

    def aliases(self, ids: Sequence[str]) -> dict[str, str | None]:
        return self._call("aliases", ids)

    def ancestors(self, ids: Sequence[str], attrs: bool = True) -> dict[str, list[Rec]]:
        return self._call("ancestors", ids, attrs)

    def roots(self) -> list[Rec]:
        return self._call("roots")

    def children(self, ids: Sequence[str]) -> dict[str, list[Rec]]:
        return self._call("children", ids)

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        return self._call("names", ids)

    def links(self, kind: str, bases: Sequence[str], attrs: bool = True) -> dict[str, list[Link]]:
        return self._call("links", kind, bases, attrs)

    def by_name(self, texts: Sequence[str], within: str | Sequence[str] | None = None) -> dict[str, list[Hit]]:
        return self._call("by_name", texts, within)

    def search(self, text: str, rank: str | None, match: str, limit: int, classes: Sequence[str] | None, within: str | Sequence[str] | None = None) -> list[Hit]:
        """See :meth:`omnitax.store.Store.search`.  The rules of a search are here, for every store (a server calls this): ``ValueError`` for a ``match``
        that is none of :data:`~omnitax.store.MATCHES`, a ``limit`` that is not a number from 1 to :data:`MAX_SEARCH`, a ``text`` over
        :data:`~omnitax.store.MAX_QUERY` characters, a rank or name class the taxonomy does not have, a ``within`` id that is no node (an alias is
        followed), and fuzzy search without its index.  No ``classes`` or ``within`` (also an empty list) means all."""
        if match not in MATCHES:
            raise ValueError(f"match is one of {', '.join(MATCHES)}")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_SEARCH:
            raise ValueError(f"limit is a number from 1 to {MAX_SEARCH}")
        if len(text) > MAX_QUERY:
            raise ValueError(f"search text is at most {MAX_QUERY} characters")
        return self._call("search", text, rank, match, limit, list(classes) if classes else None, within)

    def _stream(self, make: Callable[[_View], Iterable[Any]]) -> Iterator[Any]:
        """The items ``make`` gives from the current view, as a stream.  It keeps the store alive (a temporary file of a store lives as long as it does),
        and when the path turns out to be another file before the first item, it starts again on the new one."""
        for attempt in (0, 1):
            view = None
            try:
                view = self._view()
                yield from make(view)
                return
            except FileChanged:
                self._drop(view)
                if attempt:
                    raise

    def of_rank(self, rank: str) -> Iterator[Rec]:
        return self._stream(lambda view: view.of_rank(rank))

    def subtree(self, id: str) -> Iterator[tuple[Rec, bool]]:
        return self._stream(lambda view: view.subtree(id))

    def links_under(self, id: str) -> Iterator[tuple[str, str, str]]:
        return self._stream(lambda view: view.links_under(id))

    def rows(self) -> Rows:
        return Rows(*(self._stream(lambda view, i=i: view.rows()[i]) for i in range(4)), self.meta)  # type: ignore[arg-type]


def _phrases(words: Iterable[str]) -> str:
    """An FTS5 query for any of ``words``, each quoted as a phrase."""
    return " OR ".join('"' + w.replace('"', '""') + '"' for w in words)


def _edits(word: str) -> list[str]:
    """Every string one deletion, substitution, insertion or swap away from ``word``."""
    splits = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    edits = {a + b[1:] for a, b in splits if b}
    edits |= {a + c + b[1:] for a, b in splits if b for c in _LETTERS}
    edits |= {a + c + b for a, b in splits for c in _LETTERS}
    edits |= {a + b[1] + b[0] + b[2:] for a, b in splits if len(b) > 1}
    edits.discard(word)
    return sorted(edits)
