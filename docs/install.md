# Install

| Install | For | Brings |
|---|---|---|
| `omnitax` | Python code and the `build` and `lookup` commands, reading a file or talking to a server | `httpx` only |
| `omnitax[server]` | the machine that runs `omnitax serve`, or mounts the routes into its own app | plus `starlette`, `uvicorn`, `anyio` |

```bash
uv add omnitax                      # in a project
uv tool install 'omnitax[server]'   # the command line, with the server
pip install omnitax                 # or with pip
```

## Requirements

- Python 3.12 or newer.
- SQLite with FTS5 (the `trigram` tokenizer needs SQLite 3.34 or newer) to **build** a file with the
  fuzzy-search index; every current Python distribution has it. `omnitax build --no-fuzzy` does not
  need it.
- About 1 GB of disk for the taxonomy file, and about 160 MB to download it.

## Check

```bash
omnitax --version
omnitax build -o taxdump.sqlite
omnitax lookup --db taxdump.sqlite 562
```
