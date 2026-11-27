# How omnitax differs

Other tools do parts of this job, and several do their part better or have been used by many more people. This page says what each one does and where omnitax takes a different path. It is based on each project's own README and docs as of November 2026. If something here is out of date or unfair, please open an issue.

omnitax has not been compared with any of these on speed or accuracy, except for the multitax consensus rule, which is part of the [translation benchmark](../guides/translation.md#multitaxs-rule).

| Tool | What it is | Does well | omnitax differs by |
|---|---|---|---|
| [TaxonKit](https://github.com/shenwei356/taxonkit) | Go command line for the NCBI taxonomy (MIT) | Fast, static binaries for Linux, macOS and Windows, mature, many commands, `create-taxdump`, `taxid-changelog`, CAMI tools | A Python library with a database file and a server |
| [ETE](https://github.com/etetoolkit/ete) (ete3, ete4) | Python toolkit for trees (GPL-3.0) | Tree visualisation, phylogenetics, NCBI and GTDB taxonomy modules | Taxonomy only, many taxonomies, no trees or plots |
| [taxopy](https://github.com/apcamargo/taxopy) | Python, NCBI-format taxonomies (GPL-3.0) | Small, simple, LCA and weighted majority vote, optional fuzzy name search | A file or server instead of in-memory dicts; translation; abstention |
| [multitax](https://github.com/pirovc/multitax) | Python, several taxonomies, in memory (MIT) | A simple API, no database, years of use, GTDB ↔ NCBI translation | A SQLite file and a server; links; abstention; provenance; overlays |
| [gtdb-taxdump](https://github.com/shenwei356/gtdb-taxdump) | Published taxdumps of every GTDB release | Release history: merged and deleted ids across releases, a changelog | Builds a taxdump itself from one release, without the history |
| [gtdb_to_taxdump](https://github.com/nick-youngblut/gtdb_to_taxdump) | Python scripts: GTDB → taxdump, NCBI ↔ GTDB map | Mapping by homogeneity of the genomes' lineages | Different treatment of placeholders; benchmarked; stable ids |
| [get-tax-info](https://github.com/MrTomRod/get-tax-info) | Python, NCBI dump into SQLite (MIT) | Simple lookups, BUSCO dataset mapping | Several taxonomies, translation, server |

## TaxonKit

TaxonKit is the mature tool for NCBI taxonomy work on the command line. It is a single binary with no dependencies, it reads the taxdump files directly, and its README gives most operations as 2 to 10 seconds. It has `lineage`, `reformat` (lineages in chosen ranks), `name2taxid`, `filter`, `lca`, `list`, `taxid-changelog` (what changed between NCBI dumps, including reused taxids), `profile2cami` and `cami-filter`. Use it for shell pipelines and when you want something other people know. [pytaxonkit](https://github.com/bioforensics/pytaxonkit) calls it from Python.

omnitax is a Python library with a SQLite file behind it, and the same API can go through a server. It reads and writes the taxdump format, so it works with TaxonKit's output and the other way round. It has no `taxid-changelog` command (`omnitax diff` compares two versions built into one file; it does not have the changelog's history), no CAMI commands and no `reformat2`. It is not a replacement.

## ETE

ETE (ete3, ete4) is a toolkit for trees: Newick and Nexus, visualisation, comparing trees, phylogenetic functions. Its NCBI and GTDB taxonomy modules (`NCBITaxa`, `GTDBTaxa`) are a convenient way to put a taxonomy onto a tree. If you want to draw or analyse a tree, use ETE. omnitax has no tree objects, no Newick and no plots. It answers questions about a taxonomy as such.

## taxopy

taxopy keeps an NCBI-format taxonomy in memory and offers lineages, LCA, a majority vote with weights and a stringency (`find_majority_vote`, default 0.5, with an `agreement` value), and name search with an optional fuzzy mode. It can load a custom taxdump from a URL, such as gtdb-taxdump. It is small and does one thing. omnitax has the same kind of majority vote, with the abstention rule and a measured default on top, and the data lives in a file or on a server, not in the process.

## multitax

multitax is the closest relative, and omnitax started from its ideas. It handles NCBI, GTDB, SILVA, Greengenes, Open Tree and custom tables, parsed into memory and then usable offline, with one set of commands. It translates between NCBI and GTDB, and converts between GTDB versions through species representatives. Its API is simple, it needs no database, and it has been in use for years. The formats, the source URLs and the version lists of omnitax's loaders follow multitax.

Where omnitax differs:

- **Storage.** A SQLite file (and a server with the same answers) instead of Python objects, so several taxonomies and versions can sit in one file and be opened in milliseconds.
- **Keys and links.** Translation goes through *links*: genome accessions today, with sequence accessions and other taxonomies' ids in the design. multitax translates through the genomes of GTDB's metadata.
- **Translation rule.** multitax takes the lowest common ancestor of the most common target nodes (`top_perc`). omnitax's default is a vote with a threshold, one vote per source species, and abstention for placeholders. The `top=` rule is available for comparison and was [benchmarked](../guides/translation.md#multitaxs-rule); the benchmark scores omnitax's implementation, not multitax.
- **Provenance and overlays.** Dated, checksummed source files are recorded in the file, and changes can be kept as data and applied again to each new release. multitax's `add` and `remove` map to one call, `apply(nodes=..., links=..., remove=...)`, which edits a copy and checks all rows first; multitax's `filter` and `prune` are `subset` and `prune`.

multitax has fewer moving parts and more years of use. It covers translations (GTDB to SILVA and others) that omnitax does not.

## gtdb-taxdump and TaxonKit `create-taxdump`

TaxonKit's `create-taxdump` makes an NCBI-style taxdump from any taxonomy, with ids that are a hash of rank and name, so that they are the same from run to run. gtdb-taxdump is its output for every GTDB release (and ictv-taxdump for ICTV), published as downloads. Given the previous release it also keeps the merged and deleted ids, and a changelog tracks what happened to every taxid. That history is the main thing omnitax does not have: it knows only the releases it was given, and writes empty `merged.dmp` and `delnodes.dmp` for GTDB. (`gtdb:232+aliases:226` derives aliases of old names from shared genomes for `status`, `lookup` and `diff`, but they are not written to `merged.dmp`.)

omnitax uses TaxonKit's id recipe. For GTDB r232 the `nodes.dmp`, `names.dmp` and `taxid.map` it writes are byte for byte those of the published gtdb-taxdump (see [Taxdumps](../guides/taxdump.md)). It can also read these dumps as a taxonomy. If you need GTDB taxdumps for Kraken2 or KMCP, download gtdb-taxdump unless you want something that [`create-taxdump`](https://bioinf.shenwei.me/taxonkit/usage/#create-taxdump) does not give you.

## gtdb_to_taxdump

gtdb_to_taxdump converts GTDB lineages to a taxdump with arbitrary ids that change between runs (its README says so and points to gtdb-taxdump). Its `ncbi-gtdb_map.py` maps taxa between NCBI and GTDB in either direction through the GTDB metadata table. From reading the script: for a query it takes the genomes below the node (a random sample of at most 100), finds the target lineage of each, and keeps the deepest node that at least 0.90 of them share (`--fraction`), or says "unclassified". A genome with no name at a rank gets a placeholder node of its own, so placeholders never agree with each other. That is close to omnitax's threshold rule without abstention, with the threshold fixed at 0.9 and a subsample. It also filters genomes by CheckM completeness (50 %) and contamination (5 %).

omnitax was not compared with this script. It adds weights per species, abstention for placeholders, a measured guard, and a choice of threshold. It does not filter by genome quality.

## get-tax-info

get-tax-info loads NCBI's `names.dmp` and `nodes.dmp` into SQLite for quick lookups, and maps taxids to BUSCO lineage datasets. Its README suggests that most people use ete4's NCBI module instead. omnitax goes the same way, a taxonomy dump in a SQLite file, and widens it to several taxonomies, translation and a server. The BUSCO mapping is not in omnitax.

## sylphd

[sylphd](https://github.com/Abrinca/sylphd) is where omnitax came from: its NCBI taxonomy code, and the nearest-taxon walk behind the GlobDB example, were moved into a library. sylphd is still the only real user.

## Which to use

- Shell pipelines and NCBI-only work: TaxonKit.
- Trees: ETE.
- A small script that needs an LCA from NCBI ids: taxopy or omnitax.
- Several taxonomies in Python, in memory, with GTDB ↔ NCBI translation: multitax.
- The history of GTDB taxids: gtdb-taxdump.
- Several taxonomies in one file or behind a server, translation with abstention, or edits kept across updates: omnitax, knowing that it is new and little tested.
