# Changelog

All notable changes to `omnitax` are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### 0.2.0

A general taxonomy library; the NCBI-only 0.1.0 API (`TaxDb`, `Taxonomy.taxid`, `/taxonomy/*`, the
schema 1 file) is replaced and files must be rebuilt.

#### Added

- `Taxonomy` and `Taxon` over any taxonomy: lineage with rank slots, `at`, `closest(formal=)`, LCA,
  `consensus` (majority `threshold` or `top`, `exclude`, lifting to ranks), `translate` (`weight=` leaf or
  genome, `cap=`) through
  genomes, `subset`, `prune`, `add`, `remove`, `with_links`, `stats`, `write`, `names`.
- Loaders for NCBI, GTDB (80 to 232), SILVA, Greengenes, Open Tree and custom tables
  (`omnitax.load`), with optional assembly and GTDB links as genomes.
- One SQLite file for any number of taxonomies (`Taxonomy.save`, `omnitax.open`,
  `omnitax.taxonomies`), with the fuzzy-search index per taxonomy.
- `omnitax serve` serves every taxonomy of a file with batched endpoints; `RemoteStore` and
  `omnitax.connect(url=|socket=|db=, taxonomy=)` use it.
- Commands `list`, `lookup`, `lineage`, `search`, `translate`; `build` takes specs
  (`ncbi+assemblies`, `gtdb:232`, ...).

- `details=True` on `consensus` and `translate` (a `Placement` with support, total and votes);
  `Taxonomy.genomes` and organism names on genomes (now `name` of a link); `Taxonomy.of_rank`; `Taxon.lineage(root=)`;
  `search(match="exact"|"prefix"|"substring"|"fuzzy")` (replacing `fuzzy=`); `Taxonomy.meta` with NCBI's
  division and genetic code tables; `load(urls=)`; GTDB `representatives=True`; `omnitax genome`;
  SQLite layout 4.
- Genomes are stored under their full accession (`GCF_000005845.2`, `RS_`/`GB_` removed): versions and
  `GCA_`/`GCF_` accessions are different genomes, found by one rule (the accession, else its version, else
  the only stored one; several are ambiguous); `gca_gcf=True` on `genome`, `genomes` and `translate` joins
  the two sources.  A genome listed twice is an error.  `Taxonomy.genome` returns a `Genome`.
- `Taxon.lineage_string()` (GTDB's `d__...;s__...`) and the `lineage_string` column of `write`.
- The HTTP API has an integer `api_version` (`/` and `/taxonomies`); `RemoteStore` refuses another one.
- Ties of `threshold` and `top` are broken alike: the deeper node, then the smaller id.
- `prune(keep=True)` with ids nested in each other keeps only the outer ones as leaves.
- Genome sources: every genome link has a source label (`ncbi-assemblies`, `gtdb:232`, `taxonomy`), nothing is dropped at
  build time, and `genome`, `genomes` and `translate` take `sources` (`other_sources`): a label or labels in order of
  precedence; all sources must agree or the genome is ambiguous.  The build logs the links per source and warns about
  disagreements (stdlib `logging`, logger `omnitax`; `build --log-level`), `omnitax list` shows the sources, `--source` on
  `genome` and `translate`.  SQLite layout 5.
- `search` is autocomplete: word starts (`sapiens`), abbreviated binomials (`e. coli`), ranking (own name before
  synonyms, shorter names, standard ranks), a normalisation shared by names and queries (case, diacritics, whitespace,
  `-` `_` brackets, quotes, `×`), a meaningful trailing space, the matched name and its class (`details=True`, `Match`;
  `Hit` in the stores and over the wire), `classes=` / `--class` (authorities only match exactly by default), `rank=`
  validated and pushed into the query, NCBI unique names (`Morus <bird>`), `Taxonomy.ranks` and `name_classes`.
  Substring needs a word of three letters or more; text is at most 200 characters; empty text finds nothing.
- Provenance: every source file of a build (downloaded or local) is recorded with its URL or path, size and sha256, hashed as it
  downloads; downloads are checked against the checksum NCBI (`new_taxdump.tar.gz.md5`) and GTDB (`MD5SUM.txt`) publish, a
  mismatch fails the build; the version of omnitax that built a file is recorded.  `Taxonomy.provenance`, `omnitax list`
  (`omnitax`, `files` columns) and `list --json`, `/taxonomies`.  SQLite layout 6.
- NCBI versions are dates: `ncbi:2026-11-26` is named by the dump's date (from the dates of its files); `ncbi:YYYY-MM-DD`
  builds that day from NCBI's monthly archive (`new_taxdump_YYYY-MM-01.zip`, from 2018-12-01) or from the current dump,
  and is otherwise an error naming the nearest dates.  Zip archives are read.  Assembly summaries cannot be rebuilt for an old date.
- Nested-interval numbering of the tree (`lft`, `rgt`): the store primitive `subtree(id)` and one-query `links_under`
  replace level by level walks; `GET /{taxonomy}/subtree`; `search(within=)` / `omnitax search --within`.
- Search ranks a standard rank before the length of a name; `--no-fuzzy` now only leaves out the trigram index (fuzzy and
  substring search), the word index (word starts, abbreviations) is always built.
- SQLite layout 7: a `link_source` table (label, kind, links, the provenance of the files its links came from) that `link.source` refers to
  (`Taxonomy.link_sources`); the taxonomy's provenance is that of its tree; a node's own
  name is its row in `name` (`node.name` is its id: the name is stored once); a `name_class` table (`name.class` refers to it,
  the counts are in it); every reference is a declared foreign key (enforced when `OMNITAX_FOREIGN_KEYS` is set, as in the
  tests); a parent that is no node is a root.  A test guards that the ids of the names are in their ranking order.
- A file of a URL is recorded under its URL also when it was found in the `--cache-dir` (with its `path`).
- Names that tie are ordered by node id numerically when it is digits (`9` before `10`) in every store; `annotate` prefixes an added column that clashes with an input header (`omnitax_id`, or `--prefix`) and its summary reads `4 rows, 2 resolved, 1 ids not found, 1 ambiguous`.
- `headers=` on `Client` and `omnitax.connect`, and a repeatable `--header "Name: value"` on the commands that talk to a server: sent with every request (streams and retries too), replacing a default of the same name (`User-Agent`); the values are never logged or shown in errors.
- Faster `translate` of large clades (d__Bacteria of GTDB 232 to NCBI: 10.1 s to 6.9 s, peak memory 760 MB to 440 MB): accessions are matched in batches
  keeping only the node, a lone link skips the sort, exclusions are checked per node, a Placement reuses the fetched lineages.
- `links_under` is streamed (`GET /{taxonomy}/links_under?id=`, NDJSON): remote `translate` works at any size, the 500 000
  cap and its `truncated` error are gone.
- `Placement.support`, `total` and the vote weights are rounded to 12 significant digits (no more `187784.99999999988`).
- Documented: genome links may carry merged taxids (moved to the current node) or deleted ones (dropped).
- `prefix=` on `Client` and `omnitax.connect` (`--path-prefix` on the commands): the path a server's routes are mounted under,
  also for a socket; on a URL it comes after the URL's own path. `$OMNITAX_TAXONOMY` is the fallback of `connect(taxonomy=)` for every address.
- `omnitax.LayoutError` (a `ValueError`, with `path`, `layout`, `expected`) for a file of another layout, from `open`, `taxonomies` and `save`.
- **Abstention** in the consensus core: `min_informative=f` on `consensus` and `translate` (`--min-informative`): votes on informal species ("Xanthomonadaceae bacterium") are lifted to
  their nearest formal ancestor, the votes on the proper ancestors of a node abstain there, and the weight left must be at least `f` of all the weight (a guard against thin evidence).
  `Placement` has `abstained`, and its `total` is the weight that did not abstain at the answer. **On by default (`min_informative=0.2`; `False` turns it off; `top=` has none and ignores it)**: the benchmark picked 0.2 (at the same threshold it raises precision and recall at every rank).
- The benchmarks score a prediction against the truth lifted to its nearest formal ancestor (correct, consistent-but-deeper, wrong), and report precision and recall per rank; `translate_weights.py` evaluates
  thresholds, weights and abstention in numpy (2.5 minutes for 48 configurations on 440 000 queries).
- `STANDARD_RANKS` is now `GTDB_RANKS` (GTDB's seven ranks, which also define `lineage_string()`'s format; not a universal ladder, every function takes `ranks=`), and `cap=` takes a ladder of ranks.
- `translate` takes `threshold` and `min_informative` from a table by (source kind, target kind) (`omnitax.core.DEFAULTS`, with `FALLBACK` for the rest; `Taxonomy.defaults_for(other)`): the signature defaults are `None`
  and `min_informative=False` is the off value. Only GTDB 232 → NCBI was measured (0.9 / 0.2); the other conversions use the same values, documented as unmeasured.
- **Links** generalise genomes, so that other taxonomies become pure additions: a link attaches a key to a node, and every key has a *kind* with its own matching rule in one place
  (`genome`: assembly accessions as before; `seq`: INSDC sequence accessions with or without a region `ACC.start.stop`, an accession standing for its regions as a genome's number for its versions; a taxonomy
  kind such as `ncbi`: the same key).  Every taxonomy carries the implicit keys `<kind>:<id>` for its own nodes (merged ids reaching their current node), so an OTT-like taxonomy whose nodes list NCBI taxids translates to NCBI
  and back through the same vote; `translate(via=)` chooses the kinds, by default every kind the two share.  Renamed: tables `genome`/`genome_source` to `link`/`link_source` (the kind is a column of the source), `GenomeRow`/`GenomeSource` to
  `Link`/`LinkSource`, `Genome` to `Linked(key, taxon, name, source, kind)`, `Rows.genomes`, `with_genomes`, `genome_sources`, the store primitives `genomes`/`genomes_under` and the endpoints `/genomes`, `/genomes_under`,
  `rows/genomes` to `links`/`links_under` (`POST /{taxonomy}/links` takes a `kind`), the `list`/`/taxonomies` fields to `links` and `link_sources`.  New: `Taxonomy.link`, `links`, `link_kinds`; `omnitax link --kind`, `translate --via`, `annotate --by link --kind`.
  Files written before this change must be rebuilt (the layout number is not bumped before the first release).
- `omnitax build` refuses two specs of one taxonomy (`ncbi+assemblies gtdb:232 ncbi+gtdb:232` built NCBI twice and the second silently replaced the first, losing the assembly links), before anything is downloaded, and suggests the combined spec
  (`ncbi+assemblies+gtdb:232`); replacing a taxonomy of a file says what it had (a warning with the link sources and their counts when it had any). The README and quickstart examples had the same mistake. `--db` of a directory or of a file that is not an omnitax file is a clear error
  (it was a bare "disk I/O error"), a file given as an argument (`omnitax list FILE`) is hinted as `--db FILE`, and every command's usage leads with `--db FILE`, whose help says it reads a local file without a server.
- `omnitax translate` has the options of the Python call: `--ranks RANK,...|gtdb` (the lift to a ladder of ranks; there is no default, `gtdb` is the seven ranks domain to species), `--exclude ID,...|uninformative` (repeatable; `uninformative` is the target's own list) and `--formal`,
  next to the `--weight`, `--cap`, `--threshold`, `--top`, `--min-informative`, `--via`, `--source`, `--to-source` and `--gca-gcf` it had. Without `--ranks --exclude` the command gave *Gammaproteobacteria* for GTDB's *Arenimonas* where Python with `ranks=` gave *Arenimonas*: use `--ranks gtdb --exclude uninformative` for NCBI as the target, as the benchmark did.
- **`Taxonomy.add()` and `Taxonomy.remove()` are gone**: `apply(overlay, nodes=[...], links=[...], remove=[...], uninformative=[...])` and the overlay files are the one way to edit a taxonomy (one rebuild for any number of edits).
  Port: `add(id, parent, name, rank, **attrs)` is `apply(nodes=[{"id": id, "parent": parent, "name": name, "rank": rank, **attrs}])` (`"parent": None` makes a root). `remove(id)` moved the node's children and links to its parent;
  `apply(remove=[id])` is stricter: a node with children is an error unless the same call gives them another parent (`nodes=[{"id": child, "parent": up}]`, or `None` for roots), and the links of a removed node are dropped unless
  the same call re-links them (`links=[{"key": ..., "node": up, "source": ...}]`). Another difference: `add()` refused an id that exists, an `apply` row with an existing id changes that node (idempotent).
- **Real-data test subsets.** `scripts/make_test_data.py` cuts small, consistent subsets of the real sources into `tests/data/real/` (229 KB: NCBI new_taxdump 2026-11-26 with its merged and deleted ids, homonyms, informal species,
  the assembly summary rows of the genomes; GTDB r232 and r226 for Escherichia, Pseudomonas, Arenimonas, Ruminococcoides, Thiolapillus, Aenigmatarchaeales, Woesearchaeales, UBA920, Micavibrionaceae; SILVA 138.2, Greengenes2 2024.09, Open Tree 3.7.3, ictv-taxdump;
  the real gtdb-taxdump R232 ids), with a README (sources, sha256 of the full files, licences) and `tests/test_real_data.py` (28 tests, 0.6 s): every loader offline, the translations of the named clades with and without abstention,
  merged ids, unique names, link attributes, and the taxdump ids against the real release (all but the one species a collision with a taxon outside the subset moved).
- **`uninformative` is metadata, not a constant.** `meta["uninformative"]` is what `Taxonomy.uninformative` reads (empty when a taxonomy declares none); the NCBI loader writes `12908`, `28384`, `48479` there (a dump of another origin, such as gtdb-taxdump, does not),
  and an overlay extends it (`uninformative.tsv`, `apply(uninformative=[...])`). `core` has no NCBI constant left. Fix found on the way: an excluded node is judged on the whole lineage, so lifting an informal species to its formal ancestor no longer takes it out from under `exclude=`.
- `save()` of a temporary taxonomy without the fuzzy index adds it to the copy (`VACUUM INTO`, then the trigram index from the word index's vocabulary): `load("ncbi").save(path)` 6.3 s, 65.6 s for a rebuild. Changes to the taxonomy's own nodes by an overlay (and `remove()`) are one summary warning, each node at DEBUG.
- **No in-memory store; temporary files.** `MemoryStore` is gone: `load`, `subset`, `prune`, `apply`, `add`, `remove` and `with_links` build a SQLite file in a private
  temporary directory (`$OMNITAX_TMPDIR`, else the system's; NCBI's is about 1.2 GB, so mind a RAM-disk `/tmp`) that its `Taxonomy` owns: `close()` removes it, and so does garbage
  collection or the end of the program. `Taxonomy.build(rows, kind, version, provenance, path=None, fuzzy=None)` is the one way to make a taxonomy, `load(..., path=FILE, fuzzy=)` keeps the
  file (`omnitax build` is that), `Taxonomy(store)` reads kind, version and provenance from the store, the temporary file has no fuzzy index unless asked, and `save()` of one copies the file to a new path
  (`VACUUM INTO`) when the `fuzzy` matches. An edit is a rebuild (NCBI about 80 s), so `apply` takes Python data too, `apply(overlay, nodes=[...], links=[...], remove=[...])`,
  for many edits in one rebuild; `add` and `remove` stay, as `apply` of one row. Measured on the real NCBI new_taxdump: temporary file 90.4 s and 1.25 GB before, 80.5 s and 1.18 GB after the
  secondary indexes are created after the bulk insert (file with the fuzzy index 98.3 s, 1.33 GB, to 83.9 s, 1.27 GB); `temp_store = MEMORY` made it slower (138 s) and was not kept. GTDB 232: 7.5 s, 231 MB.
  A record cache in `SqliteStore` (100,000 records, the upper levels every lineage passes through) takes 2,000 `consensus` of 20 GTDB species from 1.14 s to 0.67 s, and 2,000 `lineage_string` from 0.31 s to 0.12 s
  (the dicts did 0.22 s and 0.01 s). The memory search ranking moved to `tests/reference_search.py` as the oracle of the SQL strategies.
- **Layout number derived from the DDL** (`omnitax.schema.LAYOUT`, a CRC of the tables, indexes and index templates), so a file of an older development layout is refused at open with `LayoutError`
  instead of failing in a query. Every file built before must be rebuilt (once).
- **One link vocabulary.** `genome()` and `genomes()`, the `genome` command and `annotate --by genome` are gone: `link()` and `links()` default to the kind `genome`. `Taxonomy.sources` is gone
  (`provenance["files"]` has the files); `write_taxdump(links=)` is `kind=` (`export-taxdump --kind`); `omnitax build --url` and `--header` are `--source-url` and `--custom-header` (they clashed with the
  address options of the other commands). `links()` of the taxonomy's own kind with `sources` or `gca_gcf` is a `ValueError`.
- Fixes: `search(classes=[])` is no filter on a server too (it was a 400); `write(columns=["leaves"])` no longer keeps a list per node (gigabytes on NCBI); `annotate --ambiguous first` is one batched lookup instead of one
  per key, `lookup` two batched calls; the CLI's log handler follows `sys.stderr`.
- Code: `consensus.py` (voting, `Placement`, the per-conversion defaults: `Defaults` lost `measured`, `DEFAULT_THRESHOLD` went), `_majority` split into the plain and the abstaining rule; `links.py` (key rules, `match_link` unfolded into its three
  steps, `as_link`, `checked_links`) and `names.py` out of `store.py`, whose name ranking and tree numbering moved next to their only user, `dbwrite.py`; `read_overlay` has one reader per file kind. Sources: 4,950 lines before, 4,853 after;
  tests 3,523, 3,830.
- **Overlays.** `Taxonomy.apply(overlay)` and `omnitax build --overlay DIR` (repeatable) add, change and remove taxa and links from `nodes.tsv`, `links.tsv`, `remove.tsv` (the `custom` format; declarative, so it applies again to
  every newer dump); everything is checked before anything is written (merged parents followed, deleted or unknown parents, `parent_name` guard against reused taxids, numeric new ids, cycles, orphans), changes to the
  taxonomy's own nodes warn, the files are in the provenance with `"role": "overlay"`. A taxdump of an overlaid NCBI keeps NCBI's taxids and gives the new nodes TaxonKit-style ones, never one of NCBI's. Guide: *Adding your own taxa*.
- Links keep the order they were given in (`link.seq`): a taxonomy saved in a file exports **byte-identical** taxdumps to the one loaded from files (GTDB 232: `nodes.dmp`, `names.dmp`, `taxid.map` same as gtdb-taxdump R232 from both routes). Files built before need a rebuild.
- **Taxdumps.** `Taxonomy.write_taxdump(directory)` and `omnitax export-taxdump` write any taxonomy as NCBI-style files (`nodes.dmp`, `names.dmp`, `merged.dmp`, `delnodes.dmp` and a `taxid.map` of link keys to taxids)
  for Kraken2, KMCP, ganon and TaxonKit.  NCBI's ids stay; other ids are made by a port of TaxonKit's `create-taxdump` (xxHash64 of rank and lower-cased name, root 1, collision handling, genomes as `no rank` nodes): for GTDB 232 loaded
  from its files the `nodes.dmp`, `names.dmp` and `taxid.map` are byte-identical to gtdb-taxdump R232.  The loader kind `taxdump` reads such dumps (gtdb-taxdump, ictv-taxdump, NCBI's) with `taxid.map` as genome links.  Optional extra
  `omnitax[taxdump]` (`xxhash`; a pure-Python xxHash64 gives the same ids).
- **Link attributes.** A link has `attrs` (one JSON dict, interned in the `attrs` table with the nodes'; on the wire, in `Link`, `Linked` and the stores: `links(kind, bases, attrs=True)`).  The `ncbi-assemblies` source stores `refseq_category`,
  `assembly_level`, `version_status`, `genome_rep`, `assembly_type`, `group`, `release_type`, `seq_rel_date`, `relation_to_type_material`, `excluded_from_refseq`, `asm_not_live_date` and `species_taxid` (the file grows 9 %, 2.02 to 2.21 GB; sizes, GC and
  FTP path would add 50 to 90 % and are not kept).
- Guides: *NCBI taxonomy without pitfalls* and *Taxdumps*.
- `omnitax annotate`: appends id, name, rank, lineage, `lineage_string` or a rank (`genus`) of the taxa a column of a table names (by
  id, exact name or genome accession), a batch of rows at a time; `omnitax.annotate.annotate`; `Taxonomy.lookup` and the store
  primitive `by_name` (`POST /{taxonomy}/by_name`): exact names for many texts at once.

#### Removed

- `omnitax.taxdb`, `omnitax.taxonomy`, `Match`, `TaxonNotFound`, the `/taxonomy/*` endpoints, taxid
  autocomplete, genetic code tables.

### 0.1.0

First release: the NCBI taxonomy code of [sylphd](https://github.com/Abrinca/sylphd) (0.8.0),
extracted into a standalone package. Behaviour, the `/taxonomy/*` wire format and the SQLite
layout (schema version 1) are unchanged.

#### Added

- `omnitax.taxdb`: `build_taxdb` turns NCBI's `new_taxdump.tar.gz` into one SQLite file, `TaxDb`
  reads it (lineages, children and descendants, names, exact lookup, prefix, fuzzy and taxid search).
- `omnitax.Taxonomy` / `omnitax.connect()` with `Taxon` and `Match` objects over three backends:
  a file, a Unix socket and an HTTP(S) server. `connect()` without arguments reads `$OMNITAX_DB`,
  `$OMNITAX_URL` and `$OMNITAX_SOCKET`, then the default socket
  `$XDG_RUNTIME_DIR/omnitax.sock`.
- `omnitax.client`: the `httpx` transport (retries on 429/503, path prefixes).
- `omnitax.server`: `taxonomy_routes(catalog)` to mount into a Starlette app, and a standalone app.
  No authentication and no rate limit: a reverse proxy does those (see the `serve` page).
- The `omnitax` command: `build`, `lookup` and `serve` (a Unix socket, TCP or both).
