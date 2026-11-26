"""Writing taxonomies into a SQLite file (read by :mod:`omnitax.sqlite`).

One file holds any number of taxonomies, each addressed by ``kind:version``.  Every
table is keyed by the row id of its ``taxonomy``.  Adding a taxonomy that exists
replaces it, all in one transaction, so a failed write leaves the file as it was (and a replacement is
followed by a VACUUM, so the file shrinks); a file that does not exist yet is written aside and renamed into place.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Callable, Sequence
from itertools import batched
from pathlib import Path

from .sqlite import SCHEMA_VERSION, list_taxonomies
from .store import MAX_ALIAS_HOPS, Rows, genome_key, split_accession

SCHEMA = """
CREATE TABLE IF NOT EXISTS taxonomy (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, version TEXT NOT NULL,
    sources TEXT NOT NULL, built TEXT NOT NULL, fuzzy INTEGER NOT NULL,
    nodes INTEGER, names INTEGER, aliases INTEGER, genomes INTEGER, meta TEXT NOT NULL DEFAULT '{}', UNIQUE (kind, version));
CREATE TABLE IF NOT EXISTS attrs (
    taxonomy INTEGER NOT NULL, id INTEGER NOT NULL, json TEXT NOT NULL,
    PRIMARY KEY (taxonomy, id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS node (
    taxonomy INTEGER NOT NULL, id TEXT NOT NULL, parent TEXT, rank TEXT NOT NULL,
    name TEXT NOT NULL, attrs INTEGER, PRIMARY KEY (taxonomy, id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS name (
    id INTEGER PRIMARY KEY, taxonomy INTEGER NOT NULL, node TEXT NOT NULL,
    name TEXT NOT NULL, class TEXT NOT NULL, lc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alias (
    taxonomy INTEGER NOT NULL, old TEXT NOT NULL, new TEXT,
    PRIMARY KEY (taxonomy, old)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS genome (
    taxonomy INTEGER NOT NULL, accession TEXT NOT NULL, base TEXT NOT NULL, node TEXT NOT NULL, organism TEXT,
    PRIMARY KEY (taxonomy, accession)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS node_by_parent ON node (taxonomy, parent);
CREATE INDEX IF NOT EXISTS name_by_lc ON name (taxonomy, lc);
CREATE INDEX IF NOT EXISTS name_by_node ON name (taxonomy, node);
CREATE INDEX IF NOT EXISTS genome_by_node ON genome (taxonomy, node);
CREATE INDEX IF NOT EXISTS genome_by_base ON genome (taxonomy, base);
"""

#: Name classes the fuzzy index leaves out (NCBI's authorities and the like).
NOT_FUZZY = ("authority", "includes", "in-part", "type material")

BATCH = 50_000


def _run(db: sqlite3.Connection, script: str) -> None:
    """``executescript`` without its implicit COMMIT (we are inside a transaction)."""
    for statement in script.split(";"):
        if statement.strip():
            db.execute(statement)


def _fuzzy_index(db: sqlite3.Connection, tid: int) -> None:
    """Per taxonomy: ``ft`` (words of every name), ``fw`` (the vocabulary), ``fg`` (its trigrams)."""
    skip = ",".join(f"'{c}'" for c in NOT_FUZZY)
    _run(
        db,
        f"""
        CREATE VIRTUAL TABLE ft{tid} USING fts5(lc, content='', detail='none',
            tokenize='unicode61 remove_diacritics 2');
        INSERT INTO ft{tid}(rowid, lc) SELECT id, lc FROM name
            WHERE taxonomy = {tid} AND class NOT IN ({skip});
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


def _drop(db: sqlite3.Connection, tid: int) -> None:
    for table in ("node", "attrs", "name", "alias", "genome"):
        db.execute(f"DELETE FROM {table} WHERE taxonomy = ?", (tid,))
    for table in (f"ft{tid}", f"fg{tid}", f"fw{tid}"):
        db.execute(f"DROP TABLE IF EXISTS {table}")
    db.execute("DELETE FROM taxonomy WHERE id = ?", (tid,))


def _insert_nodes(db: sqlite3.Connection, tid: int, rows: Rows) -> None:
    """Nodes in, with their own names."""
    known: dict[int, tuple[object, int]] = {}  # id(attrs) -> (attrs, row id): one JSON document per attribute set
    documents: dict[str, int] = {}
    for batch in batched(rows.nodes, BATCH):
        node_rows, name_rows = [], []
        for rec in batch:
            ident = None
            if rec.attrs:
                if id(rec.attrs) not in known:
                    text = json.dumps(dict(rec.attrs), sort_keys=True)
                    known[id(rec.attrs)] = (rec.attrs, documents.setdefault(text, len(documents) + 1))
                ident = known[id(rec.attrs)][1]
            parent = rec.parent if rec.parent and rec.parent != rec.id else None
            node_rows.append((tid, rec.id, parent, rec.rank, rec.name, ident))
            if rec.name:
                name_rows.append((tid, rec.id, rec.name, "name", rec.name.lower()))
        db.executemany("INSERT OR REPLACE INTO node VALUES (?,?,?,?,?,?)", node_rows)
        db.executemany("INSERT INTO name (taxonomy, node, name, class, lc) VALUES (?,?,?,?,?)", name_rows)
    db.executemany("INSERT INTO attrs VALUES (?,?,?)", [(tid, i, text) for text, i in documents.items()])


def _insert_genomes(db: sqlite3.Connection, tid: int, rows: Rows) -> None:
    for batch in batched(rows.genomes, BATCH):
        try:
            db.executemany("INSERT INTO genome VALUES (?,?,?,?,?)", [(tid, (key := genome_key(a)), split_accession(key)[0], node, (o or [None])[0] or None) for a, node, *o in batch])
        except sqlite3.IntegrityError as error:
            raise ValueError("a genome is listed twice (every accession may appear once)") from error
    for _ in range(MAX_ALIAS_HOPS):  # merged ids move to their replacement, a hop at a time (they may chain)
        moved = db.execute(
            "UPDATE genome SET node = (SELECT new FROM alias WHERE alias.taxonomy = genome.taxonomy AND alias.old = genome.node) "
            "WHERE taxonomy = ? AND NOT EXISTS (SELECT 1 FROM node WHERE node.taxonomy = genome.taxonomy AND node.id = genome.node) "
            "AND EXISTS (SELECT 1 FROM alias WHERE alias.taxonomy = genome.taxonomy AND alias.old = genome.node AND alias.new IS NOT NULL)",
            (tid,),
        ).rowcount
        if not moved:
            break
    db.execute("DELETE FROM genome WHERE taxonomy = ? AND NOT EXISTS (SELECT 1 FROM node WHERE node.taxonomy = genome.taxonomy AND node.id = genome.node)", (tid,))  # unknown and deleted ids


def write_taxonomy(
    path: str | os.PathLike[str],
    rows: Rows,
    kind: str,
    version: str | None = None,
    sources: Sequence[str] = (),
    *,
    fuzzy: bool = True,
    log: Callable[[str], None] | None = None,
) -> dict:
    """Add ``rows`` to the file ``path`` as ``kind:version`` (replacing that taxonomy if it is
    there) and return its entry of :func:`omnitax.sqlite.list_taxonomies`.  ``fuzzy`` adds
    the fuzzy-search index (about a third of the size of a taxonomy of names).  A genome listed
    twice is a ``ValueError``."""
    say = log or (lambda _: None)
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
            raise ValueError(f"{path} is not an omnitax file of this version (layout {found}, expected {SCHEMA_VERSION})")
        db.execute("BEGIN IMMEDIATE")
        _run(db, SCHEMA)
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        replaced = False
        for (old,) in db.execute("SELECT id FROM taxonomy WHERE kind = ? AND version = ?", (kind, version)).fetchall():
            say(f"replacing {kind}:{version}")
            _drop(db, old)
            replaced = True
        tid = db.execute(
            "INSERT INTO taxonomy (kind, version, sources, built, fuzzy, meta) VALUES (?,?,?,?,?,?)",
            (kind, version, json.dumps(list(sources)), time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), int(fuzzy), json.dumps(dict(rows.meta))),
        ).lastrowid
        say("nodes")
        _insert_nodes(db, tid, rows)
        say("names, aliases")
        for batch in batched(rows.names, BATCH):
            db.executemany(
                "INSERT INTO name (taxonomy, node, name, class, lc) VALUES (?,?,?,?,?)",
                [(tid, n, name, cls, name.lower()) for n, name, cls in batch],
            )
        for batch in batched(rows.aliases, BATCH):
            db.executemany("INSERT OR REPLACE INTO alias VALUES (?,?,?)", [(tid, old, current) for old, current in batch])
        live = "EXISTS (SELECT 1 FROM node WHERE node.taxonomy = {t}.taxonomy AND node.id = {t}.{c})"
        db.execute(f"DELETE FROM name WHERE taxonomy = ? AND NOT {live.format(t='name', c='node')}", (tid,))
        db.execute(f"DELETE FROM alias WHERE taxonomy = ? AND {live.format(t='alias', c='old')}", (tid,))
        say("genomes")
        _insert_genomes(db, tid, rows)
        if fuzzy:
            say("fuzzy-search index")
            _fuzzy_index(db, tid)
        counts = [db.execute(f"SELECT count(*) FROM {t} WHERE taxonomy = ?", (tid,)).fetchone()[0] for t in ("node", "name", "alias", "genome")]
        db.execute("UPDATE taxonomy SET nodes=?, names=?, aliases=?, genomes=? WHERE id=?", (*counts, tid))
        db.execute("COMMIT")
        if replaced:  # the old copy's pages would stay in the file for ever
            say("vacuum")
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
