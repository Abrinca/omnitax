# Fixtures from multitax

Minimal real-format extracts taken from the test data of
[multitax](https://github.com/pirovc/multitax) (MIT License, Copyright (c) 2026 Vitor C. Piro),
used here to exercise omnitax's loaders and algorithms on quirks of real files.

| file | origin |
|---|---|
| `ncbi/` | `ncbi.tar.gz`: taxdump extract with `includes` names, merged ids, clades and unranked leaves |
| `ott/` | `ott.tgz`: Open Tree extract (forwards, synonyms, `no rank - terminal`) |
| `silva.txt` | `silva.txt.gz` |
| `unit_tree.tsv` | `custom_unit_test.tsv.gz`: 14 nodes, leaves at mixed depth, ranks skipped on some branches |
| `custom_ncbi_lineages.tsv`, `custom_gtdb_lineages.tsv` | `custom.tsv.gz`, `custom2.tsv.gz`: two custom files that together form one tree (the second hangs below id `1`); the second also holds genome rows |
| `gtdb/ar_taxonomy.tsv`, `gtdb/bac_taxonomy.tsv` | `gtdb_ar.tsv.gz`, `gtdb_bac.tsv.gz` (GB_/RS_ accession prefixes, `_A` suffixes, one name at several ranks) |
| `gtdb/links.tsv` | `gtdb_acc_rep_lin_ncbi.tsv.gz`: accession, representative, GTDB lineage, NCBI taxid |
| `gtdb/links_taxonomy.tsv` | columns 1 and 3 of `links.tsv`, in the layout of GTDB's taxonomy files |
| `gtdb/v1_*`, `gtdb/v2_*` | columns of `gtdb_v1_acc_rep_lin_ncbi.tsv.gz` and `gtdb_v2_acc_rep_lin_ncbi.tsv.gz`: a taxonomy file (accession, lineage) and a metadata file (`accession`, `gtdb_representative`) per release |

In `gtdb/v1_taxonomy.tsv` and `gtdb/v2_taxonomy.tsv` the species below `g__GG` and `g__GGG` were renamed (`s__GG H`, `s__GGG 1 H`, ...): omnitax ids are the rank-prefixed names, which are unique in real GTDB releases, whereas the original fixture reuses `s__H` under several genera.
