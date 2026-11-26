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

The tests build a small synthetic taxdump (`tests/conftest.py`): nine taxa, a merged and a deleted
taxid, divisions and genetic codes. Nothing is downloaded.

| File | Covers |
|---|---|
| `test_taxdb.py` | the build, `TaxDb` queries, and the `Taxonomy` and `Taxon` objects over a file |
| `test_server.py` | the `/taxonomy/*` endpoints and the standalone app in process: errors, rate limit, tokens, mounting, and the remote backend giving the file's answers |
| `test_client.py` | the transport: base URLs, address precedence, path prefixes, retries, tokens |
| `test_address_cases.py` | `omnitax lookup` address resolution from a table of cases |
| `test_cli.py` | `build` and `lookup` in process; `serve` as a real subprocess on a Unix socket and TCP |
| `test_imports.py` | `import omnitax` loads no third-party package; the client side needs no server packages |

## Source layout

| Module | Holds |
|---|---|
| `taxdb.py` | the SQLite builder and the `TaxDb` reader (standard library only) |
| `taxonomy.py` | `Taxonomy`, `Taxon`, `Match`, the backend protocol, the file and remote backends |
| `client.py` | the `httpx` transport |
| `server.py` | `taxonomy_routes()`, `create_app()`, the middleware and `serve()` |
| `limits.py` | the rate limiter, client identity and token helpers (standard library only) |
| `paths.py` | the default socket path, socket path and `HOST:PORT` parsing |
| `_download.py` | the resumable taxdump download |
| `cli.py` | the `omnitax` command |
