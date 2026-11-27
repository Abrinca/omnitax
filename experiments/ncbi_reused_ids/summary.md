# `omnitax diff` on NCBI, and what its reused ids are (`ncbi_reused_ids`)

- **Question.** What does `omnitax diff` find between two NCBI releases, how fast, and what are the ids it reports as *reused* (an id that was deleted in the old release and is a live node again in the new)?
- **Why it matters.** If you stored NCBI taxids in a table and update the database, an id that is still a node is not necessarily the same organism: a reused id can mean something different from what it meant when you stored it.
- **What is tested.** `diff_ncbi.py` builds NCBI 2025-06-01 and 2026-11-01 into one file and runs `omnitax diff --summary`. `reused_ids.py` looks at every reused id in the archive's dumps back to 2018 and in the taxid-changelog: was it a live node earlier, and under which name?
- **Ground truth.** None to score: nothing here is a prediction. The numbers are counts from NCBI's own archived dumps and changelog. A lookup in the archive would answer for one id; `diff` has to work on the two releases alone, in one pass.
- **Result.** `results/diff_ncbi.json`: 123,787 reused deleted ids, 95 reused merged ids and 239,690 new nodes; the diff took 12.7 s and a peak of 104 MB. `results/reused_ids.md`: of the 123,787, 985 were live nodes in at least one half-yearly dump from 2018-12-01 to 2025-01-01 and 122,802 in none.
- **Decision.** `diff` reports reused ids on lines of their own (`reused_deleted`, `reused_merged`) instead of counting them as new nodes.
- **Limits.** NCBI only, two release dates. The results say whether an id was live before and under which name, not whether the organism now behind it is related to the old one.

## Method, results and decision

Both read NCBI's monthly archive (`new_taxdump_YYYY-MM-01.zip`); `reused_ids.py` downloads it (about 1.9 GB for the series) and the [taxid-changelog](https://github.com/shenwei356/taxid-changelog) into the cache directory, `diff_ncbi.py` then builds the two dumps into one file and runs `omnitax diff --summary` on it.

Results: `results/reused_ids.md` and `.json`, `results/diff_ncbi.json`, with the URL, size and sha256 of every file read. The docs of [`diff`](../../docs/commands/diff.md) quote them.

### What `omnitax diff` found, and what it costs

NCBI 2025-06-01 (2,668,746 nodes, 761,857 merged and deleted ids) against NCBI 2026-11-01 (3,024,931 nodes, 877,522), both built into one file, from the archive's own dumps: `omnitax diff --summary` took 12.7 s and a peak of 104 MB of memory, and found

| `change` | lines |
|---|---|
| `new` | 239,690 |
| `deleted` | 328 |
| `merged` | 7,059 |
| `renamed` | 13,794 |
| `rank` | 7,798 |
| `parent` | 19,896 |
| `reused_merged` | 95 |
| `reused_deleted` | 123,787 |

These are in `results/diff_ncbi.json`, made by `diff_ncbi.py`, with the URL, size and sha256 of the dumps. The two streams of nodes, which come in the order of their ids, are merged like two sorted files, so no node is kept; only the ids that are in one version and not the other, and the nodes whose parent changed, are collected, 5,000 at a time, to ask the other version what they are. The output is the same from a file, from two files (`--new-db`) and through a server; through a server it is slower, as every batch is a request.

### What the reused ids are

`results/reused_ids.md` (made by `reused_ids.py` from the archive's dumps and the taxid-changelog) looks at the 123,787 `reused_deleted` ids of that pair:

* A half-yearly series of dumps from 2018-12-01 to 2025-01-01 has 985 of them as live nodes at some time; 122,802 are not a node in any of those dumps. The taxid-changelog, which has every version (monthly since 2014-08), has 1,244 of them live before 2025-06-01 and 122,543 never.
* Of those never live, 48,622 were already deleted in the changelog's first version (2013-02-21): they may have been live before that. 73,921 were first listed as deleted later, without having been a node in any version before.
* Of the 985 that were live in the half-yearly dumps, 927 had in every dump the name they have now and 27 another one; the rest differ between dumps.
* The result is no proof that the others were never public: an id that was live for less than a month is not in a monthly version, and NCBI's readme says only that `delnodes.dmp` has "nodes that existed but were deleted".

So `reused_deleted` is, for about 99 of 100 ids, an id that was listed as deleted and then became a node without any dump showing it as a taxon before. The `reused_merged` ones are different: the id was a taxon. The 95 are listed, with the name of the node each led to and the name it has now, in `reused_ids.md`. Examples: 1001065 is merged into 130139 (*Mammillaria*) in `merged.dmp` of 2025-06-01 and a genus, *Cochemiea*, in 2026-11-01; 113627 was merged into 124036 (*Berkeleyomyces basicola*) and is now *Thielavia basicola*; 1304240 was merged into 856731 (*Salinisphaera orenii*) and is now its subspecies *S. orenii* subsp. *halophila*; 139099 was merged into 409239 (*Aegerita*) and is now *Bulbillomyces*.

## Reproduce

Run from the repository root. The scripts download NCBI's monthly archive (`new_taxdump_YYYY-MM-01.zip`, about 1.9 GB for the series) and the taxid-changelog once; the URL, size and sha256 of every file read are in `results/reused_ids.json` and `results/diff_ncbi.json`.

```bash
uv run python -m experiments.ncbi_reused_ids.reused_ids --cache-dir scratch/cache-archive
uv run python -m experiments.ncbi_reused_ids.diff_ncbi --cache-dir scratch/cache-archive --work-dir scratch/diff-work
```
