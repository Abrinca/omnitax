# Install

omnitax is not on PyPI yet and runs on Linux only (see the [roadmap](https://github.com/Abrinca/omnitax/blob/main/ROADMAP.md)). Install it from GitHub:

```bash
uv add git+https://github.com/Abrinca/omnitax                                # in a project
uv tool install 'omnitax[server] @ git+https://github.com/Abrinca/omnitax'   # the command line, with the server
pip install git+https://github.com/Abrinca/omnitax                           # or with pip
```

| Install | For | Brings |
|---|---|---|
| `omnitax` | Python code and every command but `serve`: reading a file, talking to a server, downloading | `httpx` only |
| `omnitax[server]` | the machine that runs `omnitax serve`, or mounts the routes into its own app | plus `starlette`, `uvicorn`, `anyio` |
| `omnitax[taxdump]` | `omnitax export-taxdump` of a taxonomy whose ids are not numbers (GTDB, SILVA), about three times faster | plus `xxhash` (without it a pure-Python xxHash64 gives the same ids) |

## Requirements

- Python 3.12 or newer.
- SQLite with FTS5 (the `trigram` tokenizer needs SQLite 3.34 or newer) to **build** a file with the fuzzy-search index. Current Python distributions have it. `--no-fuzzy` does not need it.
- Disk and memory depend on what you load; see [`build`](commands/build.md#size-and-time). A loaded taxonomy (`omnitax.load`) lives in a temporary file; for NCBI that is about 1.2 GB, in RAM if `/tmp` is a RAM disk. `OMNITAX_TMPDIR` moves it ([details](guides/python-api.md#loading-taxonomies)).

## Check

```bash
omnitax --version
omnitax build -o taxonomies.sqlite gtdb:232     # downloads the GTDB 232 taxonomy files
omnitax lookup --db taxonomies.sqlite g__Escherichia
```
