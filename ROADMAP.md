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

- **The GTDB → NCBI abstention guard (0.2) is a judgement.** It was re-decided
  with a rule fixed beforehand (threshold 0.9, leaf weights, leaving a species out:
  the guard with the highest yield among those with a strict precision of at
  least 80 %, to replace 0.2 only if both halves of the phyla and the full set
  agree). Half A picks 0.3, half B and the full set pick 0.2, so 0.2 stays; the
  choice between 0.2 and 0.3 hangs on 0.28 points of strict precision
  (`benchmarks/results/translate_weights_heldout.md`). A second NCBI date or
  GTDB release would show whether a guard between 0.2 and 0.5 is stable.
- **`cap=True` as a default for GTDB → NCBI?** It is measured now: at the
  default it raises strict precision by 0.8 points leaving a species out and 0.4
  leaving a genome out, at no cost in yield (and by much more without abstention),
  but it hides information (nothing finer than the node asked). It is off; decide
  whether it should be on for naming.
- **A benchmark for GTDB release → release.** It uses `consensus.FALLBACK`
  (0.9, plain voting, no ladder) with nothing measured. NCBI → GTDB was measured
  (`benchmarks/ncbi_to_gtdb.py`) and keeps the fallback: nothing beat it on the
  held-out halves. What remains from it is that an NCBI species spread over
  several GTDB species is answered high (NCBI *E. coli* gives the family
  Enterobacteriaceae at 0.9, 87.8 % of species are answered as species): a feature of the
  data, shown by `details=True`, not a setting.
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
