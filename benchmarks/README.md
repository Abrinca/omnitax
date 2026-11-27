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

`--cache` stores the prepared tables (lifted lineages, genome records, and the provenance of the inputs) so reruns skip the ~100 s parse;
`--verify N` cross-checks N random queries (all rules, both `formal`) against `Taxonomy.consensus`.
Output: `results/consensus.md` (all tables), `results/consensus.csv` (raw counts), `results/consensus_precision_resolution.png`, and
`results/provenance.json` (the input files with URL, size, date and sha256, and the genome counts).  Imports from omnitax are at the top of the script.
The run recorded in `results/consensus.md` (with `--verify 300`, which loads NCBI into a temporary SQLite file of about 1.2 GB in `$OMNITAX_TMPDIR`) took 287 s and peaked at 5.6 GB.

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
  `--verify` shows 0 mismatches against `Taxonomy.consensus(..., min_informative=False)` (7,008 comparisons: 300 queries, 12 rules, `formal` and not; the line is in `results/consensus.md`).  The benchmark is plain voting, so
  the library is asked for plain voting explicitly (it is also the library's default for `consensus`).  Ties among equal weights are ordered as in the library, for `top=` too: the heavier vote, then the deeper, then the smaller id as text.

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
| top=0.8 | 95.11 | 83.42 | 11.69 | 0.77 | 2.31 | 2.05 | 16.2 |
| top=0.9 | 96.24 | 87.96 | 8.28 | 1.90 | 1.88 | 1.66 | 11.4 |
| top=0.95 | 96.50 | 89.02 | 7.49 | 4.13 | 1.69 | 1.45 | 9.5 |
| top=0.99 | 96.64 | 89.39 | 7.25 | 6.35 | 1.49 | 1.23 | 8.4 |

Leave-one-genome-out (n = 242 500: all genomes of small species plus the species-balanced sample):

| rule | precision % | strict % | deeper % | none % | mean rank | yield | correct genus+ % |
|---|---|---|---|---|---|---|---|
| threshold=0.5 | 84.78 | 41.88 | 42.90 | 0.00 | 4.76 | 3.93 | 57.2 |
| threshold=0.8 | 90.28 | 61.54 | 28.74 | 0.00 | 3.87 | 3.34 | 42.3 |
| threshold=0.9 | 91.22 | 65.07 | 26.15 | 0.00 | 3.59 | 3.10 | 38.7 |
| threshold=0.95 | 91.55 | 66.50 | 25.05 | 0.00 | 3.38 | 2.90 | 36.2 |
| threshold=0.99 | 91.79 | 67.23 | 24.56 | 0.30 | 3.11 | 2.63 | 33.9 |
| threshold=1.0 | 91.43 | 65.70 | 25.73 | 5.08 | 3.12 | 2.49 | 33.2 |
| top=0.8 | 90.79 | 62.89 | 27.91 | 0.40 | 3.53 | 3.00 | 37.8 |
| top=0.9 | 91.47 | 65.85 | 25.62 | 0.92 | 3.28 | 2.77 | 35.0 |
| top=0.95 | 91.58 | 66.38 | 25.20 | 1.95 | 3.19 | 2.65 | 33.9 |

Precision / recall (%) at each rank, leaving a species out (all rules and both scenarios in `results/consensus.md`):

| rule | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| threshold=0.5 | 99.9 / 99.9 | 95.4 / 92.1 | 93.5 / 88.0 | 92.1 / 82.7 | 90.5 / 76.1 | 86.9 / 67.8 | 18.4 / 3.7 |
| threshold=0.7 | 99.9 / 99.9 | 96.7 / 90.0 | 95.9 / 81.7 | 94.9 / 74.1 | 93.9 / 65.6 | 91.7 / 58.0 | 25.6 / 2.5 |
| threshold=0.9 | 99.9 / 99.9 | 97.8 / 84.5 | 97.1 / 65.5 | 96.2 / 53.2 | 95.7 / 45.8 | 94.7 / 36.7 | 31.9 / 1.7 |
| threshold=0.95 | 99.9 / 99.9 | 98.0 / 79.4 | 96.9 / 53.1 | 95.8 / 41.2 | 95.5 / 36.2 | 94.3 / 26.1 | 30.2 / 1.5 |
| top=0.9 | 99.9 / 98.0 | 97.8 / 71.2 | 96.1 / 42.2 | 94.6 / 31.6 | 93.4 / 24.0 | 90.6 / 13.8 | 32.0 / 1.8 |

### Conclusions

* **The majority rule dominates `top=`**: at every matched precision it resolves deeper, and it never
  returns "none" below 1.0.  `threshold=0.95` (96.28 %, yield 1.99) matches `top=0.9` (96.24 %, yield 1.66) with 20 % more
  yield and no "none" (`top=0.9`: 1.90 %); `threshold=0.99` (96.75 %, yield 1.47) beats `top=0.95` (96.50 %, 1.45) and `top=0.99` (96.64 %, 1.23); `threshold=0.9`
  (95.64 %, yield 2.34) beats `top=0.8` (95.11 %, yield 2.05).  `top=` drops the tail of rare nodes and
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
* Excluding NCBI's uninformative subtrees from the members changes precision by at most 0.15 points (last table of `results/consensus.md`); it is not needed for accuracy.

## `translate_weights.py`: weights, thresholds and abstention

Evaluates the options of `Taxonomy.translate` on the data and scenarios above, with the scoring above (truth lifted to its
formal ancestor; precision and recall per rank).  Source = the GTDB clade of the walk: in leave-one-genome-out the species (then
genus, ...), in leave-one-species-out the genus *minus the hidden species* (then family, ...).  The grid:

* `weight`: `genome` (every genome votes 1) or `leaf` (every GTDB species votes 1 in total, split among its genomes);
* `threshold`: 0.5, 0.7, 0.8, 0.9;
* **abstention** (`min_informative`): *off*, or on with the guard 0, 0.05, 0.1, 0.2, 0.3, 0.5.  *On* lifts the votes on informal
  species to their nearest formal (standard-rank) ancestor, lets the votes on the proper ancestors of a node abstain there, and
  requires the weight that did not abstain to be at least the guard of all the weight.

Every configuration is the measured one in the other respects: the ladder is `GTDB_RANKS` (every vote is lifted to a standard rank) and NCBI's uninformative nodes are excluded.  These two are defaults of `translate` for GTDB → NCBI, so the library's bare call is the same as the configuration *default* below.  (`cap` is not in this grid; it was never measured on the current scoring and there is no number for it.)

```sh
uv run --with numpy python benchmarks/translate_weights.py --taxdump scratch/cache/new_taxdump.tar.gz \
    --gtdb-dir scratch/cache --cache scratch/bench/prepared.pkl --verify 200
```

Output: `results/translate_weights.md` (every configuration, four scenarios, per-rank tables) and `.csv` (which also has the half scenarios), `results/translate_weights_heldout.md` and `results/provenance.json`.  Every clade is a set of numpy
arrays (the weight at or below each node, and at its proper ancestors), hiding a genome or a species adjusts them, and all thresholds and
guards of a query are judged in one vectorised step.  `--verify N` makes two checks against `Taxonomy.translate`, both with 0 mismatches (the lines are at the end of `results/translate_weights.md`):

* **Whole clades**: N = 200 random clades, both weights, thresholds 0.5 and 0.9, abstention off and guards 0 and 0.2, plus the bare `translate(clade, ncbi, weight=, threshold=)` against guard 0.2 (the default must be the measured configuration): 3 200 comparisons.
* **Leave-out queries**, which exercise `delta_genome`, `delta_species`, the adjustment of the arrays and the walk, none of which the whole-clade check touches: 100 random genomes and 100 random species are hidden *in the library itself* (the links of the hidden genome or species are left out of `ncbi.with_links(...)`, on a small copy of NCBI with the nodes of their families), and the walk (species or genus, then family) is asked of `gtdb.translate` for five configurations: 1 000 comparisons.  The queries are drawn among genomes of families of up to 3 000 genomes whose default answer comes from the family or finer (the small copy reaches no higher); this is a restriction of the check, not of the benchmark.

The run recorded here took 555 s and peaked at 4.4 GB with `--verify 200` (`load` builds temporary files, about 80 s for NCBI).

**Held out.**  Every query also counts in the half (A or B) of the GTDB phyla that its own phylum is in (largest phylum to the smaller half in turn: half A has 93 phyla, 93 211 species and 447 713 genomes, with Pseudomonadota and Actinomycetota; half B 99 phyla, 104 696 species, 447 712 genomes, with Bacillota and Bacteroidota).  `results/translate_weights_heldout.md` has the tables by half and shows which configuration two criteria pick on one half (highest yield among those with precision 95 %, or strict precision 80 %, leaving a species out) and what it does on the other.  Result: the gain of abstention over plain voting at the same threshold holds on both halves at every rank from phylum to genus (genus recall leaving a species out, leaf weights 0.9: 37.1 → 61.7 % on half A, 26.4 → 49.9 % on half B).  The picks are not the default: the precision criterion picks leaf weights at 0.9 with no guard on half A and genome weights at 0.9 with no guard on half B, the strict criterion threshold 0.8 with guard 0.5 on both.  So *abstention with a threshold of 0.8 to 0.9* is supported out of sample, the guard 0.2 is not a measured optimum, and every number in the tables below is in-sample.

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

Precision here is "not wrong"; a finer answer than a placeholder truth counts as consistent.  That is also what abstention produces, so read the strict column next to it (below).

* **Abstention beats counting placeholders against lower ranks, at every rank from phylum to genus, for the same threshold, judged where the truth has the rank.**  Leaving a species out,
  `threshold=0.9`, leaf weights: genus 95.0 % precision / 32.7 % recall without abstention, 97.0 / 56.8 with it (guard 0.2); family
  95.8 / 42.2 against 97.5 / 68.6; order 96.2 / 50.8 against 97.8 / 76.5.  The same in leave-one-genome-out (genus 89.4 / 53.4 against 96.0 / 68.9).
  Without it the placeholders ("Xanthomonadaceae bacterium", "uncultured Bacteroidales bacterium") vote against every rank below
  their own, which is why a threshold of 0.9 collapsed the answers of GlobDB's genomes to class and phylum (see below).
  **The cost shows in the strict column**: leaving a species out at `t=0.9`, leaf weights, strict precision (correct only) goes from 87.06 to 80.01 % and the share of answers deeper than the (placeholder) truth from 8.87 to 15.77 %; leaving a genome out 65.56 → 78.74 % strict (deeper 25.80 → 15.46 %), where abstention *raises* it.  The lenient score cannot say whether the deeper answers of the first case are right, because the truth stops at the placeholder; the per-rank tables can, where the truth has the rank, and they favour abstention.
* **The guard matters little on average and somewhat for single answers.**  From 0 to 0.2 (leaf weights, thresholds 0.5 to 0.9, leaving a species out) the precision per rank from domain to genus changes by 0.1 point at most and the recall by at most 0.9 points; at the species rank
  precision changes by up to 1.5 points (0.9: 44.5 → 45.4 %).  The share of answers finer than a placeholder truth (*deeper*) falls from 18.9 % to 15.8 %, i.e. fewer answers that a
  handful of informative genomes decided among many placeholders.  A guard of 0.5 costs 3 points of genus recall.  **`min_informative=0.2`** is the library's default for GTDB → NCBI; the held-out check above did not pick it (see there), so it is a judgement, not an optimum.
* **Threshold and recall.**  Abstention with 0.8 resolves about as deep as the old rule (0.5, a vote per genome) but is much more precise: genus
  95.6 / 65.8 against 86.9 / 67.8, family 96.7 / 75.3 against 90.5 / 76.1, order 97.2 / 82.0 against 92.1 / 82.7.  With 0.9 it keeps the precision of
  the default (97 to 98 %) and recovers about half of the recall that the default lost.  0.7 and 0.5 buy recall (genus 71 % and 79 %)
  with precision of 94.5 % and 90.8 %: the old trade-off, at a higher level.
* **Leaf weights** still win slightly over genome weights (leaving a species out +0.3 to +1.6 points of precision, leaving a genome out +0.1 to +0.8, up to 0.08 ranks coarser).
* The species rank stays poor whatever the setting (leaving a species out: precision 26.7 to 51.7 % over the 48 abstention configurations, recall under 7 %, for a species that is new by construction).

**Recommendation.**  For GTDB → NCBI the library default is abstention with `min_informative=0.2`, threshold 0.9, the ladder `GTDB_RANKS` and NCBI's uninformative nodes excluded: the bare `translate` call is this configuration.  For *naming* (precision first) keep `threshold=0.9`; for *placing* novel
genomes at the deepest defensible rank (resolution first, the use of a nearest-taxon walk) use `threshold=0.8`.  `min_informative=False`, `ranks=()` and `exclude=()` turn the parts off (unmeasured pairs have all three off).
The per-rank trade-off (leaving a species out, leaf weights, guard 0.2):

| threshold | genus | family | order | class |
|---|---|---|---|---|
| 0.9 (naming) | 97.0 / 56.8 | 97.5 / 68.6 | 97.8 / 76.5 | 98.1 / 82.2 |
| 0.8 (placing) | 95.6 / 65.8 | 96.7 / 75.3 | 97.2 / 82.0 | 97.6 / 86.0 |
| 0.7 | 94.5 / 71.2 | 95.7 / 79.2 | 96.4 / 85.3 | 96.9 / 88.4 |

(precision / recall, %).  Naming favours the first row, placing a novel genome the second: it gives up 1.4 points of genus precision for 9 points of genus recall.

### The ladder has no kingdom

`GTDB_RANKS` (domain ... species) has no kingdom, so the measured configuration cannot answer at kingdom; where clades agree on a kingdom but not on a phylum it falls to the domain.  The leave-out benchmark was not run with a kingdom in the ladder (it would change the rank indices, so every table).  The GlobDB walk below has a row for it.

### GlobDB: the nearest NCBI taxon of 146 310 genomes without an NCBI record

`nearest_walk.py` walks the GTDB lineage of each GlobDB genome that GTDB does not have, from the species upwards, and takes the first clade with a placement (`gtdb.translate(clade, ncbi, ...)`, each clade once; 208 925 distinct clades).  The keys are those of
`taxonomy_nearest` in sylphd's GlobDB r232 metadata database, read through its `taxonomy_entry` lineages; the database's sha256 and date are in `results/globdb.md`.  The list itself is sylphd's and is not committed.  There is no truth: the table is a distribution.  Rank of the answer (84 s on 12 processes):

| setting | domain | kingdom | phylum | class | order | family | genus | species | informal species |
|---|---|---|---|---|---|---|---|---|---|
| old: threshold 0.5, genome weights, no abstention | 8,435 | 0 | 9,998 | 17,119 | 22,718 | 22,055 | 21,958 | 44,027 | 40,537 |
| leaf, threshold 0.9, no abstention | 26,763 | 0 | 38,926 | 37,539 | 16,490 | 11,334 | 9,771 | 5,487 | 5,238 |
| abstention 0.9, guard 0 | 23,194 | 0 | 17,105 | 22,574 | 24,129 | 28,911 | 27,110 | 3,287 | 0 |
| **abstention 0.9, guard 0.2 (default)** | 23,280 | 0 | 17,967 | 23,751 | 26,274 | 27,324 | 26,688 | 1,026 | 0 |
| abstention 0.9, guard 0.5 | 23,710 | 0 | 19,876 | 26,814 | 27,191 | 26,617 | 21,609 | 493 | 0 |
| abstention 0.8, guard 0.2 | 17,725 | 0 | 16,773 | 18,501 | 27,668 | 29,780 | 34,710 | 1,153 | 0 |
| abstention 0.7, guard 0.2 | 12,610 | 0 | 16,387 | 16,653 | 28,146 | 32,071 | 38,678 | 1,765 | 0 |
| abstention 0.5, guard 0.2 | 4,448 | 0 | 15,322 | 15,594 | 22,059 | 38,090 | 47,600 | 3,197 | 0 |
| default, kingdom added to the ladder (not measured against a truth) | 14,117 | 9,164 | 17,967 | 23,751 | 26,274 | 27,324 | 26,688 | 1,025 | 0 |

An answer at the order or finer: 81 312 genomes with abstention (0.9, guard 0.2) and 93 311 with 0.8, against 43 082 for plain voting at 0.9 (5 487 species answers, 5 238 of them informal species) and 110 758
for the old rule (44 027 species, 40 537 of them informal; informal species cannot be an answer under abstention, their votes are lifted).

### Four real clades

`clades.py` (`results/clades.md`) translates four GTDB clades of the walk and says what each default answer rests on, on the full data:

| clade | old (0.5, genome) | leaf 0.9, no abstention | abstention 0.9, guard 0.2 (default) | abstention 0.8, guard 0.2 |
|---|---|---|---|---|
| g__Arenimonas | Arenimonas (genus) | Gammaproteobacteria (class) | Arenimonas (genus) | Arenimonas (genus) |
| g__Ruminococcoides | Ruminococcus (genus) | Clostridia (class) | Ruminococcus (genus) | Ruminococcus (genus) |
| o__Aenigmatarchaeales | *Candidatus* Aenigmatarchaeota archaeon (species) | Archaea (domain) | Archaea (domain) | *Candidatus* Aenigmatarchaeota (phylum) |
| g__Thiolapillus | *Thiolapillus* sp. (species) | Gammaproteobacteria (class) | Sedimenticolaceae (family) | Sedimenticola (genus) |

* `g__Arenimonas`: 120 genomes in 83 species; 57.0 of the 58.0 informative weight is at the genus, 25.0 abstained.
* `g__Ruminococcoides`: 1 531 genomes in 222 species; 152.8 of 155.2 informative weight at the genus, 66.8 abstained.
* `o__Aenigmatarchaeales`: 42 species; of 28.5 informative leaf-weights 24.5 (86 %) are in *Candidatus* Aenigmatarchaeota, 3 in Nanobdellota and 1 in Microcaldota; 13.5 are placeholders at the domain, which abstain, so 0.9 refuses the phylum and 0.8 accepts it.
* `g__Thiolapillus`: 20 species-weights, 15 for *Sedimenticola*, 2 for *Thiolapillus*, 1 for *Chromatiaceae*, 2 placeholders above the order.

### Cap

`cap=True` never answers finer than the source clade.  It has **no measurement** in the current benchmark (an earlier one used a different scoring and is not published, so its numbers were removed).  It is not
the default because it hides information.  The release table below shows it on seven nodes.

### GTDB 214.1 → 232 for a few nodes (threshold 0.9, real releases)

From `results/clades.md` (`clades.py --releases`); the defaults of an unmeasured pair (plain voting, no ladder).  Only two nodes differ between the four settings:

| 214.1 node | genome weights | leaf weights | genome weights + cap | leaf weights + cap |
|---|---|---|---|---|
| g__Pseudomonas | *Pseudomonas aeruginosa* (species) | Pseudomonas (genus) | Pseudomonas (genus) | Pseudomonas (genus) |
| g__Escherichia | Enterobacteriaceae (family) | Escherichia (genus) | Enterobacteriaceae (family) | Escherichia (genus) |

*Streptomyces*, *Lactobacillus*, *Bacillus*, *Clostridium* (genus) and *Lachnospiraceae* (family) give themselves under all four.  Why *Escherichia* by genome weights lands on the family was not measured.  The cap only changes *Pseudomonas*, whose genome-weighted answer was a species.
