# Database

`omnitax build` and `Taxonomy.save` write one SQLite file that holds any number of taxonomies, each
addressed as `kind:version`. The layout is versioned (`PRAGMA user_version` is `6`); a file of
another layout, or any other SQLite file, is refused with a message. Files are opened read-only
(`mode=ro`, `query_only`), one connection per thread, and a file replaced by renaming another over it
is reopened on the next call.

## Tables

Every table is keyed by `taxonomy`, the row id in `taxonomy`.

```sql
CREATE TABLE taxonomy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,   -- ids are never reused
    kind TEXT NOT NULL, version TEXT NOT NULL,  -- UNIQUE (kind, version)
    provenance TEXT NOT NULL,               -- JSON: {"omnitax": version, "files": [{"source", "size", "sha256", "verified"}]}
    built TEXT NOT NULL, fuzzy INTEGER NOT NULL,
    nodes INTEGER, names INTEGER, aliases INTEGER, genomes INTEGER,
    meta TEXT NOT NULL DEFAULT '{}',                -- JSON tables about the taxonomy (NCBI: divisions, genetic codes)
    genome_sources TEXT NOT NULL DEFAULT '{}',      -- JSON {label: links}, in the order the sources were built
    name_from INTEGER, name_to INTEGER,             -- the ids of the taxonomy's names (they are in rank order)
    ranks TEXT NOT NULL DEFAULT '{}',               -- JSON {rank: nodes}
    name_classes TEXT NOT NULL DEFAULT '{}');       -- JSON {class: names}
CREATE TABLE attrs (taxonomy INTEGER, id INTEGER, json TEXT,       -- one row per distinct attribute set
    PRIMARY KEY (taxonomy, id)) WITHOUT ROWID;
CREATE TABLE node (taxonomy INTEGER, id TEXT, parent TEXT,         -- parent is NULL for a root
    rank TEXT NOT NULL, name TEXT NOT NULL,
    attrs INTEGER,                                                  -- attrs.id, NULL when there are none
    lft INTEGER, rgt INTEGER,                                       -- nested intervals: the subtree of a node is the nodes whose lft is between its lft and rgt; NULL in a cycle
    PRIMARY KEY (taxonomy, id)) WITHOUT ROWID;
CREATE TABLE name (id INTEGER PRIMARY KEY, taxonomy INTEGER, node TEXT,  -- the ids of a taxonomy are in rank order
    name TEXT, class TEXT, lc TEXT,                                 -- lc: normalize(name), for exact and prefix search
    rank TEXT);                                                     -- the rank of the node
CREATE TABLE alias (taxonomy INTEGER, old TEXT, new TEXT,           -- new is NULL for a deleted id
    PRIMARY KEY (taxonomy, old)) WITHOUT ROWID;
CREATE TABLE genome (taxonomy INTEGER, accession TEXT,              -- upper case, without RS_/GB_, with the version
    source INTEGER,                                                 -- the label's position in taxonomy.genome_sources
    base TEXT,                                                      -- the accession without its version
    node TEXT, organism TEXT,
    PRIMARY KEY (taxonomy, accession, source)) WITHOUT ROWID;
CREATE INDEX node_by_parent ON node (taxonomy, parent);
CREATE INDEX node_by_lft ON node (taxonomy, lft);
CREATE INDEX name_by_lc ON name (taxonomy, lc);
CREATE INDEX name_by_rank ON name (taxonomy, rank);
CREATE INDEX name_by_node ON name (taxonomy, node);
CREATE INDEX genome_by_node ON genome (taxonomy, node);
CREATE INDEX genome_by_base ON genome (taxonomy, base);
```

- `name` holds **every** name of a node (class `name` for its own, then synonyms, common names, `unique name`s such as
  `Morus <bird>`, authorities, ...) in the order of rank (see the [design](../project/design.md#consensus-lca-and-translation) on search):
  the id of a name is its rank, best first, so the best names of a prefix are the first ids, and `names()` is
  `ORDER BY id`. `lc` is the name as `omnitax.store.normalize` makes it (case folded, diacritics removed, `-` `_` brackets as
  blanks, quotes dropped); queries are normalised alike. One index (`name_by_lc`) serves exact and prefix search. Attributes live in
  `attrs` once per distinct set: NCBI has thousands of sets for three million nodes, and a reader
  loads them in one query.
- `alias` maps merged ids to their replacement and deleted ids to `NULL`. Genomes whose node was
  merged are moved on saving (through a chain of merges, at most 100 steps); genomes of unknown or
  deleted nodes are dropped.
- A genome is stored under its full accession (`GCF_000005845.2`; GTDB's `RS_`/`GB_` prefix is removed, the
  case is upper), so the versions of an assembly and its `GCA_` and `GCF_` accessions are different genomes.
  A source lists an accession once, several sources may list it (on different nodes, too); writing the same accession
  twice for one source is an error (the write fails, the file stays as it was). `base` is the
  accession without its version, for looking up all versions of a number; how a query picks among them is
  one rule in `omnitax.store.match_genome`, not part of the file.

## Word and trigram indexes

Each taxonomy has `ftN`, named after its id `N`: an FTS5 index of the words of all names except authorities, with the id of the
name as rowid, which is its rank, so it yields names best first (how word starts, long prefixes and substrings are answered).
With `fuzzy` (the default) it also gets `fwN` (the vocabulary of those words) and `fgN` (a trigram index of the vocabulary). A
substring query expands its longest word to the vocabulary words that contain it; a fuzzy query corrects each of its words against
the vocabulary (shared trigrams, then edit distance), finds the names that contain the corrected words and ranks them by
similarity to the whole query. `Taxonomy.save(path, fuzzy=False)` leaves out `fwN` and `fgN` (about 5 % of an NCBI file):
substring search then behaves as prefix search and fuzzy search is an error; `ftN` stays.

## Writing

`write_taxonomy` (behind `Taxonomy.save` and `omnitax build`) adds a taxonomy in **one transaction**:
a taxonomy of the same `kind:version` is deleted in the same transaction, so a failure leaves the
file as it was, and readers see the old or the new taxonomy, never half of one. A file that does
not exist yet is written next to its path (`.part`, without a journal, much faster) and renamed into
place, so a failed first build leaves nothing. After a **replacement** the file is
`VACUUM`ed, so it shrinks to what it holds (this needs free disk space of about the file's size and
holds the write lock for a while; adding a new taxonomy needs neither).
