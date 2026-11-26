# HTTP API

The server speaks HTTP, on a Unix socket by default, or on TCP with `--tcp`. All responses are JSON,
and errors are objects `{"error": "..."}` with a 4xx or 5xx status. With `curl` over a Unix socket:

```bash
curl --unix-socket "$XDG_RUNTIME_DIR/omnitax.sock" http://localhost/taxonomy/info
```

| Endpoint | Method | Purpose |
|---|---|---|
| `/` | GET | service name, version and the endpoints |
| `/health` | GET | liveness: status, version, uptime |
| `/taxonomy/*` | GET, POST | the taxonomy, below |

## `/taxonomy/*` { #taxonomy }

The calls are index lookups. They are covered by [`--rate-limit`](../commands/serve.md#rate-limit).
Bodies are JSON (at most 1 MiB), at most 1000 taxids or names per request. A merged taxid answers
with its replacement (`merged_from`); an unknown or deleted one answers `null`. The
[Python objects](../guides/python-api.md) wrap these calls.

| Endpoint | Request | Answer |
|---|---|---|
| `GET /taxonomy/info` | | `source`, `source_date`, `taxa`, `names`, `fuzzy`, `divisions`, `genetic_codes` |
| `POST /taxonomy/nodes` | `{"taxids": [562, ...]}` | `{"nodes": [record or null, ...]}` in order |
| `POST /taxonomy/lineage` | `{"taxids": [...]}` | `{"lineages": [[{taxid, name, rank}, ...root first] or null]}` |
| `POST /taxonomy/names` | `{"taxids": [...]}` | `{"names": [[{name, name_class, unique_name}, ...] or null]}` |
| `POST /taxonomy/children` | `{"taxid": 561, "descendants": false, "rank": null, "limit": 100000}` | `{"taxid", "taxa": [{taxid, name, rank, parent}] or null, "truncated"}` |
| `POST /taxonomy/lookup` | `{"names": ["E. coli", ...]}` | `{"results": [{"query", "matches": [{taxid, name, name_class, scientific_name, rank}]}]}` |
| `POST /taxonomy/search` | `{"query": "escherichia c", "fuzzy": false, "rank": null, "limit": 20}` | `{"hits": [{taxid, name, name_class, scientific_name, rank, score}]}`; `limit` at most 100 |

`/taxonomy/search` is the autocomplete. A `query` of letters completes names (`name` is the matched name,
`name_class` its class, `scientific_name` the taxon's own name, `score` 1.0 for an exact match;
`fuzzy` tolerates typos). A `query` of **digits only** completes the taxid instead: the exact
taxid first, then those that start with the digits, shorter ids first (`"56"` gives 56, 561, 562,
563, ...), with `name_class` `"taxid"` and `fuzzy` ignored. An old taxid that was merged answers
with its replacement (`name_class` `"merged taxid"`, `name` the id you typed). Each hit is one taxon;
fetch the full record with `/taxonomy/nodes`.

A node record has `taxid`, `parent`, `rank`, `name`, `unique_name`, `embl_code`, `division_id`,
`genetic_code_id`, `mito_genetic_code_id`, `plastid_genetic_code_id`,
`hydrogenosome_genetic_code_id`, `hidden`, `hidden_subtree_root`, `specified_species`, `comments`
(and `merged_from` when it was merged).

## Errors

| Status | When |
|---|---|
| `400` | bad input: a body that is not a JSON object, a missing or malformed field, an empty or oversized list, a name over 200 characters, a `limit` that is not a positive integer |
| `404` | an unknown path |
| `405` | the wrong method |
| `413` | a body over 1 MiB |
| `429` | rate limited (`--rate-limit`); with `Retry-After` in seconds; a valid token skips it |
| `503` | the taxonomy file is missing, unreadable or of another layout |

## Access tokens

A request may carry `Authorization: Bearer <token>`. A token from the server's
`--privileged-token-file` skips the rate limit; anything else is treated as no token. The response
to a request that carried a token has `X-Token-Valid: true` or `false`.
