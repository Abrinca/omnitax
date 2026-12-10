# Translation between taxonomies

`translate` takes a node of one taxonomy and answers with a node of another one. GTDB and NCBI do not map one to one (different species, different ranks, different names), so the answer is a vote, not a lookup.

Five conversions have been measured: **GTDB 232 → NCBI 2026-11**, **NCBI → GTDB 232** and **a GTDB release into another** (214.1 → 232, 226 → 232 and 232 → 226) for bacteria and archaea, plus **SILVA 138.2 SSU ↔ NCBI** and **SILVA 138.2 SSU → GTDB 232** (both keep the plain rule). The method is general, and only pairs whose measurements met the [convention](https://github.com/Abrinca/omnitax/blob/main/experiments/README.md) have defaults of their own. Other pairs are [planned](https://github.com/Abrinca/omnitax/blob/main/ROADMAP.md) and nothing is claimed for them. Each measurement is one experiment in [`experiments/`](https://github.com/Abrinca/omnitax/tree/main/experiments), with its question, method, tables, decision and the commands to repeat it in one `summary.md`; this page only says what the defaults are and where each comes from.

```python
import omnitax

# omnitax build -o taxonomies.sqlite gtdb:232 ncbi+gtdb:232
gtdb = omnitax.open("taxonomies.sqlite", "gtdb:232")
ncbi = omnitax.open("taxonomies.sqlite", "ncbi")

p = gtdb.translate("g__Arenimonas", ncbi, details=True)
p.taxon, p.support, p.total, p.abstained     # Arenimonas (genus), 57.0, 58.0, 25.0 (rounded; experiments/gtdb_to_ncbi/results/clades.md)
```

For GTDB → NCBI the bare call is the measured configuration: the ladder of ranks and the exclusion of NCBI's uninformative nodes that the experiment used are defaults (see [Defaults](#defaults)). Nothing has to be passed.

## The method

1. **Shared keys.** Both taxonomies must hold the same keys. For NCBI and GTDB `omnitax build` builds genome accessions: NCBI's assembly summaries give the taxid of each genome, GTDB's files name the genomes of each species. Sequence accessions (SILVA ↔ NCBI) and ids of another taxonomy (Open Tree ↔ NCBI) work the same way through Python link helpers attached with `with_links`; see [links](python-api.md#links-genomes-sequences-other-taxonomies-ids).
2. **One vote per source leaf.** Take the node in the source taxonomy. Every leaf below it (a GTDB species) votes once, and its vote is split among its genomes. A species with tens of thousands of genomes therefore does not outvote the rest of its genus. Each genome's vote goes to the node it has in the target taxonomy. `weight="genome"` lets every genome vote 1 instead.
3. **Votes move up.** NCBI files many genomes under placeholders such as "Xanthomonadaceae bacterium" or "Escherichia sp. 4" (`specified_species` is false). These say nothing below their family or genus, so their vote is moved to their nearest formal ancestor. With `ranks=` (the default for GTDB → NCBI) *every* vote, informal or not, goes to its nearest ancestor of one of those ranks: the "unclassified X" nodes between are no taxa, and a strain votes for its species. A vote with no node of those ranks above it says nothing at all and is not counted anywhere but in `Placement.unplaced`. (Only with abstention; plain voting leaves the votes where they are and lifts the answer.)
4. **Votes above a candidate abstain.** To judge a candidate node, the votes that ended at its *proper ancestors* are left out of its total. They do not count for it and they do not count against it. Votes in other branches still count against. Without this, ten placeholder genomes at the family would stop the genus from ever reaching the threshold.
5. **The guard.** What is left after abstention must be at least `min_informative` of *all* the weight (0.3 for GTDB → NCBI). Otherwise one informative genome among 99 placeholders could name the genus alone.
6. **The threshold.** The answer is the deepest node that strictly more than `threshold` (0.9) of the remaining weight has as ancestor-or-self. Ties go to the deeper node, then the heavier, then the smaller id.

Three more options:

- **`top=P`** replaces steps 3 to 6. It is [multitax](https://github.com/pirovc/multitax)'s rule: keep the most common nodes until they cover `P` of the weight and take their lowest common ancestor. It has no abstention.
- **`cap=True`** never answers finer than the source node (compared on `GTDB_RANKS`, or a ladder you give). multitax's own translation is `weight="genome", cap=True, top=...`.
- **`weight="genome"`** lets every genome vote 1 instead of one vote per leaf.

### Defaults

What you do not give is taken from a table by (source kind, target kind):

| conversion | `threshold` | `min_informative` | `ranks` | `exclude` | `cap` |
|---|---|---|---|---|---|
| GTDB → NCBI (measured) | 0.9 | 0.3 | `GTDB_RANKS` | `ncbi.uninformative` | **on** |
| NCBI → GTDB (measured: nothing beat the plain rule) | 0.9 | off: plain voting | none | nothing | off |
| GTDB release → GTDB release, either way (measured) | 0.8 | off: plain voting | none | nothing | **on** |
| every other conversion | 0.9 | off: plain voting | none | nothing | off |
| `consensus` | 0.9 | off: plain voting | none | nothing | (no `cap`) |

The weight is `"leaf"` everywhere. A default is off with `min_informative=False`, `ranks=()`, `exclude=()` and `cap=False` (`--min-informative off`, `--ranks none`, `--exclude none` and `--no-cap` on the command line); leaving the argument out takes the conversion's default. `top=` replaces the threshold and has no abstention, so `top=` with a `min_informative` other than `False` is a `ValueError` (the ladder and the exclusion still apply).

```python
gtdb.defaults_for(ncbi)       # Defaults(threshold=0.9, min_informative=0.3, ranks=GTDB_RANKS, exclude_uninformative=True, cap=True)
ncbi.defaults_for(gtdb)       # Defaults(threshold=0.9, min_informative=False, ranks=None, exclude_uninformative=False, cap=False)
gtdb232.defaults_for(gtdb226) # Defaults(threshold=0.8, min_informative=False, ranks=None, exclude_uninformative=False, cap=True)
```

0.9 is for *naming* (a wrong answer is worse than a coarse one). For *placing* a novel genome as deep as is defensible, 0.8 is better for GTDB → NCBI (it gives up 1.4 points of genus precision for 9 points of genus recall; see the experiment). The ladder is part of the GTDB → NCBI configuration because without it the informal species hang under unranked "unclassified X" nodes and abstention has little to act on: the bare `translate` of `g__Arenimonas` with `ranks=(), exclude=()` answers *Gammaproteobacteria*, with the defaults *Arenimonas*.

### The command line

`omnitax translate` has the same options and the same defaults as Python. `--ranks gtdb` (or `RANK,...`, or `none`), `--exclude uninformative` (or ids, or `none`), `--min-informative SHARE|off` and `--cap`/`--no-cap` override them:

```console
$ omnitax translate --db taxonomies.sqlite -t gtdb:232 --to ncbi g__Arenimonas
$ omnitax translate --db taxonomies.sqlite -t gtdb:232 --to ncbi --ranks none --exclude none --min-informative off g__Arenimonas
```

## Where the defaults come from

Each default is the result of one experiment: hidden genomes or species whose answer is known are placed by the method and compared with that answer (each summary says what its truth is and why the method is needed anyway: for a genome in both taxonomies the answer can be looked up, and the method is for the cases where it cannot). The numbers are in the summaries, not here.

### GTDB → NCBI

[`experiments/gtdb_to_ncbi`](https://github.com/Abrinca/omnitax/blob/main/experiments/gtdb_to_ncbi/summary.md) measured weights, thresholds, abstention and `cap` on 901,341 genomes; [`experiments/consensus_rule`](https://github.com/Abrinca/omnitax/blob/main/experiments/consensus_rule/summary.md) compared the majority rule with multitax's `top=`. One headline: leaving a species out at threshold 0.9, the genus is right in 95.0 % of answers and found for 32.7 % of the species without abstention, 97.2 and 55.8 % with the default (`experiments/gtdb_to_ncbi/results/translate_weights.md`). The guard 0.3 and `cap` are the owner's decision (it was 0.2 and no `cap`): with a kingdom in the ladder the held-out halves and the full set all pick 0.3, but with the seven ranks the halves still disagree (0.3 on one, 0.2 on the other), so the guard is a judgement. Against guard 0.2 without `cap`, strict precision rose from 80.01 to 82.24 % leaving a species out and from 78.74 to 80.30 % leaving a genome out, and the yield fell from 2.85 to 2.81 and from 3.05 to 3.02. The previous behaviour is `min_informative=0.2, cap=False` (`--min-informative 0.2 --no-cap`). Main weakness: abstention lowers strict precision leaving a species out (87.06 → 82.24 % against plain voting at the same threshold), and with `cap` a taxon is never answered by a finer one, so a species that NCBI has no genomes for is never answered at the species rank.

### NCBI → GTDB

[`experiments/ncbi_to_gtdb`](https://github.com/Abrinca/omnitax/blob/main/experiments/ncbi_to_gtdb/summary.md) measured the other direction. Hiding a genome at threshold 0.9, strict precision is 93.72 % (`experiments/ncbi_to_gtdb/results/ncbi_to_gtdb.md`); no configuration was clearly better on held-out halves, so the plain rule stays. Main weakness: only 25.7 % of the answers are at the species rank (56.8 % when the query is a formal NCBI species), because one NCBI species is often spread over several GTDB species; the rest are genus or family answers.

### GTDB release → release

[`experiments/gtdb_release_to_release`](https://github.com/Abrinca/omnitax/blob/main/experiments/gtdb_release_to_release/summary.md) measured three pairs. Hiding a genome, strict precision was 93.78, 95.17 and 95.28 % at threshold 0.9 and rises to 98.74, 99.66 and 99.74 % with threshold 0.8 and `cap` (`experiments/gtdb_release_to_release/results/gtdb_release_*.md`, pairs 214.1 → 232, 226 → 232 and 232 → 226). That is the default. It was entered by decision: the rule written in advance asked for the same pick on every half of the phyla, and one half of one pair picked genome weights by 0.01 point.

### Aliases: the old name now means X

`gtdb:232+aliases:226` derives, from the genomes two releases share, an alias for each name of 226 that 232 no longer has, so that `status`, `lookup` and `diff` can say what an old name means now (the rule and what it never does are on the [`build`](../commands/build.md) page). The alias rule has its own threshold (0.7, at least two shared genomes), set by its own criterion in [`experiments/gtdb_release_to_release`](https://github.com/Abrinca/omnitax/blob/main/experiments/gtdb_release_to_release/summary.md); it is not the default of `translate`. Its leave-out precision is 98.59 % or better on each half of 214.1 → 232 and 226 → 232, and weakest for nodes with exactly two shared genomes (97.71 % for 214.1 → 232). `export-taxdump` does not write these aliases to `merged.dmp` (GTDB's ids are names, not numbers); that is open.

## Where the method comes from

The default rule is a majority-threshold lowest common ancestor written for omnitax: the deepest taxon that more than a share `t` of the weight belongs to (`t=1.0` is the strict LCA). Two other tools have a rule of the same family:

- **gtdb_to_taxdump** (`bin/ncbi-gtdb_map.py`) takes the genomes of a taxon (at most `--max-tips`, 100, drawn at random), finds the most common node at each rank from the finest up, and takes the first rank where at least a share `--fraction` of them agree (default 0.90: `ref/gtdb_to_taxdump/bin/ncbi-gtdb_map.py`, lines 46 to 50 and 102; the test is `lca_frac_pass`). It is the same idea with a different default, "at least" instead of "more than", a random sample and one vote per genome. It has **not been compared** with omnitax.

### multitax's rule

**multitax** has `translate(node, top_perc=)`: it keeps the most common translations until their counts reach `top_perc` and returns them. The rule `top=P` of omnitax follows it and then takes the lowest common ancestor of the kept nodes. It is in the benchmark: with the same scoring `threshold=0.95` is as precise as `top=0.9` and resolves deeper ([`consensus_rule`](https://github.com/Abrinca/omnitax/blob/main/experiments/consensus_rule/summary.md)), which measures the rule inside omnitax, with omnitax's scoring and tie order, not multitax's code.

### What omnitax adds

omnitax adds weighting by leaf (every source species is one vote, however many genomes it has), abstention for GTDB → NCBI (votes from placeholder names do not count against lower ranks) and `cap` (never answer finer than the taxon asked), which is on by default for GTDB → NCBI and between GTDB releases.

## What was not measured

- GTDB releases other than 214.1, 226 and 232, and aliases for names of releases not built with `+aliases`. The alias rule was measured on 214.1 → 232 and 226 → 232 only.
- Eukaryotes and viruses. GTDB has none; the experiments are bacteria and archaea only.
- GTDB → SILVA, SILVA LSU, any pair with Greengenes2, and `translate` on Open Tree ↔ NCBI. SILVA 138.2 SSU ↔ NCBI (`silva_seq_links`, `ena_seq_links`; [`experiments/silva_to_ncbi`](https://github.com/Abrinca/omnitax/blob/main/experiments/silva_to_ncbi/summary.md)) and SILVA 138.2 SSU → GTDB 232 (`gtdb_silva_links`; [`experiments/gtdb_silva`](https://github.com/Abrinca/omnitax/blob/main/experiments/gtdb_silva/summary.md)) were measured and met no `DEFAULTS` entry rule, so they stay on the plain rule. Open Tree's links to NCBI taxids are attached with `ott_ncbi_links` (`ott:VERSION/ncbi`): `ott.link(taxid, "ncbi")` looks up a taxid directly, whereas `translate` between Open Tree and NCBI votes over the subtree on the plain rule and has not been measured. No loader makes links for Greengenes2 yet.
- A comparison with gtdb_to_taxdump's `ncbi-gtdb_map.py` (above).
- One NCBI date (2026-11) and GTDB releases 214.1, 226 and 232. The truth is the other taxonomy's own placement of each genome, a snapshot, so it is not independent of how that taxonomy was made.
- Accuracy on real queries. GlobDB and the real clades only show what the answers are. The experiments say how well a genome that is left out is placed among genomes that are in the reference, not how well an unknown organism is classified. And the choice of the defaults is in-sample, with held-out halves of the phyla as the only protection; where they did not support a choice (the guard of GTDB → NCBI, the release default by one tie) the summaries say so.
