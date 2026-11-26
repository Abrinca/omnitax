# omnitax

**Taxonomy as Python objects, from a file, a socket or a server.** Today that is the NCBI taxonomy:
every taxon of NCBI's `new_taxdump` in one indexed SQLite file, with lineages, ranks, genetic codes,
synonyms, merged taxids, exact and fuzzy name search, and taxid autocomplete.

```python
import omnitax

tax = omnitax.connect(db="taxdump.sqlite")
tax.taxid(562).lineage()          # [<Taxon 1 root>, <Taxon 2 Bacteria>, ..., <Taxon 562 Escherichia coli>]
tax.search("escherichia colli", fuzzy=True)[0].taxon
```

- **One file, no database server.** `omnitax build` makes a single SQLite file (about 1 GB, built in
  about 30 s); a reader opens it read-only and picks up a replaced file without a restart.
- **Four ways to connect, one API.** A file, a Unix socket, an HTTP(S) URL or the environment; code
  written against one runs unchanged against the others.
- **Light.** Importing `omnitax` needs only the standard library; `httpx` is loaded when a server is
  used, `starlette` only by the server module.
- **A small server.** `omnitax serve` answers [`/taxonomy/*`](reference/http-api.md) on a Unix socket
  or TCP, with an optional per-client rate limit. The routes can be mounted into your own Starlette app.

Start with [Install](install.md) and the [Quick start](quickstart.md).

## Where it comes from

omnitax was extracted, with its behaviour, wire format and SQLite layout unchanged, from the NCBI
taxonomy code of [sylphd](https://github.com/Abrinca/sylphd). It is inspired by
[multitax](https://github.com/pirovc/multitax) (MIT), which gives a common interface to several
taxonomies.

## Roadmap

- assembly accession → taxid tables
- `specified_species`-aware lifting of a taxon to species level
- filtering of uninformative subtrees
- GTDB as a second backend
- majority / `top_perc` consensus algorithms, with a leave-out benchmark
