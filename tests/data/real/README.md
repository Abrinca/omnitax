# Real-data test subsets

Small, consistent cuts of the real sources, made by `scripts/make_test_data.py` (standard library only; `uv run python scripts/make_test_data.py --cache DIR`) and
used by `tests/test_real_data.py`, which builds every loader from them offline. Made on 2026-11-26; the full files are not in the repository.

Every subset is closed under ancestors, every link points at a node that is there, merged and deleted ids are the real ones. What is kept: the genomes of
GTDB r232 clades (`CLADES` in the script: all of Arenimonas, Aenigmatarchaeales, UBA920, Micavibrio and Thiolapillus, up to two or three genomes of each species of
the big ones: Escherichia, Pseudomonas, Ruminococcoides, a hundred species of Woesearchaeales and forty of Micavibrionaceae), their NCBI taxids with all ancestors, the taxa
of `NAMES` (Escherichia coli and K-12, Pseudomonas, Morus (a homonym), Homo sapiens, Saccharomyces cerevisiae, SARS-CoV-2, ...), informal species ("Escherichia sp. X") of
the placeholder-heavy genera and families, the three uninformative nodes, the merged ids that point at kept taxa (and a few chains), some deleted ids, and the
assembly summary rows of the genomes. A translation computed on a subset can differ from one on the full data, which has many more genomes per clade: the tests
assert what the subset implies (with the reasons in the test) and where the full data answers the same, say so.

## Sources (the full files)

| what | url | bytes | sha256 |
|---|---|---|---|
| NCBI new_taxdump | https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/new_taxdump/new_taxdump.tar.gz | 163,709,418 | `0c6b78569e043544d0cc73efc5a54f0480c84013d710c8a40dd873ecb0a10dd9` |
| NCBI RefSeq assembly summary | https://ftp.ncbi.nlm.nih.gov/genomes/refseq/assembly_summary_refseq.txt | 256,080,920 | `9b94407e29a0b29a70cedd4b7112ce79af2ae6449105c71e165f8e29bb053816` |
| NCBI GenBank assembly summary | https://ftp.ncbi.nlm.nih.gov/genomes/genbank/assembly_summary_genbank.txt | 1,856,907,493 | `c53f8be6396693cbfa5c6073f8e5c54611bd24f4cdcf64d48b63154a15caa528` |
| GTDB r232 ar53 taxonomy | https://data.gtdb.ecogenomic.org/releases/release232/232.0/ar53_taxonomy_r232.tsv.gz | 311,583 | `53c71cf120662c527ade15fa3994550f0012fdc0f37b2f32b0ca0eaa17424f84` |
| GTDB r232 ar53 metadata | https://data.gtdb.ecogenomic.org/releases/release232/232.0/ar53_metadata_r232.tsv.gz | 7,015,869 | `d6ddc0f95d269a6e31af8329e0c3c2af0d90d5dad48f5b3e9d820f340951d8c3` |
| GTDB r232 bac120 taxonomy | https://data.gtdb.ecogenomic.org/releases/release232/232.0/bac120_taxonomy_r232.tsv.gz | 9,886,191 | `d565d92730db443cd394a4b685ea682fe3691a3a1da3713804bbef2025d2cc71` |
| GTDB r232 bac120 metadata | https://data.gtdb.ecogenomic.org/releases/release232/232.0/bac120_metadata_r232.tsv.gz | 289,043,801 | `1650d3164666e5839c20ee15d82511909a5bbd5269035a7b564b9048dd777893` |
| GTDB r226 ar53 taxonomy | https://data.gtdb.ecogenomic.org/releases/release226/226.0/ar53_taxonomy_r226.tsv.gz | 227,138 | `4ea492ea290772583348af67a87e98444759b51d8106d8f5adcfe2d57335e6c3` |
| GTDB r226 ar53 metadata | https://data.gtdb.ecogenomic.org/releases/release226/226.0/ar53_metadata_r226.tsv.gz | 5,673,200 | `f12310f223e6dd27dc942379de1cfbeec5ebd2b917786cf2ce28695555eab6e5` |
| GTDB r226 bac120 taxonomy | https://data.gtdb.ecogenomic.org/releases/release226/226.0/bac120_taxonomy_r226.tsv.gz | 7,607,942 | `a54d30b1deb505e813cb754f4298a225687df3cd882675cad7b53796d1429ebc` |
| GTDB r226 bac120 metadata | https://data.gtdb.ecogenomic.org/releases/release226/226.0/bac120_metadata_r226.tsv.gz | 235,663,508 | `45f1614aff80c19752860880b47b3cdeb66def8ff66dc106909b28bb2bd9bcbf` |
| SILVA 138.2 SSU taxonomy | https://www.arb-silva.de/fileadmin/silva_databases/release_138_2/Exports/taxonomy/tax_slv_ssu_138.2.txt.gz | 210,848 | `847c794b0a3a5f4e66ca09682f349d28e96e44e5069a29bb4f358ae804169d42` |
| Greengenes2 2024.09 taxonomy | https://ftp.microbio.me/greengenes_release/2024.09/2024.09.taxonomy.id.tsv.gz | 101,742,871 | `71fadae6a20455fa9a452e70115b53b69c940b6addd3f175b3ee047e6442f1c0` |
| Open Tree Taxonomy 3.7.3 | https://files.opentreeoflife.org/ott/ott3.7.3/ott3.7.3.tgz | 111,278,327 | `7603aeb68ff45749773b4885811b1280d057f8c178b93bd903849fb7f237dfb3` |
| ictv-taxdump v40.1.0 | https://github.com/shenwei356/ictv-taxdump/releases/download/v40.1.0/ictv-taxdump.tar.gz | 539,093 | `60d5636ed4fd6b349cdaff7e5397596ed62247d39b738d2ed3a8eaed3302ab26` |
| gtdb-taxdump R232 | https://github.com/shenwei356/gtdb-taxdump/releases/download/v0.7.0/gtdb-taxdump-R232.tar.gz | 33,693,736 | `090dc29b6e96261aef7f97e5b7a776298d26bff84f586ac1d651c6bc78eb6034` |

## Licences

| source | licence |
|---|---|
| NCBI taxonomy and assembly summaries | no restrictions by NCBI, "NCBI itself places no restrictions on the use or distribution of the data"; submitters of the original data may claim rights NCBI cannot assess (https://www.ncbi.nlm.nih.gov/home/about/policies/) |
| GTDB | CC BY-SA 4.0, share-alike (https://gtdb.ecogenomic.org/licenses) |
| SILVA | CC BY 4.0 (https://www.arb-silva.de/silva-license-information/) |
| Greengenes2 | BSD 3-clause, "the data are released under a BSD-3 clause license" (McDonald et al., Nature Biotechnology 42:715, 2024; also `00LICENSE` of https://ftp.microbio.me/greengenes_release/2024.09/) |
| Open Tree Taxonomy (OTT) | CC0 "where not limited by pre-existing terms of use" (https://tree.opentreeoflife.org/about/licenses); OTT merges NCBI, GBIF, IRMNG, SILVA and others and says it uses only limited information of them (its release notes) |
| ictv-taxdump | MIT for the builder (https://github.com/shenwei356/ictv-taxdump); the ICTV taxonomy it holds is CC BY 4.0 (https://ictv.global/msl) |
| gtdb-taxdump | MIT for the builder (https://github.com/shenwei356/gtdb-taxdump), of GTDB data under CC BY-SA 4.0 |

The subsets are redistributed under the licences of their sources: attribution for all of them (SILVA, GTDB, ICTV, Greengenes2, OTT's sources), and GTDB's share-alike for the GTDB and gtdb-taxdump files.

## Files (226,780 bytes)

| file | bytes |
|---|---|
| `greengenes/2024.09.taxonomy.id.tsv.gz` | 1,961 |
| `gtdb/gtdb-taxdump-r232-slice.tar.gz` | 52,311 |
| `gtdb/r226/ar53_metadata_r226.tsv.gz` | 1,665 |
| `gtdb/r226/ar53_taxonomy_r226.tsv.gz` | 1,255 |
| `gtdb/r226/bac120_metadata_r226.tsv.gz` | 9,862 |
| `gtdb/r226/bac120_taxonomy_r226.tsv.gz` | 6,556 |
| `gtdb/r232/ar53_metadata_r232.tsv.gz` | 3,015 |
| `gtdb/r232/ar53_taxonomy_r232.tsv.gz` | 2,469 |
| `gtdb/r232/bac120_metadata_r232.tsv.gz` | 13,731 |
| `gtdb/r232/bac120_taxonomy_r232.tsv.gz` | 9,499 |
| `ictv/ictv-taxdump.tar.gz` | 771 |
| `ncbi/assembly_summary_genbank.txt.gz` | 68,981 |
| `ncbi/assembly_summary_refseq.txt.gz` | 14,484 |
| `ncbi/new_taxdump.tar.gz` | 21,240 |
| `ncbi/taxonkit-reformat-v0.20.0.tsv.gz` | 5,751 |
| `ott/ott3.7.3.tgz` | 9,443 |
| `silva/tax_slv_ssu_138.2.txt.gz` | 3,786 |

## What is in them

* GTDB r232 genomes: 922
* GTDB r226 genomes (the same ones, where r226 has them): 610
* assembly summary rows (RefSeq and GenBank): 1049
* NCBI nodes / merged ids / deleted ids: 461 / 61 / 26
* SILVA 138.2 rows: 386
* Greengenes2 2024.09 features: 240
* OTT 3.7.3 taxa: 193
* ictv-taxdump taxa: 23

* GTDB metadata files are reduced to the columns the loaders read (`accession`, `gtdb_representative`, `gtdb_taxonomy`, `ncbi_taxid`, `ncbi_organism_name`).
* `gtdb/gtdb-taxdump-r232-slice.tar.gz` is the real gtdb-taxdump R232 (`nodes.dmp`, `names.dmp`, `taxid.map`) restricted to the genomes above and their ancestors: the taxids that
  `Taxonomy.write_taxdump` has to reproduce for the same taxa.
* The NCBI dump keeps the modification time of the real one (the dump's date is the version of the taxonomy); the assembly summaries are the whole rows, plain text once unzipped.
* `ncbi/taxonkit-reformat-v0.20.0.tsv.gz` is TaxonKit v0.20.0's `reformat -I 1 -F -T -P -f "{d};{p};{c};{o};{f};{g};{s}"` of every node of the NCBI subset (id, tab, text), run on `omnitax export-taxdump` of it;
  `scripts/make_taxonkit_fixture.py --taxonkit PATH` makes it. `tests/test_real_data.py` compares `lineage_string(fill=True)` with it. It is not made by `make_test_data.py`.
* SILVA's `taxmap` files are not here: omnitax does not read them yet.
