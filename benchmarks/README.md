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
Runtime 2 min (35 s parse + 50 s leave-one-genome/species + verify), peak RSS 3.5 GB when the whole NCBI
taxonomy was in memory plus the verification copy (before `load` built temporary SQLite files; `--verify` now loads NCBI into one, about 80 s and 1.2 GB
of `$OMNITAX_TMPDIR`, which is also where the RAM goes if `/tmp` is a RAM disk).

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
* **Truth**: the genome's NCBI taxid lifted to a standard rank, and then to its nearest *formal* ancestor (an informal species such as
  "Xanthomonadaceae bacterium" only says its family).  A prediction is *correct* when it is an ancestor-or-self of that truth,
  *deeper* when it is a descendant of it (consistent: a placeholder truth cannot contradict a finer answer), *wrong* when it is in another
  branch; *none* = no clade ever gave a prediction.  *precision* = (correct + deeper) / predicted (not wrong), *strict* = correct / predicted.
  Per rank R: **recall** = right at R / truths that have a rank-R ancestor, **precision** = right at R / predictions that reach R
  (and whose truth has R); *right* = the prediction's rank-R ancestor is the truth's.  *mean rank* = mean predicted rank index
  (0 domain … 6 species) over predictions.  *yield* = mean over all queries of the rank index when correct (0 when
  wrong or none; a deeper prediction counts): precision and resolution in one number.  *rank dist* = truth rank index − predicted rank index
  when not wrong (negative: deeper than the truth).
* The rules are re-implemented on precomputed per-clade counters (hiding = subtracting), and
  `--verify` shows 0 mismatches against `Taxonomy.consensus` (for `top=`, when ties among equal weights are
  ordered the same way, see below).

### Results (members under uninformative subtrees excluded, `formal=False`)

Leave-one-species-out (n = 197 907 species):

| rule | precision % | strict % | deeper % | none % | mean rank | yield | correct genus+ % |
|---|---|---|---|---|---|---|---|
| threshold=0.5 | 85.25 | 50.45 | 34.80 | 0.00 | 4.35 | 3.59 | 48.9 |
| threshold=0.6 | 88.72 | 62.15 | 26.57 | 0.00 | 3.90 | 3.34 | 41.8 |
| threshold=0.7 | 91.61 | 72.20 | 19.41 | 0.00 | 3.45 | 3.05 | 34.6 |
| threshold=0.8 | 93.99 | 80.49 | 13.50 | 0.00 | 3.01 | 2.72 | 26.2 |
| threshold=0.9 | 95.64 | 86.17 | 9.46 | 0.00 | 2.56 | 2.34 | 20.1 |
| threshold=0.95 | 96.28 | 88.50 | 7.77 | 0.00 | 2.18 | 1.99 | 15.4 |
| threshold=0.99 | 96.75 | 89.84 | 6.91 | 0.51 | 1.64 | 1.47 | 10.1 |
| threshold=1.0 | 96.51 | 88.96 | 7.55 | 10.42 | 1.47 | 1.15 | 8.1 |
| top=0.8 | 95.16 | 83.57 | 11.59 | 2.08 | 2.22 | 1.94 | 15.4 |
| top=0.9 | 96.24 | 87.97 | 8.26 | 4.03 | 1.79 | 1.53 | 10.8 |
| top=0.95 | 96.44 | 88.87 | 7.58 | 6.79 | 1.60 | 1.32 | 9.0 |
| top=0.99 | 96.53 | 89.05 | 7.49 | 9.53 | 1.48 | 1.17 | 8.2 |

Leave-one-genome-out (n = 242 500: all genomes of small species plus the species-balanced sample):

| rule | precision % | strict % | deeper % | none % | mean rank | yield | correct genus+ % |
|---|---|---|---|---|---|---|---|
| threshold=0.5 | 84.78 | 41.88 | 42.90 | 0.00 | 4.76 | 3.93 | 57.2 |
| threshold=0.8 | 90.28 | 61.54 | 28.74 | 0.00 | 3.87 | 3.34 | 42.3 |
| threshold=0.9 | 91.22 | 65.07 | 26.15 | 0.00 | 3.59 | 3.10 | 38.7 |
| threshold=0.95 | 91.55 | 66.50 | 25.05 | 0.00 | 3.38 | 2.90 | 36.2 |
| threshold=0.99 | 91.79 | 67.23 | 24.56 | 0.30 | 3.11 | 2.63 | 33.9 |
| threshold=1.0 | 91.43 | 65.70 | 25.73 | 5.08 | 3.12 | 2.49 | 33.2 |
| top=0.8 | 90.81 | 62.93 | 27.89 | 0.91 | 3.49 | 2.94 | 37.3 |
| top=0.9 | 91.43 | 65.67 | 25.76 | 1.90 | 3.24 | 2.70 | 34.6 |
| top=0.95 | 91.49 | 66.04 | 25.45 | 3.16 | 3.16 | 2.59 | 33.6 |

Precision / recall (%) at each rank, leaving a species out (all rules and both scenarios in `results/consensus.md`):

| rule | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| threshold=0.5 | 99.9 / 99.9 | 95.4 / 92.1 | 93.5 / 88.0 | 92.1 / 82.7 | 90.5 / 76.1 | 86.9 / 67.8 | 18.4 / 3.7 |
| threshold=0.7 | 99.9 / 99.9 | 96.7 / 90.0 | 95.9 / 81.7 | 94.9 / 74.1 | 93.9 / 65.6 | 91.7 / 58.0 | 25.6 / 2.5 |
| threshold=0.9 | 99.9 / 99.9 | 97.8 / 84.5 | 97.1 / 65.5 | 96.2 / 53.2 | 95.7 / 45.8 | 94.7 / 36.7 | 31.9 / 1.7 |
| threshold=0.95 | 99.9 / 99.9 | 98.0 / 79.4 | 96.9 / 53.1 | 95.8 / 41.2 | 95.5 / 36.2 | 94.3 / 26.1 | 30.2 / 1.5 |
| top=0.9 | 99.9 / 95.9 | 97.7 / 66.8 | 95.8 / 38.2 | 93.9 / 27.5 | 92.5 / 20.4 | 89.7 / 12.2 | 32.0 / 1.8 |

### Conclusions

* **The majority rule dominates `top=`**: at every matched precision it resolves deeper, and it never
  returns "none" below 1.0.  `threshold=0.95` (96.28 %, yield 1.99) matches `top=0.9` (96.24 %, yield 1.53) with 30 % more
  yield and no "none"; `threshold=0.99` beats `top=0.95` and `top=0.99` on both; `threshold=0.9`
  (95.64 %, yield 2.34) beats `top=0.8` (95.16 %, yield 1.94).  `top=` drops the tail of rare nodes and
  then often finds a mixed clade (LCA = root, no standard rank), so it falls to a higher clade or to none.
  `threshold=1.0` is worse than 0.99 (10 % none, no precision gain).
* **Default `threshold=0.9`** is the elbow: from 0.8 to 0.9 precision rises 1.7 points for 0.38 yield, from 0.9 to 0.95
  0.6 points for 0.35, from 0.95 to 0.99 0.5 for 0.52.  `0.5` is far too permissive for naming a novel
  genome (85 % not wrong when the species is novel, and only 50 % correct against the formal truth; 15 % wrong even with the species' relatives present);
  it only fits when resolution matters more than correctness.
* Species level is intrinsically poor (GTDB and NCBI species differ): the species rank of a prediction is
  right only 79 % of the time even with the species' relatives present (leave-one-genome-out, `threshold=0.9`, per-rank tables), so `formal=True` (or genus as the lowest answer)
  is advisable for naming (`formal=True`, leaving a species out at 0.9: 96.8 % not wrong, 92.8 % strictly correct against 95.6 / 86.2).
* **Placeholders**: counting votes on informal species and on ancestors against every lower rank costs recall and precision alike, see abstention below.
* Excluding NCBI's uninformative subtrees from the members makes no measurable difference (≤ 0.1 point); keep it for principle, it is not needed for accuracy.

## `translate_weights.py`: weights, thresholds and abstention

Evaluates the options of `Taxonomy.translate` on the data and scenarios above, with the scoring above (truth lifted to its
formal ancestor; precision and recall per rank).  Source = the GTDB clade of the walk: in leave-one-genome-out the species (then
genus, ...), in leave-one-species-out the genus *minus the hidden species* (then family, ...).  The grid:

* `weight`: `genome` (every genome votes 1) or `leaf` (every GTDB species votes 1 in total, split among its genomes);
* `threshold`: 0.5, 0.7, 0.8, 0.9;
* **abstention** (`min_informative`): *off*, or on with the guard 0, 0.05, 0.1, 0.2, 0.3, 0.5.  *On* lifts the votes on informal
  species to their nearest formal (standard-rank) ancestor, lets the votes on the proper ancestors of a node abstain there, and
  requires the weight that did not abstain to be at least the guard of all the weight.

(`cap` is not in this grid any more; its earlier measurement is kept below.)

```sh
uv run --with numpy python benchmarks/translate_weights.py --taxdump scratch/cache/new_taxdump.tar.gz \
    --gtdb-dir scratch/gtdb232 --cache scratch/gtdb232/prepared.pkl --verify 200
```

Output: `results/translate_weights.md` (every configuration, four scenarios, per-rank tables) and `.csv`.  Every clade is a set of numpy
arrays (the weight at or below each node, and at its proper ancestors), hiding a genome or a species adjusts them, and all thresholds and
guards of a query are judged in one vectorised step.  `--verify N` checks N random whole clades (weights, thresholds 0.5 and 0.9,
off and guards 0 and 0.2, and the library default against guard 0.2: 3 200 comparisons) against `Taxonomy.translate`: 0 mismatches.  Runtime 3 min, 6 GB with the taxonomies in memory; since `load` builds temporary files (about 80 s for NCBI) `--verify 200 --limit 500` takes 177 s and 2.5 GB peak RSS, 3,200 comparisons, 0 mismatches.

### Results

Leave-one-species-out (n = 197 907), a selection (all 48 configurations in `results/translate_weights.md`):

| config | precision % | strict % | deeper % | none % | mean rank | species % | genus+ % | yield | correct genus+ % |
|---|---|---|---|---|---|---|---|---|---|
| genome t=0.5 off | 85.25 | 50.45 | 34.80 | 0.00 | 4.35 | 36.6 | 60.5 | 3.59 | 48.9 |
| leaf t=0.9 off | 95.93 | 87.06 | 8.87 | 0.00 | 2.48 | 9.3 | 21.3 | 2.29 | 18.3 |
| leaf t=0.9 f=0.0 | 95.66 | 76.77 | 18.89 | 0.00 | 3.08 | 3.6 | 28.8 | 2.92 | 27.3 |
| leaf t=0.9 f=0.2 | 95.78 | 80.01 | 15.77 | 0.00 | 3.00 | 1.6 | 26.8 | 2.85 | 25.4 |
| leaf t=0.9 f=0.5 | 96.05 | 84.57 | 11.48 | 0.00 | 2.86 | 1.0 | 23.8 | 2.73 | 22.6 |
| leaf t=0.8 off | 94.65 | 81.50 | 13.15 | 0.00 | 2.96 | 12.1 | 29.0 | 2.71 | 25.4 |
| leaf t=0.8 f=0.2 | 94.20 | 76.10 | 18.10 | 0.00 | 3.25 | 1.7 | 32.2 | 3.04 | 30.1 |
| leaf t=0.7 f=0.2 | 92.29 | 72.03 | 20.26 | 0.00 | 3.43 | 2.0 | 36.1 | 3.15 | 33.4 |
| leaf t=0.5 f=0.2 | 87.31 | 63.06 | 24.25 | 0.00 | 3.75 | 2.9 | 43.4 | 3.28 | 38.4 |

Precision / recall (%) at each rank, leaving a species out:

| config | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| genome t=0.5 off | 99.9 / 99.9 | 95.4 / 92.1 | 93.5 / 88.0 | 92.1 / 82.7 | 90.5 / 76.1 | 86.9 / 67.8 | 18.4 / 3.7 |
| leaf t=0.9 off | 99.9 / 99.9 | 97.9 / 84.7 | 97.1 / 65.1 | 96.2 / 50.8 | 95.8 / 42.2 | 95.0 / 32.7 | 30.1 / 1.5 |
| leaf t=0.9 f=0.0 | 99.9 / 99.9 | 97.8 / 86.5 | 98.1 / 82.3 | 97.8 / 76.8 | 97.5 / 69.1 | 97.0 / 57.4 | 44.5 / 2.7 |
| leaf t=0.9 f=0.2 | 99.9 / 99.9 | 97.9 / 86.5 | 98.1 / 82.2 | 97.8 / 76.5 | 97.5 / 68.6 | 97.0 / 56.8 | 45.4 / 2.3 |
| leaf t=0.9 f=0.5 | 99.9 / 99.9 | 97.9 / 86.4 | 98.2 / 81.2 | 98.0 / 74.6 | 97.7 / 66.3 | 97.2 / 54.1 | 48.3 / 2.0 |
| leaf t=0.8 off | 99.9 / 99.9 | 97.4 / 87.9 | 96.9 / 75.2 | 96.1 / 65.1 | 95.6 / 56.6 | 94.5 / 44.6 | 32.2 / 1.8 |
| leaf t=0.8 f=0.2 | 99.9 / 99.9 | 97.4 / 89.3 | 97.6 / 86.0 | 97.2 / 82.0 | 96.7 / 75.3 | 95.6 / 65.8 | 45.6 / 2.5 |
| leaf t=0.7 f=0.2 | 99.9 / 99.9 | 96.8 / 91.0 | 96.9 / 88.4 | 96.4 / 85.3 | 95.7 / 79.2 | 94.5 / 71.2 | 49.0 / 3.1 |
| leaf t=0.5 f=0.2 | 99.9 / 99.9 | 95.4 / 93.1 | 95.5 / 91.5 | 94.9 / 89.3 | 93.0 / 85.6 | 90.8 / 79.0 | 48.9 / 4.3 |

Leave-one-genome-out (n = 242 500):

| config | precision % | strict % | deeper % | none % | mean rank | species % | genus+ % | yield | correct genus+ % |
|---|---|---|---|---|---|---|---|---|---|
| genome t=0.5 off | 84.78 | 41.88 | 42.90 | 0.00 | 4.76 | 55.7 | 70.3 | 3.93 | 57.2 |
| leaf t=0.9 off | 91.36 | 65.56 | 25.80 | 0.00 | 3.56 | 37.0 | 45.7 | 3.07 | 37.9 |
| leaf t=0.9 f=0.0 | 94.14 | 76.58 | 17.56 | 0.00 | 3.31 | 10.8 | 34.0 | 3.10 | 31.7 |
| leaf t=0.9 f=0.2 | 94.20 | 78.74 | 15.46 | 0.00 | 3.26 | 9.6 | 32.7 | 3.05 | 30.5 |
| leaf t=0.9 f=0.5 | 94.38 | 82.08 | 12.30 | 0.00 | 3.17 | 8.9 | 30.7 | 2.96 | 28.6 |
| leaf t=0.8 off | 90.60 | 61.98 | 28.62 | 0.00 | 3.85 | 39.2 | 50.3 | 3.34 | 42.1 |
| leaf t=0.8 f=0.2 | 93.27 | 76.46 | 16.82 | 0.00 | 3.41 | 9.8 | 35.6 | 3.16 | 33.0 |
| leaf t=0.7 f=0.2 | 92.07 | 73.97 | 18.10 | 0.00 | 3.53 | 10.2 | 37.9 | 3.23 | 34.9 |
| leaf t=0.5 f=0.2 | 89.00 | 68.52 | 20.48 | 0.00 | 3.72 | 10.8 | 42.1 | 3.32 | 37.8 |

Precision / recall (%) at each rank, leaving a genome out:

| config | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| genome t=0.5 off | 99.9 / 99.9 | 95.5 / 92.7 | 93.2 / 88.1 | 91.2 / 83.1 | 89.1 / 77.8 | 86.6 / 72.5 | 73.8 / 43.1 |
| leaf t=0.9 off | 99.9 / 99.9 | 97.2 / 87.9 | 95.3 / 73.7 | 93.1 / 63.6 | 91.1 / 57.8 | 89.4 / 53.4 | 79.0 / 37.5 |
| leaf t=0.9 f=0.0 | 99.9 / 99.9 | 97.5 / 89.3 | 97.7 / 85.4 | 97.3 / 80.9 | 96.5 / 75.2 | 95.9 / 69.2 | 90.9 / 45.3 |
| leaf t=0.9 f=0.2 | 99.9 / 99.9 | 97.5 / 89.3 | 97.7 / 85.3 | 97.3 / 80.7 | 96.5 / 74.8 | 96.0 / 68.9 | 91.4 / 45.1 |
| leaf t=0.9 f=0.5 | 99.9 / 99.9 | 97.5 / 89.2 | 97.8 / 84.6 | 97.4 / 79.4 | 96.5 / 73.3 | 96.0 / 67.1 | 92.0 / 44.2 |
| leaf t=0.8 off | 99.9 / 99.9 | 96.9 / 89.9 | 95.3 / 79.9 | 93.4 / 72.1 | 91.6 / 65.9 | 89.8 / 59.8 | 79.3 / 39.2 |
| leaf t=0.8 f=0.2 | 99.9 / 99.9 | 97.3 / 91.0 | 97.4 / 87.6 | 97.0 / 83.9 | 96.1 / 78.7 | 95.4 / 73.4 | 91.3 / 46.0 |
| leaf t=0.7 f=0.2 | 99.9 / 99.9 | 96.8 / 92.2 | 97.0 / 89.2 | 96.5 / 86.0 | 95.6 / 81.2 | 94.8 / 76.5 | 90.9 / 47.0 |
| leaf t=0.5 f=0.2 | 99.9 / 99.9 | 96.0 / 93.6 | 96.0 / 91.3 | 95.6 / 88.6 | 94.1 / 85.1 | 92.9 / 80.8 | 89.8 / 48.2 |

The guard, leaving a species out, leaf weights, threshold 0.9:

| config | precision % | strict % | deeper % | none % | mean rank | species % | genus+ % | yield | correct genus+ % |
|---|---|---|---|---|---|---|---|---|---|
| leaf t=0.9 f=0.0 | 95.66 | 76.77 | 18.89 | 0.00 | 3.08 | 3.6 | 28.8 | 2.92 | 27.3 |
| leaf t=0.9 f=0.05 | 95.68 | 77.59 | 18.09 | 0.00 | 3.05 | 2.5 | 28.3 | 2.90 | 26.8 |
| leaf t=0.9 f=0.1 | 95.71 | 78.19 | 17.52 | 0.00 | 3.04 | 2.1 | 28.0 | 2.89 | 26.6 |
| leaf t=0.9 f=0.2 | 95.78 | 80.01 | 15.77 | 0.00 | 3.00 | 1.6 | 26.8 | 2.85 | 25.4 |
| leaf t=0.9 f=0.3 | 95.88 | 81.62 | 14.26 | 0.00 | 2.95 | 1.3 | 25.7 | 2.81 | 24.4 |
| leaf t=0.9 f=0.5 | 96.05 | 84.57 | 11.48 | 0.00 | 2.86 | 1.0 | 23.8 | 2.73 | 22.6 |

### Conclusions

* **Abstention beats counting placeholders against lower ranks, at every rank, for the same threshold.**  Leaving a species out,
  `threshold=0.9`, leaf weights: genus 95.0 % precision / 32.7 % recall without abstention, 97.0 / 56.8 with it (guard 0.2); family
  95.8 / 42.2 against 97.5 / 68.6; order 96.2 / 50.8 against 97.8 / 76.5.  The same in leave-one-genome-out (genus 89.4 / 53.4 against 96.0 / 68.9).
  Without it the placeholders ("Xanthomonadaceae bacterium", "uncultured Bacteroidales bacterium") vote against every rank below
  their own, which is why a threshold of 0.9 collapsed the answers of GlobDB's genomes to class and phylum (see below).
* **The guard matters little on average and a lot for single answers.**  From 0 to 0.2 the precision per rank changes by under 0.1 point and the recall by
  under 1 point; the share of answers finer than a placeholder truth (*deeper*) falls from 18.9 % to 15.8 %, i.e. fewer answers that a
  handful of informative genomes decided among many placeholders.  A guard of 0.5 costs 3 points of genus recall.  **Recommended `min_informative=0.2`.**
* **Threshold and recall.**  Abstention with 0.8 resolves about as deep as the old rule (0.5, a vote per genome) but is much more precise: genus
  95.6 / 65.8 against 86.9 / 67.8, family 96.7 / 75.3 against 90.5 / 76.1, order 97.2 / 82.0 against 92.1 / 82.7.  With 0.9 it keeps the precision of
  the default (97 to 98 %) and recovers about half of the recall that the default lost.  0.7 and 0.5 buy recall (genus 71 % and 79 %)
  with precision of 94.5 % and 90.8 %: the old trade-off, at a higher level.
* **Leaf weights** still win slightly over genome weights (+0.3 to +1.6 points of precision, up to 0.08 ranks coarser).
* The species rank stays poor whatever the setting (precision 44 to 52 %, recall under 5 % for a species that is new by construction).

**Recommendation.**  Use abstention with `min_informative=0.2`.  For *naming* (precision first) keep `threshold=0.9`; for *placing* novel
genomes at the deepest defensible rank (resolution first, the use of a nearest-taxon walk) use `threshold=0.8`.  `min_informative=0.2` is the library default (`False` turns it off), `threshold` stays 0.9.
The per-rank trade-off (leaving a species out, leaf weights, guard 0.2):

| threshold | genus | family | order | class |
|---|---|---|---|---|
| 0.9 (naming) | 97.0 / 56.8 | 97.5 / 68.6 | 97.8 / 76.5 | 98.1 / 82.2 |
| 0.8 (placing) | 95.6 / 65.8 | 96.7 / 75.3 | 97.2 / 82.0 | 97.6 / 86.0 |
| 0.7 | 94.5 / 71.2 | 95.7 / 79.2 | 96.4 / 85.3 | 96.9 / 88.4 |

(precision / recall, %).  Naming favours the first row, placing a novel genome the second: it gives up 1.4 points of genus precision for 9 points of genus recall.

### GlobDB: the nearest NCBI taxon of 146 310 genomes without an NCBI record

sylphd walks the GTDB lineage of each GlobDB genome that GTDB does not have, from the species upwards, and takes the first clade with a
placement (`translate` gtdb:232 to ncbi 2026-11, `exclude=uninformative`, `ranks=GTDB_RANKS`, a cache per clade).  The keys are those of
sylphd's `taxonomy_nearest` (146 310); the old rule reproduces sylphd's recorded distribution within 0.2 % (species 43 999 against 44 027,
genus 21 962 against 21 958, order 22 718 both, domain with kingdom 8 435 both).  Rank of the answer:

| setting | domain | phylum | class | order | family | genus | species | informal species |
|---|---|---|---|---|---|---|---|---|
| old: threshold 0.5, genome weights | 8,435 | 9,982 | 17,111 | 22,718 | 22,103 | 21,962 | 43,999 | 40,507 |
| default: threshold 0.9, leaf weights | 26,763 | 38,921 | 37,535 | 16,491 | 11,345 | 9,772 | 5,483 | 5,232 |
| abstention 0.9, guard 0 | 23,189 | 17,120 | 22,542 | 24,129 | 28,966 | 27,063 | 3,301 | 0 |
| **abstention 0.9, guard 0.2** | 23,277 | 17,965 | 23,751 | 26,274 | 27,381 | 26,634 | 1,028 | 0 |
| abstention 0.9, guard 0.5 | 23,707 | 19,873 | 26,815 | 27,191 | 26,631 | 21,598 | 495 | 0 |
| **abstention 0.8, guard 0.2** | 17,722 | 16,770 | 18,440 | 27,560 | 29,959 | 34,704 | 1,155 | 0 |
| abstention 0.7, guard 0.2 | 12,611 | 16,385 | 16,651 | 28,065 | 32,161 | 38,675 | 1,762 | 0 |
| abstention 0.5, guard 0.2 | 4,446 | 15,318 | 15,595 | 22,057 | 38,099 | 47,594 | 3,201 | 0 |

An answer at the order or finer: 81 317 genomes with abstention (0.9, guard 0.2) and 93 378 with 0.8, against 43 091 for the default (5 483 of them informal species) and 110 782
for the old rule (43 999 species, 40 507 of them informal: "Gemmatales bacterium" and the like; informal species cannot be an answer under abstention, their votes are lifted).

`benchmarks/nearest_walk.py` runs the walk with any setting on a table of `key<TAB>lineage`.

Three clades of this walk (`g__Arenimonas`: 120 genomes, `g__Ruminococcoides`: 1 536, `o__Aenigmatarchaeales`: 58):

| clade | old (0.5, genome) | default (0.9, leaf) | abstention 0.9, guard 0.2 | abstention 0.8, guard 0.2 |
|---|---|---|---|---|
| g__Arenimonas | Arenimonas (genus) | Gammaproteobacteria (class) | Arenimonas (genus) | Arenimonas (genus) |
| g__Ruminococcoides | Ruminococcus (genus) | Clostridia (class) | Ruminococcus (genus) | Ruminococcus (genus) |
| o__Aenigmatarchaeales | *Candidatus Aenigmatarchaeota archaeon* (species) | Archaea (domain) | Archaea (domain) | Candidatus Aenigmatarchaeota (phylum) |

`o__Aenigmatarchaeales` is not an unanimous phylum: of its 28.5 informative leaf-weights 24.5 (86 %) are in *Candidatus Aenigmatarchaeota*, 3 in
Nanobdellota and 1 in Microcaldota (and 13.5 are placeholders at the domain, which abstain), so 0.9 correctly refuses the phylum and 0.8 accepts it.

(`g__Arenimonas`: 57 of the 58 informative weight at the genus; 25 abstained.  `g__Ruminococcoides`: 152.8 of 155.2; 66.8 abstained.)

### Cap (an earlier measurement)

`cap=True` never answers finer than the source clade.  Measured before the truth was lifted to its formal ancestor and not part of the current grid:
at threshold 0.9 leaving a species out it bought +2.3 points of precision for −0.12 yield and −0.34 mean rank (leaf + cap the most precise, the coarsest; genome without cap the finest).  It is not
the default because it hides information, but it is the safer setting for naming.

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
