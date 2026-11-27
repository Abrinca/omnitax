# GTDB → NCBI: weights, thresholds, abstention (`gtdb_to_ncbi`)

Terms such as *weights*, *abstention*, *yield* and *held-out halves* are explained in the [glossary](../README.md#glossary) and again where they first appear below.

- **Question.** When a GTDB taxon is translated into NCBI (`gtdb.translate(node, ncbi)`), which settings give the best answer: *leaf weights* (each GTDB species is one vote in total, split among its genomes) or *genome weights* (each genome is one vote), the *threshold* (the share of the votes that must be at or below the answer), and *abstention* (votes from placeholder names such as "Xanthomonadaceae bacterium", which only say their family, do not count against lower ranks; the *guard* is the least share of the total weight that must not abstain)?
- **Why it matters.** Placing novel genomes by their nearest taxon (sylphd does this for GlobDB) and converting abundance tables made with GTDB: without abstention a high threshold collapsed many answers to the class or the phylum.
- **What is tested.** The hide-a-genome and hide-a-species setup of [`consensus_rule`](../consensus_rule/summary.md), with 96 configurations (weights, threshold 0.5 to 0.9, guard, and `cap`: never answer finer than the taxon asked). The *ladder* is the list of ranks that votes and answers are lifted to; the measured one is GTDB's seven ranks, and a ladder with a kingdom was run too. Every query is also counted in one of two *held-out halves* (the GTDB phyla split in two halves: settings are picked on one and checked on the other). Smaller checks of the same experiment: four real clades, and the nearest NCBI taxon of the 146,310 GlobDB genomes that have no NCBI record.
- **Ground truth.** As in `consensus_rule`: NCBI's classification of the hidden genome, which exists for these genomes and is withheld to imitate a genome or species NCBI does not have. GlobDB and the four clades have no truth: they only show what the answers are.
- **Result.** Hiding a species, threshold 0.9, leaf weights: genus precision / recall is 95.0 / 32.7 % without abstention and 97.0 / 56.8 % with it at guard 0.2, 97.2 / 55.8 % at the new default (`results/translate_weights.md`). The gain holds on both halves (genus recall 37.1 → 61.7 % on half A, 26.4 → 49.9 % on half B, `results/translate_weights_heldout.md`). The guard picked on half A is 0.3, on half B and on the full set 0.2; with a kingdom added to the ladder all three pick 0.3 (`results/kingdom/translate_weights_heldout.md`). The new default, guard 0.3 with `cap` (row `leaf t=0.9 f=0.3 cap`), against the previous one (guard 0.2, no cap), hiding a species: strict precision 82.24 against 80.01 %, yield 2.81 against 2.85; hiding a genome: 80.30 against 78.74 % and 3.02 against 3.05. On both halves strict precision is higher too (hiding a species 81.75 and 82.67 % against 79.72 and 80.26 %) and the yield is 0.02 to 0.05 lower (`results/translate_weights_heldout.md`).
- **Decision.** By the owner's decision the default of GTDB → NCBI is abstention with guard 0.3 and `cap=True`, threshold 0.9, leaf weights, the seven GTDB ranks, and NCBI's uninformative nodes excluded (`consensus.DEFAULTS`); it was guard 0.2 without `cap`. The evidence: with a kingdom in the ladder the held-out check picks 0.3 on both halves and on the full set, and `cap` raised strict precision at no cost in yield. What stays unsupported: with the seven ranks the halves still disagree (0.3 on half A, 0.2 on half B and on the full set). The price is a yield lower by 0.02 to 0.05, about one point of genus recall (56.8 → 55.8 %, hiding a species), and no answer at the species rank for a hidden species (it cannot be one; with `cap` a genus is never answered by a species). The previous behaviour is `min_informative=0.2, cap=False`. 0.8 is recommended for placing novel genomes.
- **Limits.** Known weak points: *precision* here is lenient (a finer answer than a placeholder truth counts as not wrong), and hiding a species the *strict* score (only answers that are an ancestor-or-self of the truth) falls from 87.06 to 80.01 % with abstention, which the lenient score cannot judge; the guard 0.3 is a decision of the owner that the held-out check supports only with a kingdom ladder (with the seven ranks the halves pick 0.3 and 0.2); every table is in-sample except the half-against-half checks. One pair of dates, bacteria and archaea.

## Method, results and decision

Evaluates the options of `Taxonomy.translate` on the data and scenarios of [`consensus_rule`](../consensus_rule/summary.md), with its scoring (truth lifted to its
formal ancestor; precision and recall per rank).  Source = the GTDB clade of the walk: in leave-one-genome-out the species (then
genus, ...), in leave-one-species-out the genus *minus the hidden species* (then family, ...).  The grid:

* `weight`: `genome` (every genome votes 1) or `leaf` (every GTDB species votes 1 in total, split among its genomes);
* `threshold`: 0.5, 0.7, 0.8, 0.9;
* **abstention** (`min_informative`): *off*, or on with the guard 0, 0.05, 0.1, 0.2, 0.3, 0.5.  *On* lifts the votes on informal
  species to their nearest formal (standard-rank) ancestor, lets the votes on the proper ancestors of a node abstain there, and
  requires the weight that did not abstain to be at least the guard of all the weight.

Every configuration is the measured one in the other respects: the ladder is `GTDB_RANKS` (every vote is lifted to a standard rank) and NCBI's uninformative nodes are excluded.  These two are defaults of `translate` for GTDB → NCBI, so the library's bare call is the same as the configuration `leaf t=0.9 f=0.3 cap` (the default since the owner's decision; until then `leaf t=0.9 f=0.2`).  (`cap` is in the tables as separate rows, `... cap`: 96 configurations, 48 of them with `cap=True`.  `cap` lifts an answer finer than the GTDB clade that was asked to that rank; the walk asks the clades species, genus, family, ..., so the cap is relative to the clade of the step.)

Output: `results/translate_weights.md` (every configuration, four scenarios, per-rank tables) and `.csv` (which also has the half scenarios), `results/translate_weights_heldout.md` and `results/provenance.json`.  Every clade is a set of numpy
arrays (the weight at or below each node, and at its proper ancestors), hiding a genome or a species adjusts them, and all thresholds and
guards of a query are judged in one vectorised step.  `--verify N` makes two checks against `Taxonomy.translate`, both with 0 mismatches (the lines are at the end of `results/translate_weights.md`):

* **Whole clades**: N = 200 random clades, both weights, thresholds 0.5 and 0.9, abstention off and guards 0, 0.2 and 0.3, plus the bare `translate(clade, ncbi, weight=, threshold=)` against guard 0.3 with `cap` (the default must be the measured configuration), each with and without `cap`: 7 200 comparisons.
* **Leave-out queries**, which exercise `delta_genome`, `delta_species`, the adjustment of the arrays and the walk, none of which the whole-clade check touches: 100 random genomes and 100 random species are hidden *in the library itself* (the links of the hidden genome or species are left out of `ncbi.with_links(...)`, on a small copy of NCBI with the nodes of their families), and the walk (species or genus, then family) is asked of `gtdb.translate` for eight configurations (three of them with `cap`; the default is also asked bare, with nothing but the clade and the target): 1 800 comparisons.  The queries are drawn among genomes of families of up to 3 000 genomes whose default answer comes from the family or finer (the small copy reaches no higher); this is a restriction of the check, not of the benchmark.

The run recorded here took 710 s and peaked at 4.4 GB with `--verify 200` (`load` builds temporary files, about 80 s for NCBI).

**Held out.**  Every query also counts in the half (A or B) of the GTDB phyla that its own phylum is in (largest phylum to the smaller half in turn: half A has 93 phyla, 93 211 species and 447 713 genomes, with Pseudomonadota and Actinomycetota; half B 99 phyla, 104 696 species, 447 712 genomes, with Bacillota and Bacteroidota).  `results/translate_weights_heldout.md` has the tables by half and shows which configuration two criteria pick on one half (highest yield among those with precision 95 %, or strict precision 80 %, leaving a species out) and what it does on the other.  Result: the gain of abstention over plain voting at the same threshold holds on both halves at every rank from phylum to genus (genus recall leaving a species out, leaf weights 0.9: 37.1 → 61.7 % on half A, 26.4 → 49.9 % on half B).  The picks are not the default: the precision criterion picks leaf weights at 0.9 with no guard on half A and genome weights at 0.9 with no guard on half B, the strict criterion threshold 0.8 with guard 0.5 on both.  So *abstention with a threshold of 0.8 to 0.9* is supported out of sample, the guard 0.2 is not a measured optimum, and every number in the tables below is in-sample.

### Results

Leave-one-species-out (n = 197 907), a selection (all 96 configurations, 48 without and 48 with `cap`, in `results/translate_weights.md`):

| config | precision % | strict % | deeper % | none % | mean rank | species % | genus+ % | yield | correct genus+ % |
|---|---|---|---|---|---|---|---|---|---|
| genome t=0.5 off | 85.25 | 50.45 | 34.80 | 0.00 | 4.35 | 36.6 | 60.5 | 3.59 | 48.9 |
| leaf t=0.9 off | 95.93 | 87.06 | 8.87 | 0.00 | 2.48 | 9.3 | 21.3 | 2.29 | 18.3 |
| leaf t=0.9 f=0.0 | 95.66 | 76.77 | 18.89 | 0.00 | 3.08 | 3.6 | 28.8 | 2.92 | 27.3 |
| leaf t=0.9 f=0.2 | 95.78 | 80.01 | 15.77 | 0.00 | 3.00 | 1.6 | 26.8 | 2.85 | 25.4 |
| leaf t=0.9 f=0.3 cap | 96.18 | 82.24 | 13.93 | 0.00 | 2.93 | 0.0 | 25.4 | 2.81 | 24.4 |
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
| leaf t=0.9 f=0.3 cap | 99.9 / 99.9 | 97.9 / 86.4 | 98.1 / 81.9 | 97.9 / 75.9 | 97.6 / 67.7 | 97.2 / 55.8 | 0.0 / 0.0 |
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
| leaf t=0.9 f=0.3 cap | 94.43 | 80.30 | 14.13 | 0.00 | 3.22 | 8.5 | 31.8 | 3.02 | 29.8 |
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
| leaf t=0.9 f=0.3 cap | 99.9 / 99.9 | 97.5 / 89.3 | 97.7 / 85.1 | 97.3 / 80.3 | 96.5 / 74.2 | 96.0 / 68.2 | 93.9 / 43.7 |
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
  handful of informative genomes decided among many placeholders.  A guard of 0.5 costs 3 points of genus recall.  **`min_informative=0.2`** was the library's default for GTDB → NCBI until the owner's decision of 0.3 with `cap` ("The guard, decided" below); the tables of this section are for 0.2 without `cap` unless a row says otherwise.
* **Threshold and recall.**  Abstention with 0.8 resolves about as deep as the old rule (plain voting, threshold 0.5, genome weights) but is much more precise: genus
  95.6 / 65.8 against 86.9 / 67.8, family 96.7 / 75.3 against 90.5 / 76.1, order 97.2 / 82.0 against 92.1 / 82.7.  With threshold 0.9 and abstention (guard 0.2) the precision is 97.0 to 98.1 % from genus to class, against 95.0 to 97.1 % for plain voting at 0.9 with leaf weights, and the recall is higher: genus 56.8 against 32.7 %, family 68.6 against 42.2 %.  0.7 and 0.5 buy recall (genus 71 % and 79 %)
  with precision of 94.5 % and 90.8 %: the old trade-off, at a higher level.
* **Leaf weights** still win slightly over genome weights (leaving a species out +0.3 to +1.6 points of precision, leaving a genome out +0.1 to +0.8, up to 0.08 ranks coarser).
* The species rank stays poor whatever the setting (leaving a species out: precision 26.7 to 51.7 % over the 48 abstention configurations, recall under 7 %, for a species that is new by construction).

**Recommendation.**  For GTDB → NCBI the library default is abstention with `min_informative=0.3` and `cap=True`, threshold 0.9, the ladder `GTDB_RANKS` and NCBI's uninformative nodes excluded: the bare `translate` call is this configuration (it was `min_informative=0.2` and no `cap` when the tables below were first written; they are still for guard 0.2 without `cap`).  For *naming* (precision first) keep `threshold=0.9`; for *placing* novel
genomes at the deepest defensible rank (resolution first, the use of a nearest-taxon walk) use `threshold=0.8`.  `min_informative=False`, `ranks=()` and `exclude=()` turn the parts off (unmeasured pairs have all three off).
The per-rank trade-off (leaving a species out, leaf weights, guard 0.2, no `cap`):

| threshold | genus | family | order | class |
|---|---|---|---|---|
| 0.9 (naming) | 97.0 / 56.8 | 97.5 / 68.6 | 97.8 / 76.5 | 98.1 / 82.2 |
| 0.8 (placing) | 95.6 / 65.8 | 96.7 / 75.3 | 97.2 / 82.0 | 97.6 / 86.0 |
| 0.7 | 94.5 / 71.2 | 95.7 / 79.2 | 96.4 / 85.3 | 96.9 / 88.4 |

(precision / recall, %).  Naming favours the first row, placing a novel genome the second: it gives up 1.4 points of genus precision for 9 points of genus recall.

### A ladder with a kingdom

`translate_weights.py --ladder kingdom --out experiments/gtdb_to_ncbi/results/kingdom` runs the whole benchmark with the ladder domain, kingdom, phylum, ..., species: the truths are lifted to it, the answers may be a kingdom (NCBI's *Bacillati*, *Pseudomonadati*), and `ranks=` of the library is the same ladder; the walk over GTDB's clades and everything else is as above.  It gave 0 mismatches against `Taxonomy.translate` (3 600 whole-clade and 899 leave-out comparisons, `--verify 100`, including the bare default call).  The results are in `results/kingdom/`.  Precision / recall per rank leaving a species out:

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

Every rank from phylum down is the same as with GTDB's seven ranks (the rows of the first tables above); the new column is the kingdom, and it takes answers from the domain.  At the previous default (`leaf t=0.9 f=0.2`, no `cap`; shares of answers by rank are the `pred_*` columns of the two `.csv` files) leaving a species out, 12.75 % of the queries were answered at the domain and now 7.28 % are, with 5.47 % at the kingdom (leaving a genome out: 9.60 % at the domain, now 5.77 % and 3.83 %).  The kingdom of an answer is right for 98.9 % of the answers that reach it (leaving a species out; recall 92.6 %, against the domain's 99.9 %).  The price is small and in the right direction for a finer answer: overall strict precision goes from 80.01 to 79.65 % leaving a species out (78.74 to 78.49 % leaving a genome out), precision from 95.78 to 95.66 % (94.20 to 94.11 %).  *Yield* and *mean rank* are not comparable with the seven-rank tables (every rank below the domain moves one place).  The default ladder stays `GTDB_RANKS`: the kingdom is a rank GTDB does not have, the gain is that about 4 to 5 queries in 100 are answered at the kingdom instead of the domain, and the ladder is one argument away (`ranks=("domain", "kingdom", "phylum", "class", "order", "family", "genus", "species")`).

### GlobDB: the nearest NCBI taxon of 146 310 genomes without an NCBI record

`nearest_walk.py` walks the GTDB lineage of each GlobDB genome that GTDB does not have, from the species upwards, and takes the first clade with a placement (`gtdb.translate(clade, ncbi, ...)`, each clade once; 208 925 distinct clades).  The keys are those of
`taxonomy_nearest` in sylphd's GlobDB r232 metadata database, read through its `taxonomy_entry` lineages; the database's sha256 and date are in `results/globdb.md`.  The list itself is sylphd's and is not committed.  There is no truth: the table is a distribution.  Rank of the answer (84 s on 12 processes):

| setting | domain | kingdom | phylum | class | order | family | genus | species | of these, informal species |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| old: threshold 0.5, genome weights, no abstention | 8,435 | 0 | 9,998 | 17,119 | 22,718 | 22,055 | 21,958 | 44,027 | 40,537 |
| leaf, threshold 0.9, no abstention | 26,763 | 0 | 38,926 | 37,539 | 16,490 | 11,334 | 9,771 | 5,487 | 5,238 |
| abstention 0.9, guard 0 | 23,194 | 0 | 17,105 | 22,574 | 24,129 | 28,911 | 27,110 | 3,287 | 0 |
| abstention 0.9, guard 0.2, no cap (previous default) | 23,280 | 0 | 17,967 | 23,751 | 26,274 | 27,324 | 26,688 | 1,026 | 0 |
| **abstention 0.9, guard 0.3, cap (default)** | 23,410 | 0 | 18,574 | 24,587 | 27,944 | 26,384 | 25,411 | 0 | 0 |
| abstention 0.9, guard 0.5 | 23,710 | 0 | 19,876 | 26,814 | 27,191 | 26,617 | 21,609 | 493 | 0 |
| abstention 0.8, guard 0.2 | 17,725 | 0 | 16,773 | 18,501 | 27,668 | 29,780 | 34,710 | 1,153 | 0 |
| abstention 0.8, guard 0.3, cap | 17,855 | 0 | 17,504 | 19,516 | 29,591 | 29,668 | 32,176 | 0 | 0 |
| abstention 0.7, guard 0.2 | 12,610 | 0 | 16,387 | 16,653 | 28,146 | 32,071 | 38,678 | 1,765 | 0 |
| abstention 0.5, guard 0.2 | 4,448 | 0 | 15,322 | 15,594 | 22,059 | 38,090 | 47,600 | 3,197 | 0 |
| default, with kingdom in the ladder (not measured against a truth) | 14,236 | 9,174 | 18,574 | 24,587 | 27,944 | 26,384 | 25,411 | 0 | 0 |

An answer at the order or finer: 79 739 genomes with the default (abstention 0.9, guard 0.3, `cap`; 81 312 with the previous default, guard 0.2 without `cap`), 91 435 with 0.8 and the same guard and `cap` (93 311 with 0.8 and guard 0.2), against 43 082 for plain voting at 0.9 (5 487 species answers, 5 238 of them informal species) and 110 758 for the old rule (threshold 0.5, genome weights, no abstention; 44 027 species, 40 537 of them informal; informal species cannot be an answer under abstention, their votes are lifted).  With `cap` no genome is answered at the species rank (1 026 were with the previous default: they came from genus clades, where a species answer is finer than the clade asked, and are now answered at the genus).  The table was re-run with the new default (`results/globdb.md`); the rows with guard 0.2 and no `cap` are the earlier default's, now computed with `cap=False` given explicitly.

### Four real clades

`clades.py` (`results/clades.md`) translates four GTDB clades of the walk and says what each default answer rests on, on the full data:

| clade | old (0.5, genome, no abstention) | leaf 0.9, no abstention | previous default (0.9, guard 0.2, no cap) | default (0.9, guard 0.3, cap) | 0.8, guard 0.3, cap | default without ladder and exclusion |
|---|---|---|---|---|---|---|
| g__Arenimonas | Arenimonas (genus) | Gammaproteobacteria (class) | Arenimonas (genus) | Arenimonas (genus) | Arenimonas (genus) | Gammaproteobacteria (class) |
| g__Ruminococcoides | Ruminococcus (genus) | Clostridia (class) | Ruminococcus (genus) | Ruminococcus (genus) | Ruminococcus (genus) | Clostridia (class) |
| o__Aenigmatarchaeales | Candidatus Aenigmatarchaeota archaeon (species) | Archaea (domain) | Archaea (domain) | Archaea (domain) | Candidatus Aenigmatarchaeota (phylum) | Archaea (domain) |
| g__Thiolapillus | Thiolapillus sp. (species) | Gammaproteobacteria (class) | Sedimenticolaceae (family) | Sedimenticolaceae (family) | Sedimenticola (genus) | Gammaproteobacteria (class) |

Other named clades (the ones of `tests/test_real_data.py`, and *Escherichia*), on the full data:

| clade | old (0.5, genome, no abstention) | leaf 0.9, no abstention | previous default (0.9, guard 0.2, no cap) | default (0.9, guard 0.3, cap) | 0.8, guard 0.3, cap | default without ladder and exclusion |
|---|---|---|---|---|---|---|
| g__Micavibrio | Micavibrio aeruginosavorus (species) | Micavibrio (genus) | Micavibrio aeruginosavorus (species) | Micavibrio (genus) | Micavibrio (genus) | Micavibrio (genus) |
| g__Pseudomonas | Pseudomonas aeruginosa (species) | Pseudomonas (genus) | Pseudomonas (genus) | Pseudomonas (genus) | Pseudomonas (genus) | Pseudomonas (genus) |
| o__Woesearchaeales | Candidatus Woesearchaeota (phylum) | Archaea (domain) | Archaea (domain) | Archaea (domain) | Archaea (domain) | Archaea (domain) |
| f__Micavibrionaceae | Alphaproteobacteria (class) | Bacteria (domain) | Bacteria (domain) | Bacteria (domain) | Bacteria (domain) | Pseudomonadati (kingdom) |
| g__Escherichia | Escherichia coli (species) | Escherichia (genus) | Escherichia (genus) | Escherichia (genus) | Escherichia (genus) | Escherichia (genus) |
| s__Escherichia coli | Escherichia coli (species) | Escherichia coli (species) | Escherichia coli (species) | Escherichia coli (species) | Escherichia coli (species) | Escherichia coli (species) |

The answers that the new default changes against the previous one (`results/clades.md`), with the weight behind each and the votes of the new placement:

| clade | previous default | default | genus votes | family votes |
|---|---|---|---|---|
| g__Micavibrio | Micavibrio aeruginosavorus (species); support 4 of 4, abstained 3 | Micavibrio (genus); support 7 of 7, abstained 0 | Micavibrio 100.0 % | Pseudobdellovibrionaceae 100.0 % |

* `g__Arenimonas`: 120 genomes in 83 species; 57.0 of the 58.0 informative weight is at the genus, 25.0 abstained.
* `g__Ruminococcoides`: 1 531 genomes in 222 species; 152.8 of 155.2 informative weight at the genus, 66.8 abstained.
* `o__Aenigmatarchaeales`: 42 species; of 28.5 informative leaf-weights 24.5 (86 %) are in *Candidatus* Aenigmatarchaeota, 3 in Nanobdellota and 1 in Microcaldota; 13.5 are placeholders at the domain, which abstain, so 0.9 refuses the phylum and 0.8 accepts it.
* `g__Thiolapillus`: 20 species-weights, 15 for *Sedimenticola*, 2 for *Thiolapillus*, 1 for *Chromatiaceae*, 2 placeholders above the order.

### How the guard of GTDB → NCBI is decided (also fixed in advance)

* **Criterion**: the guard is chosen among `off` (plain voting), 0, 0.05, 0.1, 0.2, 0.3 and 0.5, at threshold 0.9 and leaf weights (the documented purpose: naming).  In leave-one-species-out on the picking half, keep the guards with a **strict precision of at least 80 %** (the strict number is the one that abstention could lose) and take the one with the highest *yield*.
* **A guard replaces 0.2 (then the default) only if** the same value is picked on both halves and on the full set.  If not, 0.2 stays and is documented as not supported by the held-out check.


### The guard, decided

The criterion was fixed before looking (see "How the guard of GTDB → NCBI is decided" above): at threshold 0.9 with leaf weights, leaving a species out, keep the guards with a strict precision of at least 80 % and take the highest yield; replace 0.2 only if both halves and the full set pick the same value.  `results/translate_weights_heldout.md` has the tables for off, 0, 0.05, 0.1, 0.2, 0.3 and 0.5 on each half and on the full set.  The picks:

| picked on | guard |
|---|---|
| A | 0.3 |
| B | 0.2 |
| all | 0.2 |

Same value on both halves and the full set: **no**; the rule leaves the guard at 0.2 (then the default; see "The owner's decision" below).


Half A misses the floor with 0.2 by 0.28 points (strict 79.72 %), so it picks 0.3; half B and the full set pick 0.2.  The picks are not the same, so by the rule **the guard stays at 0.2** (the default at the time), and it is *not supported by the held-out check*: a choice between 0.2 and 0.3 hangs on 0.28 points of strict precision, and the other criterion of the held-out report (precision of 95 %, no strict floor) picks the guard 0, abstention without a guard.  What the check supports is abstention itself, with a guard between 0.2 and 0.5 if strict precision matters.  It is kept at 0.2 as the value the earlier tables and tests used; nothing here says it is better than 0.3.

**With a kingdom in the ladder** (`results/kingdom/translate_weights_heldout.md`, the same criterion) the picks are the same on both halves and on the full set: **0.3**, because 0.2 falls below the 80 % strict floor everywhere (half A 79.39 %, half B 79.87 %, full set 79.65 %; 0.3 gives 80.76, 81.71 and 81.26 %).  So the guard 0.2 is even less supported than the seven-rank result above says: with the default ladder the halves disagree, with a kingdom ladder every pick is 0.3.

### The owner's decision: guard 0.3 and `cap`

The owner decided to make the guard 0.3 and `cap=True` the default of GTDB → NCBI (`DEFAULTS[("gtdb", "ncbi")] = Defaults(0.9, 0.3, GTDB_RANKS, True, True)`), on this evidence: the kingdom-ladder check picks 0.3 on both halves and on the full set; `cap` was measured as a gain in strict precision at no cost in yield; and the exact combination is a row of the tables, `leaf t=0.9 f=0.3 cap`, which was re-run for the decision (`results/translate_weights.md`, `results/translate_weights_heldout.md`, `--verify 200` with the bare default call: 0 mismatches).  The row against the previous default (guard 0.2, no `cap`), strict precision / lenient precision / yield:

| scenario | previous default | new default |
|---|---|---|
| hiding a species, all | 80.01 / 95.78 / 2.85 | 82.24 / 96.18 / 2.81 |
| hiding a species, half A | 79.72 / 96.05 / 3.24 | 81.75 / 96.49 / 3.21 |
| hiding a species, half B | 80.26 / 95.53 / 2.50 | 82.67 / 95.90 / 2.45 |
| hiding a genome, all | 78.74 / 94.20 / 3.05 | 80.30 / 94.43 / 3.02 |
| hiding a genome, half A | 78.92 / 94.61 / 3.44 | 80.37 / 94.86 / 3.42 |
| hiding a genome, half B | 78.58 / 93.83 / 2.69 | 80.24 / 94.05 / 2.66 |

With the kingdom ladder (`results/kingdom/translate_weights_heldout.md`) the same holds: hiding a species, half A 79.39 → 81.44 % and half B 79.87 → 82.28 % strict precision, the yield 4.16 → 4.14 and 3.36 → 3.30.  Strict precision is higher everywhere; the yield is lower everywhere by 0.02 to 0.06, which is the price of the guard (the guard 0.3 without `cap` has the same yield as with it).  So the two changes add up as their separate measurements said.  What remains unsupported: with the seven ranks the halves still disagree between 0.3 (half A) and 0.2 (half B and the full set), and the 80 % floor of the criterion is a choice.  A few points of genus recall are given up (56.8 → 55.8 % hiding a species, 68.9 → 68.2 % hiding a genome).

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

At the previous default (`leaf t=0.9 f=0.2`) it raises strict precision by 0.8 points leaving a species out and by 0.4 leaving a genome out and costs no yield; without abstention it raises strict precision much more (87.06 → 93.81 %, leaving a species out, at 0.9) because it removes the species answers, which are wrong by construction when the species is hidden (answers at the species rank fall from 9.3 % to 0).  `cap` was off in the first default because the gain was small and it hides information (nothing finer than the node asked); the owner then made it part of the default (see "The owner's decision"): at guard 0.3 it raises strict precision by 0.6 points hiding a species and by 0.35 hiding a genome (81.62 → 82.24 %, 79.95 → 80.30 %) at the same yield.  `cap=False` turns it off.  The [release experiment](../gtdb_release_to_release/summary.md) shows it on seven nodes of GTDB 214.1.

## Reproduce

Run from the repository root, with the inputs of [`consensus_rule`](../consensus_rule/summary.md) in `scratch/cache` (provenance: `results/provenance.json`; the sha256 of the files that `clades.py` and `nearest_walk.py` read are in `results/clades.json` and `results/globdb.json`). The recorded runs took 657 s and 4.4 GB (`translate_weights.py --verify 200`), 1 s (`clades.py`) and 84 s on 12 processes (`nearest_walk.py`).

```sh
export OMNITAX_TMPDIR=$PWD/scratch/bench/tmp
uv run --with numpy python -m experiments.gtdb_to_ncbi.translate_weights --taxdump scratch/cache/new_taxdump.tar.gz \
    --gtdb-dir scratch/cache --cache scratch/bench/prepared.pkl --verify 200
uv run --with numpy python -m experiments.gtdb_to_ncbi.translate_weights --taxdump scratch/cache/new_taxdump.tar.gz \
    --gtdb-dir scratch/cache --cache scratch/bench/prepared_kingdom.pkl --ladder kingdom --verify 100 \
    --out experiments/gtdb_to_ncbi/results/kingdom
omnitax build -o scratch/bench/tax.sqlite gtdb:232 ncbi+gtdb:232 --cache-dir scratch/cache
omnitax build -o scratch/bench/releases.sqlite gtdb:214.1 gtdb:226 gtdb:232 --cache-dir scratch/cache
uv run python -m experiments.gtdb_to_ncbi.clades scratch/bench/tax.sqlite --releases scratch/bench/releases.sqlite
uv run python -m experiments.gtdb_to_ncbi.nearest_walk ../sylphd/db/meta-globdb-r232-omnitax.sqlite scratch/bench/tax.sqlite
```
