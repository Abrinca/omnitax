# HTTP API

`omnitax serve` speaks HTTP, on a Unix socket by default or on TCP with `--tcp`. All responses are
JSON (the `rows` endpoints stream NDJSON), and errors are objects `{"error": "..."}` with a 4xx or
5xx status. The endpoints are the batched primitives of the store protocol (see the
[design](../project/design.md#store-protocol-and-rows)): a client needs one request per batch, never
one per node. [`omnitax.connect`](../guides/python-api.md#connecting) wraps them.

```bash
curl --unix-socket "$XDG_RUNTIME_DIR/omnitax.sock" http://localhost/taxonomies
curl --unix-socket "$XDG_RUNTIME_DIR/omnitax.sock" http://localhost/ncbi/nodes -d '{"ids": ["562"]}'
```

`{taxonomy}` in a path is `kind:version` (`gtdb:232`; a colon is fine in a URL path) or a bare
`kind`, which is its newest version. A taxonomy the file does not have is a `404`.

| Endpoint | Purpose |
|---|---|
| `GET /` | service name, version and the endpoints |
| `GET /health` | liveness: status, version, uptime |
| `GET /taxonomies` | the taxonomies served, and the server's batch limit |
| `POST /{taxonomy}/nodes` | nodes by id |
| `POST /{taxonomy}/ancestors` | lineages |
| `POST /{taxonomy}/children` | children |
| `POST /{taxonomy}/names` | names and synonyms |
| `POST /{taxonomy}/search` | exact, prefix and fuzzy name search |
| `POST /{taxonomy}/genomes` | the node of genomes, by accession key |
| `POST /{taxonomy}/genomes_under` | the genomes at and below a node |
| `POST /{taxonomy}/organisms` | organism names of genomes |
| `GET /{taxonomy}/meta` | the taxonomy's metadata tables |
| `GET /{taxonomy}/rank/{rank}` | the nodes of a rank, as NDJSON |
| `GET /{taxonomy}/rows/{part}` | a whole taxonomy as NDJSON |

Bodies are JSON objects of at most 1 MiB. Ids are strings (an integer is accepted and read as its
string); lists hold at most `max_batch` (1000) entries.

## Taxonomies

`GET /taxonomies` answers `{"max_batch": 1000, "taxonomies": [entry, ...]}`; an entry has `id`,
`label` (`kind:version`), `kind`, `version`, `sources`, `built`, `fuzzy`, `nodes`, `names`,
`aliases`, `genomes`.

## Records

A node travels as `[id, parent, rank, name, attrs]`: `parent` is `null` for a root, `attrs` an
object (taxonomy specific: for NCBI `division`, `genetic_code`, `specified_species`, ...) or `null`.
Unknown ids are left out of every answer; an id that was merged or renamed answers with the current
node, under the id you asked for.

| Endpoint | Request | Answer |
|---|---|---|
| `nodes` | `{"ids": [...]}` | `{"nodes": {id: record}}` |
| `ancestors` | `{"ids": [...], "attrs": true}` | `{"lineages": {id: [id, ...root first]}, "nodes": {id: record}}`: every node once, since lineages share most of theirs. `"attrs": false` leaves the records' `attrs` out (`null`); clients send it when they only need ids, as for a consensus (about 5 times smaller on NCBI) |
| `children` | `{"ids": [...]}` | `{"children": {id: [record]}}`; ids without children are left out |
| `names` | `{"ids": [...]}` | `{"names": {id: [[name, class], ...]}}`; the node's own name first, class `"name"` |
| `search` | `{"text": "escherichia c", "rank": null, "match": "prefix", "limit": 10}` | `{"hits": [record]}`: names equal to the text (any case); for `match` `"prefix"` then names starting with it, `"substring"` names containing it, `"fuzzy"` similar ones (`"exact"`: only the first); one hit per node; `limit` at most 100. Fuzzy search on a taxonomy saved without its index is a `400` |
| `genomes` | `{"keys": [...]}` | `{"genomes": {key: node id}}`; a key is the accession's number (`GCF_000005845.2` is `000005845`) |
| `genomes_under` | `{"id": "561"}` | `{"genomes": {key: node id}, "truncated": false}`; at most 500 000 genomes, more is `truncated` |

`organisms` takes `{"keys": [...]}` and answers `{"organisms": {key: name}}` (genomes without a name are left out).
`meta` answers the tables of the taxonomy (NCBI: `divisions`, `genetic_codes`; `{}` for others).

## Export

`GET /{taxonomy}/rows/nodes`, `names`, `aliases` or `genomes` stream one JSON value per line: node
records, `[node, name, class]`, `[old id, new id or null]` and `[key, node, organism or null]`;
`GET /{taxonomy}/rank/{rank}` the node records of one rank (URL-encode a rank with a space). They are what
`Taxonomy.subset`, `prune`, `add`, `stats`, `write` and `save` need when the taxonomy is remote.
`--no-export` answers `403`.

## Errors

| Status | When |
|---|---|
| `400` | bad input: a body that is not a JSON object, a missing or malformed field, an empty or oversized list, an id over 200 characters, a `limit` that is not a positive integer, fuzzy search without an index |
| `403` | `rows` with `--no-export` |
| `404` | an unknown path or taxonomy |
| `405` | the wrong method |
| `413` | a body over 1 MiB |
| `429` | rate limited (`--rate-limit`); with `Retry-After` in seconds; a valid token skips it |

## Access tokens

A request may carry `Authorization: Bearer <token>`. A token from the server's
`--privileged-token-file` skips the rate limit; anything else is treated as no token. The response
to a request that carries a token has `X-Token-Valid: true` or `false`, so a client can warn about a
mistyped or rotated token (the Python client does).
