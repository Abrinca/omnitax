# Roadmap

Possible future developments, with the context needed to pick them up later.
Decided items move to the changelog when they are done; rejected ideas stay
here under "Decided against" so they are not re-proposed.

## Before the first release

- **Final review round**, in this order: technical review (read-only) →
  refactor → prune unnecessary tests → docs correctness check (every page
  against the code; remove claims about unsupported taxonomies, e.g. in
  `docs/guides/python-api.md`; credit get-tax-info next to sylphd and
  multitax).
- **CI/CD, tags, PyPI** – on hold until the owner says so.
- **sylphd switch** – sylphd pins omnitax by path today (expected commit in
  a comment); becomes a real pin once omnitax is on GitHub/PyPI.

## Next: modifying a taxonomy (queued after the taxdump-export round)

Overlays: user changes kept as data, re-applied to every new dump.

- **Declarative, not an operation log**: an overlay says how nodes should be
  (idempotent, order-free, mergeable), not a sequence of add/move/rename.
- **Format = the custom loader's TSV**: `nodes.tsv` (`id parent rank name`
  [+ attribute columns, optional `parent_name` guard]): a new id adds a node,
  an existing id changes it; optional `links.tsv` (`key node kind name`);
  `remove.tsv` (ids) for removals. `#` comment lines allowed. JSON was
  considered and rejected (no comments, not spreadsheet/script friendly, no
  nesting needed).
- **Ids**: never numeric for numeric taxonomies (rejected); docs recommend a
  per-project slug, `<slug>:<id>` (e.g. `abrinca:mag7`), same namespace style
  as cross-reference keys. Taxdump export gives them stable integer taxids
  (gtdb-taxdump hash).
- **Replay on a newer dump**: merged parents followed; deleted parent or id
  clash → error; `parent_name` mismatch (reused taxid) → error; changes to
  the base taxonomy's own nodes logged as warnings.
- **Atomic**: applied in memory, validated, then written in one SQLite
  transaction (new files via `.part` + rename); the overlay files' sha256 go
  into provenance.
- **API/CLI**: `tax.apply(overlay_dir_or_files)` → new taxonomy;
  `omnitax build ... ncbi --overlay DIR`.

## Taxonomies and translation

- **SILVA ↔ NCBI / GTDB** through `seq` links. SILVA publishes
  `taxmap_slv_*` (sequence → SILVA node) and `ncbi/taxmap_embl-ebi_ena_*`
  (same sequences → NCBI taxid); GTDB metadata already has
  `ssu_silva_blast_subject_id` (best SILVA hit per genome, with identity).
  Details: research report (scratch/mappings/report.md, not in git) and
  "How SILVA, Greengenes2 and OTT plug in" in `docs/project/design.md`.
- **OTT ↔ NCBI / GBIF / SILVA** through `sourceinfo` cross-references
  (`ncbi:` on 1.96 M nodes, pinned to NCBI 2019-10-15). One-to-one, no
  voting needed; suggested as the first new pair.
- **Greengenes2 ↔ GTDB / NCBI / SILVA** through the genome and INSDC
  accessions inside its feature ids (2024.09 = GTDB r220). ASVs cannot be
  linked.
- **ICTV (viruses)** – native loader from the Master Species List / Virus
  Metadata Resource (xlsx: `openpyxl` extra or ~50 lines of stdlib
  zipfile+XML); VMR GenBank accessions as `seq` links → ICTV ↔ NCBI.
  Until then, ictv-taxdump releases load through the taxdump reader.
- **GTDB release-to-release aliases** – derive "old GTDB node now means X"
  from shared genomes (what `translate` does) and store them as aliases
  when several releases are in one file. gtdb-taxdump does this with a
  parent-change heuristic.
- **Defaults per conversion** – every new pair gets a benchmark in
  `benchmarks/` and an entry in `core.DEFAULTS` (today only gtdb → ncbi is
  measured).

## Reproducibility

- **`omnitax diff OLD NEW`** – changelog between two versions of one kind in
  the same file (new, deleted, merged, renamed, rank/lineage changes and
  *reused* taxids). NCBI reuses deleted and merged taxids (taxid-changelog:
  REUSE_DEL / REUSE_MER), so resolving an old taxid through merged.dmp can
  silently land on a different taxon. Would let `annotate` / `many()` warn
  instead. ~100 lines over two stores.
- **Status codes in lookups and `annotate`** – report merged / deleted /
  not found / reused explicitly (TaxonKit `lineage -c` style) instead of
  resolving silently.
- **Reproducible RefSeq genome sets** – "complete, reference/representative
  bacterial RefSeq as of DATE" as one query. The assembly-summary columns
  are stored on genome links already; missing: the `_historical` summaries
  (replaced/suppressed assemblies with `asm_not_live_date`, ~55 MB each)
  and a selection function + CLI (~100–150 lines). Open decision: whether
  omnitax publishes full genome lists with `ftp_path` (and thereby owns the
  selection rules, which then need docs and tests against known lists).
- **Filtered accession2taxid** – stream NCBI's `nucl_gb` (2.5 GB) /
  `nucl_wgs` (6.3 GB) / `prot` once and keep only the sequence accessions a
  user passes (e.g. from FASTA headers) as `seq` links. Only needed for
  sequences that are not whole assemblies (nt, single GenBank records,
  Kraken `seqid2taxid`). Loading everything (billions of rows) is out of
  scope.

## Small features

- `lineage_string(fill=True)` – fill empty ranks with
  `unclassified <nearest named ancestor>` (TaxonKit `reformat2`; sylphd had
  its own version).
- `omnitax annotate` extras as they come up.

## Decided against

- **Searching across several taxonomies in one call** – search always runs
  within one taxonomy.
- **Rate limiting and tokens in `omnitax serve`** – belongs to the host app
  or a reverse proxy; clients can send `headers=`.
- **`omnitax.MAJOR_RANKS`** (GTDB ranks + kingdom) – callers pass their own
  `ranks=`; omnitax should not be narrowed to bacteria or to sylphd.
- **pytaxonkit / TaxonKit as a dependency** – a subprocess wrapper around a
  separately installed Go binary; omnitax interoperates through the taxdump
  format instead (reads and writes TaxonKit-style dumps).
- **CAMI profile conversion** – TaxonKit has `profile2cami` and
  `cami-filter`.
- **Standardising the reference genome set itself** – not a taxonomy
  library's job; omnitax can make a selection reproducible, not define it.
