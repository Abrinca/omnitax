# Experiments

Each experiment has one `summary.md`: the question, the method, the results, the decision and the commands. The terms are explained in the [glossary](#glossary) below.

- [`consensus_rule`](consensus_rule/summary.md): which rule turns many NCBI names into one, omnitax's majority threshold or multitax's `top=`? The threshold rule, default 0.9.
- [`gtdb_to_ncbi`](gtdb_to_ncbi/summary.md): GTDB → NCBI: which weights, threshold and abstention give the best answer? Abstention with guard 0.3 and `cap` at threshold 0.9 is the default, by the owner's decision (the guard is still a judgement: the held-out halves disagree with the seven ranks).
- [`ncbi_to_gtdb`](ncbi_to_gtdb/summary.md): NCBI → GTDB: how often is the answer right, and do the GTDB → NCBI settings suit? Nothing beat the plain rule, so NCBI → GTDB keeps it (threshold 0.9, leaf weights, no abstention).
- [`gtdb_release_to_release`](gtdb_release_to_release/summary.md): GTDB release → release: how often is `translate` right, and can the old name be aliased? Threshold 0.8 with `cap` entered as the default; the `+aliases` build option.
- [`silva_to_ncbi`](silva_to_ncbi/summary.md): SILVA 138.2 SSU → NCBI: which threshold gives the deepest correct answers on held-out sequences? The highest yield is at 0.5, but its precision among answers (70.7%) is below the convention's 95%, so nothing is entered and the plain rule applies. The reverse, NCBI → SILVA, is flat (0.4 to 0.9 within 0.04 yield), so nothing is entered for it.
- [`gtdb_silva`](gtdb_silva/summary.md): SILVA 138.2 SSU → GTDB 232 through GTDB's SSU hits: which threshold and identity cut-off give the deepest correct answers on held-out genomes? Threshold 0.8 is the best on both random splits and in-sample, with a margin over 0.9 of 0.10 (split a) and 0.099 (split b) with no cut-off; on the pre-registered phylum split no threshold beats 0.9 by 0.1, so there is no entry.
- [`ncbi_reused_ids`](ncbi_reused_ids/summary.md): NCBI `diff`: what changes between releases, and what are reused ids? `diff` labels reused ids separately (`reused_deleted`, `reused_merged`) instead of counting them as `new`.

## Convention for a DEFAULTS entry

An entry in `DEFAULTS` needs an experiment that meets all of these. They are written before the held-out results are scored.

1. **Held-out data is split by clade, not at random.** Genome pairs hold out whole phyla; sequence pairs hold out whole genera of the source. A random split lets close relatives vote for each other. A random salt split is a stability check only, and never counts as a held-out pass.
2. **The yield beats the fallback by at least 0.1** on each held-out split and on the full set (yield is on a 0 to 7 scale; 0.1 is a judgement, chosen once and used everywhere).
3. **Precision among answers is at least 95%** on each held-out split (correct answers over answered ones, not hits over all).
4. **The same configuration is picked on every held-out split and the in-sample run.** A configuration is the threshold, and any identity cut-off or weighting the entry sets. The in-sample run scores every item on both sides: it is reported, not a pass.

A pair with no clade split cannot get an entry, whatever its numbers: its only held-out evidence would be a random split, which rule 1 excludes.
5. **The rule, the split and the grid are written in the experiment summary before the held-out results are scored.**
6. **An entry that fails a rule is allowed only by owner decision.** The summary's Decision names the rule, by how much it failed, and who decided; the `DEFAULTS` comment points to the summary; the exception is listed here.

## When a pair is a lookup, not a vote

A pair needs no `DEFAULTS` entry and no experiment when translation is a lookup. That holds when every link of the pair is an exact identifier (a taxid or an accession, as the source gives it) and each key matches at most one node on each side. Such a pair answers from its links; there is no vote and no threshold to measure.

- A key that matches two nodes is ambiguous: it gets no link, and the load logs one warning. The pair is still a lookup, with the ambiguity reported.
- "Exact" means the identifiers are equal, not that names or sequences are similar. A link that rests on a guess is a vote.
- A pair that does not meet these conditions is a vote, and the six rules above apply to it.
- Open Tree to NCBI is the one pair so far. `ott_ncbi_links` follows a retired (merged) NCBI taxid to its current node before the link is made, so every Open Tree link names a current NCBI node.

## Glossary

- **Hide a genome / hide a species** (leave-one-genome-out / leave-one-species-out): a genome, or all genomes of one species, is taken out of the reference and the method must place it from what is left. The answer is known, so it can be scored.
- **Leaf weights / genome weights**: with leaf weights every species of the source taxon is one vote in total, split among its genomes, so a heavily sequenced species does not outvote the rest; with genome weights every genome is one vote. `translate` uses leaf weights unless told otherwise.
- **Threshold**: the answer is the deepest taxon that more than this share of the votes are at or below. 1.0 is the strict lowest common ancestor.
- **Abstention and guard**: votes that stop at a higher rank than a candidate (a placeholder such as "Xanthomonadaceae bacterium" says only its family) do not count for or against it. The *guard* is the least share of the whole weight that must not abstain; a candidate is not accepted if less than this share of the whole weight is left.
- **Ladder**: the list of ranks that votes and answers are lifted to (GTDB's seven ranks, or those plus a kingdom, or none).
- **Cap**: never answer finer than the taxon that was asked.
- **Strict and lenient precision**: *strict* counts an answer as right only if it is an ancestor-or-self of the truth. *Lenient* is looser: in `consensus_rule` and `gtdb_to_ncbi` an answer finer than a placeholder truth counts as not wrong; in `ncbi_to_gtdb` and `gtdb_release_to_release` it ignores GTDB's letter suffixes (`_A`).
- **Yield**: the mean rank index of the answers, 0 = domain to 6 = species, counted as 0 when an answer is wrong or missing: precision and depth in one number.
- **Held-out halves**: the GTDB phyla split in two halves. A setting is picked on one half and checked on the other, so the check is not on the data that chose it.
- **Plain rule / fallback**: threshold 0.9, leaf weights, no abstention, no ladder, no `cap`: what `translate` does for a pair of taxonomies with no entry of its own.
