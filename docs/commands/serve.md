# serve

```text
omnitax serve [FILE] [--socket PATH] [--tcp HOST:PORT] [--rate-limit N/min]
              [--privileged-token-file PATH] [--trusted-proxy IP]... [--no-export]
              [--log-level LEVEL]
```

Serves **every taxonomy** of a file built by [`build`](build.md) with the batched
[HTTP API](../reference/http-api.md). Needs the `server` extra (`pip install 'omnitax[server]'`).
Clients ([`omnitax.connect`](../guides/python-api.md#connecting), the [query commands](query.md))
run all algorithms themselves; the server only answers lookups, so it stays small and cheap.

| Option | Meaning |
|---|---|
| `FILE` | the taxonomy file [`$OMNITAX_DB`]. Taxonomies added or replaced in it (by `build` or `Taxonomy.save`) are served from the next request on, without a restart |
| `--socket PATH` | Unix socket to listen on; the default when `--tcp` is not given: `$XDG_RUNTIME_DIR/omnitax.sock` |
| `--tcp HOST:PORT` | also (or, without `--socket`, only) listen on TCP; `[::1]:9000` and `:9000` work |
| `--rate-limit N/min` | per-client rate limit of the taxonomy endpoints (`N/s` works too); off by default |
| `--privileged-token-file PATH` | bearer tokens (one per line, at least 16 characters) whose holders skip the rate limit; keep the file `0600` |
| `--trusted-proxy IP` | a reverse proxy whose `X-Forwarded-For` is believed for the rate limit; repeatable |
| `--no-export` | refuse the `rows` endpoints that stream a whole taxonomy (which `subset`, `prune`, `stats` and `save` of a remote taxonomy use) |
| `--log-level LEVEL` | `critical`, `error`, `warning`, `info` or `debug` [info] |

The Unix socket is created with mode `0660` (the owner and their group may connect), and removed on
shutdown. A socket that another server is listening on is never replaced; a stale one is.
`--socket` and `--tcp` together listen on both.

```bash
omnitax serve taxonomies.sqlite
omnitax serve taxonomies.sqlite --tcp 127.0.0.1:8765 --rate-limit 120/min
```

## Mounting into your own app

```python
from starlette.applications import Starlette
from starlette.routing import Mount
from omnitax.server import Catalog, taxonomy_routes

app = Starlette(routes=[Mount("/taxonomy", routes=taxonomy_routes())])
app.state.catalog = Catalog("taxonomies.sqlite")
```

Clients then connect to `https://your.host/taxonomy`. `create_app(path, rate_limit=None,
trusted_proxies=(), privileged_tokens=())` builds the standalone app of this command.

## Rate limit

`--rate-limit` is a sliding window per client, counted over all taxonomy endpoints (`/` and
`/health` are free). A client is its socket peer; behind a reverse proxy name the proxy with
`--trusted-proxy`, and its `X-Forwarded-For` is believed (the rightmost address that is not itself a
trusted proxy is the client). Without `--trusted-proxy` the header is ignored, since a client could
otherwise pick its own bucket. Over the limit a request gets `429` with `Retry-After`; a request with
a valid privileged token is not limited. Every response to a request that carries a token has
`X-Token-Valid: true` or `false`, which the client turns into a warning when its token is wrong.

There is no authentication: without `--rate-limit`, anyone who can reach the socket or port can read
the taxonomies. Keep it on a socket or behind a proxy you control.
