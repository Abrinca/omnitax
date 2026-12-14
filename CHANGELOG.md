# Changelog

All notable changes to `omnitax` are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.1] - 2026-12-14

Files built with 0.3.0 (and 0.2.0) open as they are, and the wire format version is unchanged.

### Added

- Multi-branch `within` on `Taxonomy.search(within=...)`, `Taxonomy.lookup(names, within=...)`, `annotate(..., by="name", within=...)`, `Store.search`, `Store.by_name`, `POST /{taxonomy}/search`, `POST /{taxonomy}/by_name`, and `--within ID,...` (comma-separated and repeatable) on `omnitax search`, `omnitax lookup` and `omnitax annotate --by name`. Live overlays (`OverlayStore`) support multi-branch `within` on both `search` and `by_name`. The file layout and `API_VERSION` are unchanged: a single `within` id on `search` continues to work against older servers, several `within` ids on `search` against an older server raise `omnitax.Unsupported` (`OlderServer`), and `by_name` with `within` against an older server filters through lineages on the client.

### Fixed

- `omnitax serve --tcp`: pre-bound TCP sockets now set `TCP_NODELAY`, avoiding the 40 ms Nagle / delayed-ACK pause on kept-alive HTTP connections after the first request.
- `Taxonomy.search(..., within=...)` and `Taxonomy.lookup(..., within=...)` no longer send a preliminary `/nodes` request before `/search` or `/by_name`: `within` is validated by the search call itself (1 request instead of 2).
- `SqliteStore.search`: faster prefix and fuzzy searches inside medium subtrees (`1,500` to `60,000` nodes, such as Archaea) when few names match: queries with a 3-letter word use the word/prefix indexes instead of scanning every name in the subtree, multi-tier FTS prefix scans share a single pass, FTS queries filter node membership through a Bloom-filtered `node_by_lft` subquery before joining `node`, and corrected fuzzy vocabulary words are cached per view.
- Small-scope searches (`< 20,000` nodes) across multiple `within` intervals keep the `node_by_lft` index scan instead of scanning all nodes of the taxonomy.
- Live overlays (`OverlayStore`): fuzzy search with `within` or `rank` falls back to matching any query word when an all-words match lies outside the requested scope, matching a materialised file.

## [0.3.0] - 2026-12-10

Overlays move from TSV files to small SQLite files with JSON export and import, and can be mounted live over a read-only taxonomy without rebuilding it. Existing 0.2.0 taxonomy files open as they are, and the wire format version is unchanged.

### Changed

- **Overlays now live in small SQLite files with JSON export and import; TSV overlay files (`nodes.tsv`, `links.tsv`, `remove.tsv`, `uninformative.tsv`) are removed.**
  - `omnitax.overlay`: `write_overlay`, `update_overlay`, `read_overlay`, `export_json`, `import_json`, `to_json`, `from_json`, `materialize`. Only the overlay itself is exported to JSON (never the base taxonomy).
  - Live overlays (`OverlayStore`): `omnitax.open(path, taxonomy, overlay=...)`, `omnitax.connect(db=..., overlay=...)`, `omnitax serve --overlay TAXONOMY=FILE`, and `--overlay FILE` on `--db` CLI query commands (`--to-overlay FILE` on `translate`) mount an overlay SQLite file over a read-only base taxonomy without modifying or rebuilding the base file, and follow both files when either is replaced. `Taxonomy.save()` and `omnitax.overlay.materialize()` write an overlaid taxonomy into a flat SQLite file and replace it atomically.
  - CLI: `omnitax overlay export`, `omnitax overlay import`, `omnitax overlay check`, `omnitax overlay materialize`.

### Fixed

- Search gives the same answer whatever the size of the taxonomy or of the scope. Authorities (`classes=["authority"]`) are found by an exact match and by the start of the name, not by a word inside it or a substring; before, a small taxonomy also found them by a word or a substring, and the full NCBI file with a prefix of 3000 names or more found none. A substring needs a word of three characters or more that is not only digits (`1234` no longer finds `strain 91234` when a rank is given). On the full NCBI file an authority search takes about 0.2 s at most.
- A build no longer fails at the end when two link sources disagree on nodes whose ids contain `=` or `,`.
- `Taxonomy.links(keys, kind=<its own kind>)` accepts a generator of keys (it returned `{}`).
- Overlays: a link of another kind under a source the taxonomy already has (`Taxonomy.apply`), a `parent_name` that does not fit a merged parent or a parent the overlay adds, and an empty `id` in `apply(nodes=[...])` are an `OverlayError` before anything is written.
- Digits that are not ASCII (`²`) are no numbers in a version, a `--column`, a download size, an overlay id or a GTDB taxid (`int()` failed on them).
- A blank line at the end of a `.dmp` file or of OTT's `forwards.tsv` is ignored.
- A source URL with a `?query` gives a file named by its path (so `.gz` is recognised), and the provenance records the URL without its query and fragment.
- `omnitax lookup`, `search` and `lineage` ask the store for the parents and lineages of all rows at once instead of once per row (the output is the same).
- `translate` on a taxonomy with several link sources asks for the links of a source in chunks of 20,000 keys.
- `write_taxdump(ids="hash")` writes the synonyms and other names too, as `ids="keep"` does (GTDB has none: its files are unchanged).

### Added

- `Taxon.parent_id`: the id of the parent without fetching it.
- SILVA ↔ NCBI sequence links: `silva_seq_links(files)` (a `taxmap_slv_*` file, to `silva.with_links(...)`) and `ena_seq_links(files, ncbi)` (the ENA taxmap of the same release, to `ncbi.with_links(...)`; taxids are followed to their current node, and those NCBI does not have give no link and one warning). `translate` between SILVA and NCBI uses the plain rule: no default is entered for `("silva", "ncbi")` or `("ncbi", "silva")` (`experiments/silva_to_ncbi`). Only SSU 138.2 was measured.
- GTDB ↔ SILVA genome links: `gtdb_silva_links(metadata, silva_taxmap, source="gtdb-silva:232", min_identity=None)` links each GTDB genome to the SILVA node of its best SSU BLAST hit (`ssu_silva_blast_subject_id`), for `silva.with_links(...)`. `translate` from SILVA to GTDB uses the plain rule: no default is entered for `("silva", "gtdb")`, because threshold 0.8 failed the pre-registered phylum split (`experiments/gtdb_silva`). Only SILVA 138.2 SSU → GTDB 232 was measured.
- `Taxonomy.roots()` and `POST /{taxonomy}/roots`: the nodes without a parent, in tree order. A new endpoint, so the wire format version is unchanged; an older server answers `404`.
- `Placement.reason` (`details=True`): why there is no `taxon`: `"no votes"`, `"no node of the ranks"` or `"below threshold"`. A new field at the end, so positional use is unchanged.
- A build checks the number of roots against what its kind expects (`NCBI`, `OTT`, `GTDB`, `SILVA`, `Greengenes` each have one): another number logs a warning. Other kinds, and overlays, are not refused.
- Open Tree of Life: the NCBI taxids in `sourceinfo` are links to NCBI, source `ott:VERSION/ncbi`, made by `ott_ncbi_links(files, ncbi, source=...)` (attach them with `ott.with_links(...)`). They are read against an NCBI taxonomy: a retired taxid is followed to its current node (as `ena_seq_links` does), and a taxid that NCBI does not have, or one that two OTT nodes come to, gives no link and a warning. A value that is not a plain integer (`ncbi:abc`, or `ncbi:0562` with a leading zero) gives no link and a warning too. `load("ott")` no longer makes these links, so `ncbi_links=False` is gone. The other kinds of `sourceinfo` (GBIF, IRMNG, WoRMS, Index Fungorum, SILVA) are not loaded.

## [0.2.0] - 2026-11-27

Files built with 0.1.1 or older must be converted once (the error message gives the command), and two translation defaults changed. Clients and servers of 0.1.x work with this version.

### Changed

- **A file is never modified in place.** Every write (a new file, a taxonomy added to a file or replaced in it, `save()`) copies the file aside, writes into the copy, flushes it and renames it over the path. A file at rest is an ordinary SQLite file with no `-wal`, `-shm` or `-journal` beside it; readers are never locked out, and a half-read export does not delay a build. A write into an existing file needs room for a second copy unless the file system shares blocks. WAL, the busy handling and the server's 503-for-busy with `Retry-After` are gone.
- A running `omnitax serve` follows its file to the new one on the next request and releases the old one when its last request ends. Builds into one directory take turns. A symlinked path keeps pointing at the replaced file, the replaced file's mode is kept, and a killed build leaves the file as it was.
- A replaced taxonomy reuses the room of the old one; the file is no longer vacuumed.
- **`translate` between two GTDB releases defaults to threshold 0.8 with `cap=True`** (it was 0.9 without a cap, which answered worse than assuming a taxon kept its name). `Defaults.cap` is new, `translate(cap=None)` follows the conversion's default, `cap=False` and `omnitax translate --no-cap` turn it off. See `experiments/gtdb_release_to_release/summary.md`.
- **GTDB → NCBI `translate` now defaults to abstention guard 0.3 and `cap=True`** (it was `min_informative=0.2` and no cap), by the owner's decision. Strict precision rises (82.24 against 80.01 % leaving a species out, 80.30 against 78.74 % leaving a genome out) and the yield falls by 0.02 to 0.05; a genus clade is never answered by a species. The old behaviour is `min_informative=0.2, cap=False` (`--min-informative 0.2 --no-cap`). See `experiments/gtdb_to_ncbi/summary.md`.
- `benchmarks/` is now `experiments/<slug>/`, each with a `summary.md` (a plain-language summary, then method, results and decision), its scripts and its `results/`; the scripts run as `python -m experiments.<slug>.<script>`. The translation page of the docs keeps the method and the defaults and links to the summaries.
- **Files built with 0.1.1 or older must be converted once.** They are in WAL mode and are refused for reading and writing, with a message that gives the command (it needs no `sqlite3` program and loses nothing): `python -c "import sqlite3,sys; sqlite3.connect(sys.argv[1]).execute('PRAGMA journal_mode=DELETE')" FILE`. Also refused, each with what to do: a `-journal` beside a file, a non-empty `-wal` beside a file that is not in WAL mode, and a path with no file but such a leftover.
- A build is refused, and the file left as it was, if another program changed the file while the build ran. A build that has to wait for another build into the same directory says so and waits as long as it takes; where the file system cannot lock a directory, a warning says builds are not serialised and the build goes on. A build with several specs into an existing file copies the file once per spec.
- `omnitax serve` lets go of a replaced file for all its taxonomies at the next request. A server that gets no request after a rebuild holds the old file until it does.
- `translate(cap=)` defaults to `None` (the conversion's default; it was `False`), and `consensus.Defaults` has a fifth field, `cap`.
- Gone from the modules: `sqlite.is_busy`, `sqlite.BUSY_SECONDS`, `dbwrite.publish`, `dbwrite.BUSY_SECONDS`, `server.RETRY_AFTER`. The wire format is unchanged (`API_VERSION` 1): 0.1.x clients and servers work with this version.

### Added

- `Taxonomy.lineages(ids, ranks=None)` and `Taxonomy.names_of(ids)`: lineages and `(name, class)` lists for many ids in one batch, in input order (`None` for unknown or deleted ids, merged ids followed to the current node).
- `omnitax build gtdb:V+aliases:W` (repeatable): aliases for the names of an older GTDB release that are gone, derived from the genomes both releases have (the node of the same rank that holds more than 0.7 of the weight, from at least two shared genomes; a name that still exists is never aliased). `status`, `lookup` and `diff` use them, and the rule is recorded in `provenance["aliases"]`. The file layout is unchanged.
- GTDB release → release is measured (214.1 → 232, 226 → 232, 232 → 226).

## [0.1.1] - 2026-11-27

Files built with 0.1.0 open as they are, and a 0.1.0 client and a 0.1.1 server (or the reverse) work together for everything 0.1.0 could do.

### Added

- `Taxonomy.status(ids)`: for each id, `current`, `merged`, `deleted` or `not found`, and the taxon it stands for (`Status`). `omnitax annotate --add status` (with `--by id`); the `annotate` summary counts merged and deleted ids; `lookup` and `lineage` note a merged id on stderr (stdout and the exit status are unchanged).
- `omnitax diff` and `Taxonomy.diff()`: new, deleted, merged, renamed, rank and parent changes between two versions of a taxonomy, and reused ids (listed as merged or deleted in the older version, nodes in the newer), streamed (`Change`). Two taxonomies of different kinds are refused. For NCBI 2025-06-01 against 2026-11-01 about 99 in 100 `reused_deleted` ids were never a node in any earlier dump (`benchmarks/results/reused_ids.md`).
- `lineage_string(fill=True)`, `Taxonomy.write(fill=)`, `annotate(fill=)` and `omnitax annotate --fill`: an empty rank before the last named one becomes `unclassified NAME RANK`, the text of TaxonKit's `reformat -F -T` (checked against TaxonKit 0.20.0 on the NCBI test subset; the two differences are in the Python guide). Off by default.
- `omnitax build --source-url gtdb-links=URL` (one per metadata file) downloads the GTDB metadata of `ncbi+gtdb:VERSION`.
- Server: the endpoint `POST /{taxonomy}/aliases` and the store primitive `aliases(ids)`. The wire format version is unchanged. Against a 0.1.0 server only `status` and `annotate --add status` need it and say so before writing anything (`omnitax.Unsupported`).

### Changed

- `omnitax build` checks every NCBI date (`ncbi:YYYY-MM-DD`) before the first download; a date that cannot be a dump is refused without a request, and the error still names the nearest archive dates.
- `--file` and `--source-url` for one kind are refused together.
- Readers no longer leave `-wal` and `-shm` files beside a database: the last connection to close removes them. A file that cannot be written is read as before, read-only media included.
- `Store.rows()` streams nodes in id order.

### Translation benchmarks

No default changed: translation behaves as in 0.1.0. What changed is what is measured and written down.

- **NCBI → GTDB is measured** (`benchmarks/ncbi_to_gtdb.py`; leave-one-genome-out and leave-one-species-out with the GTDB lineage of the hidden genome as the truth, strict and lenient scores, held-out halves of the phyla, 4,800 whole-node and 1,000 leave-out comparisons against `Taxonomy.translate` with 0 mismatches). A rule fixed beforehand did not select any configuration over the plain rule (threshold 0.9, leaf weights, no ladder, no cap), so `("ncbi", "gtdb")` stays on `consensus.FALLBACK`. 87.8 % of the NCBI species are answered at the species rank, 9.9 % at the genus, 1.1 % at the family and 1.3 % higher; NCBI *Escherichia coli* (562) is answered as the family Enterobacteriaceae at 0.9 because 24.8 % of its leaf weight is in another GTDB genus (`results/clades.md`); at 0.7 and below the answer is `s__Escherichia coli`, which the leave-out numbers show is wrong for about a quarter of its genomes. Abstention and `exclude=` do nothing for a GTDB target.
- **The GTDB → NCBI abstention guard was re-decided and stays 0.2**, which the held-out check does not support: the rule picks 0.3 on one half of the phyla and 0.2 on the other half and on the full set (the choice hangs on 0.28 points of strict precision). Abstention itself holds on both halves from phylum to genus.
- **`cap=True` is measured** (new rows `... cap` of `translate_weights.py`): at the GTDB → NCBI default it raises strict precision by 0.8 points leaving a species out and 0.4 leaving a genome out for no yield. It stays off.
- **A kingdom ladder is measured** (`translate_weights.py --ladder kingdom`, `results/kingdom/`): the kingdom of an answer is right for 98.9 % of the answers that reach it, 4 to 5 queries in 100 move from the domain to the kingdom, strict precision falls by 0.25 to 0.36 points. The default ladder stays `GTDB_RANKS`; pass `ranks=("domain", "kingdom", ...)` to use it.
- Every number on the translation page is regenerated or removed; `benchmarks/README.md` commands run as written (`scratch/cache`). `benchmarks/clades.py` has NCBI species translated into GTDB with their vote shares.

## [0.1.0] - 2026-11-27

First release. omnitax began as the NCBI taxonomy code of [sylphd](https://github.com/Abrinca/sylphd) and is now a library for several taxonomies. It is written with LLM coding agents, reviewed by a human, and largely untested in practice; APIs may change before 1.0. Linux only.

### Taxonomies and loaders

- Loaders (`omnitax.load`, `omnitax build SPEC`) for NCBI, GTDB releases 80 to 232, SILVA, Greengenes2, Open Tree, custom tables, and taxdump files (gtdb-taxdump, ictv-taxdump, TaxonKit output). SILVA, Greengenes2 and Open Tree load real files but have had little more checking.
- NCBI versions are dates: `ncbi:2026-11-26` is the current dump, `ncbi:YYYY-MM-DD` is built from NCBI's monthly archive (from 2018-12-01); any other date is an error that names the nearest ones.
- Links attach keys to nodes: `ncbi+assemblies` (NCBI's assembly summaries, with their attributes), `ncbi+gtdb:232` (GTDB's genomes with NCBI taxids), a taxdump's `taxid.map`. Genomes are stored under their full accession; `gca_gcf=True` joins `GCA_` and `GCF_`.
- GTDB `+representatives` keeps only the species-representative genomes.

### Python API

- `Taxonomy` and `Taxon` over any taxonomy: lineages with rank slots, `at`, `closest(formal=)`, `lca`, `consensus`, `lineage_string()`, `lookup`, `many`, `of_rank`, `subset`, `prune`, `with_links`, `stats`, `write`, `save`, `names`, `provenance`.
- `search` is autocomplete: `match="exact"|"prefix"|"substring"|"fuzzy"`, word starts, abbreviated binomials (`e. coli`), `rank=`, `classes=`, `within=`, `details=True`.
- `omnitax.open`, `omnitax.taxonomies`, `omnitax.connect` (a file, a Unix socket or a URL; `headers=`, `prefix=`, `retries=`). `omnitax.LayoutError` for a file of another layout.
- A taxonomy that is loaded, subset or edited lives in a temporary SQLite file (`$OMNITAX_TMPDIR`; NCBI is about 1.2 GB, mind a RAM-disk `/tmp`); `close()` removes it.
- `omnitax.annotate`: append taxa (id, name, rank, lineage, a rank) to the rows of a table.

### Translation and its defaults

- `Taxonomy.translate` maps a node to another taxonomy through shared keys (genomes, sequence accessions, or the ids of the other taxonomy) by a weighted vote. `weight="leaf"` (default) or `"genome"`, `cap=`, `via=`, `sources=`, `details=True` (a `Placement` with support, total, abstained and the votes).
- `consensus` and every conversion that was not measured (NCBI → GTDB, GTDB release → release): threshold 0.9, plain voting, no ranks ladder, nothing excluded.
- GTDB → NCBI, the one measured conversion (GTDB 232 → NCBI 2026-11, bacteria and archaea): threshold 0.9, `min_informative=0.2` (abstention of placeholder votes), `ranks=GTDB_RANKS`, the target's uninformative nodes excluded. Turn off with `min_informative=False`, `ranks=()`, `exclude=()` (command line: `--min-informative off`, `--ranks none`, `--exclude none`). `Taxonomy.defaults_for(other)` shows what applies.
- `top=` is multitax's rule (no abstention). The benchmarks and their results are in `benchmarks/`.

### Files and the SQLite layout

- One SQLite file holds any number of taxonomies (`kind:version`), each with a word index and, by default, a trigram index. The layout number is a CRC of the DDL (comments and white space left out); a file of another layout is refused with `LayoutError`.
- Files are in WAL mode: readers and the one writer do not wait for each other. A new file is written under `FILE.PID.RANDOM.part`, synced and then given its name, so a failed build leaves nothing. Writing a taxonomy is one transaction.
- Nested-interval numbering (`lft`, `rgt`) makes subtree queries one range scan. Foreign keys are declared.

### Server and client

- `omnitax serve` serves every taxonomy of a file on a Unix socket, TCP, or both (extra `omnitax[server]`); `omnitax.server.taxonomy_routes(catalog)` mounts the routes into a Starlette app. No authentication and no rate limit: a reverse proxy does those.
- `RemoteStore` gives the same answers as a file (a conformance test checks it). Endpoints are batched; large answers are NDJSON streams. The wire format is positional and carries an integer `api_version` that the client compares for equality.

### Command line

- `build`, `list`, `lookup`, `lineage`, `search`, `translate`, `link`, `annotate`, `export-taxdump`, `serve`. Query commands take `--db FILE`, `--url`, `--socket`, or the matching environment variables; `--header` and `--path-prefix` for servers behind a proxy.
- `build` refuses two specs of one taxonomy before downloading, and warns when it replaces a taxonomy that had links.

### Overlays

- `build --overlay DIR` and `Taxonomy.apply(overlay, nodes=, links=, remove=, uninformative=)` add, change and remove nodes and links from `nodes.tsv`, `links.tsv`, `remove.tsv`. They are declarative, so they apply again to every newer release, and everything is checked, with file and line, before anything is written.

### Taxdumps

- `Taxonomy.write_taxdump` and `omnitax export-taxdump` write `nodes.dmp`, `names.dmp`, `merged.dmp`, `delnodes.dmp` and `taxid.map` for Kraken2, KMCP, ganon and TaxonKit. NCBI's ids stay; other ids follow TaxonKit's `create-taxdump` recipe (optional extra `omnitax[taxdump]`: `xxhash`).

### Provenance and downloads

- Every source file of a build is recorded with its URL or path, size and sha256, and the omnitax version is recorded. Downloads resume and are checked against the checksum NCBI and GTDB publish; a mismatch fails the build. `omnitax list --json` shows it.

### Known limits

- Only GTDB 232 → NCBI translation is measured; no SILVA, Greengenes2 or Open Tree pair can be translated (no links for them). An NCBI → GTDB answer can come out high (see the translation guide).
- Not supported: native ICTV, GBIF, Catalogue of Life, UNITE, PR2, LTP, RDP, BOLD; export other than taxdump and tables.
- An edit (overlay, `subset`, `prune`) is a rebuild into a new file (NCBI about 80 s). A file of another layout must be rebuilt; there is no migration.
- Readers leave `-wal` and `-shm` files beside the file. `--source-url gtdb-links=` is not supported (use `--file gtdb-links=`). NCBI archive dates are checked only when downloading.
- Linux only; the file must be on a local disk.
