# Goals, positioning and gaps

What omnitax is trying to be, how the docs should present it, and what is
still missing for each goal. Concrete future items live in ROADMAP.md.

Status at the time of writing (first release, 0.1.0): written with LLM coding
agents and reviewed by a human, one real downstream user (sylphd), on PyPI.

## Goals

1. **Many taxonomies, handled the same way**: downloaders, parsing, unified
   Python objects, conversion, and export to standard formats.
2. **One API, several backends**: a SQLite file (also the temporary one a
   loaded or edited taxonomy lives in) and a server (Unix socket or HTTP),
   with identical answers.
3. **Benchmarked translation between taxonomies**, with the method and the
   results published (NCBI ↔ GTDB first).
4. **Changing taxonomies**: declarative overlays that survive taxonomy
   updates (add, change and remove nodes and links, kept in a small overlay
   SQLite file with JSON export/import, mounted live or materialised), export
   and import (taxdump).
5. **Reproducibility built in**: dated, checksummed snapshots of several
   taxonomies and versions in one file; NCBI rebuilt from its monthly archive.

## How the docs should present it (instructions for the docs round)

- Plain, human language. No marketing, no AI-speak ("seamless", "powerful",
  "robust", "leverage", "comprehensive", emoji bullets, "In summary").
  Short sentences, concrete examples, numbers where we have them.
- Say up front, on the home page and in the README: omnitax is written with
  LLM coding agents, reviewed by a human, and still largely untested in
  practice; APIs may change before 1.0.
- Don't promise more than exists. Goals are goals; say which parts work today
  and which are planned (link ROADMAP.md).
- A "How omnitax differs" page comparing honestly with TaxonKit, ETE,
  taxopy, multitax, gtdb-taxdump / TaxonKit create-taxdump, gtdb_to_taxdump,
  get-tax-info (and sylphd, where omnitax came from). For each: what it does
  better (e.g. TaxonKit: speed, mature CLI, CAMI tools; ETE: tree
  visualisation and phylogenetics; multitax: a simple API, no database, more
  years of use; gtdb-taxdump: published releases with history), and where
  omnitax differs (backends, several taxonomies per file, links and
  translation, abstention, provenance, overlays). Credit what we borrowed
  (multitax formats and URLs, TaxonKit's id recipe, get-tax-info).
- A "Translation" page explaining the method (votes through shared keys,
  weights per leaf, abstention of placeholder votes, threshold) and showing
  the GTDB → NCBI results (per-rank precision/recall tables, GlobDB example,
  what was and was not measured), linking experiments/.

## Is it realistic?

Goals 2–5 are largely in place, for NCBI and GTDB. Goal 1 is open-ended:
"all taxonomies" is not realistic and the docs should not claim it; "the
common ones for microbiome work, with a pattern to add more" is. The main
risk is not features but trust: correctness on real data beyond what was
spot-checked, upstream formats changing (one SILVA URL already moved), and
maintenance of many loaders.

## What is missing, per goal

### 1. Many taxonomies
- Loaders exist for NCBI, GTDB (all releases 80–232), SILVA, Greengenes2,
  OTT, custom TSV and taxdump (gtdb-taxdump, ictv-taxdump, TaxonKit output).
  SILVA, Greengenes2 and OTT were only smoke-tested on real downloads.
- Not supported: native ICTV, GBIF backbone, Catalogue of Life, UNITE,
  PR2, LTP, RDP, BOLD.
- Export formats: taxdump only. Missing: lineage-string tables
  (QIIME2 / MetaPhlAn-style), Newick.
- Links (keys shared with other taxonomies) are loaded by `load` / `omnitax build` only for NCBI assemblies
  and GTDB; OTT ↔ NCBI links (`ott_ncbi_links`), SILVA ↔ NCBI sequence links (`silva_seq_links`, `ena_seq_links`) and GTDB ↔ SILVA genome links (`gtdb_silva_links`) are Python helper functions attached by the caller (`with_links`); Greengenes2 links and the other OTT sources are designed but not implemented.

### 2. Backends
- Done and tested against each other. A loaded or copied taxonomy (`load`, `subset`, `prune`, `apply`) lives in a
  temporary SQLite file (NCBI about 1.2 GB, in RAM if `/tmp` is a RAM
  disk; `$OMNITAX_TMPDIR` moves it) and a materialised copy is a rebuild (NCBI about
  90 s), while a live overlay (`open(..., overlay=...)`, `serve --overlay`) mounts without rebuilding the base file. Missing: authentication beyond passing headers, Windows (Unix
  sockets), macOS.

### 3. Translation
- Measured: GTDB 232 → NCBI 2026-11 (bacteria and archaea; leave-one-
  species-out and leave-one-genome-out; per-rank precision/recall) and a
  real GlobDB regression check.
- Also measured: NCBI → GTDB 232 (leave-out, strict and lenient scores, held-out
  halves of the phyla); nothing beat the plain rule, so it has no entry in
  `DEFAULTS`. A ladder with a kingdom was measured for GTDB → NCBI
  (not the default); `cap` is part of its default.
- Also measured: GTDB release → release (214.1 → 232, 226 → 232, 232 → 226), where
  threshold 0.8 with `cap` is the default (entered by decision: one half of one pair
  broke the rule written in advance by 0.01 point), and the alias rule of `+aliases`.
- Also measured: SILVA 138.2 SSU ↔ NCBI (`experiments/silva_to_ncbi`, random splits) and SILVA 138.2 SSU → GTDB 232 (`experiments/gtdb_silva`, random and phylum splits); none met the convention for a `DEFAULTS` entry, so all keep the plain rule.
- Not measured: eukaryotes and viruses, GTDB → SILVA, SILVA LSU, Open Tree ↔ NCBI `translate`, any
  Greengenes2 pair, comparison with gtdb_to_taxdump's `ncbi-gtdb_map.py` as an
  external baseline (multitax's rule is in the benchmark as `top=`).
- The method and the results are on the translation page of the docs
  (`docs/guides/translation.md`); the experiments, with their results, are in `experiments/`.
  The default of GTDB → NCBI is guard 0.3 with `cap` by decision of the owner: the held-out
  check (a split by phylum) picks 0.3 on both halves with a kingdom ladder, but 0.3 on one
  half and 0.2 on the other with the seven ranks; see ROADMAP.md.

### 4. Changing taxonomies
- Done: live overlays (`OverlayStore`), overlay SQLite files with JSON export/import (`omnitax.overlay`), materialised `apply` / `materialize`, `subset`/`prune`, taxdump
  export and import; `gtdb:V+aliases:W` derives aliases of old GTDB names.
  Missing: release-to-release history in exported merged.dmp / delnodes.dmp,
  and GTDB aliases in `merged.dmp`.

### 5. Reproducibility
- Done: dated NCBI versions, monthly archive rebuilds, per-file sha256 and
  publisher md5, omnitax version in each file, `omnitax diff` between two
  versions (with reused ids) and the status of an id (merged, deleted).
- Missing: rebuilding a file from its recorded provenance with checksum
  verification, reproducible RefSeq genome sets (historical assembly
  summaries), archives for SILVA / OTT versions.

### Release readiness
- Done: the review round, CI (tests on Python 3.12 to 3.14, lint, docs build), docs
  deployment (GitHub Pages), the PyPI release through Trusted Publishing.
- Missing: a versioning and deprecation policy (APIs may change before 1.0), more
  real users and real data than sylphd.
