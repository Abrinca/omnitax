# omnitax

Taxonomy as Python objects, from a file, a socket or a server. Today that is the **NCBI taxonomy**:
every taxon of NCBI's `new_taxdump` in one indexed SQLite file, with lineages, ranks, genetic codes,
synonyms, merged taxids, exact and fuzzy name search and taxid autocomplete. More backends and
helpers are planned (see the [roadmap](#roadmap)).

omnitax was extracted, with its behaviour, wire format and SQLite layout unchanged, from the NCBI
taxonomy code of [sylphd](https://github.com/Abrinca/sylphd).

## Install

```bash
uv add omnitax                 # the library: only httpx
pip install omnitax            # the same with pip
pip install 'omnitax[server]'  # also `omnitax serve` (starlette, uvicorn)
```

Python 3.12 or newer. Importing `omnitax` needs only the standard library; `httpx` is loaded when a
server is used or a taxdump is downloaded, and `starlette` only by `omnitax.server`.

## Use

Build the file once (about 30 s, plus the 160 MB download; the file is about 1 GB):

```bash
omnitax build -o taxdump.sqlite
```

Then connect, in one of four ways:

```python
import omnitax

tax = omnitax.connect(db="taxdump.sqlite")                    # a file, no server
tax = omnitax.connect(socket="/run/user/1000/omnitax.sock")   # a local server
tax = omnitax.connect(url="https://omnitax.example.org")      # a remote one
tax = omnitax.connect()   # $OMNITAX_DB, else $OMNITAX_URL, else $OMNITAX_SOCKET,
                          # else the default socket $XDG_RUNTIME_DIR/omnitax.sock

t = tax.taxid(562)
t.name, t.rank, t.genetic_code_id        # 'Escherichia coli', 'species', 11
t.lineage()                              # Taxon objects, root first
t.at_rank("genus")                       # <Taxon 561 Escherichia (genus)>
tax.by_name("E. coli")                   # exact name of any class, case-insensitive
tax.search("escherichia colli", fuzzy=True)   # tolerates typos
tax.search("56")                         # digits complete the taxid
```

All backends answer identically, so code written against a file runs unchanged against a server.

### Command line

```bash
omnitax build -o taxdump.sqlite [--taxdump new_taxdump.tar.gz] [--no-fuzzy] [--force]
omnitax lookup --db taxdump.sqlite 562 "Homo sapiens"          # tab-separated lines
omnitax lookup --db taxdump.sqlite --lineage 9606
omnitax lookup --db taxdump.sqlite --search --fuzzy "bacilus subtilis"
omnitax serve --db taxdump.sqlite [--socket PATH] [--tcp HOST:PORT] [--rate-limit 120/min]
omnitax lookup --socket "$XDG_RUNTIME_DIR/omnitax.sock" 562    # ... against the server
```

The server's `/taxonomy/*` routes can also be mounted into your own Starlette app with
`omnitax.server.taxonomy_routes()`.

Documentation: <https://abrinca.github.io/omnitax/>.

## Roadmap

- assembly accession → taxid tables
- `specified_species`-aware lifting of a taxon to species level
- filtering of uninformative subtrees
- GTDB as a second backend
- majority / `top_perc` consensus algorithms, with a leave-out benchmark

## Credits

omnitax is inspired by [multitax](https://github.com/pirovc/multitax) by Vitor C. Piro (MIT), which
gives a common interface to several taxonomies. It shares none of multitax's code.

## License

[MIT](LICENSE), copyright 2026 Thomas Roder, Abrinca Genomics.
