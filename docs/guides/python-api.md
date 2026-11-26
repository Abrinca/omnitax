# Python API

A taxonomy is a `Taxonomy` whatever its kind (NCBI, GTDB, SILVA, Greengenes, Open Tree, your own) and
wherever it lives: in a SQLite file (a temporary one for `load`), or on a server. The same code runs on all
three and gets the same answers.

```python
import omnitax

tax = omnitax.load("gtdb", "232")                            # parse into a temporary file
tax = omnitax.open("taxonomies.sqlite", "ncbi")              # a file
tax = omnitax.connect(url="https://...", taxonomy="ncbi")    # a server
tax.save("taxonomies.sqlite")                                # temporary -> a file of your own
```

## Loading taxonomies

```python
import omnitax

ncbi = omnitax.load("ncbi")                       # NCBI new_taxdump, current; its version is its date, ncbi.version == "2026-11-26"
old = omnitax.load("ncbi", "2024-03-01")          # an old dump, from NCBI's monthly archive (the first of each month, from 2018-12-01)
gtdb = omnitax.load("gtdb", "232")                # also 226, 220, 214.1, 207, 202, 95, 89, 86.2, 83, 80
silva = omnitax.load("silva", "ssu_138.2")        # or lsu_138.2
gg = omnitax.load("greengenes", "2024.09")        # or 2022.10
ott = omnitax.load("ott", "3.7.3")                # or 3.6
mine = omnitax.load("custom", files=["tree.tsv"], columns=["id", "parent", "rank", "name"])
omnitax.load("gtdb", "232", files=["bac120_taxonomy_r232.tsv.gz", "ar53_taxonomy_r232.tsv.gz"])  # local files
omnitax.load("ncbi", cache_dir="~/.cache/omnitax")   # keep (and reuse) the downloads
```

Downloads stream through `httpx` and are discarded after parsing unless `cache_dir` is given.
`files` take plain, `.gz` and tar archives (or a directory).  `omnitax.load` returns a
read-only `Taxonomy` that lives in a **temporary SQLite file** (there is no other local store): the same file `omnitax build` makes, so a loaded taxonomy
and an opened one behave alike. The file is in a private directory of the system's temporary directory, or of `$OMNITAX_TMPDIR` when that is set, and goes when you
`close()` the taxonomy (or leave a `with` block), when the taxonomy is garbage collected, and when the program ends. **Mind where it is**: on many Linux systems
`/tmp` is a RAM disk, and the temporary file of NCBI is about 1.2 GB (a file with the fuzzy-search index 1.3 GB), of Open Tree about as much: point
`OMNITAX_TMPDIR` at a disk if that is not what you want.

`omnitax.Taxonomy.build(rows, kind, version, provenance, path=None, fuzzy=None)` is what `load` ends with, for rows of your own (`omnitax.store.Rows`).

**Load or build a file?** `load` parses on every start; a file is opened in milliseconds. Measured on the full releases (see also [`build`](../commands/build.md)):

| | temporary file (`load`) | size |
|---|---|---|
| GTDB 232 (247 k nodes, 0.9 M genomes) | 7.5 s | 231 MB |
| NCBI (3.0 M nodes, 4.2 M names) | 80 s | 1.18 GB |

For anything you open often: `omnitax.load(kind, version, path="taxonomies.sqlite")` (or `omnitax build`) writes the file where you say, with the fuzzy-search
index unless you pass `fuzzy=False`, and `omnitax.open` opens it; `tax.save(path)` of a loaded taxonomy copies the temporary file to a new `path` in seconds
(NCBI: 6 s, against about 65 s for a rebuild), adding the fuzzy index to the copy when it has none (it is made of the word index's vocabulary). Serve it with `omnitax serve` to share it between processes and machines.
Small taxonomies: load them, they are milliseconds.

## Taxa

```python
t = ncbi["562"]                      # KeyError if unknown; ncbi.get("562") gives None; ints work too
t.name, t.rank, t.parent, t.children, t.attrs   # attrs: specified_species, genetic_code, division, ...
t.lineage()                          # root ... t
t.lineage(ranks=omnitax.GTDB_RANKS)   # one slot per rank, None where missing (GTDB's seven ranks: see below)
t.lineage(root="2")                  # from that ancestor down (empty if it is not an ancestor)
t.at("genus")                        # this node or its ancestor of that rank, or None
t.closest(ranks=["species", "genus"], formal=True)   # nearest one; formal skips "Escherichia sp. X"
t.leaves(), t.descendants()
t.names                              # [(name, class)]: its own name, then synonyms, common names, ...
ncbi.many(["562", "12", "nope"])     # one batch; merged ids give the current node, unknown gives None
ncbi.lookup(["Homo sapiens", "Morus"])   # {name: [Taxon, ...]}: the nodes each name names exactly (Morus: several), one batch
ncbi.search("escherichia coli", rank="species", match="fuzzy", limit=5)
ncbi.search("e. coli", within="2")                   # only below a node (Bacteria): an id or a Taxon
ncbi.search("sapiens", classes=["name", "common name"], details=True)   # [Match(taxon, name, name_class)]
ncbi.of_rank("genus")                # every node of a rank, streamed (a generator of Taxa)
ncbi.meta["divisions"]["0"]          # tables about the taxonomy: NCBI's divisions and genetic codes
ncbi.meta["genetic_codes"][str(t.attrs["genetic_code"])]   # {'name': 'Bacterial, ...', 'amino_acids': ..., 'starts': ...}
```

`search` is autocomplete: it finds what the first `match` mode finds, then more, each node once, best first,
as taxa (`details=True`: as `Match(taxon, name, name_class)`, with the name that matched):

| `match` | finds |
|---|---|
| `"exact"` | names equal to the text, of any class (multitax `exact`, sylphd `by_name`) |
| `"prefix"` (default) | then names that start with it, then names with a *word* that starts with it (`sapiens` finds *Homo sapiens*, `coli` *Escherichia coli*), then abbreviated binomials (`e. coli`, `h sapiens`: initial, then the start of the epithet) |
| `"substring"` | then names that contain it, through the trigram index (a word of three letters or more, and the trigram index; otherwise it is `prefix`, nothing is scanned) |
| `"fuzzy"` | then names that resemble it (typos) |

The text is compared as `omnitax.names.normalize` makes it, the same for names and for the text: case, diacritics
and any whitespace do not matter, `_` `-` and brackets are blanks (`Escherichia_coli`, `Gram negative`), quotes and
apostrophes are dropped (`baker's yeast`), `×` is `x`. Empty text finds nothing, text of more than 200 characters
is an error, and a space at the end ends the last word: `homo ` finds what follows *Homo*, not the genus itself.
Within a kind of match the order is: the node's own name, then synonyms and common names, then `includes` and the
like, then a standard rank before any other, then the shorter name, then alphabetically (then by node id). A node is
listed once, by its best name. `rank=` and `classes=` (`["name"]` for scientific names only, `["name", "common name",
"genbank common name"]`) restrict the search and are pushed into the query; an unknown rank or class is a
`ValueError` (`ncbi.ranks`, `ncbi.name_classes` list them with counts). Without `classes`, an exact match looks in all
classes and the others in all but `authority`: NCBI's 1.2 million "Name Author, 1870" names are noise for
autocomplete. Authorities are not in the word index: ask for `classes=["authority"]` (prefix and exact only). Substring and
fuzzy need the trigram index (`save(fuzzy=True)`, the default); word starts and abbreviations do not. `within=` keeps the
nodes at or below one node (an id or a `Taxon`; `KeyError` when unknown), in every mode; searching several taxonomies at
once is not supported.

Merged and deleted ids are aliases: `ncbi["12"].id == "562"`.

## LCA, consensus, translation

```python
ncbi.lca(["562", "564"])                                       # strict LCA
ncbi.consensus({"562": 60, "564": 40}, threshold=0.5)             # deepest node holding > 50% of the weight (default 0.9)
ncbi.consensus(ids, threshold=0.7, exclude=ncbi.uninformative)  # unclassified/environmental ids do not vote (the taxonomy's own list, see below)
ncbi.consensus(ids, top=0.95)                                   # multitax's top_perc, then the LCA
ncbi.consensus(ids, ranks=omnitax.GTDB_RANKS, formal=True)  # lifted to a standard rank
```

**`omnitax.GTDB_RANKS`** is GTDB's seven ranks (`domain` ... `species`), which also define the `d__...;s__` format of `lineage_string()`.
It is *not* a universal ladder: it has no kingdom (eukaryotes have one, and so do NCBI's prokaryotes since 2024). Every function that needs ranks takes
`ranks=` (`lineage`, `consensus`, `translate`, `lineage_string`, `write`), so pass your own ladder there; the only places that fall back to `GTDB_RANKS` are `cap=True`
and `lineage_string`, and `cap=` takes a ladder too (below).

`translate` goes through **keys that both taxonomies share** ([links](#links-genomes-sequences-other-taxonomies-ids)): today genome accessions (NCBI's assembly summaries, GTDB's metadata), so it converts between
NCBI and GTDB and between GTDB releases. Taxonomies whose loaders do not yet make links (SILVA, Greengenes, OTT) cannot be translated until they do, but the mechanism is in place:
sequence accessions and the ids of another taxonomy are keys too.
The consensus rule has [defaults per conversion](#defaults-per-conversion), in either direction (and between releases of one taxonomy):

```python
links = omnitax.loaders.gtdb_links("232")          # (accession, NCBI taxid, organism) from GTDB's metadata
ncbi = omnitax.load("ncbi", assemblies=links)       # or assemblies=True for NCBI's own assembly summaries
gtdb.translate("g__Escherichia", ncbi)              # -> NCBI node
ncbi.translate("562", gtdb, threshold=0.5)          # default 0.9; options are those of consensus
gtdb.translate("g__Pseudomonas", ncbi, weight="genome", cap=True, top=0.95)   # multitax's behaviour
ncbi.link("GCF_000005845.2")                        # -> Linked(key, taxon, name, source, kind); see Links below
gtdb.translate("g__Escherichia", ncbi, gca_gcf=True)  # GCA_ and GCF_ accessions of one number are one genome
```

Two orthogonal options of `translate` (not of `consensus`, which has no source node):

- **`weight="leaf"`** (default): every node of the source subtree that holds genomes (the leaves, in
  practice) votes with total weight 1, split equally among its genomes, so a species with thousands of
  genomes does not outvote its genus. **`"genome"`**: every genome votes 1. For a single leaf they agree.
  GTDB's *Pseudomonas* of release 214.1 becomes NCBI *P. aeruginosa* by genome weight and the genus
  *Pseudomonas* by leaf weight; *Escherichia* becomes the family *Enterobacteriaceae* by genome weight and
  the genus *Escherichia* by leaf weight.
- **`cap=False`** (default), **`True`** or **a ladder of ranks, coarse to fine** (`cap=("domain", "phylum", "class", "family")`): never return something finer than the source node. Both are
  placed on `omnitax.GTDB_RANKS` for `True`, or on your ladder (a node of another rank, such as a `clade`, by its nearest ancestor with
  a standard one) and a finer result is lifted to its nearest ancestor of a standard rank at most the
  source's. If the source or the result has no standard rank in its lineage nothing is capped (there is
  no mapping to invent).

multitax's own translation is `weight="genome", cap=True` (with `top=`). The
[benchmark](https://github.com/Abrinca/omnitax/blob/main/benchmarks/README.md) measures the four
combinations.

`threshold` (default **0.9**) is the share of the weight a node must strictly exceed; `top` is the
alternative rule, and giving both is a `ValueError`. 0.9 is the elbow of precision against resolution
in the [benchmark](https://github.com/Abrinca/omnitax/blob/main/benchmarks/README.md), and the default.
**Which value: naming or placing.** For *naming* (an answer you will print, where a wrong one is worse than a coarse one) keep **0.9**.
For *placing* novel genomes at the deepest defensible rank (nearest-taxon walks, where resolution is the point) use **0.8**: with
abstention (the default below) and leaving a whole species out, the genus is right 97.0 % of the time and found for 56.8 % of the species at 0.9, and
95.6 % / 65.8 % at 0.8 (family 97.5 / 68.6 against 96.7 / 75.3, order 97.8 / 76.5 against 97.2 / 82.0); 0.7 reaches 94.5 / 71.2 at the genus.
(Precision / recall per rank in the benchmark README.)

### Defaults per conversion

`translate` takes its `threshold` and `min_informative` from a table by (kind of the source, kind of the target), unless you pass them
(`omnitax.consensus.DEFAULTS`; `consensus` and any conversion that is not in it use `omnitax.consensus.FALLBACK`). `gtdb.defaults_for(ncbi)` tells what
applies:

```python
gtdb.defaults_for(ncbi)   # Defaults(threshold=0.9, min_informative=0.2)
ncbi.defaults_for(gtdb)   # Defaults(threshold=0.9, min_informative=0.2): the same values, never measured
```

The only measured conversion is **GTDB 232 → NCBI 2026-11** (bacteria and archaea, leave-one-species-out and leave-one-genome-out, 440 000 queries:
[benchmarks/](https://github.com/Abrinca/omnitax/tree/main/benchmarks), `translate_weights.py`); NCBI → GTDB and GTDB release → release use the same values, unmeasured.
`min_informative=False` turns abstention off, `None` means "from the table".

### Abstention: placeholders that say nothing below their rank

Genomes are often filed under placeholders: NCBI's "Xanthomonadaceae bacterium" is an informal species
(`specified_species` false) under a *family*, it says nothing about the genus. Counted as votes they count **against**
every lower rank: a GTDB genus whose members are 3 *Arenimonas* and 7 such placeholders gets the family at `threshold=0.9`, and
the class for GTDB's *Ruminococcoides*. So **`min_informative=f` is on by default, `0.2`** (`consensus`, `translate`; `--min-informative`
on the command line); **`min_informative=False`** (`--min-informative off`) turns it off, every vote counting against every node it is not below.
It belongs to `threshold`: **`top=` has no abstention** (it is a different rule) and ignores the parameter, without an error. `lca` is plain. The rule:

1. a vote on an informal species is lifted to its nearest formal ancestor (with `ranks=`, to its nearest ancestor of one of
   them: NCBI files these species under "unclassified X" nodes, which are no taxa);
2. when a node is judged, the votes on its **proper ancestors abstain** there: they are not in its total, and not against it. Votes
   in other branches still count against it;
3. the guard: the weight that did not abstain at a node must be at least `f` of *all* the weight, so that a single
   genome among 99 placeholders cannot name the genus alone (`f=0`: no guard).

```python
gtdb.translate("g__Arenimonas", ncbi, ranks=omnitax.GTDB_RANKS)                           # Arenimonas (genus), the default
gtdb.translate("g__Arenimonas", ncbi, ranks=omnitax.GTDB_RANKS, min_informative=False)     # Gammaproteobacteria (class): plain voting
p = gtdb.translate("g__Arenimonas", ncbi, details=True)
p.support, p.total, p.abstained        # 57.0, 58.0, 25.0: the weight at or below, that counted at the genus, that abstained
```

`details` shows the `support` and the informative `total` of the answer (so `share` is what the threshold was applied to) and the `abstained` weight
(`total + abstained` is all the weight). The [benchmark](https://github.com/Abrinca/omnitax/blob/main/benchmarks/README.md)
scores it against NCBI taxids with the truth lifted to its formal ancestor: at the same threshold abstention raises precision **and**
recall at every rank (leaving a species out, `threshold=0.9`: genus 95.0 % precision / 32.7 % recall without, 97.0 / 56.8 with `min_informative=0.2`;
family 95.8 / 42.2 against 97.5 / 68.6). The guard matters little on average (0.0 to 0.2 changes precision by under 0.1 point
and costs under 1 point of recall); 0.2 keeps the answers a fifth of the weight must stand behind. With `threshold=0.8` it
resolves about as deep as the old majority rule (0.5, a vote per genome: genus 86.9 / 67.8) with 95.6 / 65.8. With a node's votes on its
ancestors abstaining, votes for a node and for its own ancestor give the node (`consensus({"562": 1, "83333": 1})` is the strain, not the species):
pass `min_informative=False` when ancestors should count against.

Accessions are accepted raw everywhere (`GCF_000005845.2`, `RS_GCF_000005845.2`, any case):
`link`, `with_links`, `save` and the loaders turn them into keys (`omnitax.links.link_key`; for genomes `genome_key`:
upper case, without `RS_`/`GB_`, the version stays) and the stores only ever see keys. Ties of `threshold`
and `top` are broken the same way: the deeper node, then (for `threshold`) the heavier, then the smaller id.

### Details: the evidence behind an answer

`consensus(..., details=True)` and `translate(..., details=True)` return a `Placement` instead of the
taxon: `taxon` (or `None`), `support` (the weight at or below it), `total` (the voting weight; with
`min_informative` the weight that did not abstain at the answer), `share` (`support / total`), `votes`, every vote as
`(taxon, weight)`, heaviest first, and `abstained` (0 with `min_informative=False`).

```python
p = gtdb.translate("g__Escherichia", ncbi, details=True)   # support, total and the weights are rounded to 12 significant digits
p.taxon, p.share                       # Escherichia (genus), 0.97
[(t.name, round(w, 2)) for t, w in p.votes[:3]]    # the distribution over NCBI: multitax's translate(counts=True)
```

With `cap=True` or `ranks=` the support is that of the final taxon. Excluded and unknown nodes are not votes.

### Links: genomes, sequences, other taxonomies' ids

A **link** attaches a *key* to a node of a taxonomy; `translate` joins two taxonomies through the keys they share. Every link has a **kind**, which says what
its key is and how it is matched (one rule per kind, in `omnitax.links.match_link`):

| kind | key | matching |
|---|---|---|
| `genome` | an assembly accession, `GCF_000005845.2` (any case, `RS_`/`GB_` dropped) | the same accession; else the same version (`gca_gcf`: of the other database); else the one stored version of the number. Versions are different genomes, and so are `GCA_` and `GCF_` unless `gca_gcf=True` |
| `seq` | an INSDC sequence accession, with or without a region: `AB000278`, `A16379.1.1485` (SILVA's `acc.start.stop`) | the same key; else the same accession whatever the region, so an accession stands for its regions as a genome's number for its versions |
| a taxonomy kind (`ncbi`, `gbif`, ...) | the id in that taxonomy, `562` | the same key |

One is a match, several are *ambiguous* (several versions or regions, sources that disagree): `link()` says `None`, `links()` answers the list of stored candidates,
and `translate` lets such a key not vote.

```python
ncbi.link("GCF_000005845.2")                           # Linked(key, taxon, name, source, kind), or None; the kind is "genome" unless given
ncbi.links(["GCF_000005845.2", "GCA_000000001"])       # {key as given: Linked | [candidates]}, one batch
ncbi.link("GCF_000005845.2", gca_gcf=True)             # GCA_ and GCF_ of one number are one genome
silva.link("A16379.1.1485", "seq")                     # another kind: link(key, kind) and links(keys, kind)
silva.link("A16379", "seq")                            # an accession without its region finds the one stored region
ott.link("562", "ncbi")                                # the OTT node that carries the NCBI taxid 562
ncbi.link("12", "ncbi")                                # a taxonomy's own ids are links too (no rows stored): the node 12 was merged into, source "identity"
ncbi.link_kinds                                        # ("genome", "ncbi"): the kinds of its link sources, then its own
```

**Every taxonomy carries an implicit link `<its kind>:<id>` for each of its own nodes**, resolved through the aliases, so an id that was merged reaches its
current node. That is what lets an OTT-like taxonomy whose nodes list NCBI taxids (`("562", node, None, "ott:3.7.3/ncbi", "ncbi")`) translate to NCBI and back with
no NCBI links stored. A list of links is `(key, node[, name[, source[, kind[, attrs]]]])`, the kind `genome` unless given, and **a source has one kind** (a loader
with two kinds of keys uses two labels, `ott:3.7.3/ncbi` and `ott:3.7.3/gbif`). A key listed twice by one source (in the rows of a taxonomy, or in
`with_links`) is a `ValueError`.

#### Link sources

The links of a taxonomy can come from several sources, each with a label: `ncbi-assemblies`, `gtdb:232`, `taxonomy`
(a loader's own links; the default of `with_links(links, source=...)` too). They are all kept, and may disagree:

```python
ncbi = omnitax.open("taxonomies.sqlite", "ncbi")      # built with ncbi+assemblies+gtdb:232
ncbi.link_sources                                      # {"ncbi-assemblies": LinkSource(kind, links, provenance), "gtdb:232": ...}, in the order they were built
ncbi.link_sources["gtdb:232"].provenance["files"]      # the files its links came from; ncbi.provenance is the tree's
ncbi.link("GCF_000005845.2")                           # the sources agree: the Linked (its .source is the first)
ncbi.link("GCF_000005845.2")                           # they disagree: None; links() lists the candidates with their sources
ncbi.links(["GCF_000005845.2"])["GCF_000005845.2"]     # [Link(key, node, name, source, kind), ...]
ncbi.link("GCF_000005845.2", sources="gtdb:232")                      # only that source
ncbi.link("GCF_000005845.2", sources=["ncbi-assemblies", "gtdb:232"]) # the first source that has it wins
gtdb.translate("g__Escherichia", ncbi, other_sources="ncbi-assemblies") # `sources` is for gtdb, `other_sources` for ncbi
```

`translate` lets a key vote once, with the node of the first source that has it (the order of `sources`, else of
the build); this is the order to put the source you trust most first. `omnitax build` logs the links per source and
warns how many keys the sources put on different nodes.

The `name` of a link is the organism name of a genome, from NCBI's assembly summaries and GTDB's metadata (`ncbi_organism_name`).

#### Link attributes of the assembly summaries

A link also has `attrs`, one JSON dict of whatever else is known of it (`None` when nothing): a new field never needs a new column, and equal dicts are stored once (the `attrs` table
nodes use). The `ncbi-assemblies` source fills it from the columns of NCBI's assembly summaries that tell what *kind* of assembly a genome is (`na` and empty values are left out):

| attribute | values (examples) |
|---|---|
| `refseq_category` | `reference genome`, `representative genome` (absent: neither) |
| `assembly_level` | `Complete Genome`, `Chromosome`, `Scaffold`, `Contig` |
| `version_status` | `latest`, `replaced`, `suppressed` |
| `genome_rep` | `Full`, `Partial` |
| `assembly_type`, `group` | `haploid`, `diploid`, ...; `bacteria`, `archaea`, `fungi`, `viral`, `vertebrate_mammalian`, ... |
| `release_type`, `seq_rel_date` | `Major`, `Minor`, `Patch`; `2013-09-26` (when the sequence was released) |
| `relation_to_type_material`, `excluded_from_refseq` | `assembly from type material`, ...; the reasons NCBI excludes it from RefSeq (`genome length too large`, ...) |
| `asm_not_live_date` | when an assembly stopped being live, if it did |
| `species_taxid` | the taxid of its species (`int`), next to the link's node, which is its own taxid |

Not stored: the genome size, the GC content and the FTP path. They are different for every genome, so the file would grow by half (measured on the real build, with the summaries of RefSeq and GenBank, 4.6 million
links: 2.02 GB without attributes, 2.21 GB with these, 3.06 GB with sizes and GC, 3.79 GB with the path as well); NCBI Datasets and the FTP directory
(`genomes/all/GCF/000/005/845/GCF_000005845.2_*`) take the accession. A selection of genomes (what defines "a RefSeq database") is then a filter over the links, with no new API:

```python
# complete, latest, representative or reference genomes of RefSeq bacteria
chosen = [
    g.key for g in ncbi.store.rows().links
    if g.source == "ncbi-assemblies" and g.key.startswith("GCF_")
    and (a := g.attrs) and a.get("assembly_level") == "Complete Genome" and a.get("version_status") == "latest"
    and a.get("refseq_category") in ("reference genome", "representative genome") and a.get("group") == "bacteria"
]
ncbi.link("GCF_000005845.2").attrs    # {"refseq_category": "reference genome", "assembly_level": "Complete Genome", "version_status": "latest", ...}
```

(`Link.attrs` and `Linked.attrs` are the dicts; `store.links(kind, bases, attrs=False)` leaves them out, which a translation does.) Choosing sets of genomes, and the historical summaries,
are not part of omnitax yet.

**Translation through links.** `translate` uses every kind the two taxonomies share: a kind is shared when one has links of it and the other has links of it *or
is of that kind itself* (its ids are the keys). `via="ncbi"` (or a list) restricts it, a kind they do not share is a `ValueError`. A node that is its own key (an id link) means
every node of the source subtree holds a link: use `cap=` when an answer finer than the source node is unwanted.

**Links may carry old taxids.** Real NCBI assembly summaries and GTDB's metadata name taxids that NCBI has since merged
into another node, and some that it deleted. A link of a merged id is **resolved to the current node** when the taxonomy
is built or loaded (through a chain of merges, at most 100 steps; `omnitax.load("ncbi", assemblies=...)`,
`with_links`, `save`), so `ncbi.link("GCA_000000005.1").taxon` is the current node and you never see the old id. A link
of a **deleted** taxid, of an unknown one, or one that sits in a cycle of merges is **dropped**, silently, as if it was not
there (`omnitax.taxonomies(path)[...]["links"]` counts the links that were kept). (The same for the *keys* that are ids: a key `12` of kind `ncbi` is followed
to its current node when it is looked up, in the taxonomy that owns the ids.)

### Lineage strings

```python
ncbi["562"].lineage_string()          # "d__Bacteria;p__Pseudomonadota;...;g__Escherichia;s__Escherichia coli"
ncbi["562"].lineage_string(ranks=["genus", "species"], sep="|", prefixes=False)   # "Escherichia|Escherichia coli"
```

GTDB's format: one name per rank of `ranks` (default `GTDB_RANKS`), root first, a missing rank empty
(`g__`), the prefix the first letter of the rank (not doubled for names that carry it). The loaders parse
such strings, so GTDB lineage strings round-trip. `write(path, ["id", "lineage_string"])` writes the column.

### GTDB releases through representatives

multitax's `convert` places a clade of one GTDB release into another through the species
**representatives** of the source release. Here:

```python
old = omnitax.load("gtdb", "214.1", representatives=True)   # genomes: only the representatives (downloads the metadata too)
new = omnitax.load("gtdb", "232")
old.translate("g__Lactobacillus", new, details=True)        # the distribution of those genomes over 232
```

`representatives=True` keeps the whole tree and only the representative genomes of the taxonomy it
is loaded for (the target needs all of its genomes). multitax's `convert` returns the *set* of 232
nodes of the same rank; `details=True` gives the same set with weights (`votes`), and `translate`
the single consensus. With `omnitax build` it is `gtdb:214.1+representatives`.

### Your own sources

`load(kind, version, urls=[...])` downloads from your URLs instead of the defaults (as multitax's
`urls`); `files=` reads local files. `version` is then only a label.

### A nearest-taxon walk

With `ranks=`, `consensus` returns `None` when the result and its ancestors have none of the ranks.
That is the signal to try a larger clade:

```python
def place(gtdb_taxon, ncbi, gtdb):
    """The NCBI taxon, at a standard rank, of the smallest GTDB clade that agrees on one."""
    for clade in reversed(gtdb_taxon.lineage()):            # species, genus, family, ...
        hit = gtdb.translate(clade, ncbi, ranks=omnitax.GTDB_RANKS, formal=True)
        if hit is not None:
            return hit
    return None
```

## Annotating a table

`omnitax.annotate.annotate(tax, rows, column, by, add)` appends columns about taxa to rows (lists of strings), a batch at a time (so a server is asked once per batch),
as [`omnitax annotate`](../commands/annotate.md) does for a file:

```python
from omnitax.annotate import annotate

rows = [["sample1", "562"], ["sample2", "9606"]]
for row in annotate(ncbi, rows, column=1, by="id", add=("name", "genus", "lineage_string")):
    print(row)      # ['sample1', '562', 'Escherichia coli', 'Escherichia', 'd__Bacteria;p__;...;s__Escherichia coli']
```

`by` is `"id"`, `"name"` (exact, as `lookup`) or `"link"` (keys of the `kind=` given, genome accessions by default, with `sources=` and `gca_gcf=`); a value that names nothing, or
several taxa (`ambiguous="empty"`, or `"first"` for the best), gives empty cells and the count is logged when the rows are used up.

## Copies and exports

Taxonomies are read-only; these return new taxonomies, each **built into a temporary file of its own** (as `load` does): a copy costs a rebuild (seconds
for GTDB, about 90 s for NCBI), so batch your edits in one `apply`.

```python
small = ncbi.subset(["561"], descendants=True)      # nodes, their ancestors, optionally everything below
ncbi.prune(["2157"])                                # without Archaea (keep=True: the node stays, as a leaf)
ncbi.add("my_strain", parent="562", name="Mine", rank="strain", color="red")   # one rebuild each: for more, use apply
ncbi.remove("562")                                  # children and genomes move to the parent
ncbi.apply(nodes=[{"id": "my:a", "parent": "562", "name": "A"}, {"id": "my:b", "parent": "my:a"}], links=[{"key": "GCA_1.1", "node": "my:b"}], remove=["999"])  # many edits, one rebuild
ncbi.with_links(pairs)                              # more (key, node) pairs; kind genome unless given
ncbi.stats()                                        # nodes, leaves, ranks, leaf_ranks, aliases, genomes
small.write("tax.tsv", columns=["id", "rank", "name_lineage"], ranks=omnitax.GTDB_RANKS)
ncbi.apply("abrinca/")                                   # your own taxa on top (an overlay: nodes.tsv, links.tsv, remove.tsv; see Adding your own taxa)
gtdb.write_taxdump("gtdb-r232/")                       # nodes.dmp, names.dmp, merged.dmp, delnodes.dmp, taxid.map for Kraken2, KMCP, ganon, TaxonKit (see Taxdumps)
```

`write` columns: `id`, `parent`, `rank`, `name`, `lineage`, `name_lineage`, `rank_lineage`, `leaves`,
`children`; `.gz` paths are compressed. `small.save(path)` writes a taxonomy into a SQLite file.

## Files

```python
omnitax.taxonomies("taxonomies.sqlite")   # [{'label': 'ncbi:2026-11-26', 'nodes': ..., 'genomes': ..., 'built': ...}, ...]
tax = omnitax.open("taxonomies.sqlite", "ncbi")        # newest version of a kind
tax = omnitax.open("taxonomies.sqlite", "gtdb:232")    # a version; no name needs a file with just one taxonomy
tax.save("taxonomies.sqlite")                           # add (or replace) kind:version, all or nothing
tax.save("taxonomies.sqlite", fuzzy=False)             # without the word index (no fuzzy, substring or word-start search)
tax.close()                                             # or: with omnitax.open(...) as tax:
```

One file holds any number of taxonomies, so translation between them needs just one file. `save` of
a taxonomy that is already in the file replaces it in one transaction; a failed save leaves the
file as it was. Reads are thread safe. [Database layout](../reference/database.md).

A file that is not an omnitax file of this layout (another SQLite file, or one of another version) is refused by `open`,
`taxonomies`, `save` and the server with `omnitax.LayoutError`, a `ValueError` with `.path`, `.layout` (the layout found,
`None` for a file that is not omnitax's at all) and `.expected`; rebuild such a file with `omnitax build`.

## Connecting

```python
tax = omnitax.connect(db="taxonomies.sqlite")                   # a file, no server
tax = omnitax.connect(socket="/run/user/1000/omnitax.sock")     # a local server
tax = omnitax.connect(url="https://omnitax.example.org", taxonomy="gtdb:232")   # a remote one
tax = omnitax.connect()   # $OMNITAX_DB, else $OMNITAX_URL, else $OMNITAX_SOCKET, else the default socket
```

Give at most one of `db`, `url` and `socket`. Without any, the environment decides, in this order:
`$OMNITAX_DB`, `$OMNITAX_URL`, `$OMNITAX_SOCKET`, then `$XDG_RUNTIME_DIR/omnitax.sock`
(`/tmp/omnitax-$UID.sock` without it); an empty variable counts as unset. `taxonomy` (default
`$OMNITAX_TAXONOMY`) names the taxonomy as in `open`, and can be left out when there is only one.

- `timeout=` and `retries=` (how often a `429` or `503`, which a reverse proxy sends, is retried after its
  `Retry-After`) apply to servers. A server of another [API version](../reference/http-api.md#taxonomies)
  is refused with a clear error.
- `prefix="/taxonomy"` is the path the server's routes are mounted under, for a [server mounted in your own app](../commands/serve.md#mounting-into-your-own-app).
  On a socket it is the whole path; on a URL it comes **after** the URL's own path (`url="https://host/api", prefix="/taxonomy"`
  reaches `https://host/api/taxonomy`). Nothing else is needed: `connect` is the whole client.
- `taxonomy` falls back to `$OMNITAX_TAXONOMY` for every kind of address (a file, a URL, a socket, the default socket).
- `headers={"Authorization": "Bearer ..."}` is sent with every request to a server (streams and retries too) and replaces a default
  of the same name, `User-Agent` included (names are case-insensitive). It is for what sits in front of the server (a token, proxy
  credentials); omnitax does nothing else with it and keeps the values out of its errors.
- A remote taxonomy costs one request per batch, never one per node: `tax.many(ids)`,
  `tax.consensus(ids)` and `tax.lca(ids)` are a few requests however many ids they take (batches
  over the server's limit are split). Walking a tree node by node is slower than on a file; prefer
  the batched calls, or `tax.subset(...)` into a local taxonomy and work there.
- `omnitax.client.Client(url=...)` or `Client(socket=...)` is the HTTP transport and
  `omnitax.remote.RemoteStore` the store on top of it; `omnitax.sqlite.SqliteStore` is the file's.
  All implement the `Store` protocol of `omnitax.store`.  `omnitax.consensus` has the voting (`Placement`, `Defaults`) and `omnitax.links` the key rules.
