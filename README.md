# omnitax

Biological taxonomies (NCBI, GTDB, SILVA, Greengenes, Open Tree, your own) as Python objects, parsed
into memory, read from one SQLite file, or served: the same questions, the same answers. Lineages
with rank slots, LCA, majority consensus, translation between taxonomies through shared keys (genomes, sequences, ids),
subsets, export, exact and fuzzy name search. Inspired by [multitax](https://github.com/pirovc/multitax).

## Install

```bash
uv add omnitax                 # the library: only httpx
pip install 'omnitax[server]'  # also `omnitax serve` (starlette, uvicorn)
```

Python 3.12 or newer. Importing `omnitax` needs only the standard library.

## Use

```python
import omnitax

tax = omnitax.load("gtdb", "232")                           # parse into memory
tax = omnitax.open("taxonomies.sqlite", "ncbi")             # a file (omnitax build)
tax = omnitax.connect(url="https://...", taxonomy="ncbi")   # a server (omnitax serve)

t = tax["562"]
t.lineage(ranks=omnitax.GTDB_RANKS)          # domain ... species, None where missing
t.closest(["species", "genus"], formal=True) # skips informal species such as "Escherichia sp. X"
tax.consensus({"562": 6, "564": 4}, threshold=0.5, exclude=tax.uninformative)
tax.translate("562", omnitax.open("taxonomies.sqlite", "gtdb:232"))   # through shared keys (genome accessions today)
small = tax.subset(["561"], descendants=True)
small.save("small.sqlite")
```

```bash
omnitax build -o taxonomies.sqlite ncbi gtdb:232 ncbi+gtdb:232 silva
omnitax list --db taxonomies.sqlite
omnitax lookup --db taxonomies.sqlite -t ncbi 562 "Homo sapiens"
omnitax translate --db taxonomies.sqlite -t gtdb:232 --to ncbi "s__Escherichia coli"
omnitax serve taxonomies.sqlite --tcp 127.0.0.1:8765
```

Documentation: <https://abrinca.github.io/omnitax/>

## Licence

MIT.
