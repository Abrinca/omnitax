# lookup

```text
omnitax lookup QUERY... [--db FILE | --socket PATH | --tcp HOST:PORT | --url URL]
               [--search [--fuzzy] [--rank RANK] [--limit N]] [--lineage]
               [--token-file PATH] [--timeout SECONDS] [--retries N]
```

Looks up NCBI taxa in a file made by [`build`](build.md) (`--db FILE`, no server needed) or on a
running [`omnitax serve`](serve.md). Each `QUERY` is a taxid (digits) or an exact name. It prints a
header and one tab-separated line per taxon: `taxid`, `name`, `rank`, `parent`, `genetic_code`,
`mito_genetic_code`. A query with no match is reported on stderr and the exit status is 1.

```bash
omnitax lookup --db taxdump.sqlite 562 "Homo sapiens"
omnitax lookup --url https://omnitax.example.org --lineage 9606
omnitax lookup --db taxdump.sqlite --search --fuzzy --rank species "bacilus subtilis"
```

| Option | Meaning |
|---|---|
| `--search` | treat each `QUERY` as the start of a name, or, if it is digits only, of a taxid |
| `--fuzzy` | with `--search`: tolerate typos (`escherichia colli`) |
| `--rank RANK` | with `--search`: only taxa of this rank (`species`, `genus`, ...) |
| `--limit N` | with `--search`: hits per query [10] |
| `--lineage` | print each taxon's lineage, root first |
| `--db FILE` | read a taxonomy file instead of asking a server |
| `--token-file PATH` | file holding a bearer token for a server that knows it [`$OMNITAX_TOKEN`, the token itself] |
| `--timeout SECONDS` | read timeout of a request [none]; connecting always times out after 30 s |
| `--retries N` | send a request again, up to `N` times, when the server answers `429` or `503`, after its `Retry-After` (at least 1, 2, 4... s, at most 30 s) [0] |

## Where it looks

`--db`, `--url`, `--tcp` and `--socket` are mutually exclusive. An explicit option wins over the
environment, and URLs win over sockets:

1. `--db`
2. `--url`, then `--tcp`
3. `--socket`
4. `$OMNITAX_DB`, a file
5. `$OMNITAX_URL`
6. `$OMNITAX_SOCKET`
7. the default socket: `$XDG_RUNTIME_DIR/omnitax.sock`, else `/tmp/omnitax-$UID.sock`

`--url` also accepts a bare `host:port` (`http://` is assumed) and an optional path prefix
(`https://api.example.org/omnitax`), which is kept for every request. A URL must not contain a
query or a fragment. TLS certificates are verified normally. A token is never sent over plain
`http://` to a host other than `localhost`.
