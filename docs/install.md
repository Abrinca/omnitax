# Install

| Install | For | Brings |
|---|---|---|
| `omnitax` | Python code and every command but `serve`; reading a file, talking to a server, downloading | `httpx` only |
| `omnitax[server]` | the machine that runs `omnitax serve`, or mounts the routes into its own app | plus `starlette`, `uvicorn`, `anyio` |
| `omnitax[taxdump]` | `omnitax export-taxdump` of a taxonomy whose ids are not numbers (GTDB, SILVA): TaxonKit's ids, three times faster | plus `xxhash` (without it a pure-Python xxHash64 gives the same ids) |

```bash
uv add omnitax                      # in a project
uv tool install 'omnitax[server]'   # the command line, with the server
pip install omnitax                 # or with pip
```

## Requirements

- Python 3.12 or newer.
- SQLite with FTS5 (the `trigram` tokenizer needs SQLite 3.34 or newer) to **build** a file with the
  fuzzy-search index; every current Python distribution has it. `--no-fuzzy` does not need it.
- Disk and memory depend on what you load; see [`build`](commands/build.md#size-and-time) and
  [Load or build a file?](guides/python-api.md#loading-taxonomies).

## Check

```bash
omnitax --version
omnitax build -o taxonomies.sqlite gtdb:232
omnitax lookup --db taxonomies.sqlite g__Escherichia
```
