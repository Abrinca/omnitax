# Adding your own taxa

An **overlay** is a set of changes to a taxonomy kept in its own small SQLite file: new taxa (pending species of a strain collection, your genus, the MAGs of your lab), genomes linked to them, a rank or parent corrected, a node removed.
The overlay stays separate from the base taxonomy file — it can be **mounted live** on top of a read-only base taxonomy without touching or rebuilding it, **exported to or imported from JSON** (only the overlay is exported, never the base taxonomy), or **materialised** into a single SQLite file when you want one.
When a new version of NCBI or GTDB arrives, the same overlay is checked again against the new nodes, so a change that no longer fits (the parent was deleted, a taxid was reused) is an error, not a silent wrong tree.

An overlay says how the nodes **should be**, not what to do: a new id adds a node, an existing id changes it. So applying it twice, or with its rows in another order (children before their parents), gives the same taxonomy.

## Format: SQLite and JSON

An overlay lives in a small SQLite file (rollback-journal mode, atomic writes, with its own FTS5 and trigram search indexes) and round-trips to a single UTF-8 JSON file. **Only the overlay is exported to JSON**, never the base taxonomy:

```json
{
  "nodes": [
    {
      "id": "abrinca:genus",
      "parent": "2",
      "rank": "genus",
      "name": "Abrincaea",
      "parent_name": "Bacteria"
    },
    {
      "id": "abrinca:sp",
      "parent": "abrinca:genus",
      "rank": "species",
      "name": "Abrincaea mira"
    },
    {
      "id": "abrinca:mag7",
      "parent": "abrinca:sp",
      "rank": "strain",
      "name": "Abrincaea mira MAG 7",
      "attrs": {"isolation": "river"}
    }
  ],
  "links": [
    {
      "key": "GCA_900000001.1",
      "node": "abrinca:mag7",
      "name": "Abrincaea mira MAG 7"
    }
  ],
  "remove": [],
  "uninformative": []
}
```

The four sections:

`nodes`
: Each object has `id` (required) and optional `parent` (`null` makes a root; omitting `parent` leaves an existing node's parent unchanged, and is an error for a new node), `rank` (default `no rank` for new nodes), `name` (default `id` for new nodes), `parent_name`, and `attrs` (a JSON object of arbitrary typed attributes).

`links` (optional)
: Each object has `key` and `node` (required), and optional `kind` (default `genome`; `seq`, or a cross-reference kind), `name` (the organism), `source` (default `overlay`, or `overlay/<kind>` for another kind), and `attrs`. A link of the same key and source in the taxonomy is replaced.

`remove` (optional)
: List of node ids to remove.

`uninformative` (optional)
: List of node ids whose members say nothing (like NCBI's *unclassified* and *environmental samples*): they are added to the taxonomy's `uninformative` list (`tax.uninformative`, the `exclude=` of `consensus` and `translate`; NCBI's loader writes its three). A removed node leaves the list.

`parent_name` is a guard: the name the parent had **when you wrote the row**. If it is not the parent's name any more (NCBI reuses taxids: see [NCBI taxonomy without pitfalls](ncbi-taxonomy.md#2-taxids-change-merged-deleted-and-reused)), the overlay is rejected.

## Your ids

A new id must not be a number in a taxonomy whose ids are numbers (NCBI, taxdumps): those are NCBI's, and a number you chose today may be NCBI's tomorrow. Use **a slug of your own, `<slug>:<id>`**: `abrinca:mag7`. One slug per strain collection, user or project, the style of the cross-reference keys (`ncbi:9606`). Taxdump export (below) gives them integer taxids.

## Creating, updating, exporting and importing overlays

Import a JSON overlay into a small overlay SQLite file (optionally validating against your base taxonomy before anything is written), or export an overlay SQLite file back to JSON:

```console
$ omnitax overlay import collection.json -o collection.sqlite --db ncbi.sqlite -t ncbi
$ omnitax overlay check collection.sqlite --db ncbi.sqlite -t ncbi
$ omnitax overlay export collection.sqlite -o collection.json
```

In Python, `omnitax.overlay` provides `write_overlay`, `update_overlay`, `export_json`, `import_json`, `to_json`, `from_json`, `read_overlay`, and `from_data`:

```python
import omnitax

with omnitax.open("ncbi.sqlite", "ncbi") as base:
    # Create or incrementally update the overlay SQLite file in milliseconds (base is untouched)
    omnitax.overlay.update_overlay(
        "collection.sqlite",
        nodes=[
            {"id": "dsmz:sp1", "parent": "561", "rank": "species", "name": "Escherichia nova", "parent_name": "Escherichia"},
        ],
        links=[{"key": "GCA_900000001.1", "node": "dsmz:sp1", "name": "Escherichia nova"}],
        base=base,
    )

# Export ONLY the overlay to readable JSON, or import JSON into an overlay SQLite file
omnitax.overlay.export_json("collection.sqlite", "collection.json")
omnitax.overlay.import_json("collection.json", "collection.sqlite")

# Later, once NCBI accepts the species, drop it from the overlay:
with omnitax.open("ncbi.sqlite", "ncbi") as base:
    omnitax.overlay.update_overlay(
        "collection.sqlite",
        drop_nodes=["dsmz:sp1"],
        drop_links=["GCA_900000001.1"],
        base=base,
    )
```

## Live overlays (never touching the base database)

Mount an overlay SQLite file (or JSON file) live over a base taxonomy without rebuilding it:

```python
with omnitax.open("ncbi.sqlite", "ncbi", overlay="collection.sqlite") as tax:
    [t.name for t in tax["dsmz:sp1"].lineage()]
    tax.link("GCA_900000001.1").taxon
    tax.search("Escherichia nova")
    # Export ONLY the overlay from an overlaid taxonomy:
    text = omnitax.overlay.export_json(tax)
```

From the command line, pass `--overlay` to query commands with `--db`, or mount overlays in `omnitax serve`:

```console
$ omnitax lookup --db ncbi.sqlite -t ncbi --overlay collection.sqlite dsmz:sp1
$ omnitax search --db ncbi.sqlite -t ncbi --overlay collection.sqlite "Escherichia nova"
$ omnitax serve ncbi.sqlite --overlay ncbi=collection.sqlite
```

Both files are watched by inode: replacing `collection.sqlite` (via `update_overlay` or `import_json`) or replacing `ncbi.sqlite` (with a newer NCBI build) hot-reloads on the next query without a restart.

## Materialising into a single SQLite file

If an overlay becomes large, or you want a standalone single-file database (for distribution or serving without `--overlay`), materialise it into a new file and hot-swap atomically (the base DB stays untouched, and any other taxonomies in the base DB such as GTDB are preserved in the copy):

```console
$ omnitax overlay materialize collection.sqlite --db ncbi.sqlite -t ncbi -o served.sqlite
```

```python
omnitax.overlay.materialize("ncbi.sqlite", "collection.sqlite", "served.sqlite", "ncbi")
```

You can also materialise from an already-opened overlaid taxonomy (`tax.save("served.sqlite")`), or apply overlays directly during a build or with `Taxonomy.apply()`:

```console
$ omnitax build -o taxonomies.sqlite ncbi+assemblies --overlay collection.sqlite
```

```python
ncbi = omnitax.open("taxonomies.sqlite", "ncbi")
mine = ncbi.apply("collection.sqlite")   # or a JSON file, or Python data (one rebuild)
mine.save("taxonomies.sqlite")
```

Export for Kraken2, KMCP or ganon:

```console
$ omnitax export-taxdump kraken-taxonomy/ --db ncbi.sqlite -t ncbi --overlay collection.sqlite
```

NCBI's taxids stay; your new nodes get taxids made as [gtdb-taxdump](https://github.com/shenwei356/gtdb-taxdump) makes them (`species` + `escherichia nova` hashed to 31 bits, the next number when it is taken by **any** id of the export, including NCBI's), so they are the same on every export of the same names. `taxid.map` has your genomes: `GCA_900000001.1  <taxid>`.

## What is checked

Everything is checked **before anything is written** (and whenever a live overlay binds to a base taxonomy); all problems are reported at once. A failing overlay leaves existing files untouched.

| rule | result |
|---|---|
| the parent is a node of the taxonomy, or of the overlay | else an error: *deleted* (NCBI deleted it) or *unknown* |
| the parent was merged into another taxid | the new one is used, logged at `info` |
| `parent_name` is not the name of the parent (a merged parent is followed first; a parent the overlay adds is called what its row says) | error (was the id reused?) |
| a new id is a number, in a taxonomy of numbers | error |
| a new id is a merged or deleted id of the taxonomy | error |
| a node is its own ancestor after the overlay | error |
| a new node has no parent | error |
| a node is removed that has children | error, unless the overlay removes them too or gives them another parent in `nodes` (nothing moves silently) |
| the same id (or link, or removal) twice in the overlay | error |
| an id in both `nodes` and `remove` | error |
| a node with a blank or missing `id` | error |
| a JSON file that is not UTF-8 or has unknown fields | error, naming the file |
| a link to a removed, deleted or unknown node (a merged one is followed) | error |
| the links of one source are of two kinds, or of another kind than the taxonomy has under that label | error |
| the overlay changes nodes of the taxonomy itself (parent, rank, name, attributes) | allowed, **one warning** for all of them (how many, and three examples); every node at `DEBUG` |
| an `uninformative` id that is no node (merged ids are followed) | error |
| removing an id that is no node (removed already) | warning |

The overlay file is recorded in the provenance of the taxonomy (`tax.provenance["files"]`) with its sha256 and `"role": "overlay"`, next to the files of the source (the entries of the source have no `role`).

## Batching edits from Python data

`Taxonomy.apply` also accepts Python data directly (extra keys, or `"attrs"`, become attributes), applied after any overlay files in one rebuild:

```python
mine = ncbi.apply(
    "collection.sqlite",
    nodes=[{"id": "abrinca:mag9", "parent": "abrinca:sp", "name": "MAG 9", "completeness": 98.1},
           {"id": "564", "name": "Escherichia fergusonii"}],
    links=[{"key": "GCA_900000002.1", "node": "abrinca:mag9"}],
    remove=["999"],
)
```

In Python data and JSON, `"parent": None` (`null`) makes a root; omitting `"parent"` leaves an existing node's parent as it is.

## Limits

* A different `name` replaces the scientific name of a node (the old one is not kept as a synonym); its synonyms and common names stay.
* Merging and splitting taxa are not operations of an overlay: give the children another parent and remove the node.
* The ids of an overlaid taxonomy that is exported with `ids="hash"` are hashed as everything else; with `ids="auto"` on NCBI only yours are made.
* Live overlays require a local SQLite base (`omnitax.open`, `omnitax.connect(db=...)`, or mounted server-side with `omnitax serve --overlay`); they cannot be mounted client-side over a remote HTTP store.
