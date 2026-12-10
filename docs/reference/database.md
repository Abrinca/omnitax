# Database

`omnitax build` and `Taxonomy.save` write one SQLite file that holds any number of taxonomies, each
addressed as `kind:version`. The layout is versioned by its own text (`PRAGMA user_version` is a CRC of the DDL, `omnitax.schema.LAYOUT`, so it changes whenever the tables or indexes do; comments and white space of the DDL are not part of it); a file of
another layout, or any other SQLite file, is refused with a message.

## Reading and writing: a file is replaced, never modified

**A file is never written in place.** A write (a new file, a taxonomy added or replaced, `Taxonomy.save`) copies the file aside to `FILE.PID.RANDOM.part` (nothing for a new
file), writes into the copy in one transaction, flushes it and renames it over `FILE`. So a file at rest is an ordinary SQLite file (`journal_mode=DELETE`): one file, no `-wal`, `-shm`
or `-journal`, readable by any SQLite client with a plain read-only connection (also from a read-only mount), and nothing is ever locked against a reader. A reader that holds the old
file (a half-read `rows()` stream, a request that began before the rename) reads a complete, consistent old file for as long as it likes, and does not delay a build; the old file goes
when its last connection closes.

A **reader** opens the file `mode=ro`. A store keeps a few connections and lends one to each call; a stream (`rows`, `subtree`, ...) keeps its connection until it ends, whichever thread
asks for the next row. What a store knows of its taxonomy (its row id, the ids of its name classes and link sources, its caches) is a *view* of one file and stays true for the life of
that file. Each call first looks whether the path is still the same file (device, inode and modification time), so a store, and a running `omnitax serve`, follows its path to a new file on
its next call with no restart; calls and streams that began earlier finish on the old file:

- the new file has **no taxonomy of that label**: `KeyError` (a server answers `404`), never an answer from another taxonomy;
- the file is **missing**: `FileNotFoundError`; **not an omnitax file of this layout**: `LayoutError`; any other error of SQLite (a disk error, a corrupt file) is raised as itself, with the
  file's path in its message. Nothing can lock a reader out, so there is no "busy".

A **writer** (`write_taxonomy`, behind `omnitax build` and `Taxonomy.save`):

- **takes turns**: the writes into one directory take an exclusive `flock` on the directory (it leaves no file behind and ends with the process). A second writer logs a warning
  ("waiting for another omnitax build in DIR"), waits for as long as it takes, and then builds on the file the first one published: two builds of one path both land. The lock is held for the whole build,
  so builds into one directory take turns even for different files. Where the file system has no `flock` (some network file systems) a warning says that concurrent builds into the directory are not serialised and the build goes on;
- **copies, writes, renames**: the part is flushed (`fsync`), given the mode of the file it replaces, renamed over `FILE`, and the directory is flushed. The owner of the new file is the writer's
  (it cannot be kept without privileges). A path that is a symlink is resolved first, so `current.sqlite -> ncbi-2026-11.sqlite` keeps pointing at the file that was replaced;
- **is killed**: `FILE` is as it was; a `.part` may remain, and the next write into that path removes it unless the process in its name is alive;
- **refuses a file that is not at rest** (see below), and a file that another program changed during the build (the copy is not renamed over it);
- **needs room** for a second copy of the file unless the file system shares blocks. On the private copy the old taxonomy of the same `kind:version` is deleted first (in a transaction of its own, with the journal off: a journal would keep all its pages in memory), then the new one is written in one transaction, which reuses its pages: the file does not grow when a taxonomy is rebuilt, and does not shrink either.

**Files that are not at rest are refused, for reading and for writing**, with a message that names the file and says what to do. SQLite would otherwise do something to them that nobody asked for:
a file in **WAL mode** (its header says so: the format version bytes at offset 18 and 19 are 2; 0.1.1 and older made all their files so), a **`-journal`** beside the file (a write that was interrupted),
or a non-empty **`-wal`** beside a file that is not in WAL mode (it belongs to another file, and SQLite would replay its pages into this one; this is what is left when a WAL file is deleted and rebuilt
under the same name). One command converts a file of 0.1.1 or older once, without the `sqlite3` program, checkpoints its `-wal` and leaves one file:
`python -c "import sqlite3,sys; sqlite3.connect(sys.argv[1]).execute('PRAGMA journal_mode=DELETE')" FILE`. For a path with no file but a stale `-wal`, delete the side files. An empty `-wal` and a `-shm`
beside a file at rest are ignored by SQLite and by omnitax. The check looks at the names and the header only, so it creates nothing. Files of this version are read by 0.1.0 and 0.1.1, also behind their servers,
which follow the new file by its inode.

## Tables

Every table is keyed by `taxonomy`, the row id in `taxonomy`.

```sql
CREATE TABLE taxonomy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,                       -- ids are never reused: a taxonomy that is written again has a new one
    kind TEXT NOT NULL, version TEXT NOT NULL,                  -- UNIQUE (kind, version)
    provenance TEXT NOT NULL DEFAULT '{}',                    -- JSON {"omnitax": version, "files": [{"source", "size", "sha256", "verified"}]}: the files the TREE came from
    built TEXT NOT NULL, fuzzy INTEGER NOT NULL,
    nodes INTEGER, names INTEGER, aliases INTEGER, links INTEGER,
    meta TEXT NOT NULL DEFAULT '{}',                          -- JSON tables about the taxonomy (NCBI: divisions, genetic codes, `uninformative`: the ids whose members do not vote)
    ranks TEXT NOT NULL DEFAULT '{}',                         -- a cache: JSON {rank: nodes}, what the node table says
    name_from INTEGER, name_to INTEGER,                         -- the ids of the taxonomy's names (they are in rank order)
    UNIQUE (kind, version));
CREATE TABLE attrs (                               -- one row per distinct attribute set
    taxonomy INTEGER NOT NULL REFERENCES taxonomy (id), id INTEGER NOT NULL, json TEXT NOT NULL,
    PRIMARY KEY (taxonomy, id)) WITHOUT ROWID;
CREATE TABLE node (
    taxonomy INTEGER NOT NULL REFERENCES taxonomy (id), id TEXT NOT NULL,
    parent TEXT,                                                -- NULL for a root (also a node whose parent is no node)
    rank TEXT NOT NULL,
    name INTEGER REFERENCES name (id),                 -- the node's own name: its row of name (the name is stored once; NULL: no name)
    attrs INTEGER,                                              -- attrs.id, NULL when there are none
    lft INTEGER, rgt INTEGER,                                   -- nested intervals: the subtree of a node is the nodes whose lft is between its lft and rgt
    PRIMARY KEY (taxonomy, id),
    FOREIGN KEY (taxonomy, parent) REFERENCES node (taxonomy, id),
    FOREIGN KEY (taxonomy, attrs) REFERENCES attrs (taxonomy, id)) WITHOUT ROWID;
CREATE TABLE name_class (                         -- the classes of the names of a taxonomy: name, synonym, authority, ...
    id INTEGER PRIMARY KEY, taxonomy INTEGER NOT NULL REFERENCES taxonomy (id), name TEXT NOT NULL,
    count INTEGER NOT NULL, UNIQUE (taxonomy, name));
CREATE TABLE name (                               -- the ids of a taxonomy's names are in the order of name_pref(): the best first
    id INTEGER PRIMARY KEY, taxonomy INTEGER NOT NULL REFERENCES taxonomy (id), node TEXT NOT NULL,
    name TEXT NOT NULL, class INTEGER NOT NULL REFERENCES name_class (id),
    lc TEXT NOT NULL,                                           -- the name as normalize() makes it
    rank TEXT NOT NULL,                                         -- the rank of the node: denormalised, for filtering names by rank
    FOREIGN KEY (taxonomy, node) REFERENCES node (taxonomy, id));
CREATE TABLE alias (                              -- merged ids to their replacement, deleted ids to NULL
    taxonomy INTEGER NOT NULL REFERENCES taxonomy (id), old TEXT NOT NULL, new TEXT,
    PRIMARY KEY (taxonomy, old)) WITHOUT ROWID;
CREATE TABLE link_source (                        -- where links come from: ncbi-assemblies, gtdb:232, taxonomy
    id INTEGER PRIMARY KEY, taxonomy INTEGER NOT NULL REFERENCES taxonomy (id), label TEXT NOT NULL,
    kind TEXT NOT NULL,                                         -- what its keys are (genome, seq, ncbi, ...): one for all the links of a source
    links INTEGER NOT NULL DEFAULT 0,                           -- how many links it has
    provenance TEXT NOT NULL DEFAULT '{}',                    -- JSON {"files": [...]}: the files the LINKS came from (assembly summaries, GTDB's metadata)
    UNIQUE (taxonomy, label));
CREATE TABLE link (                               -- a key attached to a node
    taxonomy INTEGER NOT NULL REFERENCES taxonomy (id), key TEXT NOT NULL,
    source INTEGER NOT NULL REFERENCES link_source (id),
    base TEXT NOT NULL,                                         -- the key without its version or region: what lookups ask for (store.split_key)
    node TEXT NOT NULL, name TEXT,
    attrs INTEGER,                                              -- attrs.id: what else is known of the link (NULL: nothing), shared with the nodes
    seq INTEGER NOT NULL,                                       -- the order the links came in: Store.rows() gives them back so (TaxonKit's ids depend on it)
    PRIMARY KEY (taxonomy, key, source),
    FOREIGN KEY (taxonomy, node) REFERENCES node (taxonomy, id),
    FOREIGN KEY (taxonomy, attrs) REFERENCES attrs (taxonomy, id)) WITHOUT ROWID;
CREATE INDEX node_by_parent ON node (taxonomy, parent);
CREATE INDEX node_by_lft ON node (taxonomy, lft);
CREATE INDEX name_by_lc ON name (taxonomy, lc);
CREATE INDEX name_by_rank ON name (taxonomy, rank);
CREATE INDEX name_by_class ON name (taxonomy, class);
CREATE INDEX name_by_node ON name (taxonomy, node);
CREATE INDEX link_by_node ON link (taxonomy, node);
CREATE INDEX link_by_base ON link (taxonomy, base);
```

- **Foreign keys** are declared everywhere they hold, all `DEFERRABLE INITIALLY DEFERRED` (left out of the DDL above: a node refers to its name and a name to its
  node, so they are checked at the commit). A build does not enforce them; set `OMNITAX_FOREIGN_KEYS=1` and `write_taxonomy` does (the test
  suite does, and checks `PRAGMA foreign_key_check` of the files it writes). A parent that is no node is stored as `NULL`
  (a root); `alias.new` refers to nodes by id only where it can: it may name a node that is not there.
- **The tree is checked when it is written**: a node listed twice is an error unless the rows are the same (tables made of lineages list their
  ancestors again and again), and a cycle (parents that never reach a root) is an error; both name some of the ids, and the file stays as it
  was. A node that is its own parent, or whose parent is no node, is a root (the second is logged as a warning, with the count and a few
  examples). So `lft` and `rgt` are set for every node.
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

`write_taxonomy` (behind `Taxonomy.save` and `omnitax build`) is described [above](#reading-and-writing-a-file-is-replaced-never-modified): it writes a taxonomy into a part
file in **one transaction**, so a failure (also a tree that is not one, see above) leaves the published file as it was, and readers see the old or the new taxonomy, never half of one.
`Taxonomy.save` of a taxonomy that was built into a temporary file (it holds it alone) to a path that does not exist copies that file (and adds the fuzzy index to the copy if it has
none) instead of writing it again; if the path appeared meanwhile it writes into that file instead.

## Overlay files

An overlay SQLite file (`omnitax.overlay`, `omnitax overlay import`) follows the same file rules — rollback-journal mode, never modified in place, written into `FILE.PID.RANDOM.part` and atomically renamed — with its own `PRAGMA user_version` (`omnitax.schema.OVERLAY_LAYOUT`, the fingerprint of `OVERLAY_TABLES + OVERLAY_SEARCH`). It holds only the overlay's own rows, never the base taxonomy:

```sql
CREATE TABLE overlay_node (
    id TEXT PRIMARY KEY,
    parent TEXT,                            -- NULL when parent_set=1 makes a root; ignored when parent_set=0
    parent_set INTEGER NOT NULL DEFAULT 1,  -- 1: parent given (NULL = root); 0: keep base parent
    rank TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    parent_name TEXT NOT NULL DEFAULT '',
    attrs TEXT NOT NULL DEFAULT '{}'
) WITHOUT ROWID;

CREATE TABLE overlay_link (
    key TEXT NOT NULL,                      -- normalised link_key(kind, key)
    source TEXT NOT NULL,
    base TEXT NOT NULL,                     -- split_key(kind, key)[0]
    node TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'genome',
    name TEXT NOT NULL DEFAULT '',
    attrs TEXT NOT NULL DEFAULT '{}',
    seq INTEGER NOT NULL,
    PRIMARY KEY (key, source)
) WITHOUT ROWID;

CREATE TABLE overlay_remove (id TEXT PRIMARY KEY) WITHOUT ROWID;
CREATE TABLE overlay_uninformative (id TEXT PRIMARY KEY) WITHOUT ROWID;

CREATE TABLE overlay_name (
    id INTEGER PRIMARY KEY,
    node TEXT NOT NULL,
    name TEXT NOT NULL,
    lc TEXT NOT NULL,
    fallback INTEGER NOT NULL DEFAULT 0     -- 1 when overlay_node.name was empty (used only for new nodes)
);

CREATE INDEX overlay_node_by_parent ON overlay_node (parent);
CREATE INDEX overlay_link_by_base ON overlay_link (base);
CREATE INDEX overlay_link_by_node ON overlay_link (node);
CREATE INDEX overlay_name_by_lc ON overlay_name (lc);
CREATE INDEX overlay_name_by_node ON overlay_name (node);
```

`overlay_name` is indexed by `overlay_ft` (FTS5 words), `overlay_fw` (vocabulary) and `overlay_fg` (trigram FTS5), matching the base taxonomy's word and trigram tables so a live `OverlayStore` searches both files with the same rules.
