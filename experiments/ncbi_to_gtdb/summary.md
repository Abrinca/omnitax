# NCBI → GTDB (`ncbi_to_gtdb`)

Terms such as *weights*, *abstention*, *yield* and *held-out halves* are explained in the [glossary](../README.md#glossary) and again where they first appear below.

- **Question.** When an NCBI taxon is translated into GTDB, how often is the answer right, and do the settings that suit GTDB → NCBI suit this direction?
- **Why it matters.** Tables made with NCBI names (a genus in an abundance table) that you want in GTDB names. One NCBI species is often spread over several GTDB species, so a high threshold answers at the genus or the family.
- **What is tested.** One genome is hidden (its link to GTDB is left out) and its NCBI taxon is asked for, then its ancestors until an answer comes; or a whole NCBI species is hidden. 32 configurations vary the weights (*leaf*: each source species is one vote in total; *genome*: each genome is one vote), the threshold (0.5, 0.7, 0.8, 0.9), the *ladder* (the list of ranks that votes and answers are lifted to; GTDB's seven ranks or none) and `cap` (never answer finer than the taxon asked). The *held-out halves* (the phyla split in two halves: a configuration is picked on one and checked on the other) and the decision rule were written down before the halves were looked at.
- **Ground truth.** GTDB's classification of the hidden genome in r232, which is complete for every genome. For a genome that GTDB contains you would look it up; the method is for an NCBI taxon with no genomes behind it, or a genome GTDB does not have.
- **Result.** Hiding a genome, threshold 0.9, leaf weights: strict precision 93.72 %, and 25.7 % of the answers are at the species rank (56.8 % when the query is a formal NCBI species), the rest at the genus or higher, because one NCBI species is often spread over several GTDB species. With nothing hidden (asking for each NCBI species as `translate` would), 87.8 % of the 24,423 species are answered at the species rank (`results/ncbi_to_gtdb.md`). Picked on one half and judged on the other, the best configuration reaches 93.90 and 95.10 % strict precision against 92.52 and 94.45 % for the plain rule, with a *yield* (mean rank index of the answers, 0 = domain to 6 = species, 0 when wrong) no higher: 3.70 against 3.75, 4.51 against 4.52 (`results/ncbi_to_gtdb_heldout.md`).
- **Decision.** NCBI → GTDB keeps the plain rule (threshold 0.9, leaf weights, no abstention, no ladder, no `cap`), and nothing is entered in `DEFAULTS` for it: the pick failed the rule (strict precision of at least 95 % and a yield 0.1 above the plain rule on each half).
- **Limits.** *Strict* precision counts only an answer that is an ancestor-or-self of the truth; the lenient one, which ignores GTDB's suffixes (`_A`, `_B`), is 1 to 3 points higher. Votes include genomes under NCBI's uninformative subtrees ("environmental samples", "unclassified X"), and nodes under them are not asked as queries; what the library does when such a node is the source is not measured. One pair of dates, bacteria and archaea.

## Method, results and decision

The other direction. Unlike GTDB → NCBI it was unmeasured when 0.1.0 came out, and it behaves differently: one NCBI species is often spread over several
GTDB species (GTDB splits and renames), so a high threshold answers at the genus or the family. This section is the design, written down before the results.

### Design

* **Data and keys** are those of [`consensus_rule`](../consensus_rule/summary.md): NCBI 2026-11-26, GTDB r232, the 901 341 genomes that GTDB's metadata links to an NCBI taxid.  A genome is a key; it sits at an NCBI node (its taxid, the *unit* of leaf weights) and at a GTDB species (its *vote*).
  Votes are all genomes under the query node, *including* those under NCBI's uninformative subtrees (the library has no way to leave source-side votes out: `exclude=` is about the target, and GTDB has no uninformative nodes).
* **Queries** are NCBI nodes of the seven standard ranks (domain … species).  A query is a node that holds genomes with a GTDB link.  Nodes of other ranks (strain, subspecies, no rank) are not asked; a genome at one is asked at its nearest standard ancestor, as in [`consensus_rule`](../consensus_rule/summary.md).
* **Leave-one-genome-out** (the analogue of the first scenario of [`consensus_rule`](../consensus_rule/summary.md)): hide one genome and ask for its NCBI node (the species, or the nearest standard rank above it) with that genome's link left out, so the answer rests on its relatives; then, like a nearest-taxon walk, if the node gives no answer, its standard-rank ancestors in turn (genus, family, …).  Queries: all genomes of NCBI nodes with three or fewer eligible genomes, plus a species-balanced sample of 20 000 of the others, two per node (seed 1).  *Eligible* genomes are those not under NCBI's uninformative nodes: the others are never asked, only voters.
* **Leave-one-species-out**: hide a formal NCBI species (standard rank species, `specified_species` not false) with all its genomes, and ask for its genus (then family, …) without them.  Each genome of the hidden species is a truth, a species weighs 1.  This is the case of a species that GTDB has no genome of.
* **Truth**: the GTDB lineage of the hidden genome (its GTDB species and the six ranks above it), which every GTDB genome has in full.  So *correct* is "the answer is an ancestor-or-self of the truth" and everything else is *wrong*: there is no "consistent deeper" outcome (the other benchmark needed one because NCBI truths can stop at a placeholder), and an answer that is wrong by naming the wrong species of a spread species counts as wrong.  GTDB's placeholder names (`s__ECMA0423 sp047199055`) are species like any other, and a suffixed split (`g__Bacillus_A`) is a different node from `g__Bacillus`.  **Strict** scores count node identity.  A **lenient** score is also given: a node counts as right if its name equals the truth's at that rank after dropping GTDB's `_A`, `_B` suffixes (so `g__Bacillus` for `g__Bacillus_A` is right); it says how much of the error is the suffix splits, and is never used to choose.
* **Metrics** as in [`consensus_rule`](../consensus_rule/summary.md), per rank: recall = right at the rank / all truths (every truth has every rank), precision = right at the rank / answers that reach it; overall strict and lenient precision (correct / answered), none, mean rank, *yield* (mean rank index when correct, 0 when wrong or none).
* **NCBI-side inputs.** Informal species ("Escherichia sp. 4", `specified_species` false) *are* asked: a genome whose nearest standard node is one has it as its query node; they are reported as their own stratum (`informal species`), not mixed into the rank rows.  Nodes under NCBI's uninformative subtrees ("environmental samples", "unclassified X") are *not* asked: their genomes vote when a higher node is asked but are never a query or a truth; what the library does when such a node is the source is not measured.
* **Grid** (32 configurations): weight `leaf` or `genome`; threshold 0.5, 0.7, 0.8, 0.9; `ranks=GTDB_RANKS` or none; `cap` or not.
  * *Abstention* (`min_informative`) is left out: it acts on votes that end at a proper ancestor of a candidate, and every vote here is a GTDB species, so nothing ever abstains and the guard (a share of all weight that is never below 1) never bites.  `--verify` checks that on real queries (`min_informative=0.2` against `False`: 0 differences).
  * `exclude=` is left out for the same reason (GTDB has no uninformative nodes).
  * The ladder can differ from none only where the answer would be the GTDB root (a clade of both domains); `cap` lifts an answer finer than the query node to the query's rank.
* **Held out** from the start: the GTDB phyla of the truths are split into the same two halves A and B as in [`gtdb_to_ncbi`](../gtdb_to_ncbi/summary.md); a configuration is picked on one half and judged on the other, both ways.
* **Verification**: the arrays are cross-checked against `Taxonomy.translate` for whole nodes (nothing hidden) and for leave-out queries (the links of the hidden genome or species left out of `ncbi.with_links(...)`), as in `translate_weights.py`.

### How the default is decided (fixed before the held-out halves were looked at)

* **Criterion** (naming, precision first, then yield): in leave-one-genome-out on the picking half, among the 32 configurations whose strict precision is at least 95 %, the highest *yield*; ties go to the higher threshold. If none reaches 95 %, the one with the highest strict precision.
* **A default is entered in `DEFAULTS[("ncbi", "gtdb")]` only if** (1) both halves pick the same configuration, (2) on each held-out half its strict precision is at least 95 % and its yield is at least 0.1 above the fallback's (threshold 0.9, leaf weights, no ladder, no cap, plain voting), and (3) the same holds on the full set.  Otherwise the fallback stays, and the answer-rank distribution of species queries under it is documented.
* The *answer-rank distribution* of species-rank queries (every NCBI species with genomes asked with nothing hidden, as `ncbi.translate("562", gtdb)` does) is reported for the fallback and for the best configuration of the criterion.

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
* **Formal species queries are harder than informal ones** (strict 92.46 against 94.38 % at 0.9): an informal species is a bin with a few relatives, a formal species can be spread over GTDB species.  The *E. coli* case of [`gtdb_to_ncbi/results/clades.md`](../gtdb_to_ncbi/results/clades.md) is the extreme: 72.3 % of its leaf weight is in `s__Escherichia coli`, 24.8 % in `s__ECMA0423 sp047199055` (a second genus), so 0.9 answers the family Enterobacteriaceae and 0.5 answers *Escherichia coli*, which is wrong for a quarter of its genomes.

**Held out** (half A: Pseudomonadota, Actinomycetota; half B: Bacillota, Bacteroidota; the same halves as for GTDB → NCBI).  The criterion was fixed before looking, see above.

### The pick on each half, leave-one-genome-out

| picked on | picked | pick: strict % | pick: yield | held out: strict % | held out: lenient % | held out: yield | fallback held out: strict % | fallback: yield |
|---|---|---|---|---|---|---|---|---|
| half A | leaf t=0.9 ranks cap | 95.08 | 4.51 | 93.90 | 95.27 | 3.70 | 92.52 | 3.75 |
| half B | leaf t=0.9 cap | 93.91 | 3.70 | 95.10 | 96.20 | 4.51 | 94.45 | 4.52 |


### The decision rule

1. Both halves and the full set pick the same configuration: **no** (half A: `leaf t=0.9 ranks cap`, half B: `leaf t=0.9 cap`, all: `leaf t=0.9 cap`).
2. On each held-out half the pick has a strict precision of at least 95 % and a yield at least 0.1 above the fallback's (threshold 0.9, leaf weights, plain voting, no ladder, no cap): **no**.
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

Under the fallback (threshold 0.9, leaf weights, plain voting) 87.8 % of the species queries are answered at the species rank, 9.9 % at the genus, 1.1 % at the family and 1.3 % higher.  For the other ranks of query (`results/ncbi_to_gtdb.md`, "Nothing hidden"): genus nodes are answered at the genus or finer for 74.5 %, family nodes at the family or finer for 76.5 %.

## Reproduce

Run from the repository root, with the inputs of [`consensus_rule`](../consensus_rule/summary.md) in `scratch/cache` (NCBI taxdump 2026-11-26, GTDB r232; URL, size, date and sha256 in `results/ncbi_to_gtdb_provenance.json`). The recorded run took 623 s and 2.6 GB.

```sh
export OMNITAX_TMPDIR=$PWD/scratch/bench/tmp
uv run --with numpy python -m experiments.ncbi_to_gtdb.ncbi_to_gtdb --taxdump scratch/cache/new_taxdump.tar.gz \
    --gtdb-dir scratch/cache --cache scratch/bench/prepared_n2g.pkl --verify 200
```
