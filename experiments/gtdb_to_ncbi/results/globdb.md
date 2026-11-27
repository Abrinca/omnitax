## The nearest NCBI taxon of 146,310 GlobDB genomes

Each genome walks the GTDB clades of its lineage from the species upwards and takes the first clade that `gtdb.translate(clade, ncbi, ...)` places (208,925 distinct clades, each translated once per setting). Rank of the answer, in genomes; there is no truth, so this is a distribution, not an accuracy.

| setting | domain | kingdom | phylum | class | order | family | genus | species | of these, informal species | no answer | order or finer |
|---|---|---|---|---|---|---|---|---|---|---|---|
| old: threshold 0.5, genome weights, no abstention | 8,435 | 0 | 9,998 | 17,119 | 22,718 | 22,055 | 21,958 | 44,027 | 40,537 | 0 | 110,758 |
| leaf, threshold 0.9, no abstention | 26,763 | 0 | 38,926 | 37,539 | 16,490 | 11,334 | 9,771 | 5,487 | 5,238 | 0 | 43,082 |
| abstention 0.9, guard 0 | 23,194 | 0 | 17,105 | 22,574 | 24,129 | 28,911 | 27,110 | 3,287 | 0 | 0 | 83,437 |
| abstention 0.9, guard 0.2, no cap (previous default) | 23,280 | 0 | 17,967 | 23,751 | 26,274 | 27,324 | 26,688 | 1,026 | 0 | 0 | 81,312 |
| abstention 0.9, guard 0.3, cap (default) | 23,410 | 0 | 18,574 | 24,587 | 27,944 | 26,384 | 25,411 | 0 | 0 | 0 | 79,739 |
| abstention 0.9, guard 0.5 | 23,710 | 0 | 19,876 | 26,814 | 27,191 | 26,617 | 21,609 | 493 | 0 | 0 | 75,910 |
| abstention 0.8, guard 0.2 | 17,725 | 0 | 16,773 | 18,501 | 27,668 | 29,780 | 34,710 | 1,153 | 0 | 0 | 93,311 |
| abstention 0.8, guard 0.3, cap | 17,855 | 0 | 17,504 | 19,516 | 29,591 | 29,668 | 32,176 | 0 | 0 | 0 | 91,435 |
| abstention 0.7, guard 0.2 | 12,610 | 0 | 16,387 | 16,653 | 28,146 | 32,071 | 38,678 | 1,765 | 0 | 0 | 100,660 |
| abstention 0.5, guard 0.2 | 4,448 | 0 | 15,322 | 15,594 | 22,059 | 38,090 | 47,600 | 3,197 | 0 | 0 | 110,946 |
| default, with kingdom in the ladder (not measured against a truth) | 14,236 | 9,174 | 18,574 | 24,587 | 27,944 | 26,384 | 25,411 | 0 | 0 | 0 | 79,739 |

Runtime 110 s on 12 processes.  Inputs:

```json
{
 "lineages": {
  "taxonomy": "GlobDB_r232",
  "origin": "https://fileshare.lisc.univie.ac.at/globdb/globdb_r232/globdb_r232_taxonomy.tsv.gz",
  "md5 of that file": "7dd4a6b2c3bc3c7727118b3f772f7a4e",
  "rows": 346233,
  "keys": 146310,
  "database": {
   "built": "2026-11-27T08:01:07+00:00",
   "release": "232",
   "sylphd_version": "0.8.0"
  }
 },
 "gtdb": "Taxonomy(gtdb:232)",
 "ncbi": "Taxonomy(ncbi:2026-11-26)",
 "omnitax file": "tax.sqlite",
 "gtdb files": [
  {
   "source": "https://data.gtdb.ecogenomic.org/releases/release232/232.0/ar53_taxonomy_r232.tsv.gz",
   "size": 311583,
   "sha256": "53c71cf120662c527ade15fa3994550f0012fdc0f37b2f32b0ca0eaa17424f84",
   "verified": null,
   "modified": "2026-11-26"
  },
  {
   "source": "https://data.gtdb.ecogenomic.org/releases/release232/232.0/bac120_taxonomy_r232.tsv.gz",
   "size": 9886191,
   "sha256": "d565d92730db443cd394a4b685ea682fe3691a3a1da3713804bbef2025d2cc71",
   "verified": null,
   "modified": "2026-11-26"
  }
 ],
 "ncbi files": [
  {
   "source": "https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/new_taxdump/new_taxdump.tar.gz",
   "size": 163709418,
   "sha256": "0c6b78569e043544d0cc73efc5a54f0480c84013d710c8a40dd873ecb0a10dd9",
   "verified": null,
   "modified": "2026-11-26"
  }
 ],
 "lineages file": {
  "file": "meta-globdb-r232-omnitax.sqlite",
  "source": null,
  "size": 312909824,
  "modified": "2026-11-27",
  "sha256": "eb65027e2c76ed6951595104ddfa8081d3643d9d6cdb1109f95fcb393592428c"
 }
}
```
