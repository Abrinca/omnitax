# list, lookup, lineage, search, translate

```text
omnitax list                                      [WHERE]
omnitax lookup    ID_OR_NAME...                   [WHERE]
omnitax lineage   ID... [--standard]              [WHERE]
omnitax search    TEXT [--match exact|prefix|substring|fuzzy] [--rank RANK] [--class CLASS]... [--within ID] [--limit N]   [WHERE]
omnitax genome    ACCESSION... [--gca-gcf] [--source LABEL]...   [WHERE]
omnitax link      KEY... [--kind KIND] [--gca-gcf] [--source LABEL]...   [WHERE]
omnitax translate ID... --to NAME [--weight leaf|genome] [--cap] [--gca-gcf] [--source LABEL]... [--to-source LABEL]... [--via KIND]... [--details] [--threshold T | --top P] [--min-informative F|off]  [WHERE]
```

Questions about taxonomies in a file made by [`build`](build.md) (no server needed) or on a running
[`omnitax serve`](serve.md). Output is tab-separated with a header line; a query with no answer is
reported on stderr and makes the exit status 1.

- **`list`**: the taxonomies there: `taxonomy` (`kind:version`), `nodes`, `names`, `aliases`,
  `links`, `link_sources` (`label=links`, comma separated, in the order they were built), `fuzzy`, `built`,
  `omnitax` (the version that built it) and `files` (how many source files are recorded). `--json` prints the full
  entries as JSON: for each file its URL or path, size, sha256 and whether it matched the publisher's checksum
  (see [provenance](build.md#provenance)).
- **`lookup`**: each argument is an id (an old, merged id gives the current node) or an exact name,
  synonyms included. Columns: `id`, `name`, `rank`, `parent`.
- **`lineage`**: the lineage of each id, root first: `query`, `id`, `name`, `rank`. `--standard` gives
  one line per standard rank (domain to species), empty where the lineage has none.
- **`search`**: autocomplete: names that equal `TEXT` and, by `--match`, that start with it or have a word that does (`prefix`,
  the default: `sapiens` finds *Homo sapiens*, `e. coli` *Escherichia coli*), contain it (`substring`) or resemble it
  (`fuzzy`, tolerating typos such as `escherichia colli`), best first (the [ranking](../guides/python-api.md#taxa)).
  The output has the `matched` name and its `class` besides the taxon; `--rank species` keeps one rank and `--class name`
  (repeatable) only names of that class; `--within ID` only the node and its descendants (`name` is the scientific name; the available ones are in the error of an unknown one).
  Without `--class`, authorities (`Name Author, 1870`) only match exactly. A trailing space ends the last word.
- **`genome`**: genomes by accession (`GCF_000005845.2`, `RS_GCF_...`, any case): the `key`
  asked, the accession it `found`, the `source`, and `id`, `name`, `rank` of the taxon and the `link_name` (the organism).
  An accession finds the genome stored under it, else the only stored version of its number (so
  `GCF_000005845` finds `GCF_000005845.2`); with several versions it is *ambiguous* and the candidates are
  reported on stderr (exit 1, as for unknown accessions). `GCA_` and `GCF_` accessions are different genomes
  unless `--gca-gcf` says they are one. A taxonomy whose genome links come from several sources
  (`ncbi+assemblies+gtdb:232`) finds the genome when they agree and is ambiguous when they disagree;
  `--source LABEL` uses only that source (repeat it for a list in order of precedence, the first that has the genome wins) and the
  output names the `source` of the link. `omnitax list` shows the sources and their link counts.
- **`link`**: the same for keys of another `--kind` ([links](../guides/python-api.md#links-genomes-sequences-other-taxonomies-ids)): `seq` (sequence accessions, with or without a region
  `ACC.start.stop`), or the kind of a taxonomy (`--kind ncbi 562`: the taxonomy's own ids, merged ones reaching their current node, source `identity`). `genome` is `link --kind genome`.
- **`translate`**: the node of another taxonomy of the same file or server that holds the same
  genomes: `--to gtdb:232`, with the consensus rule of the [Python API](../guides/python-api.md#lca-consensus-translation)
  (`--threshold`, default 0.9, or `--top`; not both; `--min-informative F` (default 0.2; `off` for plain voting; `--top` has none) lets votes above a node abstain there and lifts informal species; `--threshold 0.8` is the value for placing novel genomes, 0.9 for naming; the defaults (0.9 and 0.2) are those of the conversion, measured for GTDB 232 → NCBI 2026-11 only ([benchmarks](https://github.com/Abrinca/omnitax/tree/main/benchmarks)); translation needs genome accessions in both taxonomies, so SILVA, Greengenes and OTT are out; see [abstention](../guides/python-api.md#abstention-placeholders-that-say-nothing-below-their-rank)). `--details` adds `support` (the weight at or below the answer) and `total` (the weight that voted). `--weight leaf` (default) lets every leaf of the source
  vote once, `--weight genome` every genome; `--cap` never answers finer than the source node (see the
  [Python guide](../guides/python-api.md#lca-consensus-translation)); the taxonomies are joined through the keys they share (genome accessions as for `genome`, `--gca-gcf` too; sequence accessions; the ids of one taxonomy that the other has links to); `--via KIND` (repeatable) uses only those kinds; `--source` and `--to-source` choose the link sources of the taxonomy translated from and into: a genome that several sources link votes once, with the node of the first source). Needs genomes in both taxonomies (see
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
| `--path-prefix PATH` | the path the server's routes are mounted under, e.g. `/taxonomy`, after the path of `--url` (see [serve](serve.md#mounting-into-your-own-app)) |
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
