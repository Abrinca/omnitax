# Notes for coding agents

omnitax is a Python library (plus CLI and a small server) for biological
taxonomies: NCBI, GTDB, SILVA, Greengenes2, Open Tree, custom tables and
taxdumps, kept in SQLite files, served over a Unix socket or HTTP, with
benchmarked translation between NCBI and GTDB. It was written with LLM coding
agents and reviewed by a human; treat existing behaviour as tested only where
a test says so.

Keep AGENTS.md up to date.

## Read first, in this order

1. `README.md`
2. `GOALS.md`
3. `ROADMAP.md`
4. `docs/project/design.md`
5. `docs/guides/translation.md` and `experiments/README.md` (one `summary.md` per experiment)
6. `CHANGELOG.md`

Reference docs as needed: `docs/reference/database.md` (SQLite schema),
`docs/reference/http-api.md` (wire format), `docs/guides/python-api.md`.

## Code map (`src/omnitax/`)

| module | role |
|---|---|
| `core.py` | `Taxon`, `Taxonomy`: every algorithm, written once against a store |
| `consensus.py` | voting, abstention, `Placement`, per-conversion `DEFAULTS` |
| `store.py` | the `Store` protocol (batched primitives), `Rec`, `Rows`, `Link` |
| `sqlite.py` | `SqliteStore` (reads; an internal `_View` of one taxonomy of one file and a pool of idle read-only connections), `LayoutError`, `FileChanged`, search strategies |
| `dbwrite.py`, `schema.py` | writing files (one transaction, `FILE.PID.RANDOM.part` then rename; a file at rest is rollback-journal mode, never WAL), DDL, layout fingerprint (CRC of the DDL without comments and white space) |
| `remote.py`, `client.py`, `server.py`, `_serve.py` | the HTTP client/server pair, socket handling |
| `loaders.py` | downloads and parsers for every source, `load()`, `parse_spec()` |
| `links.py`, `names.py` | link-key matching rules, name normalisation |
| `overlay.py` | overlays as small SQLite files with JSON export/import (`export_json`, `import_json`, `write_overlay`, `update_overlay`), validation and materialised `apply()` |
| `overlay_store.py` | live `OverlayStore` mounted over `SqliteStore` (Delta-Interval Algebra for `subtree`/`links_under`/`within`, query-split FTS5/trigram search, dual-inode hot-reload) |
| `taxdump.py` | taxdump export (TaxonKit id recipe) |
| `diff.py` | `diff(old, new)`: changes between two versions (merge of two sorted node streams; reused ids) |
| `annotate.py`, `cli.py`, `api.py`, `paths.py`, `_download.py` | CLI, `open`/`connect`, helpers |

`experiments/` (not in the package) holds the measurements behind the defaults:
`experiments/<slug>/summary.md` (plain-language summary, method, results,
decision, commands), the scripts and `results/`; `experiments/README.md` is the
index. Run them from the repository root as modules
(`uv run --with numpy python -m experiments.<slug>.<script> ...`); code used by
more than one experiment is in `experiments/common.py`.  Every experiment has one
summary: there is no second copy of its tables in the docs.

There is no in-memory store: a taxonomy without a path lives in a temporary
SQLite file (`$OMNITAX_TMPDIR`; NCBI ≈ 1.2 GB, mind that `/tmp` may be RAM).

## Working rules

- Lean, elegant code; fewer concepts beat more options. Ask before adding
  dependencies (base install: `httpx` only, imported lazily —
  `tests/test_imports.py` enforces it; extras `server`, `taxdump`).
- Linux only for now. Python ≥ 3.12 (`.python-version` pins 3.14 locally).
- Store-touching tests run over SQLite and remote (`backend` fixture in
  `tests/conftest.py`). Real-data subsets live in `tests/data/real/`
  (regenerate with `scripts/make_test_data.py`); network tests are opt-in
  (`-m network`).
- Docs: plain human language, no marketing words (list in `GOALS.md`); never
  claim unmeasured or unsupported things; numbers only from committed results.
- Translation defaults are measured, not argued: changes to voting need a
  experiment run (`uv run --with numpy python -m experiments.gtdb_to_ncbi.translate_weights --verify 200 ...`,
  0 mismatches expected; commands in each `experiments/<slug>/summary.md`).
- Keep `CHANGELOG.md` and `docs/project/changelog.md` identical (new entries go under `## [Unreleased]`).
- Compatibility: the file layout number is a fingerprint of the schema and
  changes by itself; `store.API_VERSION` (wire format) must be bumped by hand
  when the HTTP API changes incompatibly (0.1.0 is released: from now on a
  released version's wire format counts). Releases: see `docs/project/development.md`.
- Commit only when the owner asks. Do not touch `.github/` unless asked.
- Temporary files and big downloads go to `scratch/` (git-ignored).

## Checks before reporting done

```bash
uv run pytest -q                       # ~10 s
uvx ruff check src tests
uvx zensical build --clean --strict    # docs, link check
```

Preview docs: `uvx zensical serve --open`.
