# Benchmarks

## `consensus.py`: which consensus rule places a GTDB clade into NCBI best?

Compares omnitax's majority rule (`threshold=t`: deepest node that strictly more than `t` of the
weight has as ancestor-or-self; `t=1.0` is the strict LCA) with multitax's heuristic (`top=p`: keep the
most common nodes until they cover `p` of the weight, then take their LCA).

### Run

```sh
# GTDB r232 {ar53,bac120}_{taxonomy,metadata}_r232.tsv.gz in one directory, and NCBI's new_taxdump.tar.gz
uv run --with matplotlib python benchmarks/consensus.py \
    --taxdump scratch/cache/new_taxdump.tar.gz --gtdb-dir scratch/gtdb232 \
    --cache scratch/gtdb232/prepared.pkl --verify 300
```

`--cache` stores the prepared tables (lifted lineages, genome records) so reruns skip the ~35 s parse;
`--verify N` cross-checks N random queries (all rules, both `formal`) against `Taxonomy.consensus`.
Output: `results/consensus.md` (all tables), `results/consensus.csv` (raw counts),
`results/consensus_precision_resolution.png`.  Imports from omnitax are at the top of the script.
Runtime 2 min (35 s parse + 50 s leave-one-genome/species + verify), peak RSS 3.5 GB (the whole NCBI
taxonomy in memory plus the verification copy).

### Method

* Data: NCBI taxdump 2026-11 and GTDB r232 (901 341 genome to NCBI taxid links).  Each taxid is lifted to
  the nearest ancestor-or-self with a standard rank (domain … species).  5 916 genomes under NCBI's
  uninformative subtrees (`tax.uninformative`) never vote and are never a truth; 895 425 genomes remain.
* Every rule is evaluated on the same queries, always lifted to a standard rank, and walks GTDB clades
  upward (species, genus, family, …) until the rule returns a node with a standard rank, like a nearest-taxon walk.
* **Leave-one-genome-out**: hide a genome, predict from the rest of its GTDB species (then genus, …).
  Queries: all 222 500 genomes of small species (≤ 3 genomes) plus a species-balanced random sample
  of 20 000 genomes of larger species (2 per species, seed 1).
* **Leave-one-species-out** (the realistic novel-MAG case): hide a whole GTDB species (197 907 of them), predict from
  its genus, then upward.  Each genome of the species is a truth, and a species weighs 1 (its genomes
  1/n each), so large species do not dominate.
* correct = prediction is ancestor-or-self of the truth's lifted taxid; wrong = otherwise; none = no clade
  ever gave a prediction.  *precision* = correct / predicted.  *mean rank* = mean predicted rank index
  (0 domain … 6 species) over predictions.  *yield* = mean over all queries of the rank index when correct (0 when
  wrong or none): precision and resolution in one number.  *rank dist* = truth rank index − predicted rank index
  when correct.
* The rules are re-implemented on precomputed per-clade counters (hiding = subtracting), and
  `--verify` shows 0 mismatches against `Taxonomy.consensus` (for `top=`, when ties among equal weights are
  ordered the same way, see below).

### Results (members under uninformative subtrees excluded, `formal=False`)

Leave-one-species-out (n = 197 907 species):

| rule | precision % | none % | mean rank | yield | correct at genus+ % |
|---|---|---|---|---|---|
| threshold=0.5 | 67.74 | 0 | 4.35 | 2.72 | 36.6 |
| threshold=0.6 | 74.83 | 0 | 3.90 | 2.68 | 33.1 |
| threshold=0.7 | 81.29 | 0 | 3.45 | 2.59 | 28.6 |
| threshold=0.8 | 86.78 | 0 | 3.01 | 2.41 | 22.5 |
| **threshold=0.9** | 90.83 | 0 | 2.56 | 2.13 | 17.4 |
| threshold=0.95 | 92.69 | 0 | 2.18 | 1.82 | 13.2 |
| threshold=0.99 | 93.94 | 0.5 | 1.64 | 1.32 | 8.1 |
| threshold=1.0 | 93.51 | 10.4 | 1.47 | 1.01 | 6.1 |
| top=0.8 | 90.35 | 2.1 | 2.22 | 1.72 | 12.4 |
| top=0.9 | 92.89 | 4.0 | 1.79 | 1.37 | 8.5 |
| top=0.95 | 93.37 | 6.8 | 1.60 | 1.18 | 6.9 |
| top=0.99 | 93.55 | 9.5 | 1.48 | 1.03 | 6.2 |

Leave-one-genome-out, species-balanced sample (n = 20 000) / small species (n = 222 500):

| rule | precision % (sample) | yield (sample) | precision % (small) | yield (small) |
|---|---|---|---|---|
| threshold=0.5 | 78.52 | 4.02 | 65.52 | 2.86 |
| threshold=0.8 | 92.72 | 3.75 | 77.43 | 2.63 |
| threshold=0.9 | 94.45 | 3.55 | 79.88 | 2.46 |
| threshold=0.95 | 94.92 | 3.43 | 80.99 | 2.28 |
| threshold=0.99 | 95.09 | 3.32 | 81.69 | 2.01 |
| threshold=1.0 | 95.11 | 3.29 | 80.81 | 1.86 |
| top=0.8 | 92.41 | 3.71 | 79.48 | 2.26 |
| top=0.9 | 94.64 | 3.49 | 80.89 | 2.06 |
| top=0.95 | 95.05 | 3.37 | 81.00 | 1.96 |
| top=0.99 | 95.12 | 3.30 | 80.90 | 1.88 |

`formal=True` (skip informal "Genus sp. X" species) raises precision by 2–12 points (most at low thresholds)
and costs 0.1–0.4 yield, e.g. leave-one-species-out `threshold=0.9`: 90.83 → 92.79 % precision,
yield 2.13 → 2.00; leave-one-genome-out (all) `threshold=0.9`: 81.08 → 88.92 %, yield 2.55 → 2.29.
Full tables, per-clade-level and rank-distribution breakdowns: `results/consensus.md`.

### Conclusions

* **The majority rule dominates `top=`**: at every matched precision it resolves deeper, and it never
  returns "none" below 1.0.  `threshold=0.95` (92.69 %, yield 1.82) matches `top=0.9` (92.89 %) with 33 % more
  yield and no "none"; `threshold=0.99` beats `top=0.95` and `top=0.99` on both; `threshold=0.9`
  (90.83 %, yield 2.13) beats `top=0.8` (90.35 %, yield 1.72).  `top=` drops the tail of rare nodes and
  then often finds a mixed clade (LCA = root, no standard rank), so it falls to a higher clade or to none.
  `threshold=1.0` is worse than 0.99 (10 % none, no precision gain).
* **Default `threshold=0.9`** is the elbow: from 0.8 to 0.9 precision rises 4 points for 0.28 yield, from 0.9 to 0.95
  1.9 points for 0.31, from 0.95 to 0.99 1.3 for 0.5.  `0.5` is far too permissive for naming a novel
  genome (68 % precision when the species is novel, 33 % wrong even with the species' relatives present);
  it only fits when resolution matters more than correctness.
* Species level is intrinsically poor (GTDB and NCBI species differ): the species rank of a prediction is
  right only ~68 % of the time (`results/consensus.md`, by level), so `formal=True` (or genus as the lowest answer)
  is advisable for naming.
* Excluding NCBI's uninformative subtrees from the members makes no measurable difference (≤ 0.5 points,
  slightly negative at 0.5); keep it for principle, it is not needed for accuracy.
