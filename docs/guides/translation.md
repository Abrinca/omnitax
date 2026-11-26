# Translation between taxonomies

`translate` takes a node of one taxonomy and answers with a node of another one. GTDB and NCBI do not map one to one (different species, different ranks, different names), so the answer is a vote, not a lookup.

Only one conversion has been measured: **GTDB 232 → NCBI 2026-11**, for bacteria and archaea. The method is general, but the defaults and the numbers on this page are for that conversion. Other pairs are [planned](https://github.com/Abrinca/omnitax/blob/main/ROADMAP.md) and nothing is claimed for them. The benchmark scripts and every result file are in [`benchmarks/`](https://github.com/Abrinca/omnitax/tree/main/benchmarks).

```python
import omnitax

# omnitax build -o taxonomies.sqlite gtdb:232 ncbi+gtdb:232
gtdb = omnitax.open("taxonomies.sqlite", "gtdb:232")
ncbi = omnitax.open("taxonomies.sqlite", "ncbi")

p = gtdb.translate("g__Arenimonas", ncbi, ranks=omnitax.GTDB_RANKS, exclude=ncbi.uninformative, details=True)
p.taxon, p.support, p.total, p.abstained     # Arenimonas (genus), 57.0, 58.0, 25.0
```

Pass `ranks=` and `exclude=` as above. The benchmark did, and the numbers below depend on it (see [the command line](#the-command-line-and-the-benchmark)).

## The method

1. **Shared keys.** Both taxonomies must hold the same keys. Today these are genome accessions: NCBI's assembly summaries give the taxid of each genome, GTDB's files name the genomes of each species. (Sequence accessions and ids of another taxonomy work the same way, but no loader fills them yet; see [links](python-api.md#links-genomes-sequences-other-taxonomies-ids).)
2. **One vote per source leaf.** Take the node in the source taxonomy. Every leaf below it (a GTDB species) votes once, and its vote is split among its genomes. A species with 30,000 genomes therefore does not outvote the rest of its genus. Each genome's vote goes to the node it has in the target taxonomy. `weight="genome"` lets every genome vote 1 instead.
3. **Informal species move up.** NCBI files many genomes under placeholders such as "Xanthomonadaceae bacterium" or "Escherichia sp. 4" (`specified_species` is false). These say nothing below their family or genus, so their vote is moved to their nearest formal ancestor, or, with `ranks=`, to the nearest ancestor of one of those ranks.
4. **Votes above a candidate abstain.** To judge a candidate node, the votes that ended at its *proper ancestors* are left out of its total. They do not count for it and they do not count against it. Votes in other branches still count against. Without this, ten placeholder genomes at the family would stop the genus from ever reaching the threshold.
5. **The guard.** What is left after abstention must be at least `min_informative` (0.2) of *all* the weight. Otherwise one informative genome among 99 placeholders could name the genus alone.
6. **The threshold.** The answer is the deepest node that strictly more than `threshold` (0.9) of the remaining weight has as ancestor-or-self. Ties go to the deeper node, then the heavier, then the smaller id.

Two more options:

- **`top=P`** replaces steps 3 to 6. It is [multitax](https://github.com/pirovc/multitax)'s rule: keep the most common nodes until they cover `P` of the weight and take their lowest common ancestor. It has no abstention.
- **`cap=True`** never answers finer than the source node (compared on `GTDB_RANKS`, or a ladder you give). multitax's own translation is `weight="genome", cap=True, top=...`.

### Defaults

`translate` takes `threshold` and `min_informative` from a table by (source kind, target kind). Today the table has one entry, `("gtdb", "ncbi")`: 0.9 and 0.2. Every other conversion, NCBI → GTDB and GTDB release → release included, uses the same values as a fallback; they were not measured there.

```python
gtdb.defaults_for(ncbi)       # Defaults(threshold=0.9, min_informative=0.2)
```

0.9 is for *naming* (a wrong answer is worse than a coarse one). For *placing* a novel genome as deep as is defensible, 0.8 is better: it gives up 1.4 points of genus precision for 9 points of genus recall (below). `min_informative=False` turns abstention off.

### The command line and the benchmark

`omnitax translate` has the same options under the same names, but **no default ladder of ranks**: give `--ranks gtdb --exclude uninformative` to do what the benchmark did. On NCBI an informal species hangs under an "unclassified X" node that has no standard rank, so without `--ranks` the lifted vote lands there and abstention has little to act on. On the full data the command without them answers *Gammaproteobacteria* for GTDB's *Arenimonas*; with them, as the Python call above, *Arenimonas* (and *Ruminococcus* for *Ruminococcoides*, not *Clostridia*):

```console
$ omnitax translate --db taxonomies.sqlite -t gtdb:232 --to ncbi --ranks gtdb --exclude uninformative g__Arenimonas
```

## How it was tested

Data: NCBI 2026-11 and GTDB 232 (901,341 genome-to-taxid links). 5,916 genomes under NCBI's uninformative subtrees never vote and are never a truth; 895,425 remain. Each taxid is lifted to its nearest ancestor with a standard rank (domain to species).

- **Leave-one-genome-out.** Hide one genome and predict its NCBI node from the rest of its GTDB species (then genus, family, ... until a node with a standard rank comes out). Queries: all 222,500 genomes of species with three or fewer genomes, plus 20,000 genomes of larger species, two per species (seed 1). 242,500 in all.
- **Leave-one-species-out.** Hide a whole GTDB species and predict from the rest of its genus (then family, ...). This is the case of a new genome that has no species in the reference. 197,907 species; each genome of the species is a truth, and a species weighs 1 in total.

**Scoring.** The truth is the genome's NCBI node, lifted to its nearest *formal* ancestor, because an informal species such as "Xanthomonadaceae bacterium" only says its family. A prediction is

- *correct* if it is an ancestor-or-self of the truth;
- *consistent deeper* if it is a descendant of the truth: a placeholder truth cannot contradict a finer answer, so this is not counted wrong;
- *wrong* if it is in another branch.

*Precision* is (correct + consistent deeper) / predicted, and *strict* counts correct only. Per rank, *recall* is right at that rank / truths that have the rank, and *precision* is right at that rank / predictions that reach it. *Yield* is the mean rank index (0 domain ... 6 species) when correct, 0 when wrong: precision and resolution in one number. The scripts re-implement the rules on precomputed counters and were checked against `Taxonomy.translate` (3,200 comparisons, no mismatch).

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

What the tables say:

- **Abstention helps at every rank, at the same threshold.** Leaving a species out at 0.9, genus precision goes from 95.0 to 97.0 % and recall from 32.7 to 56.8 %; family from 95.8 / 42.2 to 97.5 / 68.6.
- **The guard matters little on average.** From 0 to 0.2 the precision per rank changes by under 0.1 point and the recall by under 1 point (all guards are in the result file). It matters for single answers: fewer answers rest on a handful of informative genomes among many placeholders.
- **Leaf weights beat genome weights slightly** (0.3 to 1.6 points of precision).
- **Threshold trades precision for depth.** 0.8 against 0.9, leaving a species out: genus 95.6 / 65.8 against 97.0 / 56.8. That is why 0.8 is the suggestion for placing and 0.9 the default for naming.
- **The species rank is poor** whatever the setting: GTDB and NCBI species differ. Leaving a species out, species precision is 45 % and recall 2 %, which is expected for a species that is new by construction. Even with the species' relatives present, it is right 91 % of the time and found for 45 % of the genomes. For naming, stop at the genus or use `formal=True`.

### multitax's rule

`top=P` was measured with genome weights, no abstention and no cap (`benchmarks/consensus.py`, [`results/consensus.md`](https://github.com/Abrinca/omnitax/blob/main/benchmarks/results/consensus.md)). Leaving a species out:

| rule | precision % | none % | yield | genus precision / recall % |
|---|---|---|---|---|
| genome, threshold 0.9, no abstention | 95.64 | 0.00 | 2.34 | 94.7 / 36.7 |
| genome, top=0.9 | 96.24 | 4.03 | 1.53 | 89.7 / 12.2 |
| genome, top=0.95 | 96.44 | 6.79 | 1.32 | 87.4 / 9.0 |

`top=` drops the rare nodes, then often finds a mixed clade whose lowest common ancestor is the root, and falls back to a higher clade or to no answer (4 to 7 % "none" here). At matched precision, the threshold rule resolved deeper. This measures the rule inside omnitax, with omnitax's scoring. It is not a run of multitax itself.

## An example: GlobDB

sylphd places each GlobDB genome that GTDB does not know by walking its GTDB lineage from the species upwards and taking the first clade that translates to an NCBI node (`translate` GTDB 232 → NCBI 2026-11, `exclude=uninformative`, `ranks=GTDB_RANKS`). There are 146,310 such genomes. There is no ground truth here, so this is a check of how the answers are distributed, not of accuracy. The old rule reproduces the distribution sylphd had recorded to within 0.2 %. Rank of the answer, in genomes:

| setting | domain | phylum | class | order | family | genus | species | of these, informal species |
|---|---|---|---|---|---|---|---|---|
| old: threshold 0.5, genome weights | 8,435 | 9,982 | 17,111 | 22,718 | 22,103 | 21,962 | 43,999 | 40,507 |
| leaf, threshold 0.9, no abstention | 26,763 | 38,921 | 37,535 | 16,491 | 11,345 | 9,772 | 5,483 | 5,232 |
| **abstention 0.9, guard 0.2 (default)** | 23,277 | 17,965 | 23,751 | 26,274 | 27,381 | 26,634 | 1,028 | 0 |
| abstention 0.8, guard 0.2 | 17,722 | 16,770 | 18,440 | 27,560 | 29,959 | 34,704 | 1,155 | 0 |

The old rule gave 110,782 answers at order or finer, 40,507 of them informal species such as "Gemmatales bacterium". Counting placeholders against every lower rank (leaf weights, no abstention) goes the other way: only 43,091 answers reach order or finer, and 103,219 stop at class or above. With abstention (0.9) 81,317 reach order or finer, and 93,378 with 0.8. Informal species can no longer be an answer, because their votes are lifted.

Four GTDB clades from the walk show what abstention does. Counts are leaf weights (one per GTDB species), computed on the full data; the first three are also in the [benchmark README](https://github.com/Abrinca/omnitax/blob/main/benchmarks/README.md), the clade tests in `tests/test_real_data.py` check them on small real subsets.

| clade | old (0.5, genome) | leaf 0.9, no abstention | default (0.9, guard 0.2) | 0.8, guard 0.2 |
|---|---|---|---|---|
| `g__Arenimonas` | Arenimonas (genus) | Gammaproteobacteria (class) | Arenimonas (genus) | Arenimonas (genus) |
| `g__Ruminococcoides` | Ruminococcus (genus) | Clostridia (class) | Ruminococcus (genus) | Ruminococcus (genus) |
| `o__Aenigmatarchaeales` | *Candidatus* Aenigmatarchaeota archaeon (species) | Archaea (domain) | Archaea (domain) | *Candidatus* Aenigmatarchaeota (phylum) |
| `g__Thiolapillus` | *Thiolapillus* sp. (species) | Gammaproteobacteria (class) | Sedimenticolaceae (family) | Sedimenticola (genus) |

- **Arenimonas.** Many of its genomes are informal species filed under the family. Without abstention they vote against the genus, and 0.9 falls to the class. With it, 57 of the 58 informative weight is at the genus (25 abstained).
- **Ruminococcoides.** The same effect with 1,536 genomes: 152.8 of 155.2 informative weight is at the genus *Ruminococcus* (66.8 abstained). NCBI files these genomes mostly under *Ruminococcus*, so that is the answer, under another name than GTDB's.
- **Aenigmatarchaeales.** Not a unanimous phylum. Of 28.5 informative weight, 24.5 (86 %) is in *Candidatus* Aenigmatarchaeota, 3 in Nanobdellota and 1 in Microcaldota; another 13.5 are placeholders at the domain, which abstain. So 0.9 correctly refuses the phylum, and 0.8 accepts it. The old rule's species answer is an informal species.
- **Thiolapillus.** NCBI has its own genus *Thiolapillus*, with the type species *T. brandeum*, but of GTDB's 20 species-weights 15 vote for NCBI's *Sedimenticola*, 2 for NCBI's *Thiolapillus*, 1 for *Chromatiaceae*, and 2 are placeholders at the class, which abstain. At 0.9 no genus holds 90 % of the 18 that count, so the answer is the family that holds *Sedimenticola* and *Thiolapillus*, Sedimenticolaceae (17 of 18). At 0.8 *Sedimenticola* holds 15 of 18 (83 %) and wins. The two taxonomies disagree about this genus, and the vote shows it.

## What was not measured

- NCBI → GTDB, and GTDB release → release. They use the same defaults as GTDB → NCBI, unverified.
- Eukaryotes and viruses. GTDB has none; the benchmark is bacteria and archaea only.
- Any pair with SILVA, Greengenes2 or Open Tree. No loader makes links for them yet.
- A comparison with a tool other than the multitax rule. In particular [`ncbi-gtdb_map.py`](https://github.com/nick-youngblut/gtdb_to_taxdump) from gtdb_to_taxdump (a 0.90 homogeneity fraction on a random subsample of up to 100 genomes, no abstention) was not run.
- One NCBI date (2026-11) and one GTDB release (232). The truth is NCBI's taxid for each GTDB genome as GTDB's metadata gives it, a snapshot of the release, so it is not independent of GTDB's own mapping.
- Accuracy on real queries. GlobDB is a distribution check, as said above. The benchmark says how well a genome that is left out is placed among genomes that are in the reference, not how well an unknown organism is classified.

## Reproduce

```sh
uv run --with numpy python benchmarks/translate_weights.py --taxdump new_taxdump.tar.gz \
    --gtdb-dir gtdb232 --cache gtdb232/prepared.pkl --verify 200
```

It needs the GTDB r232 `{ar53,bac120}_{taxonomy,metadata}_r232.tsv.gz` files and NCBI's `new_taxdump.tar.gz`; it takes about 3 minutes and 6 GB. `benchmarks/nearest_walk.py` runs the GlobDB walk on a table of `key<TAB>lineage`. See the [benchmarks README](https://github.com/Abrinca/omnitax/blob/main/benchmarks/README.md) for the method in full.
