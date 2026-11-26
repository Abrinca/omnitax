# Python API

```python
import omnitax

tax = omnitax.connect(db="taxdump.sqlite")                    # a file, no server
tax = omnitax.connect(socket="/run/user/1000/omnitax.sock")   # a local server
tax = omnitax.connect(url="https://omnitax.example.org")      # a remote one
tax = omnitax.connect()   # $OMNITAX_DB, else $OMNITAX_URL, else $OMNITAX_SOCKET, else the default socket
```

`omnitax.connect` is `omnitax.Taxonomy.connect`. Give at most one of `db`, `url` and `socket`.
Without any, the environment decides, in this order:

1. `$OMNITAX_DB`, a taxonomy file;
2. `$OMNITAX_URL`, a server base URL;
3. `$OMNITAX_SOCKET`, a Unix socket;
4. the default socket, `$XDG_RUNTIME_DIR/omnitax.sock` (`/tmp/omnitax-$UID.sock` when
   `XDG_RUNTIME_DIR` is not set).

A `Taxonomy` is a context manager (`with omnitax.connect(...) as tax:`); `close()` releases the file
or the connection.

## Taxa

```python
t = tax.taxid(562)
t.name, t.rank, t.parent_taxid            # 'Escherichia coli', 'species', 561
t.genetic_code_id                         # 11
t.mito_genetic_code_id                    # 0 (unspecified)
t.genetic_code()                          # {'id': 11, 'name': 'Bacterial, Archaeal and Plant Plastid', 'amino_acids': ..., 'starts': ...}
t.parent, t.children(), t.lineage()       # Taxon objects, lineage from the root down
t.at_rank("genus")                        # <Taxon 561 Escherichia (genus)>
t.descendants("species", limit=1000)
t.names()                                 # synonyms, common names, authorities, ...
t.division_code                           # 'BCT'

tax.by_name("E. coli")                    # exact name of any class, case-insensitive
tax.lookup(["human", "mouse"])            # many names at once: {name: [Match, ...]}
tax.taxids([562, 9606, 12])               # many taxids in one request; None where unknown
tax.search("escherichia c")               # names starting with ...
tax.search("escherichia colli", fuzzy=True, rank="species")   # tolerates typos
tax.search("56")                          # digits complete the taxid: 56, 561, 562, 563, ...
```

- A taxid that NCBI merged gives its replacement, with `.merged_from` set to the id you asked for.
  A deleted or unknown taxid is `None` from `tax.get()` and `tax.taxids()` and raises
  `TaxonNotFound` (a `KeyError`) from `tax.taxid()`.
- Taxa are fetched in batches and cached, so walking a tree costs few requests.
  `connect(cache=False)` turns the cache off.
- The three backends answer identically.
- A `token=` (or `$OMNITAX_TOKEN`) is sent as a bearer token, which lifts the server's
  [rate limit](../commands/serve.md#rate-limit) if the server knows it. `timeout=` and `retries=`
  (how often a `429` or `503` is retried after its `Retry-After`) apply to servers.

## Genetic codes

`genetic_code_id` and the mitochondrial, plastid and hydrogenosome ids come straight from NCBI's
`nodes.dmp`, already filled in for every taxon from its ancestors. `tax.genetic_codes()` holds the
tables (`1` Standard, `2` Vertebrate Mitochondrial, `11` Bacterial, ...) with amino acids and start
codons. A mitochondrial code of `0` means NCBI gives none.

## Autocomplete

`search()` is built for a search box. Letters complete names (prefix, or `fuzzy=True` for typos);
**digits complete the taxid**: `search("56")` gives the taxon 56 and then 561, 562, 563, ... (shorter
ids first), and an old merged taxid such as `12` answers with its replacement. Each `Match` has the
matched `name`, its `name_class` (`"scientific name"`, `"synonym"`, `"common name"`, `"taxid"`, ...), a
`score` and the whole `Taxon`.

## Fuzzy search

Each query word is corrected against the vocabulary of all names, then the names that contain the
corrected words are ranked by their similarity to the whole query, best first, one hit per taxon
(`score` 0 to 1). It answers in tens of milliseconds. The file must be built with the fuzzy index
(the default; `--no-fuzzy` leaves it out).

## Lower level

- `omnitax.taxdb.TaxDb(path)` reads a file and returns plain `dict` and `list` values: the
  [wire format](../reference/http-api.md). `omnitax.taxdb.build_taxdb(...)` builds the file.
- `omnitax.client.connect(...)` is the HTTP transport (a Unix socket or a URL), with
  `Taxonomy.from_client(client)` on top.
- `omnitax.server.taxonomy_routes()` returns the Starlette routes of `/taxonomy/*`. Mount them in your
  own app and put a `TaxDb` in `app.state.taxdb`:

```python
from starlette.applications import Starlette
from omnitax.server import taxonomy_routes
from omnitax.taxdb import TaxDb

app = Starlette(routes=[*taxonomy_routes(), ...])
app.state.taxdb = TaxDb("taxdump.sqlite")
```

- `omnitax.server.create_app(path, rate_limit=None, trusted_proxies=(), privileged_tokens=())` builds
  the standalone app of `omnitax serve`.
