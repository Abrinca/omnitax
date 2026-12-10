# SILVA 138.2 SSU → NCBI: how well does `translate` agree with held-out sequences?

## Question

SILVA's SSU sequences carry an NCBI taxid each (the submitter's, from the ENA/INSDC record). If the sequences are joined to a SILVA node, `translate` answers "which NCBI node is this SILVA node" by voting over those taxids. How often is the answer consistent with sequences it did not see, how deep is it, and which threshold should a SILVA → NCBI default use?

## Method

- **Data:** SILVA 138.2 SSU NR99 taxmap (`taxmap_slv_ssu_ref_nr_138.2`, sequence → SILVA node) joined by `accession.start.stop` with the ENA taxmap of the same release (`taxmap_embl-ebi_ena_ssu_ref_nr99_138.2`, sequence → NCBI taxid). Both have 510,495 keys, and all of them match. The rows are not in the same order in the two files, so the join is by key.
- **Halves:** each key goes to half 0 or half 1 by `crc32(salt + key) % 2`. Half 0 gives the SILVA taxonomy its `seq` links (`silva-ena:138.2`). Half 1 is the truth and is never seen by the translation. Two splits are measured: salt `""` (`results/split-a`) and salt `"b"` (`results/split-b`).
- **NCBI side:** all keys, linked to their current NCBI node. Taxids that are merged in the current dump follow the merge, as the store's aliases do.
- **Scoring:** for each SILVA node with held-out sequences of its own, the answer is `translate(node, ncbi, threshold=t)` with the plain rule (the fallback: leaf weights, no abstention, no ladder, no cap); only the threshold varies. A held-out sequence is a hit when the answer is its NCBI taxid or an ancestor of it. Each sequence is counted once, at its own SILVA node. Internal nodes that have no held-out sequence of their own are not scored.
- **Yield:** the mean depth of each held-out sequence's answer, where the depth is the number of the ladder ranks (domain, phylum, class, order, family, genus, species) on the answer's lineage, and a wrong or missing answer counts 0. The maximum is 7. This is the same idea as the yield in `gtdb_to_ncbi`.
- **Thresholds:** 0.3 to 1.0 in steps of 0.1 (1.0 is the strict lowest common ancestor). The plain rule is 0.9.

## Results

Source: `results/split-a/measure.json` and `results/split-b/measure.json` (NCBI 2026-11-26, SILVA 138.2 SSU).

| | split a | split b |
|---|---|---|
| sequences in the join | 510,495 | 510,495 |
| held-out sequences (half 1) | 255,106 (255,105 with a current NCBI taxid) | 255,530 (255,528 with a current NCBI taxid) |
| SILVA nodes scored | 9,267 | 9,297 |
| NCBI taxids merged in the current dump | 1,685 (followed) | 1,685 (followed) |
| NCBI taxids unresolved | 5 (no link) | 5 (no link) |

Each threshold, split a / split b (answers are given for 79% of the nodes in both splits; the other 21% have all their sequences in half 1, so nothing votes for them):

| threshold | yield (max 7) | hits / all held-out sequences | answers at genus or finer | answers at domain |
|---|---|---|---|---|
| 0.3 | 2.15 / 2.12 | 56.5% / 56.1% | 82.5% / 82.7% | 0.0% / 0.0% |
| 0.4 | 2.47 / 2.48 | 64.8% / 65.2% | 79.4% / 79.1% | 1.0% / 1.0% |
| **0.5** | **2.52 / 2.52** | 69.9% / 70.1% | 67.6% / 67.8% | 8.5% / 8.4% |
| 0.6 | 2.41 / 2.41 | 77.4% / 77.3% | 58.8% / 59.4% | 16.4% / 15.9% |
| 0.7 | 2.27 / 2.27 | 83.8% / 83.8% | 47.5% / 47.7% | 26.6% / 26.5% |
| 0.8 | 2.00 / 2.01 | 89.8% / 89.7% | 37.9% / 38.3% | 35.6% / 35.1% |
| **0.9 (plain rule)** | 1.58 / 1.58 | 94.3% / 94.3% | 31.7% / 31.9% | 39.5% / 39.1% |
| 1.0 (strict LCA) | 0.45 / 0.43 | 97.6% / 97.6% | 29.2% / 29.4% | 32.6% / 32.0% |

The full rank counts are in the result files.

## Reading the numbers

- **The yield peaks at 0.5 in both splits.** The neighbours are 2.47 (0.4) and 2.41 (0.6), so the peak is real but flat: 0.4 to 0.6 are within 0.11 of each other.
- **The plain rule (0.9) is not the best SILVA → NCBI setting by yield.** It gives 1.58, against 2.52 at 0.5. Its high hit rate (94%) comes from answers that are 39% domain-level. At 0.5, precision among answers is 70.7%; at 0.9 it is 95.3% (split a).
- **Hits and depth trade off.** Going from 0.5 to 0.9 gains 24 points of hits and loses 36 points of genus-or-finer answers. The yield sums the two, so it sits at the peak.
- **The two splits agree to within 0.3 points** on every figure at every threshold, so the split does not drive the result.
- **The peak is not sharp**, and the threshold is chosen on the same sequences that score it (both splits use the same 510,495 sequences). The second split shows the numbers are stable, not that the choice would hold on new data.
- **No threshold makes SILVA answers species-level.** At 0.5, 8.5% of answers are domain and 67.6% are genus or finer. A SILVA genus node holds many NCBI species, so the vote lands at genus or above.

## Decision

**Nothing is entered for `("silva", "ncbi")`; the plain rule (threshold 0.9) applies.** The yield is highest at 0.5 on both random salt splits, but at 0.5 precision among answers is 70.7% (split a) and 70.8% (split b), against 95.3% at 0.9. The convention's floor is 95% on each split (`experiments/README.md`), so 0.5 does not qualify. Read the trade-off this way: 0.5 gives deeper answers that are wrong about 3 times in 10, while 0.9 gives shallower answers that are right about 19 times in 20. Anyone who wants the deeper answers can pass `threshold=0.5` to `translate` explicitly.

The experiment uses the package's link readers (`silva_seq_links` and `ena_seq_links` in `omnitax.loaders`). The 95% floor is not the main reason: the convention's rule 1 says random salt splits never count as held-out passes, and this experiment has no clade split, so it cannot support an entry on its own. The two splits are a stability check.

**Not measured:** the reverse direction (NCBI → SILVA). `translate` from NCBI to SILVA uses its own pair, and its settings need their own measurement before an entry is added.

## Limits

- Two splits of one dataset. They share the sequences, so they show stability, not independent validation.
- The NCBI taxids are the submitters' at INSDC time, checked against the current taxonomy 2026-11-26. A taxid's current node can differ from the submitter's intent.
- Only SILVA SSU NR99 is measured. LSU, the `ref` and `parc` variants, and the reverse direction (NCBI → SILVA) are not.
- Truth is the held-out sequences' own NCBI taxids, not an independent classification. The result measures consistency with the submitters' taxids.

## Commands

The input files are three SILVA 138.2 release files, named `tax_slv_ssu_138.2.txt.gz`, `taxmap_slv_ssu_ref_nr_138.2.txt.gz` and `taxmap_embl-ebi_ena_ssu_ref_nr99_138.2.txt.gz`, from the release's Exports folder on arb-silva.de (release 138.2). Keep them in a directory of your choice (here `scratch/mappings/silva/`, which is git-ignored). The NCBI taxdump is any current `new_taxdump.tar.gz`.

```bash
uv run --with numpy python -m experiments.silva_to_ncbi.measure \
  --data scratch/mappings/silva --ncbi scratch/cache/new_taxdump.tar.gz \
  --out experiments/silva_to_ncbi/results/split-a
uv run --with numpy python -m experiments.silva_to_ncbi.measure \
  --data scratch/mappings/silva --ncbi scratch/cache/new_taxdump.tar.gz \
  --salt b --out experiments/silva_to_ncbi/results/split-b
```

Each run takes a few minutes and writes `measure.json` into its `--out` directory.

## NCBI → SILVA (reverse direction, split a only)

`reverse.py` runs the same sequences and split (salt `""`) the other way: the NCBI side has the half-0 links, the SILVA side has all links, and each NCBI node with held-out sequences is scored against the SILVA nodes of those sequences. Source: `results/reverse-split-a/measure.json`.

- Scored NCBI nodes: 55,425 (255,105 held-out sequences). Only 26% of the NCBI nodes get an answer, and those hold 83% of the sequences: an NCBI node needs a half-0 sequence somewhere below it to vote.
- Yield by threshold: 0.3 → 1.99; 0.4 → 2.15; 0.5 → 2.15; 0.6 → 2.15; 0.7 → 2.15; 0.8 → 2.14; **0.9 (plain rule) → 2.11**; 1.0 → 1.38.
- Hits over all held-out sequences at 0.9: 81.6%; answers at domain level: 1.4%; at genus or finer: 86%.

**Decision:** nothing is entered for `("ncbi", "silva")`. The yield is flat from 0.4 to 0.9 (within 0.04), so the plain rule (no entry) is used. Split b was not run, as the margin is not met on split a.
