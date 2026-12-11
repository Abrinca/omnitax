# annotate

```text
omnitax annotate [FILE] [--column NAME|N] [--by id|name|link] [--kind KIND] [--add COLUMNS] [--sep CHAR] [--prefix TEXT] [--no-header]
                 [--ambiguous empty|first] [--within ID,...]... [--gca-gcf] [--source LABEL]... [-o FILE]   [WHERE]
```

Reads a delimited table (a file, or standard input), takes the taxa that one column names, appends columns about them
and writes the table (standard output, or `-o`). Nothing is interactive, so it works in a pipe:

```bash
omnitax annotate counts.tsv --column taxid --add name,genus,species -o counts.annotated.tsv
omnitax annotate counts.tsv --column taxid --add id,status -o counts.status.tsv     # which taxids are merged, deleted or unknown
cut -f1 reads.tsv | omnitax annotate --by name --no-header --add id,rank
omnitax annotate mags.csv --column genome --by link --source ncbi-assemblies --add lineage_string
omnitax annotate counts.tsv --column taxid --add lineage_string --fill     # p__unclassified Bacteria phylum, not an empty p__
```

| Option | Meaning |
|---|---|
| `FILE` | the table [standard input; `-` too] |
| `--column NAME\|N` | the column with the taxa: its header name, or its number from 1 [1] |
| `--kind KIND` | for `--by link`: what the keys are: `genome`, `seq` (sequence accessions), or the kind of a taxonomy (`ncbi`) [genome] |
| `--by id\|name\|link` | what it holds [id]: **id** (an old, merged id gives the current node; `--add status` says which ids were merged, deleted or unknown), **name** (an exact name, as [`lookup`](query.md) and `search --match exact` find it: any class, case and the like do not matter), **link** (a key of `--kind`, genome accessions by default, with `--gca-gcf` and `--source` as for [`link`](query.md)) |
| `--add COLUMNS` | the columns to append, comma separated [id,name,rank]: `id`, `name`, `rank`, `lineage` (ids, `\|`), `lineage_string` (GTDB's `d__...;s__...`; with `--fill` an empty rank above the taxon is `unclassified NAME RANK`), `status` (`--by id` only: `current`, `merged`, `deleted` or `not found`), or the name of a rank of the taxonomy (`genus`, `species`, ...: the name of the node's ancestor of that rank, empty if there is none) |
| `--fill` | for `lineage_string`: an empty rank before the last named one becomes `unclassified NAME RANK` (NAME: the nearest named rank above it, or the first node below the root for a gap at the top: `p__unclassified Bacteria phylum`); ranks after the last named one stay empty (a genus has no species). This is the text of TaxonKit's `reformat -F -T -P` (v0.20.0) for the seven standard ranks, but that an empty rank keeps its prefix (`g__`) and that the realm Riboviria and the kingdom Orthornavirae, which have no named standard rank, get nothing where TaxonKit writes `d__unclassified Viruses domain` |
| `--sep CHAR` | the delimiter, also of the output [a tab if the first line has one, else a comma]; `\t` spells a tab |
| `--prefix TEXT` | put TEXT before every added column name. Without it the names are as given, except one the table already has (an input column `id` and `--add id`), which becomes `omnitax_id` so that headers stay unique |
| `--no-header` | the first line is data (no header is written either) |
| `--ambiguous empty\|first` | a name of several nodes (homonyms such as *Morus*), or an accession of several versions or sources that disagree: leave the cells empty, or take the best [empty] |
| `--within ID,...` | for `--by name`: look only at these nodes and their descendants (comma separated, repeatable), resolving homonyms across clades |
| `-o`, `--output FILE` | write there |

Values that are empty, or that name no taxon, give empty cells; at the end a line on standard error says how many rows there were and how many resolved, were empty, were not found or were ambiguous
(`annotate: 4 rows, 2 resolved, 1 ids not found, 1 ambiguous (left empty)`; a warning when something was left empty). With `--by id` it counts the ids that were merged (they are among the resolved: `3 resolved (1 merged)`) and the ids the taxonomy lists as deleted (`1 deleted`, left empty) apart from those it does not know. Against a server of 0.1.0, which cannot list deleted ids, a deleted id is counted with the unknown ones, as that version did; only `--add status` needs a newer server and stops with an error that says so. The table is read and answered **a thousand rows at a time**: the batch is one `status` (at most two requests), one exact-name lookup or one link lookup
and one `ancestors` call for the lineages, so against a [server](serve.md) it costs a few requests per thousand rows, not
one per row. The table is not kept in memory. Other columns, rows with fewer cells than the column, and quoting (the `csv` module's) are left as they are.

A column the table does not have (`--column 5` of a table with three), an unknown `--add` column and a file that is not UTF-8 text are errors (exit status 1) before anything is written.

There is also a [Python function](../guides/python-api.md#annotating-a-table).
