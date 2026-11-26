# list, lookup, lineage, search, translate

```text
omnitax list                                      [WHERE]
omnitax lookup    ID_OR_NAME...                   [WHERE]
omnitax lineage   ID... [--standard]              [WHERE]
omnitax search    TEXT [--match exact|prefix|substring|fuzzy] [--rank RANK] [--limit N]   [WHERE]
omnitax genome    ACCESSION... [--gca-gcf]        [WHERE]
omnitax translate ID... --to NAME [--weight leaf|genome] [--cap] [--gca-gcf] [--details] [--threshold T | --top P]  [WHERE]
```

Questions about taxonomies in a file made by [`build`](build.md) (no server needed) or on a running
[`omnitax serve`](serve.md). Output is tab-separated with a header line; a query with no answer is
reported on stderr and makes the exit status 1.

- **`list`**: the taxonomies there: `taxonomy` (`kind:version`), `nodes`, `names`, `aliases`,
  `genomes`, `fuzzy`, `built`.
- **`lookup`**: each argument is an id (an old, merged id gives the current node) or an exact name,
  synonyms included. Columns: `id`, `name`, `rank`, `parent`.
- **`lineage`**: the lineage of each id, root first: `query`, `id`, `name`, `rank`. `--standard` gives
  one line per standard rank (domain to species), empty where the lineage has none.
- **`search`**: names that equal `TEXT` and, by `--match`, that start with it (`prefix`, the default),
  contain it (`substring`) or resemble it (`fuzzy`, tolerating typos such as `escherichia colli`);
  `--rank species` keeps one rank.
- **`genome`**: genomes by accession (`GCF_000005845.2`, `RS_GCF_...`, any case): the `accession`
  asked, the accession it `found`, and `id`, `name`, `rank` of the taxon and the `organism` name.
  An accession finds the genome stored under it, else the only stored version of its number (so
  `GCF_000005845` finds `GCF_000005845.2`); with several versions it is *ambiguous* and the candidates are
  reported on stderr (exit 1, as for unknown accessions). `GCA_` and `GCF_` accessions are different genomes
  unless `--gca-gcf` says they are one.
- **`translate`**: the node of another taxonomy of the same file or server that holds the same
  genomes: `--to gtdb:232`, with the consensus rule of the [Python API](../guides/python-api.md#lca-consensus-translation)
  (`--threshold`, default 0.9, or `--top`; not both). `--details` adds `support` (the weight at or below the answer) and `total` (the weight that voted). `--weight leaf` (default) lets every leaf of the source
  vote once, `--weight genome` every genome; `--cap` never answers finer than the source node (see the
  [Python guide](../guides/python-api.md#lca-consensus-translation)); genomes are joined by accession as for `genome` (`--gca-gcf` too). Needs genomes in both taxonomies (see
  [`build`](build.md#genomes-and-translation)).

```bash
omnitax lookup --db taxonomies.sqlite -t ncbi 562 "Homo sapiens"
omnitax lineage --db taxonomies.sqlite -t gtdb:232 --standard g__Escherichia
omnitax search --url https://omnitax.example.org -t ncbi --fuzzy --rank species "bacilus subtilis"
omnitax translate --db taxonomies.sqlite -t gtdb:232 --to ncbi "s__Escherichia coli"
```

## Where WHERE is

| Option | Meaning |
|---|---|
| `--db FILE` | a taxonomy file |
| `--socket PATH` | the Unix socket of a server |
| `--tcp HOST:PORT` | the address of a server |
| `--url URL` | the base URL of a server, `http://` or `https://`, optionally with a path prefix |
| `-t`, `--taxonomy NAME` | `kind` (its newest version) or `kind:version`; not needed when there is only one [`$OMNITAX_TAXONOMY`] |
| `--timeout SECONDS` | read timeout of a request [none]; connecting always times out after 30 s |
| `--retries N` | send a request again, up to `N` times, when the server answers `429` or `503`, after its `Retry-After` (at least 1, 2, 4... s, at most 30 s) [0] |

`--db`, `--url`, `--tcp` and `--socket` are mutually exclusive. Without one, the environment decides,
in this order:

1. `$OMNITAX_DB`, a file
2. `$OMNITAX_URL`
3. `$OMNITAX_SOCKET`
4. the default socket: `$XDG_RUNTIME_DIR/omnitax.sock`, else `/tmp/omnitax-$UID.sock`

An empty variable counts as unset. `--url` also accepts a bare `host:port` (`http://` is assumed) and
a path prefix (`https://api.example.org/omnitax`), which is kept for every request; a URL must not
contain a query or a fragment. TLS certificates are verified normally.
