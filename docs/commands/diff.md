# diff

```text
omnitax diff NEW [--new-db FILE] [--summary]   [WHERE]      (-t is the older version)
```

Compares two versions of one taxonomy and writes one line per change: new, deleted, merged and reused ids, renamed nodes, rank and parent changes. Both versions can be in the same file
(`omnitax build -o taxonomies.sqlite ncbi:2025-06-01 ncbi:2026-11-01`), or on the same server; `--new-db` names the file of NEW when it is another one. `-t` and the rest of [WHERE](query.md#where-where-is) say where the older version is:

```bash
omnitax diff --db taxonomies.sqlite -t ncbi:2025-06-01 ncbi:2026-11-01 > changes.tsv
omnitax diff --db taxonomies.sqlite -t gtdb:226 gtdb:232 --summary
omnitax diff --db old.sqlite -t ncbi:2025-06-01 --new-db new.sqlite ncbi:2026-11-01
```

The output is tab-separated with a header line, streamed: `change`, `id`, `old_name`, `new_name`, `old_rank`, `new_rank`, `old_parent`, `new_parent`, `into`. A column is empty where there is nothing to say (a new node has no old name). `--summary` writes only `change` and `count`, one line for each kind of change. Two versions of different kinds (`ncbi` and `gtdb:232`) are an error, and so is a server too old to list aliases (0.1.0): both before anything is written. The exit status is 0 when the comparison ran, whether or not it found changes, and 1 on an error (as for the other commands, 2 for wrong options). Something to `grep` and `cut`:

```bash
omnitax diff --db taxonomies.sqlite -t ncbi:2025-06-01 ncbi:2026-11-01 | grep -P '^reused_merged\t' | cut -f2,3,4
cut -f1 changes.tsv | sort | uniq -c
```

## The changes

The lines are **not sorted**: they come as they are found, the `renamed` and `rank` lines at once and the others in batches of 5,000 ids, so one run gives them in the same order and another file may not. `sort` gives an order: `tail -n +2 changes.tsv | sort -t$'\t' -k2,2n` (by id; the ids of GTDB are names: `-k2,2`). A node can have several lines (renamed and moved, say). Names, ranks and parents are compared as the files have them; NCBI's `superkingdom` is read as `domain` in every version, so that old and new dumps compare. `attrs` are not compared.

| `change` | what it is |
|---|---|
| `new` | an id that is a node in NEW and neither a node nor an alias in OLD |
| `deleted` | a node of OLD that is no node in NEW and that NEW does not merge into another. A taxonomy that lists no deleted ids (GTDB) shows every node that is gone this way |
| `merged` | a node of OLD that is no node in NEW but an alias of one: `into` is the id it leads to in NEW (through chains of merges), and `new_name`, `new_rank`, `new_parent` are that node's |
| `renamed` | a node of both with another scientific name |
| `rank` | a node of both with another rank |
| `parent` | a node of both with another **direct** parent |
| `reused_merged` | a reused id that OLD lists as merged (see below); `into` is the id it was merged into in OLD, and the `old_` columns are that node's, in OLD |
| `reused_deleted` | a reused id that OLD lists as deleted; the `old_` columns are empty |

**Parents.** Only the direct parent is compared. When a family moves, its own line says so; its descendants' lineages changed too, but they have no lines of their own (there would be thousands, and they are all the same change). A node whose parent was merged in NEW into its new parent has not moved and has no line.

**Reused ids.** An id is *reused* when OLD does not have it as a node but lists it as an alias (merged into another node, or deleted) and NEW has it as a node. This is what the [taxid-changelog](https://github.com/shenwei356/taxid-changelog) calls `REUSE_MER` and `REUSE_DEL`. The rule is mechanical: it compares the two files and guesses nothing. What it does not say is that the id names another organism, or that anyone ever saw it as a taxon:

* `reused_merged`: the id was a taxon that was merged into another one. The `old_` columns show what it led to in OLD, so you can compare. Mostly these are taxa that were synonymised and are accepted again.
* `reused_deleted`: the id is in OLD's `delnodes.dmp` and is a node in NEW. NCBI's readme calls the file "nodes that existed but were deleted", and does not say whether they were ever public. In the data below, **most of these ids were never a node in any dump** (see the next section): they sat in `delnodes.dmp` and were then published, which is not a hazard for a table made from a dump. A small part (about 1 in 100) were live nodes in an earlier dump, then deleted, and are back: that part matters if you stored the id. The command does not tell the two apart; it cannot, from two versions. To find them, take OLD to be the version your ids come from: an id that was live there and is a node in NEW with another name is a `renamed` line.

Look for the ids you hold in the output, not at the totals.

An id that was reused *between* the two versions and is a node in both, with another name, is a `renamed` one: two versions cannot tell the difference. Take versions that are close together to see more, and the taxid-changelog for the whole history.

## What it costs, and what the reused ids are

Between NCBI 2025-06-01 and 2026-11-01 (about 2.7 and 3.0 million nodes, built into one file from the archive's own dumps) `omnitax diff --summary` took 12.7 s and a peak of 104 MB of memory. The two streams of nodes, which come in the order of their ids, are merged like two sorted files, so no node is kept; only the ids that are in one version and not the other, and the nodes whose parent changed, are collected, 5,000 at a time, to ask the other version what they are. The output is the same from a file, from two files (`--new-db`) and through a server; through a server it is slower, as every batch is a request.

For nearly all of the 123,787 `reused_deleted` ids of that pair no earlier dump shows the id as a node: NCBI listed it as deleted and it later became a node. About 1 in 100 were live nodes in an earlier dump (most under the name they have now), and these matter if you stored the id; the 95 `reused_merged` ids are taxa that were synonymised and are accepted again. The counts of every kind of change, the series of dumps, what the search cannot show and examples are in the [experiment `ncbi_reused_ids`](https://github.com/Abrinca/omnitax/blob/main/experiments/ncbi_reused_ids/summary.md).

For GTDB 226 against 232 the subsets of the test data have changes of three kinds: new ids, deleted ids and parent changes (a family that was dissolved: its genera moved to another one); see `tests/test_status_diff.py`.

## From Python

```python
import omnitax

old = omnitax.open("taxonomies.sqlite", "ncbi:2025-06-01")
new = omnitax.open("taxonomies.sqlite", "ncbi:2026-11-01")
for change in old.diff(new):
    if change.change == "reused_merged":
        print(change.id, change.old.name, "->", change.new.name)
```

See [the Python guide](../guides/python-api.md#what-changed-between-two-versions-diff). The status of single ids is [`omnitax annotate --add status`](annotate.md) and `Taxonomy.status`.
