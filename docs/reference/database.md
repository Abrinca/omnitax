# Database

`omnitax build` and `Taxonomy.save` write one SQLite file that holds any number of taxonomies, each
addressed as `kind:version`. The layout is versioned by its own text (`PRAGMA user_version` is a CRC of the DDL, `omnitax.schema.LAYOUT`, so it changes whenever the tables or indexes do); a file of
another layout, or any other SQLite file, is refused with a message. Files are opened read-only
(`mode=ro`, `query_only`), one connection per thread, and a file replaced by renaming another over it
is reopened on the next call.

## Tables

Every table is keyed by `taxonomy`, the row id in `taxonomy`.

```sql
CREATE TABLE taxonomy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,   -- ids are never reused
    kind TEXT NOT NULL, version TEXT NOT NULL,  -- UNIQUE (kind, version)
    provenance TEXT NOT NULL,               -- JSON: {"omnitax": version, "files": [{"source", "size", "sha256", "verified"}]}: the files the TREE came from
    built TEXT NOT NULL, fuzzy INTEGER NOT NULL,
    nodes INTEGER, names INTEGER, aliases INTEGER, links INTEGER,
    meta TEXT NOT NULL DEFAULT '{}',        -- JSON tables about the taxonomy (NCBI: divisions, genetic codes, `uninformative`: the ids whose members do not vote)
    ranks TEXT NOT NULL DEFAULT '{}',       -- a cache: JSON {rank: nodes}, what the node table says
    name_from INTEGER, name_to INTEGER);    -- the ids of the taxonomy's names (they are in rank order)
CREATE TABLE attrs (taxonomy INTEGER REFERENCES taxonomy, id INTEGER, json TEXT,   -- one row per distinct attribute set
    PRIMARY KEY (taxonomy, id)) WITHOUT ROWID;
CREATE TABLE node (taxonomy INTEGER REFERENCES taxonomy, id TEXT,
    parent TEXT,                            -- NULL for a root (also a node whose parent is no node)
    rank TEXT NOT NULL,
    name INTEGER REFERENCES name,           -- the node's own name: its row of name (the name is stored once); NULL: no name
    attrs INTEGER,                          -- attrs.id, NULL when there are none
    lft INTEGER, rgt INTEGER,               -- nested intervals: the subtree of a node is the nodes whose lft is between its lft and rgt; NULL in a cycle
    PRIMARY KEY (taxonomy, id),
    FOREIGN KEY (taxonomy, parent) REFERENCES node (taxonomy, id), FOREIGN KEY (taxonomy, attrs) REFERENCES attrs (taxonomy, id)) WITHOUT ROWID;
CREATE TABLE name_class (id INTEGER PRIMARY KEY, taxonomy INTEGER REFERENCES taxonomy,
    name TEXT NOT NULL, count INTEGER NOT NULL,  -- name, synonym, authority, ...; how many names have it
    UNIQUE (taxonomy, name));
CREATE TABLE name (id INTEGER PRIMARY KEY,  -- the ids of a taxonomy are in rank order
    taxonomy INTEGER REFERENCES taxonomy, node TEXT, name TEXT, class INTEGER REFERENCES name_class,
    lc TEXT,                                -- normalize(name), for exact and prefix search
    rank TEXT,                              -- the rank of the node: denormalised, so that names can be filtered by rank
    FOREIGN KEY (taxonomy, node) REFERENCES node (taxonomy, id));
CREATE TABLE alias (taxonomy INTEGER REFERENCES taxonomy, old TEXT, new TEXT,   -- new is NULL for a deleted id
    PRIMARY KEY (taxonomy, old)) WITHOUT ROWID;
CREATE TABLE link_source (id INTEGER PRIMARY KEY, taxonomy INTEGER REFERENCES taxonomy,
    label TEXT NOT NULL,                    -- ncbi-assemblies, gtdb:232, taxonomy
    kind TEXT NOT NULL,                     -- what its keys are: genome, seq, ncbi, ...  One kind for all the links of a source
    links INTEGER NOT NULL,                 -- how many links it has
    provenance TEXT NOT NULL,               -- JSON {"files": [...]}: the files the LINKS came from (assembly summaries, GTDB's metadata)
    UNIQUE (taxonomy, label));
CREATE TABLE link (taxonomy INTEGER REFERENCES taxonomy, key TEXT,   -- a genome: upper case, without RS_/GB_, with the version; a seq: upper case, with its region
    source INTEGER REFERENCES link_source,
    base TEXT,                              -- the key without its version (genome) or region (seq): what lookups ask for
    node TEXT, name TEXT,                   -- the node, and a name of the key (the organism of a genome), both optional but the node
    attrs INTEGER,                          -- attrs.id: other fields of the link as JSON (an assembly's level, category, ...), NULL for none; interned with the nodes' sets
    seq INTEGER,                            -- the order the links were given in; `rows()` returns them in it (TaxonKit's taxids depend on the order of the records, so a file exports the same taxdump as the files it was built from)
    PRIMARY KEY (taxonomy, key, source),
    FOREIGN KEY (taxonomy, node) REFERENCES node (taxonomy, id), FOREIGN KEY (taxonomy, attrs) REFERENCES attrs (taxonomy, id)) WITHOUT ROWID;
CREATE INDEX node_by_parent ON node (taxonomy, parent);
CREATE INDEX node_by_lft ON node (taxonomy, lft);
CREATE INDEX name_by_lc ON name (taxonomy, lc);
CREATE INDEX name_by_rank ON name (taxonomy, rank);
CREATE INDEX name_by_class ON name (taxonomy, class);
CREATE INDEX name_by_node ON name (taxonomy, node);
CREATE INDEX link_by_node ON link (taxonomy, node);
CREATE INDEX link_by_base ON link (taxonomy, base);
```

- **Foreign keys** are declared everywhere they hold (`DEFERRABLE INITIALLY DEFERRED`: a node refers to its name and a name to its
  node, so they are checked at the commit). A build does not enforce them; set `OMNITAX_FOREIGN_KEYS=1` and `write_taxonomy` does (the test
  suite does, and checks `PRAGMA foreign_key_check` of the files it writes). A parent that is no node is stored as `NULL`
  (a root); `alias.new` refers to nodes by id only where it can: it may name a node that is not there.
- `name` holds **every** name of a node (class `name` for its own, then synonyms, common names, `unique name`s such as
  `Morus <bird>`, authorities, ...). **Invariant: the ids of a taxonomy's names are in the order of rank**, the order of
  `omnitax.dbwrite.name_pref` and then `lc`, then the node id (numerically for ids of digits, else as text): the id of a name is its rank, best first, so the best
  names of a prefix are the first ids, `names()` is `ORDER BY id` and the word index yields names best first
  (`tests/test_sqlite.py` checks it of every taxonomy it writes). `name_from` and `name_to` bound them.
- A node's own name is **a row of `name`** (class `name`), `node.name` is its id: the name is stored once, and a node is
  read with one more primary key lookup (`LEFT JOIN name o ON o.id = n.name`). The row exists for any non-empty name, also one that
  `lc` makes empty.
- `name_class` holds the classes of a taxonomy's names (NCBI: 12 or so) with the number of names of each; `name.class` refers to
  it. A class is a label for a reader (`Match.name_class`, `--class`), the id is the file's business.
- Two columns are **caches of what other tables say**, kept for speed: `name.rank` (the rank of the name's node, so that a
  search can filter names by rank, through `name_by_rank`, without touching `node`) and `taxonomy.ranks` (`{rank: nodes}`, for validating ranks
  and choosing a plan without counting). They are written with the taxonomy and not updated by anything else.
- `lc` is the name as `omnitax.names.normalize` makes it (case folded, diacritics removed, `-` `_` brackets as
  blanks, quotes dropped); queries are normalised alike. One index (`name_by_lc`) serves exact and prefix search. Attributes live in
  `attrs` once per distinct set: NCBI has thousands of sets for three million nodes, and a reader
  reads each when a record first needs it.
- `alias` maps merged ids to their replacement and deleted ids to `NULL`. Links whose node was
  merged are moved on saving (through a chain of merges, at most 100 steps); links of unknown or
  deleted nodes are dropped.
- A **link** attaches a `key` to a `node`. A genome is stored under its full accession (`GCF_000005845.2`; GTDB's `RS_`/`GB_` prefix is removed, the
  case is upper), so the versions of an assembly and its `GCA_` and `GCF_` accessions are different genomes.
  `link.source` refers to a row of **`link_source`**, one per source of links of a taxonomy, in the order they were built:
  its `label`, the **`kind`** of its keys (`genome`, `seq`, or the kind of a taxonomy: `ncbi`), its number of `links` and the `provenance` of the files the links came from (the tree's are in
  `taxonomy.provenance`; the links of a taxonomy's own table, label `taxonomy`, came with its tree). The kind belongs to the source, not to the row (a source has one kind; a loader with two kinds
  of keys uses two labels), so a lookup of a kind asks `source IN (the sources of that kind)`. A source lists a key once,
  several sources may list it (on different nodes, too); writing the same key
  twice for one source is an error (the write fails, the file stays as it was), and so is a source of two kinds. `base` is the key without its
  version or region (`omnitax.links.split_key`), for looking up all versions of a number or regions of a sequence; how a query picks among them is
  one rule per kind in `omnitax.links.match_link`, not part of the file. **A taxonomy's own ids are links no row stores**: every taxonomy carries
  the implicit key `<its kind>:<id>` for each node, resolved through `alias`.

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
