# omnitax

**Biological taxonomies as Python objects**: NCBI, GTDB, SILVA, Greengenes, the Open Tree of Life and
your own, with the same questions answered the same way whether the taxonomy was just parsed into
memory, sits in a SQLite file, or lives on a server.

```python
import omnitax

tax = omnitax.open("taxonomies.sqlite", "ncbi")
tax["562"].lineage(ranks=omnitax.GTDB_RANKS)       # domain ... species, None where missing
tax.consensus({"562": 6, "564": 4}, threshold=0.5, exclude=tax.uninformative)   # majority rule over taxids
tax.translate("562", omnitax.open("taxonomies.sqlite", "gtdb:232"))   # NCBI -> GTDB, through shared genomes (any shared keys)
```

- **One algorithm layer, two storages.** Lineages, ranks, LCA, consensus, translation, subsets and
  export are written once against a small batched store protocol: a SQLite file (also the temporary one a loaded
  taxonomy lives in) and a client of `omnitax serve` give the same answers.
- **One file, many taxonomies.** `omnitax build -o taxonomies.sqlite ncbi gtdb:232 silva` fills one
  file; a reader opens it in milliseconds, read-only and thread safe.
- **Consensus and translation built in.** Majority-rule (`threshold`) or `top` consensus with
  exclusion of uninformative subtrees; translation between taxonomies and between releases through
  shared keys (genome accessions, sequence accessions, ids of another taxonomy).
- **Light.** Importing `omnitax` needs only the standard library; `httpx` is loaded when something is
  downloaded or a server is used, `starlette` only by the server module.
- **A small server.** `omnitax serve` answers [batched requests](reference/http-api.md) on a Unix
  socket or TCP; its routes can be mounted into your own Starlette app, or put behind a reverse proxy that does authentication and rate limiting.

Start with [Install](install.md) and the [Quick start](quickstart.md); the [design](project/design.md)
explains the layers.

## Where it comes from

omnitax started as the NCBI taxonomy code of [sylphd](https://github.com/Abrinca/sylphd) and grew
into a general library. It is inspired by [multitax](https://github.com/pirovc/multitax) (MIT), whose
source URLs and file formats it follows.
