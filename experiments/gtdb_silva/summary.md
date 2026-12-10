# SILVA 138.2 SSU → GTDB 232: how well does `translate` agree with held-out genomes?

## Question

GTDB's r232 metadata names, for each genome, the best SSU hit in SILVA 138.2 (`ssu_silva_blast_subject_id`, with its percent identity). Those hits link genomes to SILVA nodes. If a SILVA node is translated to GTDB, the answer is a vote over the GTDB nodes of the genomes linked to it. How often is that answer consistent with genomes it did not see, how deep is it, and which threshold and identity cut-off should SILVA → GTDB use?

## Method

- **Links:** `gtdb_silva_links` (in `omnitax.loaders`) reads the two r232 metadata files and the SILVA taxmap. A genome links to the SILVA node of its hit when the hit is in the taxmap. The cut-off on identity is a choice of the caller: none, 97% or 99%.
- **Halves:** the genomes with a SILVA hit (553,365) are split by `crc32(salt + accession) % 2`. The SILVA side gets the links of half 0 only; half 1 is the truth.
- **Truth:** for each SILVA node, the GTDB nodes of its held-out genomes that pass the cut-off (each genome once). The GTDB node of a genome is its node in the GTDB taxonomy.
- **Direction:** SILVA → GTDB. The votes come from the links of the source side, so the SILVA side holds the half-0 links only. GTDB's own genome links come with its taxonomy file and cannot be held back, so GTDB → SILVA is not measured here.
- **Scoring:** a held-out genome is a hit when the answer is its GTDB node or an ancestor of it. Yield is the mean depth of each held-out genome's answer, with the depth counted on the seven GTDB ranks (domain 1 to species 7), and a wrong or missing answer counted as 0. Only SILVA nodes with a held-out genome of their own are scored.
- **Thresholds:** 0.3 to 1.0 in steps of 0.1. The plain rule (0.9) is the comparison.
- **Two splits:** salt `""` (`results/split-a`) and salt `"b"` (`results/split-b`).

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

Not yet run. The rerun is scored in the next commit.
