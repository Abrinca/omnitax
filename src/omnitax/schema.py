"""The layout of a taxonomy file: its DDL, which :mod:`omnitax.dbwrite` runs and :mod:`omnitax.sqlite` reads, and the layout number derived from it."""

from __future__ import annotations

import re
import zlib

_DEFER = "DEFERRABLE INITIALLY DEFERRED"  # foreign keys are checked at the commit: the tables refer to each other (a node to its name, a name to its node)

TABLES = f"""
CREATE TABLE IF NOT EXISTS taxonomy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,                       -- ids are never reused: a taxonomy that is written again has a new one
    kind TEXT NOT NULL, version TEXT NOT NULL,                  -- UNIQUE (kind, version)
    provenance TEXT NOT NULL DEFAULT '{{}}',                    -- JSON {{"omnitax": version, "files": [{{"source", "size", "sha256", "verified"}}]}}: the files the TREE came from
    built TEXT NOT NULL, fuzzy INTEGER NOT NULL,
    nodes INTEGER, names INTEGER, aliases INTEGER, links INTEGER,
    meta TEXT NOT NULL DEFAULT '{{}}',                          -- JSON tables about the taxonomy (NCBI: divisions, genetic codes, `uninformative`: the ids whose members do not vote)
    ranks TEXT NOT NULL DEFAULT '{{}}',                         -- a cache: JSON {{rank: nodes}}, what the node table says
    name_from INTEGER, name_to INTEGER,                         -- the ids of the taxonomy's names (they are in rank order)
    UNIQUE (kind, version));
CREATE TABLE IF NOT EXISTS attrs (                               -- one row per distinct attribute set
    taxonomy INTEGER NOT NULL REFERENCES taxonomy (id) {_DEFER}, id INTEGER NOT NULL, json TEXT NOT NULL,
    PRIMARY KEY (taxonomy, id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS node (
    taxonomy INTEGER NOT NULL REFERENCES taxonomy (id) {_DEFER}, id TEXT NOT NULL,
    parent TEXT,                                                -- NULL for a root (also a node whose parent is no node)
    rank TEXT NOT NULL,
    name INTEGER REFERENCES name (id) {_DEFER},                 -- the node's own name: its row of name (the name is stored once; NULL: no name)
    attrs INTEGER,                                              -- attrs.id, NULL when there are none
    lft INTEGER, rgt INTEGER,                                   -- nested intervals: the subtree of a node is the nodes whose lft is between its lft and rgt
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
CREATE TABLE IF NOT EXISTS alias (                              -- merged ids to their replacement, deleted ids to NULL
    taxonomy INTEGER NOT NULL REFERENCES taxonomy (id) {_DEFER}, old TEXT NOT NULL, new TEXT,
    PRIMARY KEY (taxonomy, old)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS link_source (                        -- where links come from: ncbi-assemblies, gtdb:232, taxonomy
    id INTEGER PRIMARY KEY, taxonomy INTEGER NOT NULL REFERENCES taxonomy (id) {_DEFER}, label TEXT NOT NULL,
    kind TEXT NOT NULL,                                         -- what its keys are (genome, seq, ncbi, ...): one for all the links of a source
    links INTEGER NOT NULL DEFAULT 0,                           -- how many links it has
    provenance TEXT NOT NULL DEFAULT '{{}}',                    -- JSON {{"files": [...]}}: the files the LINKS came from (assembly summaries, GTDB's metadata)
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
"""

#: The secondary indexes by table: a new file gets them after its rows are in (building an index is cheaper than keeping it up to date while inserting).
INDEXES = {
    "node": """
CREATE INDEX IF NOT EXISTS node_by_parent ON node (taxonomy, parent);
CREATE INDEX IF NOT EXISTS node_by_lft ON node (taxonomy, lft);
""",
    "name": """
CREATE INDEX IF NOT EXISTS name_by_lc ON name (taxonomy, lc);
CREATE INDEX IF NOT EXISTS name_by_rank ON name (taxonomy, rank);
CREATE INDEX IF NOT EXISTS name_by_class ON name (taxonomy, class);
CREATE INDEX IF NOT EXISTS name_by_node ON name (taxonomy, node);
""",
    "link": """
CREATE INDEX IF NOT EXISTS link_by_node ON link (taxonomy, node);
CREATE INDEX IF NOT EXISTS link_by_base ON link (taxonomy, base);
""",
}


WORD_INDEX = """
CREATE VIRTUAL TABLE ft{t} USING fts5(lc, content='', detail='none', tokenize='unicode61 remove_diacritics 2');
INSERT INTO ft{t}(rowid, lc) SELECT id, lc FROM name
    WHERE taxonomy = {t} AND class NOT IN (SELECT id FROM name_class WHERE taxonomy = {t} AND name IN ({skip}))
"""  # ``ft``: the words of every name but the authorities, with the id of the name (which is its rank) as rowid

TRIGRAM_INDEX = """
CREATE VIRTUAL TABLE fv{t} USING fts5vocab(ft{t}, 'row');
CREATE TABLE fw{t} (id INTEGER PRIMARY KEY, w TEXT NOT NULL);
INSERT INTO fw{t}(w) SELECT term FROM fv{t} WHERE length(term) >= 3 AND term GLOB '*[^0-9]*';
CREATE VIRTUAL TABLE fg{t} USING fts5(w, content='', tokenize='trigram');
INSERT INTO fg{t}(rowid, w) SELECT id, w FROM fw{t};
CREATE INDEX fw{t}_by_w ON fw{t}(w);
DROP TABLE fv{t}
"""  # ``fw`` (the vocabulary of ``ft``) and ``fg`` (its trigrams), for fuzzy and substring search

SCHEMA = TABLES + "".join(INDEXES.values())


def fingerprint(ddl: str) -> int:
    """A number for DDL text that does not change with its comments and whitespace: only a change of what the DDL says does."""
    return zlib.crc32(re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", ddl)).encode()) & 0x7FFFFFFF


#: ``PRAGMA user_version`` of the layout: derived from the DDL above, so any change of the layout makes the files of the old one be refused
#: at open (``LayoutError``) instead of failing in the middle of a query.  Comments and whitespace of the DDL are not part of it.
LAYOUT = fingerprint(SCHEMA + WORD_INDEX + TRIGRAM_INDEX)


OVERLAY_TABLES = """
CREATE TABLE IF NOT EXISTS overlay_node (
    id TEXT PRIMARY KEY,
    parent TEXT,                                                -- NULL when parent_set=1 makes a root; ignored when parent_set=0
    parent_set INTEGER NOT NULL DEFAULT 1,                      -- 1: parent given (NULL = root); 0: leave existing parent unchanged
    rank TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    parent_name TEXT NOT NULL DEFAULT '',
    attrs TEXT NOT NULL DEFAULT '{}'
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS overlay_link (
    key TEXT NOT NULL,
    source TEXT NOT NULL,
    base TEXT NOT NULL,
    node TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'genome',
    name TEXT NOT NULL DEFAULT '',
    attrs TEXT NOT NULL DEFAULT '{}',
    seq INTEGER NOT NULL,
    PRIMARY KEY (key, source)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS overlay_remove (
    id TEXT PRIMARY KEY
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS overlay_uninformative (
    id TEXT PRIMARY KEY
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS overlay_name (
    id INTEGER PRIMARY KEY,
    node TEXT NOT NULL,
    name TEXT NOT NULL,
    lc TEXT NOT NULL,
    fallback INTEGER NOT NULL DEFAULT 0                         -- 1 when overlay_node.name was empty (lc is normalize(id), used only for new nodes)
);
CREATE INDEX IF NOT EXISTS overlay_node_by_parent ON overlay_node (parent);
CREATE INDEX IF NOT EXISTS overlay_link_by_base ON overlay_link (base);
CREATE INDEX IF NOT EXISTS overlay_link_by_node ON overlay_link (node);
CREATE INDEX IF NOT EXISTS overlay_name_by_lc ON overlay_name (lc);
CREATE INDEX IF NOT EXISTS overlay_name_by_node ON overlay_name (node);
"""

OVERLAY_SEARCH = """
CREATE VIRTUAL TABLE overlay_ft USING fts5(lc, content='', detail='none', tokenize='unicode61 remove_diacritics 2');
INSERT INTO overlay_ft(rowid, lc) SELECT id, lc FROM overlay_name WHERE lc != '';
CREATE VIRTUAL TABLE overlay_fv USING fts5vocab(overlay_ft, 'row');
CREATE TABLE overlay_fw (id INTEGER PRIMARY KEY, w TEXT NOT NULL);
INSERT INTO overlay_fw(w) SELECT term FROM overlay_fv WHERE length(term) >= 3 AND term GLOB '*[^0-9]*';
CREATE VIRTUAL TABLE overlay_fg USING fts5(w, content='', tokenize='trigram');
INSERT INTO overlay_fg(rowid, w) SELECT id, w FROM overlay_fw;
CREATE INDEX overlay_fw_by_w ON overlay_fw(w);
DROP TABLE overlay_fv;
"""

#: ``PRAGMA user_version`` of an overlay SQLite file: derived from the overlay DDL above.
OVERLAY_LAYOUT = fingerprint(OVERLAY_TABLES + OVERLAY_SEARCH)
