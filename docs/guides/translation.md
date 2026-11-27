# Translation between taxonomies

`translate` takes a node of one taxonomy and answers with a node of another one. GTDB and NCBI do not map one to one (different species, different ranks, different names), so the answer is a vote, not a lookup.

Two conversions have been measured, for bacteria and archaea: **GTDB 232 → NCBI 2026-11**, whose measured configuration is the default, and **NCBI → GTDB 232**, where nothing beat the plain rule and the default stays the fallback ([below](#ncbi-gtdb)). The method is general, but the defaults and the numbers on this page are for these two. Other pairs are [planned](https://github.com/Abrinca/omnitax/blob/main/ROADMAP.md) and nothing is claimed for them. The benchmark scripts and every result file are in [`benchmarks/`](https://github.com/Abrinca/omnitax/tree/main/benchmarks); each number on this page comes from a file in `benchmarks/results/`, which also records the input files (name, URL, size, date, sha256) in `provenance.json`.

```python
import omnitax

# omnitax build -o taxonomies.sqlite gtdb:232 ncbi+gtdb:232
gtdb = omnitax.open("taxonomies.sqlite", "gtdb:232")
ncbi = omnitax.open("taxonomies.sqlite", "ncbi")

p = gtdb.translate("g__Arenimonas", ncbi, details=True)
p.taxon, p.support, p.total, p.abstained     # Arenimonas (genus), 57.0, 58.0, 25.0 (rounded; benchmarks/results/clades.md)
```

For GTDB → NCBI the bare call is the measured configuration: the ladder of ranks and the exclusion of NCBI's uninformative nodes that the benchmark used are defaults (see [Defaults](#defaults)). Nothing has to be passed.

## The method

1. **Shared keys.** Both taxonomies must hold the same keys. Today these are genome accessions: NCBI's assembly summaries give the taxid of each genome, GTDB's files name the genomes of each species. (Sequence accessions and ids of another taxonomy work the same way, but no loader fills them yet; see [links](python-api.md#links-genomes-sequences-other-taxonomies-ids).)
2. **One vote per source leaf.** Take the node in the source taxonomy. Every leaf below it (a GTDB species) votes once, and its vote is split among its genomes. A species with tens of thousands of genomes therefore does not outvote the rest of its genus. Each genome's vote goes to the node it has in the target taxonomy. `weight="genome"` lets every genome vote 1 instead.
3. **Votes move up.** NCBI files many genomes under placeholders such as "Xanthomonadaceae bacterium" or "Escherichia sp. 4" (`specified_species` is false). These say nothing below their family or genus, so their vote is moved to their nearest formal ancestor. With `ranks=` (the default for GTDB → NCBI) *every* vote, informal or not, goes to its nearest ancestor of one of those ranks: the "unclassified X" nodes between are no taxa, and a strain votes for its species. A vote with no node of those ranks above it says nothing at all and is not counted anywhere but in `Placement.unplaced`. (Only with abstention; plain voting leaves the votes where they are and lifts the answer.)
4. **Votes above a candidate abstain.** To judge a candidate node, the votes that ended at its *proper ancestors* are left out of its total. They do not count for it and they do not count against it. Votes in other branches still count against. Without this, ten placeholder genomes at the family would stop the genus from ever reaching the threshold.
5. **The guard.** What is left after abstention must be at least `min_informative` (0.2) of *all* the weight. Otherwise one informative genome among 99 placeholders could name the genus alone.
6. **The threshold.** The answer is the deepest node that strictly more than `threshold` (0.9) of the remaining weight has as ancestor-or-self. Ties go to the deeper node, then the heavier, then the smaller id.

Two more options:

- **`top=P`** replaces steps 3 to 6. It is [multitax](https://github.com/pirovc/multitax)'s rule: keep the most common nodes until they cover `P` of the weight and take their lowest common ancestor. It has no abstention.
- **`cap=True`** never answers finer than the source node (compared on `GTDB_RANKS`, or a ladder you give). multitax's own translation is `weight="genome", cap=True, top=...`.

### Defaults

What you do not give is taken from a table by (source kind, target kind):

| conversion | `threshold` | `min_informative` | `ranks` | `exclude` |
|---|---|---|---|---|
| GTDB → NCBI (measured) | 0.9 | 0.2 | `GTDB_RANKS` | `ncbi.uninformative` |
| NCBI → GTDB (measured: no better rule found, so the plain one) | 0.9 | off: plain voting | none | nothing |
| every other conversion (GTDB release → release, ...) | 0.9 | off: plain voting | none | nothing |
| `consensus` | 0.9 | off: plain voting | none | nothing |

The first row is the measured configuration. The others are the plain rule, with no abstention, no ladder and no exclusion: for NCBI → GTDB because the benchmark found nothing clearly better, for the rest because nothing was measured. To turn a default off give `min_informative=False`, `ranks=()` or `exclude=()`. `top=` replaces the threshold and has no abstention, so `top=` with a `min_informative` other than `False` is a `ValueError` (the ladder and the exclusion still apply).

```python
gtdb.defaults_for(ncbi)       # Defaults(threshold=0.9, min_informative=0.2, ranks=GTDB_RANKS, exclude_uninformative=True)
ncbi.defaults_for(gtdb)       # Defaults(threshold=0.9, min_informative=False, ranks=None, exclude_uninformative=False)
```

The guard of 0.2 is a judgement, not a measured optimum: the held-out check does not support it (see "In-sample and held out" below). 0.9 is for *naming* (a wrong answer is worse than a coarse one). For *placing* a novel genome as deep as is defensible, 0.8 is better: it gives up 1.4 points of genus precision for 9 points of genus recall (below). The ladder is part of the measured configuration because without it the informal species hang under unranked "unclassified X" nodes and abstention has little to act on: the bare `translate` of `g__Arenimonas` with `ranks=(), exclude=()` answers *Gammaproteobacteria*, with the defaults *Arenimonas*.

### The command line and the benchmark

`omnitax translate` has the same options and the same defaults as Python. `--ranks gtdb` (or `RANK,...`, or `none`), `--exclude uninformative` (or ids, or `none`) and `--min-informative SHARE|off` override them:

```console
$ omnitax translate --db taxonomies.sqlite -t gtdb:232 --to ncbi g__Arenimonas
$ omnitax translate --db taxonomies.sqlite -t gtdb:232 --to ncbi --ranks none --exclude none --min-informative off g__Arenimonas
```

## How it was tested

Data: NCBI 2026-11 and GTDB 232 (901,341 genome-to-taxid links). 5,916 genomes under NCBI's uninformative subtrees never vote and are never a truth; 895,425 remain. Each taxid is lifted to its nearest ancestor with a standard rank (domain to species).

- **Leave-one-genome-out.** Hide one genome and predict its NCBI node from the rest of its GTDB species (then genus, family, ... until a node with a standard rank comes out). Queries: all 222,500 genomes of species with three or fewer genomes, plus 20,000 genomes of larger species, two per species (seed 1). 242,500 in all.
- **Leave-one-species-out.** Hide a whole GTDB species and predict from the rest of its genus (then family, ...). This is the case of a new genome that has no species in the reference. 197,907 species; each genome of the species is a truth, and a species weighs 1 in total.

**Scoring.** The truth is the genome's NCBI node, lifted to its nearest *formal* ancestor, because an informal species such as "Xanthomonadaceae bacterium" only says its family. A prediction is

- *correct* if it is an ancestor-or-self of the truth;
- *consistent deeper* if it is a descendant of the truth: a placeholder truth cannot contradict a finer answer, so this is not counted wrong;
- *wrong* if it is in another branch.

*Precision* is (correct + consistent deeper) / predicted, and *strict* counts correct only. Per rank, *recall* is right at that rank / truths that have the rank, and *precision* is right at that rank / predictions that reach it. *Yield* is the mean rank index (0 domain ... 6 species) when correct, 0 when wrong: precision and resolution in one number. The scripts re-implement the rules on precomputed counters and were checked against `Taxonomy.translate`: 5,600 whole-clade comparisons and 1,400 comparisons of leave-out queries (100 genomes and 100 species hidden in the library itself, seven configurations, two of them with `cap`), 0 mismatches ([`results/translate_weights.md`](https://github.com/Abrinca/omnitax/blob/main/benchmarks/results/translate_weights.md), last line).

**What the lenient score cannot see.** A finer answer than a placeholder truth is counted as "consistent deeper" and never as wrong, and abstention is what makes answers finer. So "precision" (not wrong) can hide a loss, and the strict number shows it: leaving a species out at `t=0.9` with leaf weights, abstention takes strict precision from 87.06 to 80.01 % and the share of answers deeper than the truth from 8.87 to 15.77 %. Whether those deeper answers are right, the data cannot say, because the truth stops at the placeholder. The per-rank precision and recall below are judged only where the truth has the rank, and precision does not fall while recall rises at every rank from phylum to genus, but they cannot see an answer that is deeper than any truth.

**In-sample and held out.** The defaults were chosen on these same leave-out runs, so the tables are in-sample. As a check the GTDB phyla were split in two halves of equal size (half A holds Pseudomonadota and Actinomycetota, half B Bacillota and Bacteroidota), and a configuration was picked on one half and judged on the other ([`results/translate_weights_heldout.md`](https://github.com/Abrinca/omnitax/blob/main/benchmarks/results/translate_weights_heldout.md)). The result:

- Abstention against plain voting at the same threshold holds on both halves, in both scenarios: precision is the same or higher and recall is higher at every rank from phylum to genus (leaving a species out, genus recall 37.1 → 61.7 % on half A and 26.4 → 49.9 % on half B).
- The default does not come out of a fixed rule. Picking the highest yield among the 48 configurations that keep a precision of 95 % picks leaf weights at 0.9 without a guard on half A and genome weights at 0.9 without a guard on half B. Keeping a strict precision of 80 % picks threshold 0.8 with guard 0.5 on both. The pick of one half gives on the other half a precision of 94.3 to 95.5 % and a strict precision of 76.2 to 81.9 %, against 95.5 / 80.3 and 96.1 / 79.7 for the default.
- **The guard was decided by a rule fixed beforehand**: at threshold 0.9 with leaf weights, leaving a species out, keep the guards (off, 0, 0.05, 0.1, 0.2, 0.3, 0.5) with a strict precision of at least 80 % and take the highest yield; replace 0.2 only if both halves and the full set pick the same value. Half A picks 0.3 (with 0.2 its strict precision is 79.72 %, just under the floor), half B and the full set pick 0.2. They differ, so the guard stays 0.2, **and it is not supported by the held-out check**: the choice between 0.2 and 0.3 hangs on 0.28 points of strict precision. What the check does support is abstention itself, with a guard between 0.2 and 0.5.
- A clade of the walk can hold genomes of both halves (always at the domain), so this holds out the choice of the configuration, not every genome.

## Results

All 48 configurations and the other scenarios are in [`results/translate_weights.md`](https://github.com/Abrinca/omnitax/blob/main/benchmarks/results/translate_weights.md). Here are six: the old rule (one vote per genome, threshold 0.5, no abstention), leaf weights without abstention, the default, the default with genome weights, and the two lower thresholds. `f=0.2` is abstention with the guard 0.2.

**Leave-one-species-out** (n = 197,907):

| config | precision % | strict % | deeper % | yield | correct genus or finer % |
|---|---|---|---|---|---|
| genome t=0.5 off | 85.25 | 50.45 | 34.80 | 3.59 | 48.9 |
| leaf t=0.9 off | 95.93 | 87.06 | 8.87 | 2.29 | 18.3 |
| genome t=0.9 f=0.2 | 95.38 | 79.80 | 15.57 | 2.83 | 24.4 |
| **leaf t=0.9 f=0.2 (default)** | 95.78 | 80.01 | 15.77 | 2.85 | 25.4 |
| leaf t=0.8 f=0.2 | 94.20 | 76.10 | 18.10 | 3.04 | 30.1 |
| leaf t=0.7 f=0.2 | 92.29 | 72.03 | 20.26 | 3.15 | 33.4 |

Precision / recall (%) per rank, leave-one-species-out:

| config | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| genome t=0.5 off | 99.9 / 99.9 | 95.4 / 92.1 | 93.5 / 88.0 | 92.1 / 82.7 | 90.5 / 76.1 | 86.9 / 67.8 | 18.4 / 3.7 |
| leaf t=0.9 off | 99.9 / 99.9 | 97.9 / 84.7 | 97.1 / 65.1 | 96.2 / 50.8 | 95.8 / 42.2 | 95.0 / 32.7 | 30.1 / 1.5 |
| genome t=0.9 f=0.2 | 99.9 / 99.9 | 97.8 / 86.9 | 98.0 / 82.0 | 97.7 / 76.8 | 97.2 / 68.4 | 96.4 / 55.4 | 41.6 / 2.5 |
| **leaf t=0.9 f=0.2 (default)** | 99.9 / 99.9 | 97.9 / 86.5 | 98.1 / 82.2 | 97.8 / 76.5 | 97.5 / 68.6 | 97.0 / 56.8 | 45.4 / 2.3 |
| leaf t=0.8 f=0.2 | 99.9 / 99.9 | 97.4 / 89.3 | 97.6 / 86.0 | 97.2 / 82.0 | 96.7 / 75.3 | 95.6 / 65.8 | 45.6 / 2.5 |
| leaf t=0.7 f=0.2 | 99.9 / 99.9 | 96.8 / 91.0 | 96.9 / 88.4 | 96.4 / 85.3 | 95.7 / 79.2 | 94.5 / 71.2 | 49.0 / 3.1 |

**Leave-one-genome-out** (n = 242,500):

| config | precision % | strict % | deeper % | yield | correct genus or finer % |
|---|---|---|---|---|---|
| genome t=0.5 off | 84.78 | 41.88 | 42.90 | 3.93 | 57.2 |
| leaf t=0.9 off | 91.36 | 65.56 | 25.80 | 3.07 | 37.9 |
| genome t=0.9 f=0.2 | 94.01 | 78.61 | 15.40 | 3.04 | 29.8 |
| **leaf t=0.9 f=0.2 (default)** | 94.20 | 78.74 | 15.46 | 3.05 | 30.5 |
| leaf t=0.8 f=0.2 | 93.27 | 76.46 | 16.82 | 3.16 | 33.0 |
| leaf t=0.7 f=0.2 | 92.07 | 73.97 | 18.10 | 3.23 | 34.9 |

| config | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| genome t=0.5 off | 99.9 / 99.9 | 95.5 / 92.7 | 93.2 / 88.1 | 91.2 / 83.1 | 89.1 / 77.8 | 86.6 / 72.5 | 73.8 / 43.1 |
| leaf t=0.9 off | 99.9 / 99.9 | 97.2 / 87.9 | 95.3 / 73.7 | 93.1 / 63.6 | 91.1 / 57.8 | 89.4 / 53.4 | 79.0 / 37.5 |
| genome t=0.9 f=0.2 | 99.9 / 99.9 | 97.5 / 89.5 | 97.7 / 85.1 | 97.2 / 80.7 | 96.3 / 74.5 | 95.7 / 67.7 | 91.1 / 45.0 |
| **leaf t=0.9 f=0.2 (default)** | 99.9 / 99.9 | 97.5 / 89.3 | 97.7 / 85.3 | 97.3 / 80.7 | 96.5 / 74.8 | 96.0 / 68.9 | 91.4 / 45.1 |
| leaf t=0.8 f=0.2 | 99.9 / 99.9 | 97.3 / 91.0 | 97.4 / 87.6 | 97.0 / 83.9 | 96.1 / 78.7 | 95.4 / 73.4 | 91.3 / 46.0 |
| leaf t=0.7 f=0.2 | 99.9 / 99.9 | 96.8 / 92.2 | 97.0 / 89.2 | 96.5 / 86.0 | 95.6 / 81.2 | 94.8 / 76.5 | 90.9 / 47.0 |

What the tables say (precision is "not wrong"; see above for the strict number):

- **Abstention helps at every rank from phylum to genus, at the same threshold.** Leaving a species out at 0.9, genus precision goes from 95.0 to 97.0 % and recall from 32.7 to 56.8 %; family from 95.8 / 42.2 to 97.5 / 68.6. Strict precision goes down (87.06 → 80.01 %) because more answers are finer than a placeholder truth.
- **The guard matters little on average.** From guard 0 to 0.2 (leaf weights, thresholds 0.5 to 0.9, leaving a species out) the precision per rank from domain to genus changes by 0.1 point at most and the recall by at most 0.9 points. At the species rank precision changes by up to 1.5 points (at 0.9: 44.5 → 45.4 %). It matters for single answers: fewer answers rest on a handful of informative genomes among many placeholders (the share deeper than the truth falls from 18.89 to 15.77 %).
- **Leaf weights beat genome weights slightly** (leaving a species out 0.3 to 1.6 points of precision, leaving a genome out 0.1 to 0.8).
- **Threshold trades precision for depth.** 0.8 against 0.9, leaving a species out: genus 95.6 / 65.8 against 97.0 / 56.8. That is why 0.8 is the suggestion for placing and 0.9 the default for naming.
- **The species rank is poor** whatever the setting: GTDB and NCBI species differ. Leaving a species out, species precision is 26.7 to 51.7 % over the 48 abstention configurations (45.4 % for the default) and recall under 7 %, which is expected for a species that is new by construction. Even with the species' relatives present, it is right 91 % of the time and found for 45 % of the genomes. For naming, stop at the genus or use `formal=True`.
- **`cap=True`** (never finer than the clade asked) raises strict precision at the default by 0.8 points leaving a species out (80.01 → 80.80 %) and 0.4 leaving a genome out (78.74 → 79.18 %), at no cost in yield; without abstention it raises it much more (87.06 → 93.81 %, leaving a species out), because the species answers, which are wrong when the species is hidden, disappear. It is not the default: it hides information, and at the default the gain is small (`results/translate_weights_heldout.md`, last table).
- **Excluding NCBI's uninformative nodes** changes precision by at most 0.15 points for plain voting (`benchmarks/results/consensus.md`, last ablation table). It is part of the default for consistency with the benchmark, not because it was found to matter.

### multitax's rule

`top=P` was measured with genome weights, no abstention and no cap (`benchmarks/consensus.py`, [`results/consensus.md`](https://github.com/Abrinca/omnitax/blob/main/benchmarks/results/consensus.md)). Leaving a species out:

| rule | precision % | none % | yield | genus precision / recall % |
|---|---|---|---|---|
| genome, threshold 0.9, no abstention | 95.64 | 0.00 | 2.34 | 94.7 / 36.7 |
| genome, top=0.9 | 96.24 | 1.90 | 1.66 | 90.6 / 13.8 |
| genome, top=0.95 | 96.50 | 4.13 | 1.45 | 88.7 / 10.4 |

`top=` drops the rare nodes, then often finds a mixed clade whose lowest common ancestor is the root, and falls back to a higher clade or to no answer (2 to 6 % "none" over `top=` 0.9 to 0.99). At matched precision, the threshold rule resolved deeper: `threshold=0.95` (96.28 %, yield 1.99) against `top=0.9` (96.24 %, yield 1.66), and `threshold=0.99` (96.75 %, yield 1.47) against `top=0.95` (96.50 %, 1.45). This measures the rule inside omnitax, with omnitax's scoring and omnitax's order for ties between equal weights (heavier, deeper, smaller id). It is not a run of multitax itself.

## NCBI → GTDB

The other direction was measured too ([`benchmarks/ncbi_to_gtdb.py`](https://github.com/Abrinca/omnitax/blob/main/benchmarks/ncbi_to_gtdb.py); the design, written before the results, is in the [benchmarks README](https://github.com/Abrinca/omnitax/blob/main/benchmarks/README.md)). A query is an NCBI node of a standard rank; the genomes under it vote with their GTDB species. Leave-one-genome-out hides one genome (its link) and asks for its NCBI node, then for its ancestors; leave-one-species-out hides an NCBI species and asks for its genus, then upwards. The truth is the **GTDB lineage of the hidden genome**, which every GTDB genome has in full, so an answer is correct (an ancestor-or-self of the truth) or wrong: there is no "consistent deeper" outcome to hide errors in. GTDB placeholder names such as `sp047199055` are species like the rest, and a suffixed split (`g__Bacillus_A`) is a different node from `g__Bacillus`; a *lenient* score that ignores the suffixes is reported next to the strict one and never used to choose. Weights, threshold 0.5 to 0.9, the ladder and `cap` were varied. Abstention and the exclusion of uninformative nodes are not in the grid: every vote is a GTDB species, so nothing ever abstains, and GTDB has no uninformative nodes (checked against the library: 0 differences). `--verify` gave 0 mismatches in 4,800 whole-node and 1,000 leave-out comparisons.

**Leave-one-genome-out** (n = 114,200: 75,323 queries at informal NCBI species, 38,877 at formal ones; strict and lenient precision, species and genus-or-finer answers as a share of all queries):

| config | strict precision % | lenient precision % | species % | genus+ % | yield |
| --- | --- | --- | --- | --- | --- |
| genome t=0.5 | 79.30 | 82.16 | 36.7 | 80.7 | 3.94 |
| leaf t=0.5 | 82.94 | 85.90 | 32.6 | 81.1 | 4.14 |
| leaf t=0.8 | 91.54 | 93.07 | 27.3 | 70.0 | 4.27 |
| leaf t=0.9 | 93.72 | 94.90 | 25.7 | 62.4 | 4.23 |
| leaf t=0.9 cap | 94.65 | 95.85 | 22.7 | 62.2 | 4.20 |

**Leave-one-species-out** (n = 24,423 formal species):

| config | strict precision % | lenient precision % | species % | genus+ % | yield |
| --- | --- | --- | --- | --- | --- |
| genome t=0.5 | 74.86 | 78.49 | 15.8 | 87.1 | 3.61 |
| leaf t=0.5 | 81.31 | 84.83 | 9.1 | 87.3 | 3.94 |
| leaf t=0.8 | 90.64 | 92.26 | 4.9 | 72.6 | 4.18 |
| leaf t=0.9 | 93.69 | 94.25 | 4.2 | 61.5 | 4.16 |
| leaf t=0.9 cap | 97.17 | 97.88 | 0.0 | 61.0 | 4.33 |

What it says:

- **The threshold stays high.** At 0.5 more queries are answered at the species rank (32.6 % against 25.7 %), but strict precision falls from 93.72 to 82.94 % and the yield is lower too (4.14 against 4.23): the extra species answers are often the wrong species. Leaf weights beat genome weights (+0.2 points of strict precision at 0.9, +3.6 at 0.5).
- **The ladder and abstention change nothing.** GTDB's nodes all have a rank, so `ranks=GTDB_RANKS` only matters where the answer would be the root (0.2 to 0.4 % of the family, order and class nodes); nothing abstains.
- **`cap` helps a little.** Leaving a genome out it raises strict precision from 93.72 to 94.65 % for 0.03 of yield; it removes answers finer than the node asked. Leaving a species out the gain (93.69 → 97.17 %) is by construction: a hidden species can never be the answer.
- **Suffix splits are 1 to 3 points of the error** (formal species queries: strict 92.46, lenient 95.08 %). The rest is real: NCBI and GTDB disagree about where the genomes of a species go.

**The default stays the fallback.** The rule was fixed before the held-out halves were looked at: pick, on one half of the phyla, the configuration with the highest yield among those with a strict precision of at least 95 % (leaving a genome out), and enter it as the default of `("ncbi", "gtdb")` only if both halves and the full set pick the same one, its held-out strict precision is at least 95 % and its yield is at least 0.1 above the fallback's. Both halves pick `leaf t=0.9 cap` (they differ by a ladder that does nothing). It fails the second condition:

### The pick on each half, leave-one-genome-out

| picked on | picked | pick: strict % | pick: yield | held out: strict % | held out: lenient % | held out: yield | fallback held out: strict % | fallback: yield |
|---|---|---|---|---|---|---|---|---|
| half A | leaf t=0.9 ranks cap | 95.08 | 4.51 | 93.90 | 95.27 | 3.70 | 92.52 | 3.75 |
| half B | leaf t=0.9 cap | 93.91 | 3.70 | 95.10 | 96.20 | 4.51 | 94.45 | 4.52 |


On half A the pick of half B has a strict precision of 93.90 % and a yield of 3.70 against the fallback's 3.75, and on half B no configuration reaches 95 % at all. So `ncbi.translate(node, gtdb)` uses threshold 0.9, leaf weights, plain voting, no ladder and no cap, and `cap=True` is yours to ask for (about one point of strict precision for nothing in yield, where the question is a node and the answer should not be finer).

**How often a species is answered as a species.** Asking every NCBI species with genomes, nothing hidden, as `ncbi.translate("562", gtdb)` does (24,423 species; `cap` cannot act at the species rank, so the fallback and `cap=True` are the same row):

| config | species % | genus % | family % | order % | class % | phylum % | domain % | root % | none % |
|---|---|---|---|---|---|---|---|---|---|
| genome t=0.5 | 94.4 | 4.5 | 0.5 | 0.2 | 0.1 | 0.0 | 0.1 | 0.0 | 0.0 |
| leaf t=0.5 | 94.5 | 4.5 | 0.5 | 0.2 | 0.1 | 0.1 | 0.1 | 0.0 | 0.0 |
| leaf t=0.7 | 91.3 | 7.2 | 0.7 | 0.2 | 0.2 | 0.1 | 0.2 | 0.0 | 0.0 |
| leaf t=0.8 | 89.4 | 8.6 | 0.9 | 0.3 | 0.3 | 0.1 | 0.4 | 0.0 | 0.0 |
| leaf t=0.9 | 87.8 | 9.9 | 1.1 | 0.3 | 0.3 | 0.2 | 0.5 | 0.0 | 0.0 |

Under the default 87.8 % of the NCBI species are answered at the species rank, 9.9 % at the genus, 1.1 % at the family and 1.3 % higher.

**An example: *Escherichia coli*.** NCBI's *E. coli* (562) translated into GTDB 232 (NCBI 2026-11-26) gives the **family Enterobacteriaceae** under the default (and at 0.8) and `s__Escherichia coli` at `threshold=0.7` or 0.5. The votes explain it (`results/clades.md`, leaf weights): of its 48,713 genomes, which sit at 2,403 NCBI nodes, 72.3 % of the weight is in `s__Escherichia coli`, 24.8 % in `s__ECMA0423 sp047199055`, which GTDB puts in another genus (`g__ECMA0423`), and 1.4 % in a third species. The species holds 72.3 % and the heaviest genus, *Escherichia*, 72.8 %, so at 0.8 and 0.9 nothing holds enough and the answer goes to the family, while at 0.7 or 0.5 the answer is the species, which is wrong for about a quarter of *E. coli*'s genomes: the leave-out numbers above say that this trade is a bad one on average, and the vote is the honest answer for this species. Most species are not like this (S. aureus, M. tuberculosis, P. aeruginosa: 100 % in one GTDB species; the answer is the species at every threshold):

| NCBI species | default (the pair's defaults) | 0.9, leaf, no ranks | 0.8 | 0.7 | 0.5 | 0.5, genome weights |
|---|---|---|---|---|---|---|
| Escherichia coli (562) | Enterobacteriaceae (family) | Enterobacteriaceae (family) | Enterobacteriaceae (family) | Escherichia coli (species) | Escherichia coli (species) | Escherichia coli (species) |
| Staphylococcus aureus (1280) | Staphylococcus aureus (species) | Staphylococcus aureus (species) | Staphylococcus aureus (species) | Staphylococcus aureus (species) | Staphylococcus aureus (species) | Staphylococcus aureus (species) |
| Mycobacterium tuberculosis (1773) | Mycobacterium tuberculosis (species) | Mycobacterium tuberculosis (species) | Mycobacterium tuberculosis (species) | Mycobacterium tuberculosis (species) | Mycobacterium tuberculosis (species) | Mycobacterium tuberculosis (species) |
| Salmonella enterica (28901) | Salmonella enterica (species) | Salmonella enterica (species) | Salmonella enterica (species) | Salmonella enterica (species) | Salmonella enterica (species) | Salmonella enterica (species) |
| Helicobacter pylori (210) | Helicobacter (genus) | Helicobacter (genus) | Helicobacter (genus) | Helicobacter (genus) | Helicobacter (genus) | Helicobacter (genus) |

and the votes behind them:

| NCBI species | genomes | leaf weight | GTDB species | GTDB genera | GTDB family |
|---|---|---|---|---|---|
| Escherichia coli (562) | 48713 | 2403 | Escherichia coli 72.3 %; ECMA0423 sp047199055 24.8 %; G047199095 sp047199095 1.4 % | Escherichia 72.8 %; ECMA0423 24.8 % | Enterobacteriaceae 100.0 % |
| Staphylococcus aureus (1280) | 19447 | 4151 | Staphylococcus aureus 100.0 %; Mammaliicoccus sciuri_A 0.0 %; Staphylococcus haemolyticus 0.0 % | Staphylococcus 100.0 %; Mammaliicoccus 0.0 % | Staphylococcaceae 100.0 % |
| Mycobacterium tuberculosis (1773) | 7692 | 1803 | Mycobacterium tuberculosis 100.0 %; Mycobacterium simiae 0.0 %; Mycobacterium avium 0.0 % | Mycobacterium 100.0 %; Bifidobacterium 0.0 % | Mycobacteriaceae 100.0 % |
| Salmonella enterica (28901) | 19470 | 1600 | Salmonella enterica 94.9 %; Salmonella arizonae 2.2 %; Salmonella diarizonae 1.7 % | Salmonella 100.0 %; Escherichia 0.0 % | Enterobacteriaceae 100.0 % |
| Helicobacter pylori (210) | 2764 | 422 | Helicobacter pylori_BU 42.2 %; Helicobacter pylori_C 19.5 %; Helicobacter pylori 12.6 % | Helicobacter 100.0 %; CAIJNA01 0.0 % | Helicobacteraceae 100.0 % |

*Helicobacter pylori* is the other kind of spread: its genomes sit in `s__Helicobacter pylori`, `_BU`, `_C` and more, GTDB's suffix splits, so the answer is the genus; the lenient score above is the one that does not count that as wrong.

## An example: GlobDB

sylphd places each GlobDB genome that GTDB does not know by walking its GTDB lineage from the species upwards and taking the first clade that translates to an NCBI node (`gtdb.translate(clade, ncbi, ...)`). There are 146,310 such genomes (the keys of `taxonomy_nearest` in sylphd's GlobDB r232 metadata database; its sha256 and date are in `benchmarks/results/globdb.md`, and the list is not committed). There is no ground truth here, so this is a check of how the answers are distributed, not of accuracy. Rank of the answer, in genomes (`benchmarks/nearest_walk.py`, [`results/globdb.md`](https://github.com/Abrinca/omnitax/blob/main/benchmarks/results/globdb.md)):

| setting | domain | phylum | class | order | family | genus | species | of these, informal species |
|---|---|---|---|---|---|---|---|---|
| old: threshold 0.5, genome weights | 8,435 | 9,998 | 17,119 | 22,718 | 22,055 | 21,958 | 44,027 | 40,537 |
| leaf, threshold 0.9, no abstention | 26,763 | 38,926 | 37,539 | 16,490 | 11,334 | 9,771 | 5,487 | 5,238 |
| **abstention 0.9, guard 0.2 (default)** | 23,280 | 17,967 | 23,751 | 26,274 | 27,324 | 26,688 | 1,026 | 0 |
| abstention 0.8, guard 0.2 | 17,725 | 16,773 | 18,501 | 27,668 | 29,780 | 34,710 | 1,153 | 0 |

(The other settings, guards 0 and 0.5 and thresholds 0.7 and 0.5, are in the result file.) The old rule gave 110,758 answers at order or finer, 40,537 of them informal species. Counting placeholders against every lower rank (leaf weights, no abstention) goes the other way: only 43,082 answers reach order or finer, and 103,228 stop at class or above. With abstention (0.9) 81,312 reach order or finer, and 93,311 with 0.8. Informal species can no longer be an answer, because their votes are lifted. These distributions say how deep the answers are, not whether they are right; the strict numbers above are the caution.

**Kingdom.** `GTDB_RANKS` has no kingdom, but NCBI has them for prokaryotes (*Bacillati*, *Pseudomonadati*), so the measured configuration cannot answer at kingdom and falls to domain. With a ladder that has a kingdom (`ranks=("domain", "kingdom", "phylum", ...)`), 9,164 of the 23,280 domain answers of the default become kingdom answers (14,117 stay domain), a row of `results/globdb.md`. The leave-out benchmark was run with that ladder too (`--ladder kingdom`, `results/kingdom/`, 0 mismatches against the library): the kingdom of an answer is right for 98.9 % of the answers that reach it; at the default, 5.47 % of the species-out queries move from the domain to the kingdom (12.75 % at the domain becomes 7.28 %; shares of answers by rank are in the `pred_*` columns of `results/translate_weights.csv` and `results/kingdom/translate_weights.csv`), and strict precision falls by 0.36 points (80.01 → 79.65 %; leaving a genome out 78.74 → 78.49 %). Every other rank is unchanged. The ladder stays `GTDB_RANKS` by default; the kingdom is one argument away.

Four GTDB clades from the walk show what abstention does. Counts are leaf weights (one per GTDB species), computed on the full data ([`results/clades.md`](https://github.com/Abrinca/omnitax/blob/main/benchmarks/results/clades.md)); the clade tests in `tests/test_real_data.py` check the answers on small real subsets.

| clade | old (0.5, genome) | leaf 0.9, no abstention | default (0.9, guard 0.2) | 0.8, guard 0.2 |
|---|---|---|---|---|
| `g__Arenimonas` | Arenimonas (genus) | Gammaproteobacteria (class) | Arenimonas (genus) | Arenimonas (genus) |
| `g__Ruminococcoides` | Ruminococcus (genus) | Clostridia (class) | Ruminococcus (genus) | Ruminococcus (genus) |
| `o__Aenigmatarchaeales` | *Candidatus* Aenigmatarchaeota archaeon (species) | Archaea (domain) | Archaea (domain) | *Candidatus* Aenigmatarchaeota (phylum) |
| `g__Thiolapillus` | *Thiolapillus* sp. (species) | Gammaproteobacteria (class) | Sedimenticolaceae (family) | Sedimenticola (genus) |

- **Arenimonas.** 120 genomes in 83 species. Many are informal species filed under the family. Without abstention they vote against the genus, and 0.9 falls to the class. With it, 57.0 of the 58.0 informative weight is at the genus (25.0 abstained).
- **Ruminococcoides.** The same effect with 1,531 genomes in 222 species: 152.8 of 155.2 informative weight is at the genus *Ruminococcus* (66.8 abstained). NCBI files these genomes mostly under *Ruminococcus*, so that is the answer, under another name than GTDB's.
- **Aenigmatarchaeales.** Not a unanimous phylum. Of 28.5 informative weight (42 species in all), 24.5 (86 %) is in *Candidatus* Aenigmatarchaeota, 3 in Nanobdellota and 1 in Microcaldota; another 13.5 are placeholders at the domain, which abstain. So 0.9 refuses the phylum, and 0.8 accepts it. The old rule's species answer is an informal species. (At the domain, at the default, the answer rests on all 42 votes: nothing abstains.)
- **Thiolapillus.** Of GTDB's 20 species-weights 15 vote for NCBI's *Sedimenticola*, 2 for NCBI's *Thiolapillus*, 1 for *Chromatiaceae*, and 2 are placeholders above the order, which abstain. At 0.9 no genus holds 90 % of the 18 that count, so the answer is the family that holds both, Sedimenticolaceae (17 of 18). At 0.8 *Sedimenticola* holds 15 of 18 (83 %) and wins. The two taxonomies disagree about this genus, and the vote shows it.

### GTDB 214.1 into 232

Seven nodes of GTDB 214.1 translated into 232 (threshold 0.9; the defaults of an unmeasured pair, so plain voting and no ladder; [`results/clades.md`](https://github.com/Abrinca/omnitax/blob/main/benchmarks/results/clades.md), last table). Only *Pseudomonas* and *Escherichia* differ between the four settings:

| 214.1 node | genome weights | leaf weights | genome weights, `cap=True` | leaf weights, `cap=True` |
|---|---|---|---|---|
| g__Pseudomonas | *Pseudomonas aeruginosa* (species) | Pseudomonas (genus) | Pseudomonas (genus) | Pseudomonas (genus) |
| g__Escherichia | Enterobacteriaceae (family) | Escherichia (genus) | Enterobacteriaceae (family) | Escherichia (genus) |

*Streptomyces*, *Lactobacillus*, *Bacillus*, *Clostridium* (genus) and *Lachnospiraceae* (family) give themselves in all four. Genome weights let a heavily sequenced species of 214.1 outvote the rest of its genus; leaf weights do not, and `cap=True` only changes *Pseudomonas*. The cause of the *Escherichia* family answer (genomes of 214.1's *E. coli* that are in other species in 232) was not measured here. `cap` itself has no measurement of precision in the current benchmark: an earlier one was run on a different scoring and is not published.

## What was not measured

- GTDB release → release. It uses plain voting with no ladder, and nothing is claimed for it: the release table above is seven nodes, not a benchmark.
- NCBI → GTDB was measured only by the leave-out design above (hidden genomes and species of NCBI nodes, the truth the GTDB lineage); the benchmark is one NCBI date and one GTDB release, and the queries are NCBI nodes of standard ranks (not strains, not "unclassified" nodes or other uninformative subtrees as sources).
- Eukaryotes and viruses. GTDB has none; the benchmark is bacteria and archaea only.
- Any pair with SILVA, Greengenes2 or Open Tree. No loader makes links for them yet.
- A comparison with a tool other than the multitax rule. In particular [`ncbi-gtdb_map.py`](https://github.com/nick-youngblut/gtdb_to_taxdump) from gtdb_to_taxdump (a 0.90 homogeneity fraction on a random subsample of up to 100 genomes, no abstention) was not run.
- One NCBI date (2026-11) and one GTDB release (232). The truth is NCBI's taxid for each GTDB genome as GTDB's metadata gives it, a snapshot of the release, so it is not independent of GTDB's own mapping.
- Accuracy on real queries. GlobDB is a distribution check, as said above. The benchmark says how well a genome that is left out is placed among genomes that are in the reference, not how well an unknown organism is classified. And the choice of the defaults is in-sample, with the held-out check above as the only protection.

## Reproduce

```sh
# one build for the GTDB/NCBI scripts, one for the release table (omnitax build --help)
omnitax build -o scratch/bench/tax.sqlite gtdb:232 ncbi+gtdb:232 --cache-dir scratch/cache
omnitax build -o scratch/bench/releases.sqlite gtdb:214.1 gtdb:232 --cache-dir scratch/cache

uv run --with numpy python benchmarks/translate_weights.py --taxdump scratch/cache/new_taxdump.tar.gz \
    --gtdb-dir scratch/cache --cache scratch/bench/prepared.pkl --verify 200
uv run --with matplotlib python benchmarks/consensus.py --taxdump scratch/cache/new_taxdump.tar.gz \
    --gtdb-dir scratch/cache --cache scratch/bench/prepared.pkl --verify 300
uv run --with numpy python benchmarks/ncbi_to_gtdb.py --taxdump scratch/cache/new_taxdump.tar.gz \
    --gtdb-dir scratch/cache --cache scratch/bench/prepared_n2g.pkl --verify 200
uv run python benchmarks/clades.py scratch/bench/tax.sqlite --releases scratch/bench/releases.sqlite
uv run python benchmarks/nearest_walk.py ../sylphd/db/meta-globdb-r232-omnitax.sqlite scratch/bench/tax.sqlite
```

They need the GTDB r232 `{ar53,bac120}_{taxonomy,metadata}_r232.tsv.gz` files and NCBI's `new_taxdump.tar.gz` in `scratch/cache` (NCBI 2026-11-26). The runs recorded in `benchmarks/results/` took 657 s (`translate_weights.py`, 4.4 GB, with `--verify 200`), 623 s (`ncbi_to_gtdb.py`, 2.6 GB, with `--verify 200`), 251 s (`consensus.py`, 5.6 GB, with `--verify 300`), 1 s (`clades.py`) and 84 s on 12 processes (`nearest_walk.py`). See the [benchmarks README](https://github.com/Abrinca/omnitax/blob/main/benchmarks/README.md) for the method in full.
