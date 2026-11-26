# Database

`omnitax build` writes one SQLite file. Its layout is versioned: `info.schema` is `1`, and
`TaxDb` refuses a file of another version with a message to rebuild it. The file is opened
read-only (`mode=ro`, `query_only`), one connection per thread, and a file that was replaced by a
new build (another inode or mtime) is reopened on the next call.

## Tables

```sql
CREATE TABLE node (
    taxid INTEGER PRIMARY KEY,
    parent INTEGER NOT NULL,            -- the root is its own parent
    rank TEXT NOT NULL,
    name TEXT,                          -- the scientific name
    unique_name TEXT,                   -- "Bacteria <bacteria>" where NCBI makes it unique
    embl_code TEXT,
    division_id INTEGER,
    genetic_code_id INTEGER,
    mito_genetic_code_id INTEGER,
    plastid_genetic_code_id INTEGER,
    hydrogenosome_genetic_code_id INTEGER,
    genbank_hidden INTEGER,
    hidden_subtree_root INTEGER,
    specified_species INTEGER,
    comments TEXT
);
CREATE TABLE name_class (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE name (
    id INTEGER PRIMARY KEY,
    taxid INTEGER NOT NULL,
    name TEXT NOT NULL,
    name_lc TEXT NOT NULL,              -- casefolded, for exact and prefix lookups
    class_id INTEGER NOT NULL
);
CREATE TABLE unique_name (
    name_lc TEXT NOT NULL,
    taxid INTEGER NOT NULL,
    unique_name TEXT NOT NULL,
    name_id INTEGER NOT NULL
);
CREATE TABLE merged (old INTEGER PRIMARY KEY, new INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE deleted (taxid INTEGER PRIMARY KEY) WITHOUT ROWID;
CREATE TABLE division (id INTEGER PRIMARY KEY, code TEXT, name TEXT);
CREATE TABLE genetic_code (
    id INTEGER PRIMARY KEY,
    abbreviation TEXT,
    name TEXT,
    amino_acids TEXT,
    starts TEXT
);
CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
```

Indexes: `node(parent)`, `name(taxid)`, `name(name_lc)`, `unique_name(name_lc)`.

## Fuzzy-search index

Unless built with `--no-fuzzy`, the file also holds the tables behind fuzzy search: `name_words`
(an FTS5 index of the names of the searchable classes: scientific name, synonym, genbank synonym,
equivalent name, common name, genbank common name, blast name), `name_vocab`, `word` (the
vocabulary: words of three letters or more that are not only digits) and `word_trigram` (an FTS5
trigram index of those words). `info.fuzzy` says whether they exist.

## `info`

`info` holds `schema`, `source` (the taxdump URL, or the file name of a local one), `source_date`
(the taxdump's modification date), `built_at`, `fuzzy`, and the counts `taxa`, `names`, `merged`
and `deleted`. `TaxDb.info()` returns these, with the `division` and `genetic_code` tables added as
`divisions` and `genetic_codes`.

## What is not kept

NCBI's `inherited` flags (the values are already filled in), citations, hosts and type material.
