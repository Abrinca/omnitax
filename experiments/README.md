# Benchmarks

## `consensus.py`: which consensus rule places a GTDB clade into NCBI best?

Compares omnitax's majority rule (`threshold=t`: deepest node that strictly more than `t` of the
weight has as ancestor-or-self; `t=1.0` is the strict LCA) with multitax's heuristic (`top=p`: keep the
most common nodes until they cover `p` of the weight, then take their LCA).

### Run

```sh
# GTDB r232 {ar53,bac120}_{taxonomy,metadata}_r232.tsv.gz in one directory (here scratch/cache), and NCBI's new_taxdump.tar.gz
mkdir -p scratch/bench/tmp; export OMNITAX_TMPDIR=$PWD/scratch/bench/tmp
uv run --with matplotlib python benchmarks/consensus.py \
    --taxdump scratch/cache/new_taxdump.tar.gz --gtdb-dir scratch/cache \
    --cache scratch/bench/prepared.pkl --verify 300
```

`--cache` stores the prepared tables (lifted lineages, genome records, and the provenance of the inputs) so reruns skip the ~100 s parse;
`--verify N` cross-checks N random queries (all rules, both `formal`) against `Taxonomy.consensus`.
Output: `results/consensus.md` (all tables), `results/consensus.csv` (raw counts), `results/consensus_precision_resolution.png`, and
`results/provenance.json` (the input files with URL, size, date and sha256, and the genome counts).  Imports from omnitax are at the top of the script.
The run recorded in `results/consensus.md` (with `--verify 300`, which loads NCBI into a temporary SQLite file of about 1.2 GB in `$OMNITAX_TMPDIR`) took 251 s and peaked at 5.6 GB.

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

Every configuration is the measured one in the other respects: the ladder is `GTDB_RANKS` (every vote is lifted to a standard rank) and NCBI's uninformative nodes are excluded.  These two are defaults of `translate` for GTDB → NCBI, so the library's bare call is the same as the configuration *default* below.  (`cap` is in the tables as separate rows, `... cap`: 96 configurations, 48 of them with `cap=True`.  `cap` lifts an answer finer than the GTDB clade that was asked to that rank; the walk asks the clades species, genus, family, ..., so the cap is relative to the clade of the step.)

```sh
uv run --with numpy python benchmarks/translate_weights.py --taxdump scratch/cache/new_taxdump.tar.gz \
    --gtdb-dir scratch/cache --cache scratch/bench/prepared.pkl --verify 200
```

Output: `results/translate_weights.md` (every configuration, four scenarios, per-rank tables) and `.csv` (which also has the half scenarios), `results/translate_weights_heldout.md` and `results/provenance.json`.  Every clade is a set of numpy
arrays (the weight at or below each node, and at its proper ancestors), hiding a genome or a species adjusts them, and all thresholds and
guards of a query are judged in one vectorised step.  `--verify N` makes two checks against `Taxonomy.translate`, both with 0 mismatches (the lines are at the end of `results/translate_weights.md`):

* **Whole clades**: N = 200 random clades, both weights, thresholds 0.5 and 0.9, abstention off and guards 0 and 0.2, plus the bare `translate(clade, ncbi, weight=, threshold=)` against guard 0.2 (the default must be the measured configuration), each with and without `cap`: 5 600 comparisons.
* **Leave-out queries**, which exercise `delta_genome`, `delta_species`, the adjustment of the arrays and the walk, none of which the whole-clade check touches: 100 random genomes and 100 random species are hidden *in the library itself* (the links of the hidden genome or species are left out of `ncbi.with_links(...)`, on a small copy of NCBI with the nodes of their families), and the walk (species or genus, then family) is asked of `gtdb.translate` for seven configurations (two of them with `cap`): 1 400 comparisons.  The queries are drawn among genomes of families of up to 3 000 genomes whose default answer comes from the family or finer (the small copy reaches no higher); this is a restriction of the check, not of the benchmark.

The run recorded here took 657 s and peaked at 4.4 GB with `--verify 200` (`load` builds temporary files, about 80 s for NCBI).

**Held out.**  Every query also counts in the half (A or B) of the GTDB phyla that its own phylum is in (largest phylum to the smaller half in turn: half A has 93 phyla, 93 211 species and 447 713 genomes, with Pseudomonadota and Actinomycetota; half B 99 phyla, 104 696 species, 447 712 genomes, with Bacillota and Bacteroidota).  `results/translate_weights_heldout.md` has the tables by half and shows which configuration two criteria pick on one half (highest yield among those with precision 95 %, or strict precision 80 %, leaving a species out) and what it does on the other.  Result: the gain of abstention over plain voting at the same threshold holds on both halves at every rank from phylum to genus (genus recall leaving a species out, leaf weights 0.9: 37.1 → 61.7 % on half A, 26.4 → 49.9 % on half B).  The picks are not the default: the precision criterion picks leaf weights at 0.9 with no guard on half A and genome weights at 0.9 with no guard on half B, the strict criterion threshold 0.8 with guard 0.5 on both.  So *abstention with a threshold of 0.8 to 0.9* is supported out of sample, the guard 0.2 is not a measured optimum, and every number in the tables below is in-sample.

### Results

Leave-one-species-out (n = 197 907), a selection (all 96 configurations, 48 without and 48 with `cap`, in `results/translate_weights.md`):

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

### A ladder with a kingdom

`translate_weights.py --ladder kingdom --out results/kingdom` runs the whole benchmark with the ladder domain, kingdom, phylum, ..., species: the truths are lifted to it, the answers may be a kingdom (NCBI's *Bacillati*, *Pseudomonadati*), and `ranks=` of the library is the same ladder; the walk over GTDB's clades and everything else is as above.  It gave 0 mismatches against `Taxonomy.translate` (2 800 whole-clade and 699 leave-out comparisons, `--verify 100`).  The results are in `results/kingdom/`.  Precision / recall per rank leaving a species out:

| config | domain | kingdom | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|---|
| leaf t=0.9 off | 99.9 / 99.9 | 98.9 / 90.1 | 97.9 / 84.7 | 97.1 / 65.1 | 96.2 / 50.8 | 95.8 / 42.2 | 95.0 / 32.7 | 30.1 / 1.5 |
| leaf t=0.9 f=0.2 | 99.9 / 99.9 | 98.9 / 92.6 | 97.9 / 86.5 | 98.1 / 82.2 | 97.8 / 76.5 | 97.5 / 68.6 | 97.0 / 56.8 | 45.4 / 2.3 |
| leaf t=0.8 f=0.2 | 99.9 / 99.9 | 98.7 / 94.0 | 97.4 / 89.3 | 97.6 / 86.0 | 97.2 / 82.0 | 96.7 / 75.3 | 95.6 / 65.8 | 45.6 / 2.5 |

and leaving a genome out:

| config | domain | kingdom | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|---|
| leaf t=0.9 off | 99.9 / 99.9 | 98.7 / 92.5 | 97.2 / 87.9 | 95.3 / 73.7 | 93.1 / 63.6 | 91.1 / 57.8 | 89.4 / 53.4 | 79.0 / 37.5 |
| leaf t=0.9 f=0.2 | 99.9 / 99.9 | 98.9 / 94.2 | 97.5 / 89.3 | 97.7 / 85.3 | 97.3 / 80.7 | 96.5 / 74.8 | 96.0 / 68.9 | 91.4 / 45.1 |
| leaf t=0.8 f=0.2 | 99.9 / 99.9 | 98.7 / 95.0 | 97.3 / 91.0 | 97.4 / 87.6 | 97.0 / 83.9 | 96.1 / 78.7 | 95.4 / 73.4 | 91.3 / 46.0 |

Every rank from phylum down is the same as with GTDB's seven ranks (the rows of the first tables above); the new column is the kingdom, and it takes answers from the domain.  At the default (`leaf t=0.9 f=0.2`; shares of answers by rank are the `pred_*` columns of the two `.csv` files) leaving a species out, 12.75 % of the queries were answered at the domain and now 7.28 % are, with 5.47 % at the kingdom (leaving a genome out: 9.60 % at the domain, now 5.77 % and 3.83 %).  The kingdom of an answer is right for 98.9 % of the answers that reach it (leaving a species out; recall 92.6 %, against the domain's 99.9 %).  The price is small and in the right direction for a finer answer: overall strict precision goes from 80.01 to 79.65 % leaving a species out (78.74 to 78.49 % leaving a genome out), precision from 95.78 to 95.66 % (94.20 to 94.11 %).  *Yield* and *mean rank* are not comparable with the seven-rank tables (every rank below the domain moves one place).  The default ladder stays `GTDB_RANKS`: the kingdom is a rank GTDB does not have, the gain is that about 4 to 5 queries in 100 are answered at the kingdom instead of the domain, and the ladder is one argument away (`ranks=("domain", "kingdom", "phylum", "class", "order", "family", "genus", "species")`).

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

### The guard, decided

The criterion was fixed before looking (see "How the guard of GTDB → NCBI is decided" below): at threshold 0.9 with leaf weights, leaving a species out, keep the guards with a strict precision of at least 80 % and take the highest yield; replace 0.2 only if both halves and the full set pick the same value.  `results/translate_weights_heldout.md` has the tables for off, 0, 0.05, 0.1, 0.2, 0.3 and 0.5 on each half and on the full set.  The picks:

| picked on | guard |
|---|---|
| A | 0.3 |
| B | 0.2 |
| all | 0.2 |

Same value on both halves and the full set: **no**; the guard of the default stays unchanged.


Half A misses the floor with 0.2 by 0.28 points (strict 79.72 %), so it picks 0.3; half B and the full set pick 0.2.  The picks are not the same, so **the guard stays at 0.2**, and it is *not supported by the held-out check*: a choice between 0.2 and 0.3 hangs on 0.28 points of strict precision, and the other criterion of the held-out report (precision of 95 %, no strict floor) picks the guard 0, abstention without a guard.  What the check supports is abstention itself, with a guard between 0.2 and 0.5 if strict precision matters.  It is kept at 0.2 as the value the earlier tables and tests used; nothing here says it is better than 0.3.

### Cap

`cap=True` never answers finer than the clade that was asked.  Measured as separate rows of the grid (`... cap`), on the same queries (`results/translate_weights_heldout.md`, last section; all rows in `results/translate_weights.md`):

| scenario | config | precision % | strict % | deeper % | mean rank | species % | yield | correct genus+ % |
|---|---|---|---|---|---|---|---|---|
| leaving a species out | genome t=0.5 off | 85.25 | 50.45 | 34.80 | 4.35 | 36.6 | 3.59 | 48.9 |
| leaving a species out | genome t=0.5 off cap | 90.71 | 77.86 | 12.85 | 3.25 | 0.0 | 2.94 | 28.4 |
| leaving a species out | leaf t=0.9 off | 95.93 | 87.06 | 8.87 | 2.48 | 9.3 | 2.29 | 18.3 |
| leaving a species out | leaf t=0.9 off cap | 97.28 | 93.81 | 3.47 | 2.16 | 0.0 | 2.08 | 12.4 |
| leaving a species out | leaf t=0.9 f=0.2 | 95.78 | 80.01 | 15.77 | 3.00 | 1.6 | 2.85 | 25.4 |
| leaving a species out | leaf t=0.9 f=0.2 cap | 96.11 | 80.80 | 15.32 | 2.98 | 0.0 | 2.85 | 25.5 |
| leaving a species out | leaf t=0.8 f=0.2 | 94.20 | 76.10 | 18.10 | 3.25 | 1.7 | 3.04 | 30.1 |
| leaving a species out | leaf t=0.8 f=0.2 cap | 94.56 | 76.98 | 17.58 | 3.22 | 0.0 | 3.04 | 30.1 |
| leaving a species out | genome t=0.9 f=0.2 | 95.38 | 79.80 | 15.57 | 3.00 | 2.0 | 2.83 | 24.4 |
| leaving a species out | genome t=0.9 f=0.2 cap | 95.82 | 80.94 | 14.88 | 2.97 | 0.0 | 2.84 | 24.5 |
| leaving a genome out | genome t=0.5 off | 84.78 | 41.88 | 42.90 | 4.76 | 55.7 | 3.93 | 57.2 |
| leaving a genome out | genome t=0.5 off cap | 87.80 | 58.16 | 29.65 | 4.08 | 34.0 | 3.51 | 44.1 |
| leaving a genome out | leaf t=0.9 off | 91.36 | 65.56 | 25.80 | 3.56 | 37.0 | 3.07 | 37.9 |
| leaving a genome out | leaf t=0.9 off cap | 92.20 | 70.02 | 22.18 | 3.35 | 30.9 | 2.94 | 33.9 |
| leaving a genome out | leaf t=0.9 f=0.2 | 94.20 | 78.74 | 15.46 | 3.26 | 9.6 | 3.05 | 30.5 |
| leaving a genome out | leaf t=0.9 f=0.2 cap | 94.38 | 79.18 | 15.20 | 3.25 | 8.6 | 3.05 | 30.5 |
| leaving a genome out | leaf t=0.8 f=0.2 | 93.27 | 76.46 | 16.82 | 3.41 | 9.8 | 3.16 | 33.0 |
| leaving a genome out | leaf t=0.8 f=0.2 cap | 93.47 | 76.95 | 16.52 | 3.39 | 8.8 | 3.16 | 32.9 |
| leaving a genome out | genome t=0.9 f=0.2 | 94.01 | 78.61 | 15.40 | 3.26 | 9.8 | 3.04 | 29.8 |
| leaving a genome out | genome t=0.9 f=0.2 cap | 94.22 | 79.20 | 15.01 | 3.24 | 8.6 | 3.04 | 29.8 |

At the default (`leaf t=0.9 f=0.2`) it raises strict precision by 0.8 points leaving a species out and by 0.4 leaving a genome out and costs no yield; without abstention it raises strict precision much more (87.06 → 93.81 %, leaving a species out, at 0.9) because it removes the species answers, which are wrong by construction when the species is hidden (answers at the species rank fall from 9.3 % to 0).  It is not the default: the gain at the default is small and `cap` hides information (nothing finer than the node asked), which is the user's choice.  The release table below shows it on seven nodes.

### GTDB 214.1 → 232 for a few nodes (threshold 0.9, real releases)

From `results/clades.md` (`clades.py --releases`); the defaults of an unmeasured pair (plain voting, no ladder).  Only two nodes differ between the four settings:

| 214.1 node | genome weights | leaf weights | genome weights + cap | leaf weights + cap |
|---|---|---|---|---|
| g__Pseudomonas | *Pseudomonas aeruginosa* (species) | Pseudomonas (genus) | Pseudomonas (genus) | Pseudomonas (genus) |
| g__Escherichia | Enterobacteriaceae (family) | Escherichia (genus) | Enterobacteriaceae (family) | Escherichia (genus) |

*Streptomyces*, *Lactobacillus*, *Bacillus*, *Clostridium* (genus) and *Lachnospiraceae* (family) give themselves under all four.  Why *Escherichia* by genome weights lands on the family was not measured.  The cap only changes *Pseudomonas*, whose genome-weighted answer was a species.

## `ncbi_to_gtdb.py`: NCBI → GTDB

The other direction. Unlike GTDB → NCBI it was unmeasured when 0.1.0 came out, and it behaves differently: one NCBI species is often spread over several
GTDB species (GTDB splits and renames), so a high threshold answers at the genus or the family. This section is the design, written down before the results.

### Design

* **Data and keys** are those above: NCBI 2026-11-26, GTDB r232, the 901 341 genomes that GTDB's metadata links to an NCBI taxid.  A genome is a key; it sits at an NCBI node (its taxid, the *unit* of leaf weights) and at a GTDB species (its *vote*).
  Votes are all genomes under the query node, *including* those under NCBI's uninformative subtrees (the library has no way to leave source-side votes out: `exclude=` is about the target, and GTDB has no uninformative nodes).
* **Queries** are NCBI nodes of the seven standard ranks (domain … species).  A query is a node that holds genomes with a GTDB link.  Nodes of other ranks (strain, subspecies, no rank) are not asked; a genome at one is asked at its nearest standard ancestor, as in the other benchmark.
* **Leave-one-genome-out** (the analogue of the first scenario): hide one genome and ask for its NCBI node (the species, or the nearest standard rank above it) with that genome's link left out, so the answer rests on its relatives; then, like a nearest-taxon walk, if the node gives no answer, its standard-rank ancestors in turn (genus, family, …).  Queries: all genomes of NCBI nodes with three or fewer eligible genomes, plus a species-balanced sample of 20 000 of the others, two per node (seed 1).  *Eligible* genomes are those not under NCBI's uninformative nodes: the others are never asked, only voters.
* **Leave-one-species-out**: hide a formal NCBI species (standard rank species, `specified_species` not false) with all its genomes, and ask for its genus (then family, …) without them.  Each genome of the hidden species is a truth, a species weighs 1.  This is the case of a species that GTDB has no genome of.
* **Truth**: the GTDB lineage of the hidden genome (its GTDB species and the six ranks above it), which every GTDB genome has in full.  So *correct* is "the answer is an ancestor-or-self of the truth" and everything else is *wrong*: there is no "consistent deeper" outcome (the other benchmark needed one because NCBI truths can stop at a placeholder), and an answer that is wrong by naming the wrong species of a spread species counts as wrong.  GTDB's placeholder names (`s__ECMA0423 sp047199055`) are species like any other, and a suffixed split (`g__Bacillus_A`) is a different node from `g__Bacillus`.  **Strict** scores count node identity.  A **lenient** score is also given: a node counts as right if its name equals the truth's at that rank after dropping GTDB's `_A`, `_B` suffixes (so `g__Bacillus` for `g__Bacillus_A` is right); it says how much of the error is the suffix splits, and is never used to choose.
* **Metrics** as before, per rank: recall = right at the rank / all truths (every truth has every rank), precision = right at the rank / answers that reach it; overall strict and lenient precision (correct / answered), none, mean rank, *yield* (mean rank index when correct, 0 when wrong or none).
* **NCBI-side inputs.** Informal species ("Escherichia sp. 4", `specified_species` false) *are* asked: a genome whose nearest standard node is one has it as its query node; they are reported as their own stratum (`informal species`), not mixed into the rank rows.  Nodes under NCBI's uninformative subtrees ("environmental samples", "unclassified X") are *not* asked: their genomes vote when a higher node is asked but are never a query or a truth; what the library does when such a node is the source is not measured.
* **Grid** (32 configurations): weight `leaf` or `genome`; threshold 0.5, 0.7, 0.8, 0.9; `ranks=GTDB_RANKS` or none; `cap` or not.
  * *Abstention* (`min_informative`) is left out: it acts on votes that end at a proper ancestor of a candidate, and every vote here is a GTDB species, so nothing ever abstains and the guard (a share of all weight that is never below 1) never bites.  `--verify` checks that on real queries (`min_informative=0.2` against `False`: 0 differences).
  * `exclude=` is left out for the same reason (GTDB has no uninformative nodes).
  * The ladder can differ from none only where the answer would be the GTDB root (a clade of both domains); `cap` lifts an answer finer than the query node to the query's rank.
* **Held out** from the start: the GTDB phyla of the truths are split into the same two halves A and B as above; a configuration is picked on one half and judged on the other, both ways.
* **Verification**: the arrays are cross-checked against `Taxonomy.translate` for whole nodes (nothing hidden) and for leave-out queries (the links of the hidden genome or species left out of `ncbi.with_links(...)`), as in `translate_weights.py`.

### How the default is decided (fixed before the held-out halves were looked at)

* **Criterion** (naming, precision first, then yield): in leave-one-genome-out on the picking half, among the 32 configurations whose strict precision is at least 95 %, the highest *yield*; ties go to the higher threshold. If none reaches 95 %, the one with the highest strict precision.
* **A default is entered in `DEFAULTS[("ncbi", "gtdb")]` only if** (1) both halves pick the same configuration, (2) on each held-out half its strict precision is at least 95 % and its yield is at least 0.1 above the fallback's (threshold 0.9, leaf weights, no ladder, no cap, plain voting), and (3) the same holds on the full set.  Otherwise the fallback stays, and the answer-rank distribution of species queries under it is documented.
* The *answer-rank distribution* of species-rank queries (every NCBI species with genomes asked with nothing hidden, as `ncbi.translate("562", gtdb)` does) is reported for the fallback and for the best configuration of the criterion.

### How the guard of GTDB → NCBI is decided (also fixed in advance)

* **Criterion**: the guard is chosen among `off` (plain voting), 0, 0.05, 0.1, 0.2, 0.3 and 0.5, at threshold 0.9 and leaf weights (the documented purpose: naming).  In leave-one-species-out on the picking half, keep the guards with a **strict precision of at least 80 %** (the strict number is the one that abstention could lose) and take the one with the highest *yield*.
* **A guard replaces 0.2 only if** the same value is picked on both halves and on the full set.  If not, 0.2 stays and is documented as not supported by the held-out check.

### Results

All numbers are in `results/ncbi_to_gtdb.md`, `results/ncbi_to_gtdb_heldout.md` (and the `.csv` files); the inputs are in `results/ncbi_to_gtdb_provenance.json`.  `--verify 200` gave 0 mismatches against the library:
4 800 comparisons of whole NCBI nodes (200 nodes of the order or finer, both weights, thresholds 0.5 and 0.9, with and without ladder and cap, abstention 0.2 against off, and the bare call against the pair's defaults) and 1 000 comparisons of leave-out queries
(100 genomes and 100 species hidden in the library itself, five configurations); with abstention 0.2 the answers differ from plain voting in 0 of the whole-node comparisons, as argued above.  Every table below is **strict** unless it says lenient.

**Leave-one-genome-out** (n = 114 200 queries; 75 323 of them ask an informal species, 38 877 a formal species):

| config | strict precision % | lenient precision % | none % | mean rank | species % | genus+ % | yield |
|---|---|---|---|---|---|---|---|
| genome t=0.5 | 79.30 | 82.16 | 0.00 | 5.03 | 36.7 | 80.7 | 3.94 |
| leaf t=0.5 | 82.94 | 85.90 | 0.00 | 5.00 | 32.6 | 81.1 | 4.14 |
| leaf t=0.7 | 89.30 | 91.06 | 0.00 | 4.80 | 28.9 | 73.6 | 4.25 |
| leaf t=0.8 | 91.54 | 93.07 | 0.00 | 4.71 | 27.3 | 70.0 | 4.27 |
| genome t=0.9 | 93.50 | 94.63 | 0.00 | 4.53 | 25.6 | 62.4 | 4.19 |
| leaf t=0.9 | 93.72 | 94.90 | 0.00 | 4.57 | 25.7 | 62.4 | 4.23 |
| leaf t=0.9 cap | 94.65 | 95.85 | 0.00 | 4.49 | 22.7 | 62.2 | 4.20 |
| leaf t=0.8 cap | 93.08 | 94.62 | 0.00 | 4.61 | 23.4 | 69.5 | 4.25 |
| leaf t=0.5 cap | 87.43 | 90.52 | 0.00 | 4.83 | 25.8 | 79.7 | 4.19 |

**Leave-one-species-out** (n = 24 423 formal species):

| config | strict precision % | lenient precision % | none % | mean rank | species % | genus+ % | yield |
|---|---|---|---|---|---|---|---|
| genome t=0.5 | 74.86 | 78.49 | 0.00 | 5.00 | 15.8 | 87.1 | 3.61 |
| leaf t=0.5 | 81.31 | 84.83 | 0.00 | 4.93 | 9.1 | 87.3 | 3.94 |
| leaf t=0.7 | 87.57 | 89.80 | 0.00 | 4.78 | 6.6 | 78.7 | 4.11 |
| leaf t=0.8 | 90.64 | 92.26 | 0.00 | 4.68 | 4.9 | 72.6 | 4.18 |
| genome t=0.9 | 93.20 | 93.90 | 0.00 | 4.44 | 4.4 | 60.8 | 4.07 |
| leaf t=0.9 | 93.69 | 94.25 | 0.00 | 4.51 | 4.2 | 61.5 | 4.16 |
| leaf t=0.9 cap | 97.17 | 97.88 | 0.00 | 4.46 | 0.0 | 61.0 | 4.33 |
| leaf t=0.8 cap | 94.85 | 96.64 | 0.00 | 4.62 | 0.0 | 71.9 | 4.38 |
| leaf t=0.5 cap | 89.56 | 93.59 | 0.00 | 4.82 | 0.0 | 85.6 | 4.31 |

Strict precision and recall per rank, leave-one-genome-out:

| config | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| leaf t=0.5 | 100.0 / 100.0 | 99.1 / 98.2 | 98.4 / 96.9 | 97.1 / 93.2 | 95.4 / 88.2 | 90.2 / 73.2 | 77.9 / 25.4 |
| leaf t=0.9 | 100.0 / 99.9 | 99.4 / 97.3 | 99.2 / 95.1 | 99.0 / 89.9 | 98.7 / 82.6 | 96.2 / 60.0 | 84.6 / 21.7 |
| leaf t=0.9 cap | 100.0 / 99.9 | 99.4 / 97.3 | 99.3 / 92.8 | 99.0 / 88.5 | 98.8 / 81.9 | 96.4 / 59.9 | 86.1 / 19.5 |

By the rank of the query node (leave-one-genome-out; `informal species` are queries at an NCBI species with `specified_species` false):

| config | query node | n | strict precision % | lenient precision % | none % | mean rank | species % | genus+ % | yield |
|---|---|---|---|---|---|---|---|---|---|
| leaf t=0.9 | informal species | 75323 | 94.38 | 94.82 | 0.00 | 4.17 | 9.7 | 50.7 | 3.89 |
| leaf t=0.9 | species | 38877 | 92.46 | 95.08 | 0.00 | 5.33 | 56.8 | 85.0 | 4.89 |
| leaf t=0.5 | informal species | 75323 | 81.27 | 83.42 | 0.00 | 4.70 | 16.1 | 74.3 | 3.80 |
| leaf t=0.5 | species | 38877 | 86.17 | 90.71 | 0.00 | 5.57 | 64.7 | 94.3 | 4.79 |
| leaf t=0.9 cap | informal species | 75323 | 95.06 | 95.49 | 0.00 | 4.06 | 5.9 | 50.5 | 3.82 |
| leaf t=0.9 cap | species | 38877 | 93.86 | 96.56 | 0.00 | 5.31 | 55.1 | 84.7 | 4.95 |

**What the tables say.**

* **A high threshold is right here, the opposite of what the species rank suggests.**  Lowering the threshold to 0.5 answers more NCBI species at the species rank (32.6 % of genome queries against 25.7 %) but loses 10.8 points of strict precision (82.94 against 93.72 %) *and* yield (4.14 against 4.23): the extra species answers are often the wrong species.  Leaf weights beat genome weights (leaving a genome out +0.2 points at 0.9, +3.6 at 0.5).
* **The ladder changes nothing** (93.71 against 93.72 %): GTDB's nodes all have a rank, so `ranks=GTDB_RANKS` only matters where the answer would be the root, in 0.2 to 0.4 % of the family, order and class nodes.  **Abstention changes nothing** (it never fires).
* **`cap` helps modestly where it can act.**  Leaving a genome out it raises strict precision from 93.72 to 94.65 % and costs 0.03 yield (answers at the species rank fall from 25.7 to 22.7 %: they come from the walk's genus clade, where a species answer is finer than the node asked).  Leaving a species out it raises it from 93.69 to 97.17 %, but that is by construction: the hidden species cannot be an answer, so every species answer was wrong and the cap removes them.
* **Lenient against strict**: the GTDB suffix splits explain 1 to 3 points of error (formal species queries: strict 92.46, lenient 95.08 %), the rest is real.  *Helicobacter pylori* is the clearest case: its genomes sit in `s__Helicobacter pylori`, `_BU`, `_C` and more.
* **Formal species queries are harder than informal ones** (strict 92.46 against 94.38 % at 0.9): an informal species is a bin with a few relatives, a formal species can be spread over GTDB species.  The *E. coli* case of `results/clades.md` is the extreme: 72.3 % of its leaf weight is in `s__Escherichia coli`, 24.8 % in `s__ECMA0423 sp047199055` (a second genus), so 0.9 answers the family Enterobacteriaceae and 0.5 answers *Escherichia coli*, which is wrong for a quarter of its genomes.

**Held out** (half A: Pseudomonadota, Actinomycetota; half B: Bacillota, Bacteroidota; the same halves as for GTDB → NCBI).  The criterion was fixed before looking, see above.

### The pick on each half, leave-one-genome-out

| picked on | picked | pick: strict % | pick: yield | held out: strict % | held out: lenient % | held out: yield | fallback held out: strict % | fallback: yield |
|---|---|---|---|---|---|---|---|---|
| half A | leaf t=0.9 ranks cap | 95.08 | 4.51 | 93.90 | 95.27 | 3.70 | 92.52 | 3.75 |
| half B | leaf t=0.9 cap | 93.91 | 3.70 | 95.10 | 96.20 | 4.51 | 94.45 | 4.52 |


### The decision rule

1. Both halves and the full set pick the same configuration: **no** (half A: `leaf t=0.9 ranks cap`, half B: `leaf t=0.9 cap`, all: `leaf t=0.9 cap`).
2. On each held-out half the pick has a strict precision of at least 95 % and a yield at least 0.1 above the fallback's: **no**.
3. So the default of (ncbi, gtdb) is **the fallback (nothing is entered)**.


The picks differ only by the ladder, which changes nothing, so the substance is the same pick on both halves (`leaf t=0.9 cap`).  It fails the second condition: on half A the pick of half B has a strict precision of 93.90 % (below 95 %) and a yield of 3.70 against the fallback's 3.75, and on half B no configuration reaches 95 % at all (the pick there is the most precise one).  **So `("ncbi", "gtdb")` stays on the fallback**: threshold 0.9, leaf weights, plain voting, no ladder, no cap.

**How often a species query is answered at which rank** (every NCBI species with genomes asked with nothing hidden, as `ncbi.translate("562", gtdb)` does; 24 423 species; the fallback is `leaf t=0.9`, and `leaf t=0.9 cap` is the best of the criterion: `cap` cannot act at the species rank, so the two rows are the same):

| config | species % | genus % | family % | order % | class % | phylum % | domain % | root % | none % |
|---|---|---|---|---|---|---|---|---|---|
| genome t=0.5 | 94.4 | 4.5 | 0.5 | 0.2 | 0.1 | 0.0 | 0.1 | 0.0 | 0.0 |
| leaf t=0.5 | 94.5 | 4.5 | 0.5 | 0.2 | 0.1 | 0.1 | 0.1 | 0.0 | 0.0 |
| leaf t=0.7 | 91.3 | 7.2 | 0.7 | 0.2 | 0.2 | 0.1 | 0.2 | 0.0 | 0.0 |
| leaf t=0.8 | 89.4 | 8.6 | 0.9 | 0.3 | 0.3 | 0.1 | 0.4 | 0.0 | 0.0 |
| genome t=0.9 | 87.4 | 10.1 | 1.1 | 0.3 | 0.3 | 0.2 | 0.5 | 0.0 | 0.0 |
| leaf t=0.9 | 87.8 | 9.9 | 1.1 | 0.3 | 0.3 | 0.2 | 0.5 | 0.0 | 0.0 |
| leaf t=0.9 cap | 87.8 | 9.9 | 1.1 | 0.3 | 0.3 | 0.2 | 0.5 | 0.0 | 0.0 |

Under the fallback 87.8 % of the species queries are answered at the species rank, 9.9 % at the genus, 1.1 % at the family and 1.3 % higher.  For the other ranks of query (`results/ncbi_to_gtdb.md`, "Nothing hidden"): genus nodes are answered at the genus or finer for 74.5 %, family nodes at the family or finer for 76.5 %.

## `diff_ncbi.py` and `reused_ids.py`: `omnitax diff` on NCBI, and what its reused ids are

Both read NCBI's monthly archive (`new_taxdump_YYYY-MM-01.zip`); `reused_ids.py` downloads it (about 1.9 GB for the series) and the [taxid-changelog](https://github.com/shenwei356/taxid-changelog) into the cache directory, `diff_ncbi.py` then builds the two dumps into one file and runs `omnitax diff --summary` on it.

```bash
uv run python benchmarks/reused_ids.py --cache-dir scratch/cache-archive
uv run python benchmarks/diff_ncbi.py --cache-dir scratch/cache-archive --work-dir scratch/diff-work
```

Results: `results/reused_ids.md` and `.json`, `results/diff_ncbi.json`, with the URL, size and sha256 of every file read. The docs of [`diff`](../docs/commands/diff.md) quote them.
