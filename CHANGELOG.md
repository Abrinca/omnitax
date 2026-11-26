# Changelog

All notable changes to `omnitax` are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### 0.1.0

First release: the NCBI taxonomy code of [sylphd](https://github.com/Abrinca/sylphd) (0.8.0),
extracted into a standalone package. Behaviour, the `/taxonomy/*` wire format and the SQLite
layout (schema version 1) are unchanged.

#### Added

- `omnitax.taxdb`: `build_taxdb` turns NCBI's `new_taxdump.tar.gz` into one SQLite file, `TaxDb`
  reads it (lineages, children and descendants, names, exact lookup, prefix, fuzzy and taxid search).
- `omnitax.Taxonomy` / `omnitax.connect()` with `Taxon` and `Match` objects over three backends:
  a file, a Unix socket and an HTTP(S) server. `connect()` without arguments reads `$OMNITAX_DB`,
  `$OMNITAX_URL`, `$OMNITAX_SOCKET` and `$OMNITAX_TOKEN`, then the default socket
  `$XDG_RUNTIME_DIR/omnitax.sock`.
- `omnitax.client`: the `httpx` transport (retries on 429/503, path prefixes, bearer token).
- `omnitax.server`: `taxonomy_routes()` to mount into a Starlette app, and a standalone app with
  an optional per-client rate limit and privileged tokens.
- The `omnitax` command: `build`, `lookup` and `serve` (a Unix socket, TCP or both).
