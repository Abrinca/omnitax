# serve

```text
omnitax serve --db FILE [--socket PATH] [--tcp HOST:PORT] [--rate-limit N/min]
              [--privileged-token-file PATH] [--trusted-proxy IP]... [--log-level LEVEL]
```

Serves a taxonomy file built by [`build`](build.md): the [`/taxonomy/*`](../reference/http-api.md)
endpoints, plus `/` and `/health`. Needs the `server` extra (`pip install 'omnitax[server]'`).

| Option | Meaning |
|---|---|
| `--db FILE` | the taxonomy file; required. A replaced file is picked up without a restart |
| `--socket PATH` | Unix socket to listen on; the default when `--tcp` is not given: `$XDG_RUNTIME_DIR/omnitax.sock` |
| `--tcp HOST:PORT` | also (or, without `--socket`, only) listen on TCP; `[::1]:9000` and `:9000` work |
| `--rate-limit N/min` | per-client rate limit of `/taxonomy/*` (`N/s` works too); off by default |
| `--privileged-token-file PATH` | bearer tokens (one per line, at least 16 characters) whose holders skip the rate limit; keep the file `0600` |
| `--trusted-proxy IP` | a reverse proxy whose `X-Forwarded-For` is believed for the rate limit; repeatable |
| `--log-level LEVEL` | `critical`, `error`, `warning`, `info` or `debug` [info] |

The Unix socket is created with mode `0660` (the owner and their group may connect), and removed on
shutdown. A socket that another server is listening on is never replaced; a stale one is.
`--socket` and `--tcp` together listen on both.

```bash
omnitax serve --db taxdump.sqlite
omnitax serve --db taxdump.sqlite --tcp 127.0.0.1:8765 --rate-limit 120/min
```

## Rate limit

`--rate-limit` is a sliding window per client, counted over the `/taxonomy/*` endpoints. A client is
its socket peer; behind a reverse proxy name the proxy with `--trusted-proxy`, and its
`X-Forwarded-For` is believed (the rightmost address that is not itself a trusted proxy is the
client). Without `--trusted-proxy` the header is ignored, since a client could otherwise pick its own
bucket. Over the limit a request gets `429` with `Retry-After`; a request with a valid privileged
token is not limited. Every response to a request that carries a token has `X-Token-Valid: true` or
`false`, which the client turns into a warning when its token is wrong.

There is no authentication: without `--rate-limit`, anyone who can reach the socket or port can read
the taxonomy. Keep it on a socket or behind a proxy you control.
