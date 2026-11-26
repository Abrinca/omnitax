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

## `translate_weights.py`: genome or leaf weights, with or without a cap

Evaluates the two options of `Taxonomy.translate` on the data and scenarios above.  `weight="genome"` lets
every genome of the source clade vote 1; `weight="leaf"` lets every leaf of the source (here: every GTDB
species) vote 1 in total, split among its genomes.  `cap=True` never answers finer than the source clade's
level (compared on standard ranks).  multitax's own behaviour is the combination *genome + cap* (with `top=`).
Source = the GTDB clade of the walk: in leave-one-genome-out the species (then genus, ...), in
leave-one-species-out the genus *minus the hidden species* (then family, ...), so leaf weighting means one vote
per remaining species.

```sh
uv run python benchmarks/translate_weights.py --taxdump scratch/cache/new_taxdump.tar.gz \
    --gtdb-dir scratch/gtdb232 --cache scratch/gtdb232/prepared.pkl --verify 200
```

Output: `results/translate_weights.md` (all tables) and `.csv`.  `--verify N` checks N random whole clades
(all 8 combinations) against `Taxonomy.translate`: 1 600 comparisons, 0 mismatches.  The *genome*
rows reproduce `consensus.md` (90.83 %, 81.08 % at 0.9).  Runtime 1 min (after the shared cache), 3.8 GB.

### Results (threshold 0.9; 0.95 in `results/translate_weights.md`)

Leave-one-species-out (n = 197 907):

| combo | precision % | mean rank | species % | genus+ % | yield | correct genus+ % |
|---|---|---|---|---|---|---|
| a genome | 90.83 | 2.56 | 9.6 | 23.2 | 2.13 | 17.4 |
| c leaf | 91.62 | 2.48 | 9.3 | 21.3 | 2.09 | 15.9 |
| b genome + cap | 93.14 | 2.22 | 0.0 | 14.7 | 2.01 | 13.3 |
| b+c leaf + cap | 93.81 | 2.16 | 0.0 | 12.9 | 1.97 | 11.8 |

Leave-one-genome-out (n = 242 500: all genomes of small species plus a species-balanced sample):

| combo | precision % | mean rank | species % | genus+ % | yield | correct genus+ % |
|---|---|---|---|---|---|---|
| a genome | 81.08 | 3.59 | 37.1 | 46.6 | 2.55 | 30.1 |
| c leaf | 81.55 | 3.56 | 37.0 | 45.7 | 2.53 | 29.4 |
| b genome + cap | 82.49 | 3.38 | 30.9 | 41.0 | 2.46 | 27.2 |
| b+c leaf + cap | 82.90 | 3.35 | 30.9 | 40.2 | 2.45 | 26.6 |

At 0.95 the order is the same (leave-one-species-out: 92.69, 93.07, 94.88, 95.20 %).  On the species-balanced
sample alone all four are within 0.03 points: sampled species are big, so their own clade is a single leaf and
weighting cannot matter below the genus.

### Conclusions

* **Leaf weighting does not lose to genome weighting; it wins slightly everywhere**: +0.8 points of
  precision (leave-one-species-out), +0.5 (leave-one-genome-out), for 0.04 yield and 0.08 mean rank.  Its value is
  the failure mode, not the average: where one species has thousands of genomes (*Pseudomonas*,
  *Escherichia*), genome weighting answers that species, or a family, while leaf weighting answers the genus
  (table below).  The default is `leaf`.
* **The cap buys precision with resolution**: +2.3 points of precision for −0.12 yield and −0.34 mean rank
  (leave-one-species-out), because it removes the over-fine answers (a species or genus for a genus or family
  source), which are the likeliest wrong ones.  It is not the default because it hides information (a genus that
  maps entirely to one species of the other taxonomy is returned as that genus), but it is the safer setting for naming.
* Leaf + cap is the most precise and the coarsest; genome without cap is the finest and the least precise.

### GTDB 214.1 → 232 for a few nodes (threshold 0.9, real releases)

| 214.1 node | a genome | c leaf | b genome+cap | b+c leaf+cap |
|---|---|---|---|---|
| g__Pseudomonas | *Pseudomonas aeruginosa* (species) | Pseudomonas (genus) | Pseudomonas (genus) | Pseudomonas (genus) |
| g__Escherichia | Enterobacteriaceae (family) | Escherichia (genus) | Enterobacteriaceae (family) | Escherichia (genus) |
| g__Streptomyces | Streptomyces (genus) | Streptomyces (genus) | Streptomyces (genus) | Streptomyces (genus) |
| g__Lactobacillus | Lactobacillus (genus) | Lactobacillus (genus) | Lactobacillus (genus) | Lactobacillus (genus) |
| g__Bacillus | Bacillus (genus) | Bacillus (genus) | Bacillus (genus) | Bacillus (genus) |
| g__Clostridium | Clostridium (genus) | Clostridium (genus) | Clostridium (genus) | Clostridium (genus) |
| f__Lachnospiraceae | Lachnospiraceae (family) | Lachnospiraceae (family) | Lachnospiraceae (family) | Lachnospiraceae (family) |

(Identical at 0.95.)  *Escherichia* by genome weight lands on the family because 31 % of the genomes of 214.1's
*E. coli* moved to other species in 232 (about 9 000 to *ECMA0423 sp047199055*); by species weight the genus is
still the answer.  The cap only changes *Pseudomonas*, whose genome-weighted answer was a species.
