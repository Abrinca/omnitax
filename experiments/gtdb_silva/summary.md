# SILVA 138.2 SSU → GTDB 232: how well does `translate` agree with held-out genomes?

## Question

GTDB's r232 metadata names, for each genome, the best SSU hit in SILVA 138.2 (`ssu_silva_blast_subject_id`, with its percent identity). Those hits link genomes to SILVA nodes. Translating a SILVA node to GTDB votes over the GTDB nodes of the genomes linked to it. How often is that answer consistent with genomes it did not see, how deep is it, and should `("silva", "gtdb")` get a `DEFAULTS` entry?

## Method

- **Links:** `gtdb_silva_links` (in `omnitax.loaders`) reads the two r232 metadata files and the SILVA taxmap. A genome links to the SILVA node of its hit when the hit's sequence is in the taxmap. The identity cut-off is the caller's choice: none, 97% or 99%.
- **Direction:** SILVA → GTDB. The votes come from the source side's links, so the SILVA side holds only the half-0 links. GTDB's own genome links come with its taxonomy file and cannot be held back, so GTDB → SILVA is not measured.
- **Held-out split:** three kinds of run, all with the same scoring.
  - *Random split* (`--split random`): genomes split by `crc32(salt + accession) % 2`. Two salts, `""` and `"b"`. A stability check only, not a held-out pass (`experiments/README.md`, convention rule 1).
  - *Phylum split* (`--split phylum`, the default): every genome of a phylum on the same side, by `crc32(salt + phylum) % 2`. Salts `""` and `"b"`.
  - *In-sample* (`--in-sample`): every genome on both sides. Reported, not a pass.
- **Truth:** for each SILVA node, the GTDB nodes of its held-out genomes that pass the 99% cut, each genome once. The same truth is used for all three cut-offs, so they are scored on the same genomes.
- **Scoring:** a held-out genome is a hit when the answer is its GTDB node or an ancestor of it. *Precision among answers* is hits over answered genomes. *Yield* is the mean depth of each genome's answer on the seven GTDB ranks (domain 1 to species 7), with wrong or missing answers counted as 0.
- **Grid:** thresholds 0.3 to 1.0 in steps of 0.1. The plain rule is 0.9.

## Pre-registration: rerun by phylum (written before the held-out results of this rerun are scored)

The random-split results below are a stability check only (`experiments/README.md`, convention rule 1). The decision is made on this rerun.

- **Split:** by phylum of each genome's GTDB lineage. A phylum goes to half 1 (truth) when `crc32(salt + phylum) % 2 == 1`, else half 0 (links). Two partitions: salt `""` and salt `"b"`. Every genome of a phylum is on the same side.
- **Links and truth:** the SILVA side gets the half-0 links, with no identity cut-off (the entry is for the default link set, `gtdb_silva_links` with `min_identity=None`). Truth is the half-1 genomes that pass the 99% cut, as before, so the same genomes are scored for every cut-off. Cut-offs are reported, not decided on.
- **Grid:** thresholds 0.3 to 1.0 in steps of 0.1. Candidate entry: the threshold with the highest yield on partition `""`.
- **Rule for the entry (all must hold):**
  1. the candidate is the best threshold on both partitions;
  2. the yield at the candidate beats the plain rule (0.9) by at least 0.1 on each partition;
  3. precision among answers (correct over answered genomes) is at least 95% on each partition at the candidate;
  4. the full-set check picks the same threshold (an in-sample run on all genomes, reported only).
- **Exception:** a failed rule is an owner decision, recorded under Decision.

## Results

### Random split (stability check)

Source: `results/random-split-a` and `results/random-split-b`. Yield, and margin of 0.8 over 0.9, for each cut-off:

| identity cut-off | SILVA nodes scored | genomes scored | yield at 0.8 (a / b) | margin over 0.9 (a / b) | precision at 0.8 (a / b) |
|---|---|---|---|---|---|
| none | 3,729 / 3,772 | 233,457 / 232,399 | 5.44 / 5.44 | 0.105 / 0.099 | 95.7% / 95.7% |
| ≥ 97% | 3,729 / 3,772 | 233,457 / 232,399 | 5.45 / 5.45 | 0.080 / 0.079 | 95.5% / 95.5% |
| ≥ 99% | 3,729 / 3,772 | 233,457 / 232,399 | 5.45 / 5.44 | 0.068 / 0.067 | 95.2% / 95.3% |

Threshold 0.8 has the highest yield in every row, on both splits. The rows share one truth set, so the cut-offs differ only in the links. The 0.9 plain rule has precision 98.3% (a) and 98.2% (b) with no cut-off, and hits over all genomes of 98.1% and 98.0%.

### Phylum split (the pre-registered decision)

Source: `results/phylum-a` and `results/phylum-b`.

| partition | scored SILVA nodes | scored genomes | best threshold | yield at 0.8 | yield at 0.9 | margin | precision at 0.8 |
|---|---|---|---|---|---|---|---|
| a | 1,556 | 64,360 | 1.0 | 0.646 | 0.655 | −0.010 | 81.5% |
| b | 2,167 | 268,254 | 1.0 | 0.767 | 0.770 | −0.003 | 86.9% |

Whole phyla are held out, so most SILVA nodes have no held-out genome's links on the source side: a node's genomes are in one phylum, and that phylum is on the truth side. Only a few nodes are scored. The yields here measure placement of unseen phyla, which the default does not claim to do.

### In-sample (full set, reported only)

Source: `results/in-sample`. Every genome on both sides.

| identity cut-off | best threshold | yield at 0.8 | yield at 0.9 | margin | precision at 0.8 | precision at 0.9 |
|---|---|---|---|---|---|---|
| none | 0.8 | 5.47 | 5.37 | 0.103 | 96.0% | 98.6% |
| ≥ 97% | 0.8 | 5.49 | 5.41 | 0.079 | 95.9% | 98.5% |
| ≥ 99% | 0.8 | 5.50 | 5.43 | 0.071 | 95.8% | 98.4% |

## Decision

**No entry.** Under the rule in `experiments/README.md`:

1. *Clade split:* the pre-registered split (phylum) gives no best threshold of 0.8, and its margin is negative (rule 4 fails).
2. *Yield margin ≥ 0.1 on each split:* the random split fails on split b (0.099 with no cut-off). The phylum split fails on both.
3. *Precision ≥ 95% on each split:* the random split passes; the phylum split fails (81.5% and 86.9%).
4. *Same pick on every split and the full set:* 0.8 is picked on the random splits and in-sample, but not on the phylum splits.

Whether the phylum split is the right clade level for this pair is an open question for the owner, not a finding. A SILVA node usually sits in one phylum, so holding out whole phyla leaves many nodes with little or no source-side evidence, and this run cannot tell a failing pair from a split that tests the wrong thing. A genus-level split is one option; changing the split after seeing these results is an owner decision, recorded as such. Until then, `("silva", "gtdb")` stays on the plain rule.

## Limits

- The random splits share their genomes, so they show stability, not validation.
- The phylum split scores only a few SILVA nodes, and its yields are not comparable with the random split's.
- Only SILVA 138.2 SSU and GTDB r232 are measured.
- A SILVA hit is a BLAST best hit, not a classification. The truth is GTDB's placement of each genome.
- Only SILVA → GTDB. GTDB → SILVA is not measured because GTDB's own genome links cannot be held back.

## Commands

The inputs are the SILVA 138.2 taxmap and taxonomy files (see `experiments/silva_to_ncbi/summary.md`) and GTDB r232's `ar53_metadata_r232.tsv.gz`, `bac120_metadata_r232.tsv.gz`, `ar53_taxonomy_r232.tsv.gz` and `bac120_taxonomy_r232.tsv.gz`, kept in directories of your choice.

```bash
uv run --with numpy python -m experiments.gtdb_silva.measure --data scratch/mappings/silva --cache scratch/cache --split random --out experiments/gtdb_silva/results/random-split-a
uv run --with numpy python -m experiments.gtdb_silva.measure --data scratch/mappings/silva --cache scratch/cache --split random --salt b --out experiments/gtdb_silva/results/random-split-b
uv run --with numpy python -m experiments.gtdb_silva.measure --data scratch/mappings/silva --cache scratch/cache --out experiments/gtdb_silva/results/phylum-a
uv run --with numpy python -m experiments.gtdb_silva.measure --data scratch/mappings/silva --cache scratch/cache --salt b --out experiments/gtdb_silva/results/phylum-b
uv run --with numpy python -m experiments.gtdb_silva.measure --data scratch/mappings/silva --cache scratch/cache --in-sample --out experiments/gtdb_silva/results/in-sample
```
