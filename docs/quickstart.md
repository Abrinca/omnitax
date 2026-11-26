# Quick start

## 1. Build the file

```bash
omnitax build -o taxdump.sqlite
```

This downloads NCBI's `new_taxdump.tar.gz` and writes one SQLite file. See [`build`](commands/build.md).

## 2. Look something up

```bash
omnitax lookup --db taxdump.sqlite 562 "Homo sapiens"
omnitax lookup --db taxdump.sqlite --lineage 9606
omnitax lookup --db taxdump.sqlite --search --fuzzy "bacilus subtilis"
```

See [`lookup`](commands/lookup.md).

## 3. Use it from Python

```python
import omnitax

tax = omnitax.connect(db="taxdump.sqlite")
t = tax.taxid(562)
t.name, t.rank, t.genetic_code_id        # 'Escherichia coli', 'species', 11
t.at_rank("genus")                       # <Taxon 561 Escherichia (genus)>
```

The whole API is in the [Python guide](guides/python-api.md).

## 4. Serve it (optional)

```bash
omnitax serve --db taxdump.sqlite                       # on $XDG_RUNTIME_DIR/omnitax.sock
omnitax lookup 562                                      # finds that socket by itself
```

```python
tax = omnitax.connect()                  # $OMNITAX_DB, $OMNITAX_URL, $OMNITAX_SOCKET, the default socket
```

See [`serve`](commands/serve.md).
