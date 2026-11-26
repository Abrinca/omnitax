# Python API

This page has two parts: the **new taxonomy API** (any kind of taxonomy, in memory), and, further
down, the [file and server API](#file-and-server-api-ncbi-only) of the current NCBI-only release, which
phase B of the [design](../project/design.md) replaces.

## Loading taxonomies

```python
import omnitax

ncbi = omnitax.load("ncbi")                       # NCBI new_taxdump, current
gtdb = omnitax.load("gtdb", "232")                # also 226, 220, 214.1, 207, 202, 95, 89, 86.2, 83, 80
silva = omnitax.load("silva", "ssu_138.2")        # or lsu_138.2
gg = omnitax.load("greengenes", "2024.09")        # or 2022.10
ott = omnitax.load("ott", "3.7.3")                # or 3.6
mine = omnitax.load("custom", files=["tree.tsv"], columns=["id", "parent", "rank", "name"])
omnitax.load("gtdb", "232", files=["bac120_taxonomy_r232.tsv.gz", "ar53_taxonomy_r232.tsv.gz"])  # local files
omnitax.load("ncbi", cache_dir="~/.cache/omnitax")   # keep (and reuse) the downloads
```

Downloads stream through `httpx` and are discarded after parsing unless `cache_dir` is given.
`files` take plain, `.gz` and tar archives (or a directory).  The `omnitax.load` function returns a
read-only `Taxonomy` (`omnitax.core.Taxonomy`).

## Taxa

```python
t = ncbi["562"]                      # KeyError if unknown; ncbi.get("562") gives None; ints work too
t.name, t.rank, t.parent, t.children, t.attrs   # attrs: specified_species, genetic_code, division, ...
t.lineage()                          # root ... t
t.lineage(ranks=omnitax.STANDARD_RANKS)   # one slot per rank, None where missing
t.at("genus")                        # this node or its ancestor of that rank, or None
t.closest(ranks=["species", "genus"], formal=True)   # nearest one; formal skips "Escherichia sp. X"
t.leaves(), t.descendants()
ncbi.many(["562", "12", "nope"])     # one batch; merged ids give the current node, unknown gives None
ncbi.search("escherichia coli", rank="species", fuzzy=True, limit=5)
```

Merged and deleted ids are aliases: `ncbi["12"].id == "562"`.

## LCA, consensus, translation

```python
ncbi.lca(["562", "564"])                                       # strict LCA
ncbi.consensus({"562": 60, "564": 40})                          # deepest node holding > 50% of the weight
ncbi.consensus(ids, threshold=0.7, exclude=ncbi.uninformative)  # unclassified/environmental ids do not vote
ncbi.consensus(ids, top=0.95)                                   # multitax's top_perc, then the LCA
ncbi.consensus(ids, ranks=omnitax.STANDARD_RANKS, formal=True)  # lifted to a standard rank
```

`translate` goes through genomes shared by two taxonomies, in either direction (and between
releases of one taxonomy):

```python
links = omnitax.loaders.gtdb_links("232")          # (accession, NCBI taxid) from GTDB's metadata
ncbi = omnitax.load("ncbi", assemblies=links)       # or assemblies=True for NCBI's own assembly summaries
gtdb.translate("g__Escherichia", ncbi)              # -> NCBI node
ncbi.translate("562", gtdb, threshold=0.5)          # options are those of consensus
ncbi.genome("GCF_000005845.2")                      # versioned or not, GCA or GCF
```

## Copies and exports

Taxonomies are read-only; these return new in-memory taxonomies.

```python
small = ncbi.subset(["561"], descendants=True)      # nodes, their ancestors, optionally everything below
ncbi.prune(["2157"])                                # without Archaea (keep=True: the node stays, as a leaf)
ncbi.add("my_strain", parent="562", name="Mine", rank="strain", color="red")
ncbi.remove("562")                                  # children and genomes move to the parent
ncbi.with_genomes(pairs)                            # more (accession, node) pairs
ncbi.stats()                                        # nodes, leaves, ranks, leaf_ranks, aliases, genomes
small.write("tax.tsv", columns=["id", "rank", "name_lineage"], ranks=omnitax.STANDARD_RANKS)
```

`write` columns: `id`, `parent`, `rank`, `name`, `lineage`, `name_lineage`, `rank_lineage`, `leaves`,
`children`; `.gz` paths are compressed.  Writing to SQLite arrives in phase B.

---

# File and server API (NCBI only)

The rest of this page documents the current NCBI-only API (`omnitax.connect`, `omnitax.Taxonomy`),
kept until phase B replaces it.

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
