# Roadmap

Possible future developments, with the context needed to pick them up later.
Decided items move to the changelog when they are done; rejected ideas stay
here under "Decided against" so they are not re-proposed.

## After the first release

- **Platform scope: Linux only until omnitax is near-complete** (see "Later: other platforms").
- **sylphd switch** – sylphd pins omnitax by path today (expected commit in
  a comment); it can move to a real pin on PyPI.
- **A versioning and deprecation policy** before 1.0.

## Open decisions and checks from the first release

- **Re-decide the GTDB → NCBI abstention guard (0.2).** The held-out check
  (tuned on half of the GTDB phyla, judged on the other half:
  `benchmarks/results/translate_weights_heldout.md`) does not select 0.2: the
  criteria pick either no guard (precision ≥ 95 %) or threshold 0.8 with guard 0.5
  (strict precision ≥ 80 %), and the default does about as well on the held-out
  half as the picks do. 0.2 stays as a judgement about single answers; decide
  whether to keep it, move it, or drop abstention, and say so in
  `docs/guides/translation.md` and `consensus.DEFAULTS`.
- **Benchmarks for NCBI → GTDB and for GTDB release → release.** Both use
  `consensus.FALLBACK` (0.9, plain voting, no ladder) with nothing measured.
  NCBI → GTDB is known to answer high when an NCBI species is spread over several
  GTDB species: NCBI *Escherichia coli* (562) gives the family Enterobacteriaceae
  at 0.9 and `s__Escherichia coli` at `threshold=0.5` (NCBI 2026-11-26, GTDB 232;
  `ncbi.translate("562", gtdb, details=True)`). The case is not in a committed
  result: add it to `benchmarks/clades.py`, with the numbers, before quoting
  figures in the docs.
- **A leave-out benchmark with a kingdom ladder.** The measured ladder is GTDB's
  seven ranks, which cannot answer at NCBI's kingdom. The GlobDB run shows how
  many answers would move; precision and recall at kingdom are not measured.
- **A measurement of `cap`.** `cap=True` is documented, its effect on precision
  is not in the current benchmark.
- **The wire format is positional and `API_VERSION` must match exactly.** A
  client refuses a server with another version, and adding a field to a record
  breaks older clients. Decide before 1.0: named fields, or a version range.
- **Migration path for layout changes.** The layout number is a CRC of the DDL
  and a file of another layout is refused; the only path is to rebuild
  (NCBI about 90 s, plus the downloads). A `omnitax migrate` is possible for
  simple changes, not worth it while layouts change.
- **Readers leave `-wal` and `-shm` side files** beside a file they opened. They
  hold nothing that is not in the file, but they surprise people who copy the
  file; closing the last reader could checkpoint and remove them.
- **`--source-url gtdb-links=`** is not supported (the metadata of `+gtdb:` can
  only be given as `--file gtdb-links=`). Either support it or keep the error.
- **NCBI archive dates are validated only at download time.** The nearest-dates
  error comes from the download; a date is not checked earlier (for example when
  the specs are parsed, before anything is fetched).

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
  `benchmarks/` and an entry in `consensus.DEFAULTS` (today only gtdb → ncbi is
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

## Later: other platforms

- **Windows** (deferred, Linux first): CPython has no `socket.AF_UNIX` on
  Windows, so `serve --socket` / `connect(socket=)` cannot work there; `serve
  --tcp 127.0.0.1:PORT` + `connect(url=...)` already work. To do: default
  address falls back to TCP on localhost when Unix sockets are unavailable,
  docs ("on Windows use a file or TCP on 127.0.0.1", optionally a token via
  `headers=`), a Windows CI job. Also macOS and non-x86 architectures.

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
