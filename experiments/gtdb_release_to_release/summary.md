# GTDB release → release, and aliases (`gtdb_release_to_release`)

Terms such as *weights*, *abstention*, *yield* and *held-out halves* are explained in the [glossary](../README.md#glossary) and again where they first appear below.

- **Question.** `old.translate(node, new)` answers "what is this taxon of release 226 called in release 232?". It has settings (a *threshold*, the *weights* of the votes, `cap`: never answer finer than the taxon asked), and nobody had checked how often its answer is right or which settings are best.
- **Why it matters.** Two cases have nothing to look up: you have a taxon name and no genomes behind it (`g__Foo` in an abundance table made with release 226; its genomes may have stayed together, been renamed, or been split, and GTDB publishes no taxon-to-taxon mapping), or you have a genome GTDB does not contain (your own assembly classified against 226; all you know is its old taxon).
- **What is tested.** The second case is simulated with genomes whose answer is known: take a genome that is in both releases, hide its entry in the new release, ask the method to place it using only its old taxon and the other genomes of that taxon, and compare with where GTDB really put it. Hiding a whole species is a species the new release has never seen. Three pairs: 214.1 → 232, 226 → 232 and 232 → 226. The GTDB phyla are split in two *held-out halves*: a setting is picked on one half and checked on the other. Translating a whole taxon cannot be scored (there is no truth): there the experiment only describes the data, namely how often a taxon's genomes stay together and which names still exist but now hold different genomes. A second part asks how reliable an alias ("the old name now means X") derived from shared genomes would be.
- **Ground truth.** GTDB publishes the classification of every genome in each release, so for a genome in both releases we know where it sat in the old release and where it sits in the new one. For such a genome no translation is needed: you look it up. The experiment uses that known answer to score the method for the two cases where it cannot be looked up.
- **Result.** Hiding a genome, the share of right answers (*strict precision*, `results/gtdb_release_*.md`) is 93.78, 95.17 and 95.28 % with the former default (threshold 0.9, leaf weights, no `cap`), 96.16, 98.30 and 98.19 % when assuming the taxon kept its name, and 98.74, 99.66 and 99.74 % with threshold 0.8 and `cap`, for 214.1 → 232, 226 → 232 and 232 → 226. Of the old names that still exist in 232, 160 (0.17 %) in 214.1 and 51 (0.03 %) in 226 now hold other genomes at the same rank. Aliases derived from at least two shared genomes with threshold 0.7 are right in at least 98.59 % of leave-out checks on each half (`results/gtdb_release_aliases.md`).
- **Decision.** Entered by the owner's decision, not by the rule written in advance: `translate` between two GTDB releases, in either direction, now defaults to threshold 0.8, leaf weights and `cap=True` (`Defaults.cap`; `cap=False` turns it off). On the held-out halves the pick reaches 98.67 to 99.75 % strict precision against 92.68 to 95.75 % for the former default, with a *yield* (mean rank index of the answers, 0 = domain to 6 = species, 0 when wrong) 0.20 to 0.30 higher; half A of 214.1 → 232 preferred genome weights by 0.01 point, so the rule's "same pick on every half" was not met. The alias rule is implemented as the build option `gtdb:232+aliases:226` and has its own threshold, 0.7 (see the end of *Decision* in the method below).
- **Limits.** Three releases of bacteria and archaea. The alias rule is weakest for taxa with exactly two shared genomes (97.71 % for 214.1 → 232, below the 98 % pooled criterion) and gives nothing to names with one. Writing the aliases of GTDB names to `merged.dmp` with `export-taxdump` is not done (GTDB ids are names). The score is right or wrong against GTDB's own placement, so a coarse answer that contains the truth counts as right.

## Method, results and decision

`old.translate(node, new)` between two GTDB releases goes through the genomes that both releases classify; before this experiment it used `consensus.FALLBACK` (threshold 0.9, leaf weights, plain voting, no ladder, no cap) because nothing was measured; *the fallback* below means that plain rule.  This section is the design, written before the results; what was decided afterwards is under "Decision".

### Design

* **Data.** Two releases from `omnitax build -o FILE gtdb:214.1 gtdb:226 gtdb:232` (taxonomy files only: the genome of each species is its link).  The *shared genomes* are the accessions both releases list.  A genome is a key; in the old release it sits at a species (the *unit* of leaf weights), in the new release at a species (its *vote*).  Pairs: **214.1 → 232** (distant), **226 → 232** (adjacent) and **232 → 226** (backward: a new name looked up in an older database).
* **Queries** are the nodes of the *old* release at each of the seven ranks that hold shared genomes.
* **Whole nodes** (nothing hidden): the rank of the answer (its own rank, higher, finer, none), and the *same name* cases, which are why naive name matching is wrong: whether the node's name still exists in the new release; whether the translation is that same node; and when the name exists but is not the answer, whether the answer is another node of the same rank (the name now means other genomes) or a higher one (the genomes went to several new nodes).  `retention` is the share of the node's leaf weight that is below the same-named node of the new release.
* **Leave-one-genome-out**: hide one shared genome's link *in the new release* and ask for its old node (always a species: GTDB's genomes are linked at species), then its genus, family, ... until an answer.  Queries: all shared genomes of old species with three or fewer shared genomes, plus a species-balanced sample of 20 000 of the others (two per species, seed 1).  **Leave-one-species-out**: hide all shared genomes of an old species in the new release and ask for its genus, then upwards; each hidden genome is a truth, a species weighs 1.  These are the genomes and species the new release has no link for.
* **Truth**: the lineage of the hidden genome *in the new release*, which is complete, so an answer is correct (an ancestor-or-self) or wrong; strict and lenient scores as for [NCBI → GTDB](../ncbi_to_gtdb/summary.md) (the lenient one ignores GTDB's `_A` suffixes and is never used to choose).
* **Baseline**: *same name*, the naive rule: walk up from the old node and take the first ancestor-or-self whose name exists in the new release (the full node list), whether or not it holds the genome.  It is scored like an answer.
* **Grid** (40 configurations): weight `leaf` or `genome`; threshold 0.5, 0.7, 0.8, 0.9, 1.0 (the strict LCA); `ranks=GTDB_RANKS` or none; `cap` or not.  *Abstention* acts on votes that end at a proper ancestor of a candidate, and every vote here is a GTDB species, so it never fires (checked against the library); *the ladder* can differ from none only where the answer would be the root, and every node of a GTDB release is on one of the seven ranks.  Both are checked below and dropped from the decision: two configurations that differ only by the ladder count as the same.
* **Held out** from the start: the same two halves A and B of the phyla (of the truth, in the new release).  For 232 → 226 the halves are those of 226's phyla in the truth.
* **Verification**: the arrays are cross-checked against `Taxonomy.translate` of the two releases for whole nodes and, for leave-out queries, against small copies of the releases with the hidden links left out of the new one.

### How a default is decided (fixed before looking)

* **Criterion** per pair (naming, precision first, then yield): leave-one-genome-out, among the 40 configurations with a strict precision of at least 95 % on the picking half, the highest yield (ties: higher threshold, leaf, no ladder, no cap); if none reaches 95 %, the one with the highest strict precision.
* **`DEFAULTS[("gtdb", "gtdb")]` is entered only if, for each of the three pairs,** (1) both halves pick the same configuration (ignoring the ladder), (2) on each held-out half the pick has a strict precision of at least 95 % and a yield at least 0.1 above the fallback's, and (3) the three pairs pick the same configuration.  `DEFAULTS` is keyed by kind only, so one entry would cover every pair of releases in both directions.  Otherwise the fallback stays (the rule was not met, and the default was entered by decision: see "Decision").

### Aliases: how reliable would "the old name now means X" be (also fixed before looking)

Part of the same script: for the old nodes whose *name is not a node of the new release* (a renamed, merged or split node), could the shared genomes give an alias, as NCBI's `merged.dmp` does, and how often would it be right?

* **The rule that is measured.** The alias of an old node X is the answer of `translate(X)` with `cap=True` (never finer than X's rank) at a threshold `t` and leaf weights, if that answer is a node of **X's own rank**: the genomes of X go, with more than `t` of their weight, to one new node of that rank.  Anything else (the answer is higher: the genomes are split; nothing votes) stays unresolved.  Names that exist in the new release never get an alias, however the answer looks: a name that still exists but means other genomes is **not** an alias.
* **Reliability by leave-out.** For every such node with at least two shared genomes, up to ten of them are hidden one at a time; the alias is derived from the rest and is right when the hidden genome's node of that rank in the new release is the alias.  Reported pooled and per rank, by half of the phyla, by the number of shared genomes of the node, and for `t` of 0.5, 0.7, 0.8, 0.9 and 1.0.
* **Criterion.** An alias rule is the smallest evidence (shared genomes of the node: 2, 3 or 5) and the threshold `t` among the five that give, pooled over ranks, a leave-out precision of **at least 98 % on each half of the phyla, in both 226 → 232 and 214.1 → 232**; among those, the one that derives the most aliases.  If no combination reaches 98 %, nothing is implemented.
* **Coverage** (nothing hidden, per rank and pair): the old nodes of the release; those with shared genomes; those whose name exists in the new release and whose translation is that node (unchanged), another node of the same rank (the name now means other genomes: **not** an alias), or a higher one; those whose name is gone and whose translation gives an alias, or stays unresolved; and those with no shared genome.

### Results

The numbers are in `results/gtdb_release_*.md` and `.csv`, `results/gtdb_release_heldout.md`, `results/gtdb_release_aliases.md` and `results/gtdb_release_provenance.json` (the input files with URL, size, date and sha256).  `--verify 100` gave 0 mismatches against the library for each of the three pairs: 3 700 comparisons of whole nodes (100 nodes of the order or finer, both weights, thresholds 0.5, 0.9 and 1.0, with and without ladder and cap, abstention 0.2 against off with 0 differences, the bare call with a weight and a threshold against the pair's defaults, and the bare call `translate(node, new)` against the benchmark's configuration for the default: threshold 0.8, leaf weights, `cap`) and 700 comparisons of leave-out queries (50 genomes and 50 species hidden in small copies of the releases, seven configurations, one of them the default).

The releases and the genomes they share (a genome whose version of the accession changed is shared when the number has one stored version on each side, as the library joins keys):

| pair | genomes of the old release | of the new release | shared | of those under another version of the accession | old species with shared genomes |
|---|---|---|---|---|---|
| 214.1 → 232 | 402,709 | 901,341 | 379,217 | 1,282 | 81,412 |
| 226 → 232 | 732,475 | 901,341 | 726,905 | 1,381 | 142,949 |
| 232 → 226 | 901,341 | 732,475 | 726,905 | 1,381 | 143,169 |

**Leave-one-genome-out** (n = 114,141, 181,228 and 181,504 queries):

| pair | configuration | strict precision % | lenient precision % | species % | yield |
|---|---|---|---|---|---|
| 214.1 → 232 | leaf t=0.9 (the fallback) | 93.78 | 93.93 | 55.6 | 5.08 |
| 214.1 → 232 | leaf t=1.0 | 93.90 | 94.03 | 55.3 | 5.05 |
| 214.1 → 232 | leaf t=0.5 | 91.90 | 92.25 | 56.5 | 5.03 |
| 214.1 → 232 | genome t=0.9 | 93.60 | 93.76 | 55.6 | 5.08 |
| 214.1 → 232 | leaf t=0.8 cap | 98.74 | 98.87 | 50.9 | 5.33 |
| 214.1 → 232 | leaf t=0.9 cap | 98.85 | 98.96 | 50.7 | 5.32 |
| 214.1 → 232 | same name (baseline) | 96.16 | 97.30 | 53.7 | 5.18 |
| 226 → 232 | leaf t=0.9 (the fallback) | 95.17 | 95.21 | 52.6 | 5.16 |
| 226 → 232 | leaf t=1.0 | 95.24 | 95.28 | 52.6 | 5.15 |
| 226 → 232 | leaf t=0.5 | 93.99 | 94.16 | 52.7 | 5.12 |
| 226 → 232 | genome t=0.9 | 95.00 | 95.05 | 52.7 | 5.15 |
| 226 → 232 | leaf t=0.8 cap | 99.66 | 99.71 | 48.2 | 5.38 |
| 226 → 232 | leaf t=0.9 cap | 99.71 | 99.74 | 48.2 | 5.38 |
| 226 → 232 | same name (baseline) | 98.30 | 98.99 | 48.8 | 5.30 |
| 232 → 226 | leaf t=0.9 (the fallback) | 95.28 | 95.31 | 52.6 | 5.16 |
| 232 → 226 | leaf t=1.0 | 95.36 | 95.39 | 52.6 | 5.15 |
| 232 → 226 | leaf t=0.5 | 94.13 | 94.21 | 52.6 | 5.13 |
| 232 → 226 | genome t=0.9 | 95.08 | 95.14 | 52.7 | 5.15 |
| 232 → 226 | leaf t=0.8 cap | 99.74 | 99.75 | 48.3 | 5.38 |
| 232 → 226 | leaf t=0.9 cap | 99.80 | 99.81 | 48.3 | 5.38 |
| 232 → 226 | same name (baseline) | 98.19 | 98.35 | 45.4 | 5.25 |

**Leave-one-species-out** (n = 81,412, 142,949 and 143,169 old species):

| pair | configuration | strict precision % | lenient precision % | species % | yield |
|---|---|---|---|---|---|
| 214.1 → 232 | leaf t=0.9 (the fallback) | 89.89 | 90.02 | 9.2 | 4.30 |
| 214.1 → 232 | leaf t=1.0 | 90.07 | 90.19 | 9.2 | 4.23 |
| 214.1 → 232 | leaf t=0.5 | 86.90 | 87.36 | 9.2 | 4.22 |
| 214.1 → 232 | genome t=0.9 | 89.43 | 89.59 | 9.4 | 4.28 |
| 214.1 → 232 | leaf t=0.8 cap | 99.17 | 99.25 | 0.0 | 4.75 |
| 214.1 → 232 | leaf t=0.9 cap | 99.35 | 99.40 | 0.0 | 4.75 |
| 214.1 → 232 | same name (baseline) | 97.06 | 98.03 | 0.0 | 4.66 |
| 226 → 232 | leaf t=0.9 (the fallback) | 91.83 | 91.89 | 7.5 | 4.46 |
| 226 → 232 | leaf t=1.0 | 91.95 | 92.01 | 7.5 | 4.43 |
| 226 → 232 | leaf t=0.5 | 89.83 | 90.13 | 7.5 | 4.40 |
| 226 → 232 | genome t=0.9 | 91.42 | 91.50 | 7.8 | 4.44 |
| 226 → 232 | leaf t=0.8 cap | 99.56 | 99.62 | 0.0 | 4.84 |
| 226 → 232 | leaf t=0.9 cap | 99.65 | 99.67 | 0.0 | 4.83 |
| 226 → 232 | same name (baseline) | 98.28 | 98.96 | 0.0 | 4.78 |
| 232 → 226 | leaf t=0.9 (the fallback) | 91.97 | 92.02 | 7.4 | 4.45 |
| 232 → 226 | leaf t=1.0 | 92.12 | 92.17 | 7.4 | 4.43 |
| 232 → 226 | leaf t=0.5 | 89.98 | 90.12 | 7.4 | 4.40 |
| 232 → 226 | genome t=0.9 | 91.50 | 91.61 | 7.7 | 4.44 |
| 232 → 226 | leaf t=0.8 cap | 99.61 | 99.63 | 0.0 | 4.83 |
| 232 → 226 | leaf t=0.9 cap | 99.73 | 99.73 | 0.0 | 4.83 |
| 232 → 226 | same name (baseline) | 98.12 | 98.27 | 0.0 | 4.75 |

**What the tables say.**

* **The fallback is right 93.8 to 95.3 % of the time and `cap` takes it to 98.7 to 99.8 %.**  Leaving a genome out, strict precision of `leaf t=0.9` is 93.78 / 95.17 / 95.28 % and with `cap` (threshold 0.8) 98.74 / 99.66 / 99.74 %, and the yield rises too (5.08 to 5.33 for 214.1 → 232): without `cap` an answer finer than the node that was asked (a genus clade answered with one of its species) is often the wrong one when the genome's own species is the one that is hidden.  Between two releases it is natural to keep the rank (a genus into a genus), which is what `cap` does.  Leaving a species out the gain is by construction, as for NCBI → GTDB.
* **The threshold and the weights hardly matter**: 1.0 (the strict LCA) is +0.12 points of strict precision against 0.9, 0.5 is -1.88 (214.1 → 232; the other pairs are alike); genome weights are 0.2 points below leaf weights.
* **The ladder and abstention are no-ops**, as argued above: `leaf t=0.9 ranks` has the same numbers as `leaf t=0.9` in every column of the files, and abstention 0.2 gave 0 differences in the verification.
* **Same name is a good baseline and the vote is better.**  Walking up from the old node to the first name that exists in the new release (without the hidden genome) is right 96.16 / 98.30 / 98.19 % leaving a genome out, against 98.74 / 99.66 / 99.74 % for the vote with `cap` (and a yield of 5.30 against 5.38 for 226 → 232).  The lenient score shows that 0.2 to 1.1 points of its error are GTDB's suffix splits.
* **Whole nodes** (nothing hidden, `leaf t=0.9`, no cap), the old node answered at its own rank, finer or higher:

| pair | rank of the old node | nodes | answered at its own rank % | finer % | higher or none % |
|---|---|---|---|---|---|
| 214.1 → 232 | species | 81412 | 98.6 | 0.0 | 1.4 |
| 214.1 → 232 | genus | 20349 | 43.2 | 54.8 | 2.0 |
| 214.1 → 232 | family | 4755 | 48.8 | 49.2 | 2.0 |
| 214.1 → 232 | order | 1786 | 30.9 | 66.2 | 3.0 |
| 214.1 → 232 | class | 551 | 29.4 | 67.6 | 3.1 |
| 214.1 → 232 | phylum | 201 | 18.9 | 76.1 | 5.0 |
| 226 → 232 | species | 142949 | 99.8 | 0.0 | 0.2 |
| 226 → 232 | genus | 29375 | 48.1 | 50.6 | 1.3 |
| 226 → 232 | family | 5931 | 51.6 | 47.3 | 1.0 |
| 226 → 232 | order | 2164 | 28.6 | 70.4 | 1.1 |
| 226 → 232 | class | 638 | 29.5 | 69.1 | 1.4 |
| 226 → 232 | phylum | 204 | 18.6 | 76.9 | 4.4 |
| 232 → 226 | species | 143169 | 99.9 | 0.0 | 0.1 |
| 232 → 226 | genus | 29371 | 47.8 | 51.2 | 1.0 |
| 232 → 226 | family | 5753 | 51.8 | 46.5 | 1.8 |
| 232 → 226 | order | 2077 | 29.9 | 68.1 | 2.1 |
| 232 → 226 | class | 601 | 31.9 | 66.3 | 1.8 |
| 232 → 226 | phylum | 187 | 20.9 | 74.4 | 4.8 |

  A species is answered as the same rank in 98.6 % (214.1 → 232) and 99.8 % (226 → 232) of the cases; the finer answers of the higher ranks are nodes that hold more than 0.9 of the weight one rank down (or lower).
* **When the name exists and is not the answer** (the case where naive name matching is wrong), leaf weights, `cap=True` so that the answer has the rank of the old node, threshold 0.9:

| pair | rank | old nodes | name exists % | same node is the answer % | name exists, another answer | % of those that exist | of those, another node of the rank | of those, higher | node of that name holds less than half |
|---|---|---|---|---|---|---|---|---|---|
| 214.1 → 232 | species | 81412 | 85.5 | 84.1 | 1090 | 1.6 | 90 | 1000 | 352 |
| 214.1 → 232 | genus | 20349 | 92.7 | 90.5 | 443 | 2.3 | 59 | 384 | 159 |
| 214.1 → 232 | family | 4755 | 90.6 | 88.7 | 94 | 2.2 | 10 | 84 | 39 |
| 214.1 → 232 | order | 1786 | 87.2 | 84.5 | 49 | 3.1 | 1 | 48 | 11 |
| 214.1 → 232 | class | 551 | 83.3 | 80.6 | 15 | 3.3 | 0 | 15 | 2 |
| 214.1 → 232 | phylum | 201 | 65.7 | 62.2 | 7 | 5.3 | 0 | 7 | 2 |
| 226 → 232 | species | 142949 | 94.1 | 93.9 | 237 | 0.2 | 19 | 218 | 64 |
| 226 → 232 | genus | 29375 | 96.8 | 95.5 | 403 | 1.4 | 26 | 377 | 131 |
| 226 → 232 | family | 5931 | 93.9 | 92.9 | 60 | 1.1 | 5 | 55 | 17 |
| 226 → 232 | order | 2164 | 91.3 | 90.2 | 24 | 1.2 | 1 | 23 | 3 |
| 226 → 232 | class | 638 | 89.7 | 88.2 | 9 | 1.6 | 0 | 9 | 0 |
| 226 → 232 | phylum | 204 | 81.9 | 78.4 | 7 | 4.2 | 0 | 7 | 2 |
| 232 → 226 | species | 143169 | 93.9 | 93.9 | 64 | 0.0 | 7 | 57 | 17 |
| 232 → 226 | genus | 29371 | 96.8 | 95.8 | 283 | 1.0 | 6 | 277 | 91 |
| 232 → 226 | family | 5753 | 96.8 | 95.0 | 106 | 1.9 | 3 | 103 | 30 |
| 232 → 226 | order | 2077 | 95.0 | 93.0 | 43 | 2.2 | 0 | 43 | 16 |
| 232 → 226 | class | 601 | 95.2 | 93.3 | 11 | 1.9 | 0 | 11 | 2 |
| 232 → 226 | phylum | 187 | 89.3 | 85.0 | 8 | 4.8 | 0 | 8 | 2 |

  214.1 → 232: of the old names that exist in the new release (with shared genomes), 160 (0.17 %) have a *different node of the same rank* as the answer and 1,538 (1.62 %) a higher one (the genomes are split); 226 → 232: of the old names that exist in the new release (with shared genomes), 51 (0.03 %) have a *different node of the same rank* as the answer and 689 (0.40 %) a higher one (the genomes are split); 232 → 226: of the old names that exist in the new release (with shared genomes), 16 (0.01 %) have a *different node of the same rank* as the answer and 499 (0.29 %) a higher one (the genomes are split).  These are the names that `status` calls `current` and that *no alias covers*: the number to keep in mind about any name that survives a release.

**Held out.**  The criterion was fixed before looking (see above): per pair, on one half of the phyla the configuration with the highest yield among those with a strict precision of at least 95 %, judged on the other half.  The picks and the held-out numbers:

| pair | picked on | picked | pick: strict % | pick: yield | held out: strict % | held out: lenient % | held out: yield | fallback held out: strict % | fallback: yield |
|---|---|---|---|---|---|---|---|---|---|
| 214.1 → 232 | half A | genome t=0.8 cap | 98.68 | 5.28 | 98.67 | 98.81 | 5.36 | 94.60 | 5.15 |
| 214.1 → 232 | half B | leaf t=0.8 cap | 98.78 | 5.36 | 98.69 | 98.83 | 5.28 | 92.68 | 4.98 |
| 226 → 232 | half A | leaf t=0.8 cap | 99.62 | 5.38 | 99.71 | 99.73 | 5.38 | 94.90 | 5.15 |
| 226 → 232 | half B | leaf t=0.8 cap | 99.71 | 5.38 | 99.62 | 99.69 | 5.38 | 95.43 | 5.17 |
| 232 → 226 | half A | leaf t=0.8 cap | 99.73 | 5.37 | 99.75 | 99.77 | 5.39 | 94.79 | 5.15 |
| 232 → 226 | half B | leaf t=0.8 cap | 99.75 | 5.39 | 99.73 | 99.74 | 5.37 | 95.75 | 5.17 |

- 214.1 → 232: picks `genome t=0.8 cap` (A), `leaf t=0.8 cap` (B), `leaf t=0.8 cap` (all); supports a default: **no**
- 226 → 232: picks `leaf t=0.8 cap` (A), `leaf t=0.8 cap` (B), `leaf t=0.8 cap` (all); supports a default: **yes**
- 232 → 226: picks `leaf t=0.8 cap` (A), `leaf t=0.8 cap` (B), `leaf t=0.8 cap` (all); supports a default: **yes**
The three pairs pick the same configuration on the full set: **yes**.  The rule written in advance (the same pick on both halves of every pair, strict precision of at least 95 % and a yield at least 0.1 above the fallback's on each held-out half) is **not met**.  `DEFAULTS[("gtdb", "gtdb")]` is entered nonetheless, by the owner's decision: threshold 0.8, leaf weights, `cap` (the configuration of the full set in all three pairs; a half whose pick differs is listed above, and the fallback means threshold 0.9, leaf weights, no cap).

### GTDB 214.1 → 232 for a few nodes (threshold 0.9, real releases)

From `../gtdb_to_ncbi/results/clades.md` (`clades.py --releases`, run with `python -m experiments.gtdb_to_ncbi.clades`).  The script used threshold 0.9, no abstention, no ladder, with the weights and the `cap` each column names (it passes `cap` explicitly, so the numbers do not change with the default).  These rows were computed before the default of the pair became threshold 0.8 with `cap`, and none of them is that default; the `leaf weights + cap` column differs from it only by the threshold.  Only two nodes differ between the four settings:

| 214.1 node | genome weights | leaf weights | genome weights + cap | leaf weights + cap |
|---|---|---|---|---|
| g__Pseudomonas | *Pseudomonas aeruginosa* (species) | Pseudomonas (genus) | Pseudomonas (genus) | Pseudomonas (genus) |
| g__Escherichia | Enterobacteriaceae (family) | Escherichia (genus) | Enterobacteriaceae (family) | Escherichia (genus) |

*Streptomyces*, *Lactobacillus*, *Bacillus*, *Clostridium* (genus) and *Lachnospiraceae* (family) give themselves under all four.  Why *Escherichia* by genome weights lands on the family was not measured.  The cap only changes *Pseudomonas*, whose genome-weighted answer was a species.

### Decision

**Entered, by the owner's decision.**  `DEFAULTS[("gtdb", "gtdb")] = Defaults(0.8, False, None, False, cap=True)`: threshold 0.8, leaf weights, `cap`, no abstention and no ladder, for every pair of GTDB releases in both directions (the key is the kind only).  `Defaults` has a `cap` field (default `False`), and `translate(cap=None)` takes it from the conversion, as `ranks` and `exclude` are taken; `cap=False` (or `--no-cap` on the command line) turns it off.  GTDB → NCBI and NCBI → GTDB keep `cap` off.

**The rule written in advance was not met.**  All three pairs pick threshold 0.8 with leaf weights and `cap` on the full set, and every half of every pair does too, except half A of 214.1 → 232, which picks genome weights: the two differ by 0.01 point of strict precision there (98.68 against 98.69 %), and the rule asked for the *same configuration* on both halves.  So the entry is a decision, not the output of the rule.  The held-out gain is large for every pair and half: strict precision 98.67 to 99.75 % against the fallback's 92.68 to 95.75 %, and a yield that is 0.20 to 0.30 higher.

**The alias rule has its own threshold.**  The default of `translate` (0.8) was picked to place a hidden genome: strict precision first, then yield.  An alias is a different claim: that a whole old name now means one node of its own rank.  Its criterion was fixed separately (above, "Aliases: how reliable ... also fixed before looking"): the smallest evidence and the threshold that keep leave-out precision at 98 % on each half in both 226 → 232 and 214.1 → 232, and among those the one that gives the most aliases, which is at least two shared genomes and threshold 0.7.  The alias rule is unchanged by the default; `+aliases:V` uses 0.7 whatever `translate` defaults to.

**`cap` as a default for GTDB → NCBI** is not changed.  The release data show the same direction (strict precision up, no loss of yield), and no more: the question there is about answers finer than the node asked in a different target taxonomy, with abstention, and the NCBI numbers (+0.4 to +0.8 points at the default) are the evidence for it.


### Aliases: results

Coverage (nothing hidden, threshold 0.9, leaf weights, `cap=True`: what each old node is in the new release):

214.1 → 232

| rank | nodes of the old release | no shared genome | name exists, same node is the answer | name exists, another node of the rank is the answer (changed meaning) | name exists, answer higher or none | name gone: alias possible | name gone: unresolved |
|---|---|---|---|---|---|---|---|
| species | 85205 | 3793 | 68502 | 90 | 1000 | 11643 | 177 |
| genus | 20739 | 390 | 18420 | 59 | 384 | 1452 | 34 |
| family | 4814 | 59 | 4216 | 10 | 84 | 433 | 12 |
| order | 1802 | 16 | 1509 | 1 | 48 | 224 | 4 |
| class | 553 | 2 | 444 | 0 | 15 | 90 | 2 |
| phylum | 202 | 1 | 125 | 0 | 7 | 66 | 3 |
| domain | 2 | 0 | 2 | 0 | 0 | 0 | 0 |
| all ranks | 113317 | 4261 | 93218 | 160 | 1538 | 13908 | 232 |

226 → 232

| rank | nodes of the old release | no shared genome | name exists, same node is the answer | name exists, another node of the rank is the answer (changed meaning) | name exists, answer higher or none | name gone: alias possible | name gone: unresolved |
|---|---|---|---|---|---|---|---|
| species | 143614 | 665 | 134259 | 19 | 218 | 8425 | 28 |
| genus | 29405 | 30 | 28042 | 26 | 377 | 918 | 12 |
| family | 5932 | 1 | 5511 | 5 | 55 | 356 | 4 |
| order | 2164 | 0 | 1951 | 1 | 23 | 189 | 0 |
| class | 638 | 0 | 563 | 0 | 9 | 66 | 0 |
| phylum | 204 | 0 | 160 | 0 | 7 | 35 | 2 |
| domain | 2 | 0 | 2 | 0 | 0 | 0 | 0 |
| all ranks | 181959 | 696 | 170488 | 51 | 689 | 9989 | 46 |

232 → 226

| rank | nodes of the old release | no shared genome | name exists, same node is the answer | name exists, another node of the rank is the answer (changed meaning) | name exists, answer higher or none | name gone: alias possible | name gone: unresolved |
|---|---|---|---|---|---|---|---|
| species | 199923 | 56754 | 134421 | 7 | 57 | 8615 | 69 |
| genus | 37503 | 8132 | 28144 | 6 | 277 | 936 | 8 |
| family | 6747 | 994 | 5463 | 3 | 103 | 183 | 1 |
| order | 2351 | 274 | 1931 | 0 | 43 | 103 | 0 |
| class | 645 | 44 | 561 | 0 | 11 | 29 | 0 |
| phylum | 197 | 10 | 159 | 0 | 8 | 19 | 1 |
| domain | 2 | 0 | 2 | 0 | 0 | 0 | 0 |
| all ranks | 247368 | 66208 | 170681 | 16 | 499 | 9885 | 79 |

* (How these counts relate to the alias counts below: for 226 → 232 the names that are gone and have shared genomes are 9,989 + 46 = 10,035 in this table (threshold 0.9, no minimum of genomes, all ranks).  The alias rule (threshold 0.7, at least two shared genomes) finds 4,112 + 5,895 + 28 = 10,035 for the same names: 4,112 get an alias, 5,895 have fewer than two shared genomes and get none, 28 are split.  Both add up to the same 10,035 (for 214.1: 13,908 + 232 = 14,140 = 5,636 + 8,340 + 164); the thresholds move some of the 46 split names, and the minimum of genomes turns most of the "alias possible" ones into the 5,895.)
* The nodes whose name still exists and whose translation is that same node are the great majority (93,218 of 113,317 nodes of 214.1 in 232, 170,488 of 181,959 of 226).  The nodes with *a name that is gone* split into those whose genomes go to one node of the rank (**alias possible**: 13,908 of 214.1, 9,989 of 226) and the few whose genomes are split (**unresolved**: 232 and 46).
* 214.1 → 232: of the old names that exist in the new release (with shared genomes), 160 (0.17 %) have a *different node of the same rank* as the answer and 1,538 (1.62 %) a higher one (the genomes are split).  A name that exists is **never given an alias** by the rule; these cases stay visible as the numbers above.

The reliability of the alias rule by leave-out (pooled over ranks), by the smallest evidence and the threshold:

| at least shared genomes | threshold | 214.1 → 232, half A | 214.1 → 232, half B | 226 → 232, half A | 226 → 232, half B | aliases derived (hidden-genome queries) |
|---|---|---|---|---|---|---|
| 2 | 0.5 | 97.89 | 98.69 | 99.52 | 99.71 | 46971 |
| 2 | 0.7 | 98.59 | 99.14 | 99.62 | 99.77 | 46516 |
| 2 | 0.9 | 99.07 | 99.38 | 99.70 | 99.88 | 45863 |
| 2 | 1.0 | 99.21 | 99.42 | 99.74 | 99.88 | 45423 |
| 3 | 0.5 | 98.02 | 98.79 | 99.61 | 99.73 | 39695 |
| 3 | 0.7 | 98.86 | 99.33 | 99.73 | 99.79 | 39240 |
| 3 | 0.9 | 99.44 | 99.64 | 99.83 | 99.92 | 38587 |
| 3 | 1.0 | 99.62 | 99.68 | 99.88 | 99.92 | 38147 |

Both halves of both pairs reach 98 % for two genomes at threshold 0.7 and above (the criterion's pick is **at least two shared genomes, threshold 0.7**: the most aliases among the combinations that reach 98 % everywhere).  The weakest slice is the nodes with exactly two shared genomes (97.7 % for 214.1 → 232, one genome hidden and the other deciding; the per-evidence table of each pair is in `results/gtdb_release_aliases.md`); the precision is higher with more genomes and for 226 → 232 (99.2 % at two genomes).  A name with one shared genome gets no alias, because the leave-out cannot measure it.  Of the names of 226 that have shared genomes, 171,228 exist in 232 (no alias), 4,112 get an alias, 5,895 are gone and have fewer than two shared genomes, and 28 are gone and split; for 214.1: 94,916, 5,636, 8,340 and 164.

**Across releases.**  The aliases that `gtdb:232+aliases:226+aliases:214.1` stores, derived directly from each release (the loader's function on the releases of the file): 4,112 from 226 and 5,636 from 214.1; 2,063 names are aliased from both, with the same target in 2,055 (99.61 %), and the chain 214.1 → 226 → 232 gives the direct alias's target for 215 of the 215 names that have both.  So a name that two releases share gets one answer, the nearest release's, and nothing is accumulated through the middle one.

## Reproduce

Run from the repository root. The three releases are built into one file from the taxonomy files of GTDB (URL, size, date and sha256 of every file are in `results/gtdb_release_provenance.json`):

```sh
export OMNITAX_TMPDIR=$PWD/scratch/bench/tmp
omnitax build -o scratch/bench/releases.sqlite gtdb:214.1 gtdb:226 gtdb:232 --cache-dir scratch/cache
uv run --with numpy python -m experiments.gtdb_release_to_release.release_to_release scratch/bench/releases.sqlite --verify 100
# the aliases as a user gets them:
omnitax build -o scratch/bench/aliased.sqlite "gtdb:232+aliases:226+aliases:214.1" --cache-dir scratch/cache
```
