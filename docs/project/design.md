# Design

omnitax reads biological taxonomies (NCBI, GTDB, SILVA, Greengenes, Open Tree,
custom) and answers the same questions about all of them, whether the taxonomy
was just parsed into memory, sits in a SQLite file, or lives on a server.
The aim is lean code: one algorithm layer on top of three small storage
backends.

## Layers

```
 Taxon / Taxonomy            algorithms, written once (pure Python)
 ──────────────────────────────────────────────────────────────────
 Store protocol              a few batched primitives
 ──────────────────────────────────────────────────────────────────
 MemoryStore | SqliteStore | RemoteStore
 ──────────────────────────────────────────────────────────────────
 loaders (ncbi, gtdb, silva, greengenes, ott, custom)  → rows
```

* **Loaders** (`omnitax.loaders`, `omnitax.load(kind, version, files, cache_dir=, **options)`)
  download (or read local) source files and yield plain rows:
  nodes, extra names, aliases (merged/deleted ids) and genomes.  A loader does
  not know where the rows go.
* **Stores** keep rows.  `MemoryStore` is dicts filled from a loader;
  `SqliteStore` is one file holding any number of taxonomies; `RemoteStore`
  speaks HTTP to `omnitax serve` (URL or Unix socket).  A store implements only
  batched primitives, so a remote call costs one round trip per batch, never
  one per node.
* **`Taxonomy` and `Taxon`** implement everything else (lineages, ranks, LCA,
  consensus, translation, filtering, export) once, against the protocol.

## Identity

* Node ids are strings everywhere (`"562"`, `"g__Escherichia"`).  Methods that
  take ids also accept `int` and `Taxon`.
* A taxonomy is addressed as `kind:version` (`ncbi:2026-11-26`, `gtdb:232`,
  `silva:ssu_138.2`).  `gtdb` alone means the newest version in the store.
* Merged and deleted ids are *aliases*: looking up an old id returns the
  current node (`taxon.id != requested id` tells you it moved).

## Public API

```python
import omnitax

tax = omnitax.load("gtdb", version="232")          # parse into memory
tax = omnitax.open("taxonomy.sqlite", "ncbi")      # a file
tax = omnitax.connect(url="https://…", taxonomy="ncbi")  # a server (or socket=)
tax = omnitax.connect()   # $OMNITAX_DB, $OMNITAX_URL, $OMNITAX_SOCKET, default socket
omnitax.taxonomies("taxonomy.sqlite")                    # what a file holds

t = tax["562"]                 # Taxon; KeyError when unknown; tax.get() → None
t.name, t.rank, t.parent, t.children, t.attrs   # attrs: taxonomy-specific (NCBI genetic codes, specified_species, …)
t.lineage()                    # root … t, as Taxa
t.lineage(ranks=omnitax.STANDARD_RANKS)   # fixed slots, None where missing
t.lineage(root="2")            # cut at an ancestor
t.at("genus")                  # ancestor-or-self at a rank, or None
t.closest(ranks=…, formal=True)            # nearest ancestor-or-self with one of the ranks
t.leaves(), t.descendants()

tax.many(ids)                  # batched lookup
tax.search("escherichia", rank="genus", match="fuzzy")   # "exact" | "prefix" | "substring" | "fuzzy"
tax.of_rank("genus")           # every node of a rank, streamed
tax.meta["genetic_codes"]      # tables about the taxonomy (NCBI: divisions, genetic codes)
tax.genome("GCF_000005845.2")  # accession → Taxon (versioned or not)
tax.lca(ids)                   # = consensus(ids, threshold=1.0)
tax.consensus(ids_or_weights, threshold=0.9, exclude=tax.uninformative)
tax.stats()

other = omnitax.open("taxonomy.sqlite", "gtdb:232")
tax.translate("562", other, threshold=0.9)   # through shared genomes
tax.translate("562", other, top=0.95)        # multitax's top_perc heuristic
tax.translate("562", other, weight="genome", cap=True, top=0.95)   # all of multitax's translate

small = tax.subset(["g__Escherichia"], descendants=True)  # → new in-memory Taxonomy
small = tax.prune(["d__Archaea"]).add("my_node", parent="g__Escherichia", rank="strain")
tax.remove("g__Escherichia")   # one node; its children and genomes move to its parent
small.save("taxonomy.sqlite")      # into a SQLite file (next to other taxonomies)
small.write("tax.tsv", columns=["id", "rank", "name_lineage"])
```

### Store protocol and rows

A taxonomy's data travels as `Rows` (`omnitax.store`): four streams, `nodes`
(`Rec(id, parent, rank, name, attrs)`), `names` (`node, name, class`),
`aliases` (`old, new | None`), `genomes` (`GenomeRow(accession, node, organism)`, the
organism optional) and a small `meta` table (JSON-able, per taxonomy).  Loaders
produce them, `MemoryStore(rows)` takes them in, `Store.rows()` gives them
out again, so every copying edit is a filter over streams and works the same
for any store.  The primitives (all batched, unknown ids left out, aliases
answered with the current node under the id asked):

| primitive | answer |
|---|---|
| `nodes(ids)` | `{id: Rec}` |
| `ancestors(ids)` | `{id: [Rec]}`, root first, the node last |
| `children(ids)` | `{id: [Rec]}` |
| `search(text, rank, match, limit)` | `[Rec]`: exact, then (by `match`) prefix, substring or fuzzy |
| `of_rank(rank)` | every `Rec` of a rank, streamed |
| `meta()` | the taxonomy's metadata tables |
| `genomes(keys)` | `{genome key: node id}` |
| `organisms(keys)` | `{genome key: organism name}` |
| `genomes_under(id)` | `{genome key: node id}` at and below a node |
| `rows()` | everything |

A node of a taxonomy with several top nodes (GTDB, SILVA, Greengenes) hangs
below a synthetic `root`, so every LCA exists.  NCBI's `superkingdom` is
stored as `domain`.

### Genome links between taxonomies

A genome belongs to one node per taxonomy, and a *genome table is just
`accession → node` of that taxonomy*.  Accessions are compared by their
number (`GCF_000005845.2`, `GCA_000005845.1`, `RS_GCF_000005845.2` are one
genome, see `genome_key`), so translation is a join on accessions.  GTDB's
metadata files carry the NCBI taxid of each genome; rather than a second kind
of link, these are *genomes of the NCBI taxonomy*: `gtdb_links(version)`
yields `(accession, ncbi taxid)`, and `load("ncbi", assemblies=links)` (or
`ncbi.with_genomes(links)`) adds them, merged taxids resolved.  `assemblies=True`
streams NCBI's RefSeq and GenBank assembly summaries instead.  No special
cross-taxonomy machinery: one table shape, one join, either direction.

### Read-only views, copying edits

`prune(ids)` removes the nodes and everything below (`keep=True` keeps the
nodes themselves as leaves, which is what multitax's `prune` does); `remove`
takes out one node and re-parents its children, so a tree is never broken.
Subsets and edits keep nodes, extra names, aliases and genomes of what is left.

Every `Taxonomy` is read-only.  `subset`, `prune`, `add` and `remove` return a
new in-memory taxonomy and never change the store they came from, so the same
calls work on a file or a server (subset a remote NCBI into a local tree) and
nothing is ever half-edited.  `save()` writes a taxonomy into a SQLite file.

### Consensus, LCA and translation

One function covers all of them.  Given weighted nodes (a node may appear with
the number of genomes behind it):

* `threshold=t` (default 0.9): the deepest node that strictly more than `t` of
  the weight has as ancestor-or-self.  `threshold=1.0` is the strict LCA.
  With `t=0.5` this is the majority rule used by CAT/BAT.
* `top=p`: multitax's heuristic: keep the most common nodes (ties: the deeper,
  then the smaller id, so the input order never matters) until they cover `p`
  of the weight, then take their LCA.  Giving both `threshold` and `top` is a
  `ValueError`.
* `exclude`: subtrees whose members do not vote (for NCBI: *unclassified
  sequences*, *other sequences*, *environmental samples*;
  `tax.uninformative`).
* `ranks`/`formal`: lift the result to the nearest ancestor-or-self with a
  listed rank, optionally skipping informally named species
  (NCBI `specified_species = 0`).  The result is `None` when nothing at or
  above the consensus has one of the ranks: the signal, in a nearest-taxon walk
  over ever larger clades, to try the next one.

Translation from taxonomy A to B maps a node of A to the genomes under it, the
genomes to their nodes in B (accessions matched with or without version), and
runs the consensus on those.  The same mechanism converts between GTDB
releases.  Accessions are normalised to genome keys (`genome_key`: the digits
of `GCF_000005845.2`) inside the stores; every public method that takes
accessions (`genome`, `with_genomes`, `save`, loaders) accepts raw ones,
`RS_GCF_…`, `GCA_…`, versioned or not.

Which rule works best is measured, not argued.  The leave-out benchmark
([benchmarks/README.md](https://github.com/Abrinca/omnitax/blob/main/benchmarks/README.md):
GTDB r232 genomes with known NCBI taxid, placed into NCBI, standard ranks) shows
that `threshold` beats `top` at equal precision (it never answers "none", and
resolves deeper), and that 0.5 is too eager: leaving out a whole species,
precision is 68 % at 0.5, 81 % at 0.7, **91 % at 0.9** (mean rank still
2.6 of 6, 17 % of answers at genus or below), 93 % at 0.95 and 0.99, where
resolution collapses.  0.9 is the elbow, hence the default.

`translate` adds two orthogonal options, measured by `benchmarks/translate_weights.py`:

* `weight="leaf"` (default) or `"genome"`.  By genome, a heavily sequenced species decides for its
  genus (GTDB *Pseudomonas* 214.1 → NCBI *P. aeruginosa*).  By leaf, every node of the source subtree
  that holds genomes votes with weight 1 in total, split equally among its genomes (fractional weights;
  ties stay deterministic, and comparisons carry a relative slack of 1e-9 so that 1/3 + 1/3 + 1/3 is not a
  coin toss).  Rank-free, so it works for any taxonomy pair; for one leaf it equals genome weighting.
  Genomes sit on the node they are attached to, which is a leaf in GTDB and mostly in NCBI.
  Genomes whose target node falls under `exclude` are dropped before the weights are split, so a leaf's
  vote is shared only among its voting genomes, and a leaf left with none contributes nothing.
* `cap=False` (default) or `True`: never answer finer than the source, compared on `STANDARD_RANKS`
  (a non-standard source counts as its nearest standard ancestor; a finer result is lifted to the nearest
  ancestor whose own rank is standard and at most the source's; with no standard rank in either lineage
  nothing is capped).  multitax's translation is `weight="genome", cap=True` with `top=`.

`consensus` has neither (its weights are the caller's, and it has no source node).  In the benchmark leaf
weighting is a small gain (leave-one-species-out at 0.9: precision 90.8 → 91.6 %, yield 2.13 → 2.09) and
the cap trades resolution for precision (93.1 %, yield 2.01; leaf+cap 93.8 %, yield 1.97); the table is in the
benchmark README.  The default is `leaf`, no cap.

**Details.** `consensus` and `translate` take `details=True` and then return a `Placement(taxon, support,
total, votes)` (one mechanism: both call `_consensus`, which returns the answer and every vote as lineage
ids, and `_placement` turns that into the object): `support` is the weight at or below the *final* taxon
(after the rank lift and the cap), `total` the voting weight, `votes` the whole input distribution as
`(Taxon, weight)`, heaviest first; for `translate` that is multitax's `translate(counts=True)`.  The default
return stays the taxon, so nothing is built (no extra lookup) unless asked.

**Search** has one parameter, `match`: `exact`, `prefix` (default), `substring`, `fuzzy`; each finds what
the one before finds and then more, each node once, best first, so they nest cleanly (replacing `fuzzy=`).
On SQLite, substring uses the vocabulary trigram index to expand each word of three letters or more to the
words that contain it, the word index to find names with those words, and `instr` to check the rest;
shorter words (or a taxonomy saved without the index) are scanned.

**Genomes** may carry an organism name (NCBI assembly summaries, GTDB `ncbi_organism_name`).  `genome()`
still returns the Taxon; `genomes(accessions)` is the batched form returning `Genome(taxon, organism)`;
the store has a separate `organisms(keys)` primitive, so translation never pays for names.

**GTDB `representatives=True`** is a load option: the taxonomy keeps all its nodes but only the species-
representative genomes (`gtdb_representative` of the metadata files).  multitax's `convert` uses exactly
those genomes of the *source* release and looks them up in the target's full genome table, which is
`old.translate(clade, new)` with `old` loaded with representatives.  multitax returns the set of target
nodes of the clade's rank; `details=True` gives that set with weights.

**Metadata** (`Rows.meta`, `Taxonomy.meta`, the `meta` column of the `taxonomy` table, `GET
/{taxonomy}/meta`): NCBI's division and genetic code tables, with ids as strings (JSON); a node's attrs
hold the ids, so a genetic code is `tax.meta["genetic_codes"][str(t.attrs["genetic_code"])]`.  No NCBI
specific property on `Taxon`: it stays generic.  SQLite layout version 3 (genome organism, meta).

**Not done:** multitax's `latest` column of `write`: for a node of the taxonomy it is the node itself
(merged ids are aliases, which `many` resolves), so the column would only repeat `id`.

## SQLite file

One file, many taxonomies, addressed as `kind:version` (a bare `kind` is the newest version; no
name is fine for a file with one).  Every table is keyed by the taxonomy's row id.  Full layout in the
[database reference](../reference/database.md).

| table | content |
|---|---|
| `taxonomy` | id, kind, version, sources, built, fuzzy, counts, meta (JSON) |
| `attrs` | taxonomy, id, JSON: one row per *distinct* attribute set |
| `node` | taxonomy, id, parent, rank, name, attrs (an `attrs.id`) |
| `name` | taxonomy, node, name, class, lowercase name: **every** name, the node's own first (class `name`) |
| `alias` | taxonomy, old id, new id (NULL: deleted) |
| `genome` | taxonomy, key (the accession's number), node, organism (optional) |

Deviations from the first sketch: attributes are interned in `attrs` (NCBI's attribute JSON
would have been 400 MB of 1.1 GB; now it is a few thousand rows), and `name` holds the primary names
too, so one index serves exact, prefix and synonym search and `Taxon.names` is one query.  The fuzzy
index (FTS5 words, vocabulary, trigrams) is per taxonomy, in tables named after its id.

Reads: one read-only connection per thread; `ancestors`, `children` and `genomes_under` walk the tree one level per query for all ids
at once (measured faster than a recursive CTE per id and sharing work between lineages); the
`node_by_parent` index is forced (`INDEXED BY`) because without `ANALYZE` the planner scans the
taxonomy for `children`.

Writes: one transaction per taxonomy, replacing an existing `kind:version` inside it.  A new file is
written as `FILE.part` without a journal and renamed; an existing file keeps its rollback journal
and takes the lock only for the commit, and is `VACUUM`ed afterwards when a taxonomy was replaced.  Indexes exist before the insert (random inserts, still fast:
NCBI in about 35 s).

## Server

`omnitax serve FILE` serves every taxonomy in the file.  A `Catalog` (the file, stores opened on
demand and found again when taxonomies are added or replaced) lives in `app.state.catalog`, so
`taxonomy_routes()` can be mounted anywhere.  Endpoints mirror the store protocol and are batched:
`GET /taxonomies` (with the batch limit, so `RemoteStore` splits to it), `POST /{taxonomy}/nodes`,
`/ancestors`, `/children`, `/names`, `/search`, `/genomes`, `/organisms`, `/genomes_under` (capped at 500 000
keys; a client that gets `truncated` refuses and says to translate locally) and
`GET /{taxonomy}/meta`, `GET /{taxonomy}/rank/{rank}` and `GET /{taxonomy}/rows/{nodes,names,aliases,genomes}` as NDJSON (four independent streams, because
`Rows` has four independent iterables; `--no-export` refuses them).  Algorithms run in the client.

`ancestors` answers `{lineages: {id: [ids]}, nodes: {id: record}}`: every node once, since lineages
share most of theirs.  `ancestors(ids, attrs=True)` takes an internal flag: algorithms that only need
ids (consensus, subset, the lineage columns of `write`) pass `attrs=False` and a remote store leaves
the attributes out of the wire (1000 random NCBI taxids: 1.0 MB with, about 0.18 MB without);
`Taxon.lineage` and `closest` keep them.  Local stores ignore the flag.

Rate limit, trusted proxies, privileged tokens, Unix socket mode and clean-up are the first
omnitax's, unchanged; the limit now covers every endpoint except `/` and `/health`.

## Command line

* `omnitax build -o FILE ncbi gtdb:232 silva ...` adds taxonomies to a file (replacing the same
  `kind:version`); modifiers `+assemblies` and `+gtdb:232` add genomes to `ncbi`; `--file KIND=PATH`
  uses local files; `custom:NAME` loads a table.  Files are parsed as streams straight into the file.
* `omnitax list`, `lookup`, `lineage`, `search`, `translate`: queries against a file, a server or
  the environment default (`-t kind:version` picks the taxonomy), TSV with a header.
* `omnitax serve FILE`.

## Not doing

* No mutable shared trees, no lazily built caches to manage (`build_lca`, `build_lineages`):
  lookups are fast enough per backend, and memory keeps parent/child dicts from the start.
* No compatibility layer for multitax or for the previous (NCBI-only) schema or wire format.
* No taxid autocomplete (digits completing ids), no genetic code tables: `search` is about names.
  Genetic codes survive as node attributes.

## Notes

* GTDB releases 80 to 232 all load (taxonomy and metadata); the metadata `accession` and `ncbi_taxid`
  columns are found by header name (their index moves between releases) and only numeric taxids
  count.  Release-to-release translation uses the genomes named in the taxonomy files themselves.
  Measured 214.1 to 232: genera such as *Lactobacillus*, *Bacillus*, *Clostridium* map to themselves
  and back; *E. coli* of 214.1 lands on family *Enterobacteriaceae* at 0.9 (31 % of its genomes
  moved to other 232 species, at 0.5 it gives *Escherichia coli*), which is what the threshold is for.

* Downloads go to a temporary directory that lives while parsing, or into
  `cache_dir` (an existing file is reused; delete it to refresh).  There is no
  separate `output` option.  Assembly summaries are streamed and never stored
  unless `cache_dir` is given.
* Memory: parsing NCBI (3.0M nodes) peaks at 1.5 GB, OTT (4.5M) at about 3 GB.
  Nodes are tuples sharing interned ids and one attribute dict per distinct
  attribute set.
* SILVA's `current/` URL moved to another release; the release-specific
  `release_138_2/` path is used.
* `omnitax.Taxonomy` and `omnitax.Taxon` are the core classes (the NCBI-only ones are gone).
