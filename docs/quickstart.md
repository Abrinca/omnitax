# Quick start

## 1. Build a file

```bash
omnitax build -o taxonomies.sqlite ncbi gtdb:232
```

This downloads the taxonomies and adds them to one SQLite file. See [`build`](commands/build.md).

## 2. Ask it things

```bash
export OMNITAX_DB=taxonomies.sqlite OMNITAX_TAXONOMY=ncbi
omnitax lookup 562 "Homo sapiens"
omnitax lineage --standard 9606
omnitax search --fuzzy "bacilus subtilis"
omnitax list
```

See [the query commands](commands/query.md).

## 3. Use it from Python

```python
import omnitax

tax = omnitax.open("taxonomies.sqlite", "ncbi")
t = tax["562"]
t.name, t.rank                                   # 'Escherichia coli', 'species'
t.at("genus")                                    # Taxon('561', 'Escherichia', 'genus')
tax.consensus(["562", "564", "999"])             # the node most of them share
```

Small taxonomies need no file: `omnitax.load("gtdb", "232")` parses one into memory. The whole API is
in the [Python guide](guides/python-api.md).

## 4. Serve it (optional)

```bash
omnitax serve taxonomies.sqlite                  # on $XDG_RUNTIME_DIR/omnitax.sock
omnitax lookup -t ncbi 562                       # finds that socket by itself (without $OMNITAX_DB)
```

```python
tax = omnitax.connect(taxonomy="ncbi")           # $OMNITAX_DB, $OMNITAX_URL, $OMNITAX_SOCKET, the default socket
```

See [`serve`](commands/serve.md).
