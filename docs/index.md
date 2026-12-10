# omnitax

<div class="omnitax-hero">
  <img class="omnitax-hero-logo replace-animated" src="img/omnitax-animated.svg" width="96" height="96" alt="omnitax logo">
  <p>Biological taxonomies (NCBI, GTDB and a few more) as Python objects, in one SQLite file or behind a small server, with a benchmarked way to translate between NCBI and GTDB.</p>
</div>

!!! warning "Please read first"
    omnitax was written with LLM coding agents and reviewed by a human. It is largely untested in practice: it has one real user so far ([sylphd](https://github.com/Abrinca/sylphd)). APIs may change before 1.0. It runs on Linux only for now. Check results on your own data before you rely on them.

```python
import omnitax

ncbi = omnitax.open("taxonomies.sqlite", "ncbi")
gtdb = omnitax.open("taxonomies.sqlite", "gtdb:232")

ncbi["562"].lineage_string()               # d__Bacteria;p__Pseudomonadota;...;s__Escherichia coli
gtdb.translate("g__Escherichia", ncbi)     # the NCBI node that holds the same genomes
```

## Goals

1. **Many taxonomies, handled the same way**: download, parse, one set of Python objects, conversion, export to standard formats. "All taxonomies" is not the aim; the common ones for microbiome work, and a pattern to add more, is.
2. **One API, several backends**: a SQLite file, or a server on a Unix socket or HTTP, with the same answers.
3. **Benchmarked translation between taxonomies**, with the method and results published. NCBI ↔ GTDB first.
4. **Taxonomies you can change**: your own taxa in a small overlay SQLite file (with JSON export and import), mounted live over a read-only taxonomy or materialised into a single file, and checked again on every new release.
5. **Reproducibility**: dated, checksummed snapshots of several taxonomies and versions in one file.

## What works today

- **Taxonomies.** NCBI (the current dump, or any monthly archive since 2018-12), GTDB releases 80 to 232, SILVA, Greengenes2, Open Tree, custom tables, and taxdump files (gtdb-taxdump, ictv-taxdump, TaxonKit output). SILVA, Greengenes2 and Open Tree load the real files but have had little more checking than that.
- **Questions.** Lineages with rank slots, LCA, consensus, exact and fuzzy name search, subsets, edits, export as a taxdump or a table.
- **Translation.** NCBI ↔ GTDB through shared genome accessions. Measured, for bacteria and archaea: GTDB 232 → NCBI, NCBI → GTDB and one GTDB release into another. See [Translation between taxonomies](guides/translation.md).
- **Edits that survive updates.** Your own taxa as an [overlay](guides/overlays.md).
- **Backends.** A file, a [server](commands/serve.md) with a [documented HTTP API](reference/http-api.md), and a [command line](commands/build.md).

## What does not work yet

SILVA translates to NCBI when you attach its sequence links (`silva_seq_links` and `ena_seq_links`, SSU 138.2) and to GTDB when you attach GTDB's SSU hits (`gtdb_silva_links`); Open Tree translates to NCBI when you attach its `sourceinfo` taxid links (`ott_ncbi_links`), and has no links to anything else. `load` and `omnitax build` do not attach these link helpers automatically. Greengenes2 cannot be translated to anything, because no loader makes links for it. Not supported: native ICTV, GBIF, Catalogue of Life, UNITE, PR2, LTP, RDP, BOLD. Export is a taxdump or a table; there is no Newick or QIIME-style output. Linux only. The [roadmap](https://github.com/Abrinca/omnitax/blob/main/ROADMAP.md) lists what is planned.

## Where to go next

- [Install](install.md) and the [Quick start](quickstart.md).
- [How omnitax differs](project/comparison.md) from TaxonKit, ETE, taxopy, multitax, gtdb-taxdump, gtdb_to_taxdump and get-tax-info. Some of them are the better choice for some jobs.
- [Design](project/design.md): how the layers fit together.

## Where it comes from

omnitax began as the NCBI taxonomy code of [sylphd](https://github.com/Abrinca/sylphd) and grew into a library. It owes a lot to others:

- [multitax](https://github.com/pirovc/multitax) (MIT): the source URLs and file formats, and the inspiration.
- [get-tax-info](https://github.com/MrTomRod/get-tax-info): an earlier tool that loads NCBI's taxdump into SQLite.
- [TaxonKit](https://github.com/shenwei356/taxonkit) (MIT): the recipe for taxids of taxonomies that have none.
- [gtdb-taxdump](https://github.com/shenwei356/gtdb-taxdump): the published taxdumps that omnitax's output is checked against.
