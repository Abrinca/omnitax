# Which rule turns many NCBI names into one? (`consensus_rule`)

Terms such as *weights*, *abstention*, *yield* and *held-out halves* are explained in the [glossary](../README.md#glossary) and again where they first appear below.

- **Question.** When a group of genomes is named by GTDB and you want its NCBI name, which rule for combining the NCBI names of its genomes gives the best answer: omnitax's majority rule (`threshold=t`: the deepest taxon that more than a share `t` of the genomes belong to) or multitax's `top=p` (keep the most common names until they cover a share `p`, then take their lowest common ancestor)?
- **Why it matters.** Whenever you convert a GTDB taxon, or a genome that only GTDB knows, into an NCBI name: the rule decides whether you get `Escherichia` or only `Bacteria`, and how often the name is wrong.
- **What is tested.** Two ways of hiding. *Hide one genome* (leave-one-genome-out): the rule is applied to the NCBI names of the other genomes of its GTDB species, then of its genus, family and so on, until a rule gives an answer. *Hide a whole GTDB species* (leave-one-species-out): the species is new, so the prediction starts from its genus. Either way the answer is compared with the hidden genome's own NCBI taxon. In this experiment every genome votes with weight 1 (*genome weights*); `translate` itself defaults to *leaf weights* (each GTDB species is one vote in total, split among its genomes), so these numbers match the `genome` rows of [`gtdb_to_ncbi`](../gtdb_to_ncbi/summary.md), not its defaults. Twelve rules are compared on the same queries.
- **Ground truth.** NCBI's own classification of the hidden genome, from the 901,341 genomes that GTDB r232 links to an NCBI taxid (NCBI taxdump 2026-11-26). For a genome that is in both databases you could simply look this up. The method is for the genome or species that has no NCBI record, which is why it is simulated with ones that do: the answer is known and is withheld.
- **Result.** Hiding a species, genome weights (`results/consensus.md`): `threshold=0.95` is as precise as `top=0.9` (96.28 against 96.24 % not wrong) and resolves deeper (yield 1.99 against 1.66; *yield* is the mean rank index of the answers, 0 = domain to 6 = species, counted as 0 when the answer is wrong or missing); `threshold=0.9` gives 95.64 % at yield 2.34, `threshold=0.5` gives 85.25 % at 3.59.
- **Decision.** The majority rule stays, `top=` stays available for comparison, and the default threshold is 0.9 (naming, precision first): going from 0.8 to 0.9 gains 1.7 points of precision for 0.38 of yield.
- **Limits.** The rule comparison was made at genome weights, not at the leaf weights that `translate` uses. "Precision" counts an answer finer than a placeholder truth (an NCBI species such as "Xanthomonadaceae bacterium" that only says its family) as not wrong, so it is lenient; the *strict* column, which counts only answers that are an ancestor-or-self of the truth, is in the file. The species rank is poor whatever the rule. One pair of dates, bacteria and archaea only; the choice of 0.9 is read off the same data it is judged on.

## Method, results and decision

Compares omnitax's majority rule (`threshold=t`: deepest node that strictly more than `t` of the
weight has as ancestor-or-self; `t=1.0` is the strict LCA) with multitax's heuristic (`top=p`: keep the
most common nodes until they cover `p` of the weight, then take their LCA).

### Method

* Data: NCBI taxdump 2026-11 and GTDB r232 (901 341 genome to NCBI taxid links).  Each taxid is lifted to
  the nearest ancestor-or-self with a standard rank (domain … species).  5 916 genomes under NCBI's
  uninformative subtrees (`tax.uninformative`) never vote and are never a truth; 895 425 genomes remain.
* **Weights**: every genome votes with weight 1 (`weight="genome"`), and the rules are evaluated on the same queries at that weight.  `translate` defaults to leaf weights (each GTDB species one vote in total), which this experiment did not use; the `genome` rows of [`gtdb_to_ncbi`](../gtdb_to_ncbi/summary.md) are the same kind of vote.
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
* **Placeholders**: counting votes on informal species and on ancestors against every lower rank costs recall and precision alike, see abstention in [`gtdb_to_ncbi`](../gtdb_to_ncbi/summary.md).
* Excluding NCBI's uninformative subtrees from the members changes precision by at most 0.15 points ("Without excluding uninformative members" in `results/consensus.md`); it is not needed for accuracy.

## Reproduce

Run from the repository root. Needs GTDB r232 `{ar53,bac120}_{taxonomy,metadata}_r232.tsv.gz` and NCBI's `new_taxdump.tar.gz` (2026-11-26) in `scratch/cache`; the URL, size, date and sha256 of every input are in `results/provenance.json`.

```sh
mkdir -p scratch/bench/tmp; export OMNITAX_TMPDIR=$PWD/scratch/bench/tmp
uv run --with matplotlib python -m experiments.consensus_rule.consensus \
    --taxdump scratch/cache/new_taxdump.tar.gz --gtdb-dir scratch/cache \
    --cache scratch/bench/prepared.pkl --verify 300
```

`--cache` stores the prepared tables (lifted lineages, genome records, and the provenance of the inputs) so reruns skip the ~100 s parse;
`--verify N` cross-checks N random queries (all rules, both `formal`) against `Taxonomy.consensus`.
Output: `results/consensus.md` (all tables), `results/consensus.csv` (raw counts), `results/consensus_precision_resolution.png`, and
`results/provenance.json` (the input files with URL, size, date and sha256, and the genome counts).  Imports from omnitax are at the top of the script.
The run recorded in `results/consensus.md` (with `--verify 300`, which loads NCBI into a temporary SQLite file of about 1.2 GB in `$OMNITAX_TMPDIR`) took 251 s and peaked at 5.6 GB.
