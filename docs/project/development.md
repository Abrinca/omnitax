# Development

```bash
git clone https://github.com/Abrinca/omnitax
cd omnitax
uv sync
uv run pytest
```

Check Python 3.12 too (the minimum), for example with
`uv run --python 3.12 --isolated --with-editable . --with pytest --with starlette --with uvicorn --with anyio pytest`.
CI runs the suite on 3.12 and 3.14.

## Documentation

```bash
uvx zensical serve                    # live preview
uvx zensical build --clean --strict   # what CI runs: broken links fail the build
```

`docs/project/changelog.md` is a copy of `CHANGELOG.md`; update both.

## Tests

The tests use tiny hand-written files in the real formats (`tests/data/`: a NCBI taxdump, GTDB
taxonomy and metadata, SILVA, Greengenes, Open Tree, a custom table). Nothing is downloaded by default.

| File | Covers |
|---|---|
| `test_core.py` | `Taxonomy` and `Taxon`: lineage, ranks, consensus, translation, copies, export, search. **Every test runs on the SQLite store and the remote store** (`conftest.backend`), which must answer identically |
| `test_stores.py` | the conformance test: one adversarial `Rows` (alias chains and cycles, `parent == id`, names and genomes of unknown nodes, versioned accessions, repeats) into a `SqliteStore` and a `RemoteStore` over it; every primitive must answer alike |
| `test_loaders.py` | every file format |
| `test_sqlite.py` | several taxonomies in one file, replacing, failed writes, other layouts, threads |
| `test_server.py` | the endpoints and the standalone app in process: errors, mounting, the API version; `RemoteStore` batching |
| `test_client.py` | the transport: base URLs, path prefixes, retries, connection errors |
| `test_address_cases.py` | address resolution from a table of cases |
| `test_cli.py` | every command in process; `serve` as a real subprocess on a Unix socket and TCP |
| `test_annotate.py` | the columns added to a table, on every store, and the command (header, delimiter, standard input) |
| `test_download.py` | the resumable download, checksums, and the provenance and dates of NCBI dumps (the current one, the monthly archive, local files), against a local HTTP server |
| `test_real_data.py` | every loader on **real data**: the subsets of `tests/data/real/` (NCBI with merged and deleted ids, homonyms, informal species and the assembly summaries' columns; GTDB 232 and 226; SILVA; Greengenes2; Open Tree; ICTV; the real gtdb-taxdump ids), offline, and the translations of named clades (Arenimonas, Ruminococcoides, Thiolapillus, Aenigmatarchaeales, ...) with and without abstention |
| `test_imports.py` | `import omnitax` loads no third-party package |
| `test_network.py` | opt-in: loads each real default source (`uv run pytest -m network`) |

## Source layout

| Module | Holds |
|---|---|
| `core.py` | `Taxonomy`, `Taxon`: every algorithm, against the store protocol |
| `consensus.py` | the voting: `votes_of`, `decide`, `Placement`, the per-conversion `DEFAULTS` (pure functions over lineages) |
| `store.py` | `Rec`, `Rows`, `Link`, the `Store` protocol, the wire codec |
| `links.py`, `names.py` | the key rules and `match_link`; name normalisation |
| `sqlite.py`, `remote.py` | the two stores (`sqlite.py` also lists and picks taxonomies of a file) |
| `schema.py`, `dbwrite.py` | the DDL and the layout number derived from it; `write_taxonomy` (and name ranking, tree numbering) |
| `loaders.py` | file formats, default versions and URLs, `load` |
| `api.py` | `open`, `connect`, `taxonomies`, address resolution |
| `client.py` | the `httpx` transport |
| `server.py` | the endpoints, `taxonomy_routes(catalog)`, `create_app()` |
| `_serve.py`, `paths.py` | the sockets and the uvicorn process; socket and `HOST:PORT` helpers |
| `_download.py` | the resumable download |
| `cli.py` | the `omnitax` command |
