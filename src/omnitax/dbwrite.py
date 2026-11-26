"""Writing taxonomies into a SQLite file (read by :mod:`omnitax.sqlite`).

One file holds any number of taxonomies, each addressed by ``kind:version``.  Every
table is keyed by the row id of its ``taxonomy``.  Adding a taxonomy that exists
replaces it, all in one transaction, so a failed write leaves the file as it was (and a replacement is
followed by a VACUUM, so the file shrinks); a file that does not exist yet is written aside and renamed into place.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from collections.abc import Mapping
from itertools import batched, count
from pathlib import Path

from . import __version__
from .sqlite import SCHEMA_VERSION, LayoutError, list_taxonomies
from .store import GTDB_RANKS, MAX_ALIAS_HOPS, NONSTANDARD, NOT_INDEXED, Link, Rows, link_key, name_pref, name_pref_of, normalize, number_tree, split_key

log = logging.getLogger("omnitax")  # the library adds no handler; the command line does

_DEFER = "DEFERRABLE INITIALLY DEFERRED"  # foreign keys are checked at the commit: the tables refer to each other (a node to its name, a name to its node)

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS taxonomy (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, version TEXT NOT NULL,
    provenance TEXT NOT NULL DEFAULT '{{}}',                    -- JSON: the omnitax that wrote it and the files its tree came from
    built TEXT NOT NULL, fuzzy INTEGER NOT NULL,
    nodes INTEGER, names INTEGER, aliases INTEGER, links INTEGER, meta TEXT NOT NULL DEFAULT '{{}}',
    ranks TEXT NOT NULL DEFAULT '{{}}',                         -- a cache: JSON {{rank: nodes}}, what the node table says
    name_from INTEGER, name_to INTEGER, UNIQUE (kind, version));
CREATE TABLE IF NOT EXISTS attrs (
    taxonomy INTEGER NOT NULL REFERENCES taxonomy (id) {_DEFER}, id INTEGER NOT NULL, json TEXT NOT NULL,
    PRIMARY KEY (taxonomy, id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS node (
    taxonomy INTEGER NOT NULL REFERENCES taxonomy (id) {_DEFER}, id TEXT NOT NULL, parent TEXT, rank TEXT NOT NULL,
    name INTEGER REFERENCES name (id) {_DEFER},                    -- the node's own name, a row of name (NULL: none)
    attrs INTEGER,
    lft INTEGER, rgt INTEGER,                                   -- nested intervals: the subtree of a node is the nodes with lft between its lft and rgt
    PRIMARY KEY (taxonomy, id),
    FOREIGN KEY (taxonomy, parent) REFERENCES node (taxonomy, id) {_DEFER},
    FOREIGN KEY (taxonomy, attrs) REFERENCES attrs (taxonomy, id) {_DEFER}) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS name_class (                         -- the classes of the names of a taxonomy: name, synonym, authority, ...
    id INTEGER PRIMARY KEY, taxonomy INTEGER NOT NULL REFERENCES taxonomy (id) {_DEFER}, name TEXT NOT NULL,
    count INTEGER NOT NULL, UNIQUE (taxonomy, name));
CREATE TABLE IF NOT EXISTS name (                               -- the ids of a taxonomy's names are in the order of name_pref(): the best first
    id INTEGER PRIMARY KEY, taxonomy INTEGER NOT NULL REFERENCES taxonomy (id) {_DEFER}, node TEXT NOT NULL,
    name TEXT NOT NULL, class INTEGER NOT NULL REFERENCES name_class (id) {_DEFER},
    lc TEXT NOT NULL,                                           -- the name as normalize() makes it
    rank TEXT NOT NULL,                                         -- the rank of the node: denormalised, for filtering names by rank
    FOREIGN KEY (taxonomy, node) REFERENCES node (taxonomy, id) {_DEFER});
CREATE TABLE IF NOT EXISTS alias (
    taxonomy INTEGER NOT NULL REFERENCES taxonomy (id) {_DEFER}, old TEXT NOT NULL, new TEXT,
    PRIMARY KEY (taxonomy, old)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS link_source (                        -- where links come from: ncbi-assemblies, gtdb:232, taxonomy
    id INTEGER PRIMARY KEY, taxonomy INTEGER NOT NULL REFERENCES taxonomy (id) {_DEFER}, label TEXT NOT NULL,
    kind TEXT NOT NULL,                                         -- what its keys are (genome, seq, ncbi, ...): one for all the links of a source
    links INTEGER NOT NULL DEFAULT 0, provenance TEXT NOT NULL DEFAULT '{{}}',  -- JSON: the files the links came from
    UNIQUE (taxonomy, label));
CREATE TABLE IF NOT EXISTS link (                               -- a key attached to a node
    taxonomy INTEGER NOT NULL REFERENCES taxonomy (id) {_DEFER}, key TEXT NOT NULL,
    source INTEGER NOT NULL REFERENCES link_source (id) {_DEFER},
    base TEXT NOT NULL,                                         -- the key without its version or region: what lookups ask for (store.split_key)
    node TEXT NOT NULL, name TEXT,
    attrs INTEGER,                                              -- attrs.id: what else is known of the link (NULL: nothing), shared with the nodes
    seq INTEGER NOT NULL,                                       -- the order the links came in: Store.rows() gives them back so (TaxonKit's ids depend on it)
    PRIMARY KEY (taxonomy, key, source),
    FOREIGN KEY (taxonomy, node) REFERENCES node (taxonomy, id) {_DEFER},
    FOREIGN KEY (taxonomy, attrs) REFERENCES attrs (taxonomy, id) {_DEFER}) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS node_by_parent ON node (taxonomy, parent);
CREATE INDEX IF NOT EXISTS node_by_lft ON node (taxonomy, lft);
CREATE INDEX IF NOT EXISTS name_by_lc ON name (taxonomy, lc);
CREATE INDEX IF NOT EXISTS name_by_rank ON name (taxonomy, rank);
CREATE INDEX IF NOT EXISTS name_by_class ON name (taxonomy, class);
CREATE INDEX IF NOT EXISTS name_by_node ON name (taxonomy, node);
CREATE INDEX IF NOT EXISTS link_by_node ON link (taxonomy, node);
CREATE INDEX IF NOT EXISTS link_by_base ON link (taxonomy, base);
"""

# store.node_key in SQL: ids of digits (up to 18) by number, then the others as text
_DIGITS = "(s.node != '' AND s.node NOT GLOB '*[^0-9]*' AND length(s.node) <= 18)"
_NODE_ORDER = f"NOT {_DIGITS}, CASE WHEN {_DIGITS} THEN CAST(s.node AS INTEGER) END, s.node"
_STANDARD = ",".join(f"'{r}'" for r in GTDB_RANKS)
BATCH = 50_000


def _run(db: sqlite3.Connection, script: str) -> None:
    """``executescript`` without its implicit COMMIT (we are inside a transaction)."""
    for statement in script.split(";"):
        if statement.strip():
            db.execute(statement)


def _word_index(db: sqlite3.Connection, tid: int) -> None:
    """``ft``: the words of every name but the authorities, with the id of the name (which is its rank) as rowid."""
    skip = ",".join(f"'{c}'" for c in NOT_INDEXED)
    _run(
        db,
        f"""
        CREATE VIRTUAL TABLE ft{tid} USING fts5(lc, content='', detail='none',
            tokenize='unicode61 remove_diacritics 2');
        INSERT INTO ft{tid}(rowid, lc) SELECT id, lc FROM name
            WHERE taxonomy = {tid} AND class NOT IN (SELECT id FROM name_class WHERE taxonomy = {tid} AND name IN ({skip}));
        """,
    )


def _trigram_index(db: sqlite3.Connection, tid: int) -> None:
    """``fw`` (the vocabulary of ``ft``) and ``fg`` (its trigrams), for fuzzy and substring search."""
    _run(
        db,
        f"""
        CREATE VIRTUAL TABLE fv{tid} USING fts5vocab(ft{tid}, 'row');
        CREATE TABLE fw{tid} (id INTEGER PRIMARY KEY, w TEXT NOT NULL);
        INSERT INTO fw{tid}(w) SELECT term FROM fv{tid}
            WHERE length(term) >= 3 AND term GLOB '*[^0-9]*';
        CREATE VIRTUAL TABLE fg{tid} USING fts5(w, content='', tokenize='trigram');
        INSERT INTO fg{tid}(rowid, w) SELECT id, w FROM fw{tid};
        CREATE INDEX fw{tid}_by_w ON fw{tid}(w);
        DROP TABLE fv{tid};
        """,
    )


def _number_nodes(db: sqlite3.Connection, tid: int) -> None:
    """The nested intervals of the tree (see :func:`~omnitax.store.number_tree`)."""
    order, size = number_tree(db.execute("SELECT id, parent FROM node WHERE taxonomy = ? ORDER BY id", (tid,)).fetchall())
    for batch in batched(enumerate(order), BATCH):
        db.executemany("UPDATE node SET lft = ?, rgt = ? WHERE taxonomy = ? AND id = ?", [(i + 1, i + size[i], tid, id) for i, id in batch])


def _drop(db: sqlite3.Connection, tid: int) -> None:
    for table in ("link", "link_source", "alias", "name", "name_class", "node", "attrs"):
        db.execute(f"DELETE FROM {table} WHERE taxonomy = ?", (tid,))
    for table in (f"ft{tid}", f"fg{tid}", f"fw{tid}", f"fv{tid}"):
        db.execute(f"DROP TABLE IF EXISTS {table}")
    db.execute("DELETE FROM taxonomy WHERE id = ?", (tid,))


class _Attrs:
    """The attribute sets of nodes and links, one JSON document per distinct set (a row of ``attrs``, shared by whoever has it)."""

    def __init__(self) -> None:
        self.documents: dict[str, int] = {}
        self._known: dict[int, tuple[object, int]] = {}  # id(attrs) -> (attrs, row id): nodes share their dicts, so this skips the dump

    def of_node(self, attrs: Mapping[str, object]) -> int | None:
        if not attrs:
            return None
        if id(attrs) not in self._known:
            self._known[id(attrs)] = (attrs, self.of_link(attrs))
        return self._known[id(attrs)][1]

    def of_link(self, attrs: Mapping[str, object] | None) -> int | None:
        """The row id of a set (links have a dict each: found by its text, none kept)."""
        if not attrs:
            return None
        return self.documents.setdefault(json.dumps(dict(attrs), sort_keys=True), len(self.documents) + 1)

    def write(self, db: sqlite3.Connection, tid: int) -> None:
        db.executemany("INSERT INTO attrs VALUES (?,?,?)", [(tid, i, text) for text, i in self.documents.items()])


def _insert_nodes(db: sqlite3.Connection, tid: int, rows: Rows, attrs: _Attrs) -> None:
    """Nodes in, and their own names staged (the nodes get them when the names are in)."""
    for batch in batched(rows.nodes, BATCH):
        node_rows, name_rows = [], []
        for rec in batch:
            ident = attrs.of_node(rec.attrs)
            parent = rec.parent if rec.parent and rec.parent != rec.id else None
            node_rows.append((tid, rec.id, parent, rec.rank, ident))
            if rec.name:  # a node's own name is a row of name even when it has nothing to compare (the row is where the node gets its name)
                lc = normalize(rec.name)
                name_rows.append((tid, rec.id, rec.name, "name", lc, name_pref(lc, "name", rec.rank), rec.rank))
        db.executemany("INSERT OR REPLACE INTO node (taxonomy, id, parent, rank, attrs) VALUES (?,?,?,?,?)", node_rows)
        db.executemany("INSERT INTO name_stage (taxonomy, node, name, class, lc, pref, rank) VALUES (?,?,?,?,?,?,?)", name_rows)


def _sort_names(db: sqlite3.Connection, tid: int) -> None:
    """The names, staged in the order they came, into ``name`` in the order of their rank (the id is the rank), and
    the nodes to their own names.  Dangling parents become none: a node whose parent is no node is a root."""
    db.execute("INSERT INTO name_class (taxonomy, name, count) SELECT taxonomy, class, count(*) FROM name_stage WHERE taxonomy = ? GROUP BY class ORDER BY count(*) DESC", (tid,))
    db.execute(
        "INSERT INTO name (taxonomy, node, name, class, lc, rank) SELECT s.taxonomy, s.node, s.name, c.id, s.lc, s.rank FROM name_stage s "
        f"JOIN name_class c ON c.taxonomy = s.taxonomy AND c.name = s.class WHERE s.taxonomy = ? ORDER BY s.pref, s.lc, {_NODE_ORDER}, s.seq",
        (tid,),
    )
    db.execute("DELETE FROM name_stage WHERE taxonomy = ?", (tid,))
    db.execute(
        "UPDATE node SET name = (SELECT m.id FROM name m JOIN name_class c ON c.id = m.class AND c.name = 'name' WHERE m.taxonomy = node.taxonomy AND m.node = node.id) WHERE taxonomy = ?",
        (tid,),
    )
    db.execute("UPDATE node SET parent = NULL WHERE taxonomy = ? AND parent IS NOT NULL AND NOT EXISTS (SELECT 1 FROM node p WHERE p.taxonomy = node.taxonomy AND p.id = node.parent)", (tid,))


def _insert_links(db: sqlite3.Connection, tid: int, rows: Rows, attrs: _Attrs) -> dict[str, int]:
    """Links in, each source a row of ``link_source`` as it first appears; returns the ids by label, in that order."""
    ids: dict[str, int] = {}
    kinds: dict[str, str] = {}

    def source(link: Link) -> int:
        if kinds.setdefault(link.source, link.kind) != link.kind:
            raise ValueError(f"the source {link.source} has links of two kinds: {kinds[link.source]} and {link.kind}")
        if link.source not in ids:
            ids[link.source] = db.execute("INSERT INTO link_source (taxonomy, label, kind) VALUES (?, ?, ?)", (tid, link.source, link.kind)).lastrowid
        return ids[link.source]

    seq = count()
    for batch in batched(rows.links, BATCH):
        links = [(lambda link: link._replace(key=link_key(link.kind, link.key)))(Link(*row)) for row in batch]
        try:
            db.executemany("INSERT INTO link VALUES (?,?,?,?,?,?,?,?)", [(tid, g.key, source(g), split_key(g.kind, g.key)[0], g.node, g.name or None, attrs.of_link(g.attrs), next(seq)) for g in links])
        except sqlite3.IntegrityError as error:
            raise ValueError("a source lists a key twice (every key may appear once per source)") from error
    for _ in range(MAX_ALIAS_HOPS):  # merged ids move to their replacement, a hop at a time (they may chain)
        moved = db.execute(
            "UPDATE link SET node = (SELECT new FROM alias WHERE alias.taxonomy = link.taxonomy AND alias.old = link.node) "
            "WHERE taxonomy = ? AND NOT EXISTS (SELECT 1 FROM node WHERE node.taxonomy = link.taxonomy AND node.id = link.node) "
            "AND EXISTS (SELECT 1 FROM alias WHERE alias.taxonomy = link.taxonomy AND alias.old = link.node AND alias.new IS NOT NULL)",
            (tid,),
        ).rowcount
        if not moved:
            break
    db.execute("DELETE FROM link WHERE taxonomy = ? AND NOT EXISTS (SELECT 1 FROM node WHERE node.taxonomy = link.taxonomy AND node.id = link.node)", (tid,))  # unknown and deleted ids
    return ids


def _report_links(db: sqlite3.Connection, tid: int, ids: dict[str, int], provenance: Mapping[str, Mapping]) -> None:
    """The links of each source counted and its files recorded; the counts logged, and a warning for keys the sources
    put on different nodes."""
    counts = dict(db.execute("SELECT source, count(*) FROM link WHERE taxonomy = ? GROUP BY source", (tid,)).fetchall())
    for label, ident in ids.items():
        log.info("links from %s: %s", label, f"{counts.get(ident, 0):,}")
        db.execute("UPDATE link_source SET links = ?, provenance = ? WHERE id = ?", (counts.get(ident, 0), json.dumps(provenance.get(label, {})), ident))
    if len(ids) > 1:
        sql = ("SELECT l.key, group_concat(l.source || '=' || l.node) FROM link l JOIN link_source s ON s.id = l.source WHERE l.taxonomy = ? "
               "GROUP BY l.key, s.kind HAVING count(DISTINCT l.node) > 1")
        disagree = db.execute(sql, (tid,)).fetchall()
        if disagree:
            log.warning("the sources disagree on the node of %s links (the first source wins in translations)", f"{len(disagree):,}")
            labels = {ident: label for label, ident in ids.items()}
            for key, nodes in disagree[:5]:
                log.debug("disagreement: %s %s", key, ", ".join(f"{labels[int(s)]}={n}" for s, n in (p.split("=") for p in nodes.split(","))))


def write_taxonomy(
    path: str | os.PathLike[str],
    rows: Rows,
    kind: str,
    version: str | None = None,
    provenance: Mapping[str, object] | None = None,
    *,
    fuzzy: bool = True,
) -> dict:
    """Add ``rows`` to the file ``path`` as ``kind:version`` (replacing that taxonomy if it is
    there) and return its entry of :func:`omnitax.sqlite.list_taxonomies`.  ``provenance``: where the rows came from (the
    files, see :mod:`omnitax.loaders`); the version of omnitax that wrote the file is added.  ``fuzzy`` adds
    the trigram index of fuzzy and substring search (about a third of the size of a taxonomy of names).  A key listed
    twice by one source is a ``ValueError``, and so is a source of links of two kinds.  Progress goes to the ``omnitax`` logger (INFO)."""
    version = version or ""
    path = Path(path)
    new = not path.exists()
    target = path.with_name(path.name + ".part") if new else path
    path.parent.mkdir(parents=True, exist_ok=True)
    if new:
        target.unlink(missing_ok=True)  # a leftover of a failed write
    db = sqlite3.connect(target, isolation_level=None, timeout=60)
    try:
        if new:  # nobody reads it yet, and a failure throws it away
            db.execute("PRAGMA journal_mode = OFF")
            db.execute("PRAGMA synchronous = OFF")
        db.execute("PRAGMA cache_size = -400000")
        found = db.execute("PRAGMA user_version").fetchone()[0]
        if db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] and found != SCHEMA_VERSION:
            raise LayoutError(path, found)
        if os.environ.get("OMNITAX_FOREIGN_KEYS"):  # the tests enforce the declared foreign keys; a build has no need to pay for it
            db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        _run(db, SCHEMA)
        db.execute("CREATE TEMP TABLE IF NOT EXISTS name_stage (seq INTEGER PRIMARY KEY, taxonomy INTEGER, node TEXT, name TEXT, class TEXT, lc TEXT, pref INTEGER, rank TEXT)")
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        replaced = False
        for (old,) in db.execute("SELECT id FROM taxonomy WHERE kind = ? AND version = ?", (kind, version)).fetchall():
            log.info("replacing %s:%s", kind, version)
            _drop(db, old)
            replaced = True
        tid = db.execute(
            "INSERT INTO taxonomy (kind, version, built, fuzzy, meta) VALUES (?,?,?,?,?)",
            (kind, version, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), int(fuzzy), json.dumps(dict(rows.meta))),
        ).lastrowid
        log.info("nodes")
        attrs = _Attrs()
        _insert_nodes(db, tid, rows, attrs)
        log.info("tree")
        _number_nodes(db, tid)
        log.info("names, aliases")
        for batch in batched(rows.names, BATCH):  # the names of nodes there are; the node tells the rank
            db.executemany(
                "INSERT INTO name_stage (taxonomy, node, name, class, lc, pref, rank) "
                f"SELECT ?, id, ?, ?, ?, ? + (rank NOT IN ({_STANDARD})) * {NONSTANDARD}, rank FROM node WHERE taxonomy = ? AND id = ?",
                [(tid, name, cls, lc, name_pref_of(lc, cls), tid, n) for n, name, cls in batch if (lc := normalize(name))],
            )
        for batch in batched(rows.aliases, BATCH):
            db.executemany("INSERT OR REPLACE INTO alias VALUES (?,?,?)", [(tid, old, current) for old, current in batch])
        live = "EXISTS (SELECT 1 FROM node WHERE node.taxonomy = {t}.taxonomy AND node.id = {t}.{c})"
        db.execute(f"DELETE FROM alias WHERE taxonomy = ? AND {live.format(t='alias', c='old')}", (tid,))
        _sort_names(db, tid)
        log.info("links")
        _report_links(db, tid, _insert_links(db, tid, rows, attrs), (provenance or {}).get("link_sources", {}))
        attrs.write(db, tid)
        log.info("word index")
        _word_index(db, tid)
        if fuzzy:
            log.info("trigram index")
            _trigram_index(db, tid)
        counts = [db.execute(f"SELECT count(*) FROM {t} WHERE taxonomy = ?", (tid,)).fetchone()[0] for t in ("node", "name", "alias", "link")]
        ranks = dict(db.execute("SELECT rank, count(*) FROM node WHERE taxonomy = ? GROUP BY rank ORDER BY count(*) DESC", (tid,)).fetchall())
        first, last = db.execute("SELECT min(id), max(id) FROM name WHERE taxonomy = ?", (tid,)).fetchone()
        db.execute(
            "UPDATE taxonomy SET nodes=?, names=?, aliases=?, links=?, ranks=?, name_from=?, name_to=?, provenance=? WHERE id=?",
            (*counts, json.dumps(ranks), first, last, json.dumps({**{k: v for k, v in (provenance or {}).items() if k != "link_sources"}, "omnitax": __version__}), tid),  # the provenance now: streamed sources add their files as they end
        )
        db.execute("COMMIT")
        if replaced:  # the old copy's pages would stay in the file for ever
            log.info("vacuum")
            db.execute("VACUUM")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        db.close()
        if new:
            target.unlink(missing_ok=True)
        raise
    db.close()
    if new:
        os.replace(target, path)
    return next(e for e in list_taxonomies(path) if e["id"] == tid)
