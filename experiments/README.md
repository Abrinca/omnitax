# Experiments

- [`consensus_rule`](consensus_rule/summary.md): which rule turns many NCBI names into one, omnitax's majority threshold or multitax's `top=`? The threshold rule, default 0.9.
- [`gtdb_to_ncbi`](gtdb_to_ncbi/summary.md): GTDB → NCBI: which weights, threshold and abstention give the best answer? Abstention with guard 0.2 at threshold 0.9 is the default (the guard is a judgement); `cap` stays off.
- [`ncbi_to_gtdb`](ncbi_to_gtdb/summary.md): NCBI → GTDB: how often is the answer right, and do the GTDB → NCBI settings suit? Nothing beat the plain rule; no default entered.
- [`gtdb_release_to_release`](gtdb_release_to_release/summary.md): GTDB release → release: how often is `translate` right, and can the old name be aliased? Threshold 0.8 with `cap` entered as the default; the `+aliases` build option.
- [`ncbi_reused_ids`](ncbi_reused_ids/summary.md): NCBI `diff`: what changes between releases, and what are reused ids? `diff` reports them on lines of their own.
