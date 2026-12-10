# Roadmap

Possible future developments, with the context needed to pick them up later.
Decided items move to the changelog when they are done; rejected ideas stay
here under "Decided against" so they are not re-proposed.

## After the first release

- **Platform scope: Linux only until omnitax is near-complete** (see "Later: other platforms").
- **A versioning and deprecation policy** before 1.0.

## Open decisions and checks from the first release

- **The GTDB → NCBI guard 0.3 (with `cap`) is a decision, not a measured optimum.**
  The owner chose it over 0.2: with a kingdom in the ladder the held-out halves
  and the full set all pick 0.3 (`experiments/gtdb_to_ncbi/results/kingdom/translate_weights_heldout.md`),
  but with the seven ranks the rule fixed beforehand picks 0.3 on half A and 0.2 on
  half B and the full set (`experiments/gtdb_to_ncbi/results/translate_weights_heldout.md`).
  Open: a second NCBI date or GTDB release would show whether a guard between 0.2
  and 0.5 is stable, and whether a ladder with a kingdom should be the default
  (NCBI has kingdoms, GTDB none).
- **NCBI → GTDB keeps the fallback** (`experiments/ncbi_to_gtdb`): nothing beat
  it on the held-out halves. What remains from it is that an NCBI species spread over
  several GTDB species is answered high (NCBI *E. coli* gives the family
  Enterobacteriaceae at 0.9; with nothing hidden 87.8 % of species are answered as species, but hiding a genome only 25.7 % of the answers are): a feature of the
  data, shown by `details=True`, not a setting.
- **The wire format is positional and `API_VERSION` must match exactly.** A
  client refuses a server with another version, and adding a field to a record
  breaks older clients. Decide before 1.0: named fields, or a version range.
- **Migration path for layout changes.** The layout number is a CRC of the DDL
  and a file of another layout is refused; the only path is to rebuild
  (NCBI about 90 s, plus the downloads). A `omnitax migrate` is possible for
  simple changes, not worth it while layouts change.

## Taxonomies and translation

- **SILVA ↔ NCBI** (`silva_seq_links` and `ena_seq_links`, SSU 138.2 `seq` links; `experiments/silva_to_ncbi`) and **SILVA → GTDB** (`gtdb_silva_links`, GTDB r232 `ssu_silva_blast_subject_id` as `genome` links; `experiments/gtdb_silva`) have link helpers and measurements; none met the convention for a `DEFAULTS` entry, so they keep the plain rule. Open: `omnitax build` integration for these link helpers, whether a genus-level clade split rather than phylum is the right holdout for SILVA → GTDB, a clade split for SILVA ↔ NCBI, and measuring GTDB → SILVA. Background: SILVA publishes
  `taxmap_slv_*` (sequence → SILVA node) and `ncbi/taxmap_embl-ebi_ena_*`
  (same sequences → NCBI taxid); GTDB metadata already has
  `ssu_silva_blast_subject_id` (best SILVA hit per genome, with identity).
  Details: research report (scratch/mappings/report.md, not in git) and
  "How SILVA, Greengenes2 and the other OTT sources could plug in" in `docs/project/design.md`.
- **OTT ↔ NCBI / GBIF / SILVA** through `sourceinfo` cross-references
  (`ncbi:` on the nodes that carry an NCBI taxid; the NCBI date they were made from is unverified: the 2019-10-15 in older notes is not an archive date). `ott_ncbi_links` builds the NCBI links (`ott:VERSION/ncbi`, attached with `with_links`; see the
  changelog): `link()` / `links()` looks up an exact NCBI taxid in OTT, while `translate` between OTT and NCBI is an unmeasured subtree vote on the plain rule (no `DEFAULTS` entry). The other sources in `sourceinfo` are listed under "Possible
  future releases" below.
- **Greengenes2 ↔ GTDB / NCBI / SILVA** through the genome and INSDC
  accessions inside its feature ids (2024.09 = GTDB r220). ASVs cannot be
  linked.
- **ICTV (viruses)** – native loader from the Master Species List / Virus
  Metadata Resource (xlsx: `openpyxl` extra or ~50 lines of stdlib
  zipfile+XML); VMR GenBank accessions as `seq` links → ICTV ↔ NCBI.
  Until then, ictv-taxdump releases load through the taxdump reader.
- **GTDB aliases in `merged.dmp`** – `gtdb:232+aliases:226` derives "old GTDB
  node now means X" from shared genomes and stores it as an alias, but
  `export-taxdump` does not write these to `merged.dmp` (GTDB's ids are names,
  not numbers; the taxdump export would need a number for each).
- **Defaults per conversion** – every new pair gets an experiment in
  `experiments/` and an entry in `consensus.DEFAULTS` (today gtdb → ncbi and
  gtdb → gtdb are entered; ncbi → gtdb is measured and keeps the fallback).

## Possible future releases: more link sources

Ideas for later releases, not commitments. Each one is taken up when a real
user needs it. None of them is planned for a date.

Open Tree of Life (OTT 3.7.3, the file used in the research) names each of
its nodes in other databases in its `sourceinfo` column. These are the nodes in OTT that carry an id of that database:

| Source | What it is | Needs first |
|---|---|---|
| NCBI (`ncbi`) | NCBI Taxonomy, the taxid of the node | done (`ott:VERSION/ncbi`) |
| GBIF (`gbif`) | GBIF Backbone Taxonomy, a merged list of names for all life | a GBIF taxonomy loaded with its ids as nodes |
| IRMNG (`irmng`) | Interim Register of Marine and Nonmarine Genera, a genus-level register of all life | an IRMNG taxonomy with its ids as nodes |
| WoRMS (`worms`) | World Register of Marine Species, expert-curated marine taxa (AphiaIDs) | a WoRMS taxonomy with its ids as nodes |
| IF (`if`) | Index Fungorum, the register of fungal names | an IF taxonomy with its ids as nodes |
| SILVA (`silva`) | SILVA rRNA sequence database and its taxonomy | `seq` links (sequence accessions) and a SILVA taxonomy |

The `sourceinfo` column also holds labels that are not databases
(`additions-…`, `h2007`, `study713`); a loader must take only the known kinds.

Suggested order:

1. **OTT ↔ NCBI** (`ncbi`): done, see the changelog. It is the pattern for the
   other sources.
2. **SILVA** (`silva`): for microbiome work, where the docs' main audience
   is (GTDB, NCBI, SILVA, Greengenes2). Needs `seq` links and a SILVA
   taxonomy (see the SILVA item above).
3. **GBIF, WoRMS, IRMNG, IF**: only when a user asks for one. Each needs a
   loader for its own taxonomy, its own tests and docs, and a benchmark
   before it becomes a conversion default (CLAUDE.md: defaults are measured).

Why not all at once: each source is a loader to maintain, and upstream
formats and URLs change (one SILVA URL already moved). A source without a
target taxonomy cannot be translated, so the first step for each is a
loader for that taxonomy as well.

Open question: whether the audience is microbiome work only or biodiversity
more broadly. That decides whether GBIF or WoRMS comes before the rest.

## Reproducibility

- **A status that says "reused since OLD"** – `Taxonomy.status` tells current, merged, deleted
  and not found, and `omnitax diff` lists reused ids between two versions; they are not
  joined (the docs give the recipe: merged or deleted in the old version, current in the
  new). `lookup` and `lineage` do not tell deleted from unknown ids.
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
