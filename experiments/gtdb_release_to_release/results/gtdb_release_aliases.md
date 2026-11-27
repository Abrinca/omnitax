## GTDB release → release: aliases ("the old name now means X")

The rule and its criterion are in the summary.  Coverage is nothing hidden, threshold 0.9, leaf weights, `cap=True` for the alias.

### GTDB 214.1 → 232

| rank | nodes of the old release | no shared genome | name exists, same node is the answer | name exists, another node of the rank is the answer (changed meaning) | name exists, answer higher or none | name gone: alias possible | name gone: unresolved |
|---|---|---|---|---|---|---|---|
| species | 85205 | 3793 | 68502 | 90 | 1000 | 11643 | 177 |
| genus | 20739 | 390 | 18420 | 59 | 384 | 1452 | 34 |
| family | 4814 | 59 | 4216 | 10 | 84 | 433 | 12 |
| order | 1802 | 16 | 1509 | 1 | 48 | 224 | 4 |
| class | 553 | 2 | 444 | 0 | 15 | 90 | 2 |
| phylum | 202 | 1 | 125 | 0 | 7 | 66 | 3 |
| domain | 2 | 0 | 2 | 0 | 0 | 0 | 0 |
| all ranks | 113317 | 4261 | 93218 | 160 | 1538 | 13908 | 232 |

#### GTDB 214.1 → 232: aliases by leave-out

Old nodes whose name is not a node of 232, with at least the given number of shared genomes; one genome hidden at a time (up to 10 per node), alias from the rest (`cap=True`, leaf weights, a node of the node's own rank).  *derived*: share of the hidden-genome queries that give an alias; *precision*: share of those whose alias is the hidden genome's node of that rank.

| at least shared genomes | threshold | A: derived % | A: precision % | B: derived % | B: precision % |
|---|---|---|---|---|---|
| 2 | 0.5 | 99.2 | 97.89 | 98.8 | 98.69 |
| 2 | 0.7 | 97.7 | 98.59 | 97.4 | 99.14 |
| 2 | 0.8 | 96.4 | 98.91 | 96.8 | 99.35 |
| 2 | 0.9 | 94.6 | 99.07 | 96.5 | 99.38 |
| 2 | 1.0 | 93.1 | 99.21 | 95.8 | 99.42 |
| 3 | 0.5 | 99.1 | 98.02 | 98.5 | 98.79 |
| 3 | 0.7 | 97.2 | 98.86 | 96.9 | 99.33 |
| 3 | 0.8 | 95.8 | 99.25 | 96.2 | 99.59 |
| 3 | 0.9 | 93.7 | 99.44 | 95.8 | 99.64 |
| 3 | 1.0 | 91.8 | 99.62 | 95.0 | 99.68 |
| 5 | 0.5 | 99.2 | 97.99 | 98.6 | 98.87 |
| 5 | 0.7 | 97.4 | 98.76 | 96.8 | 99.40 |
| 5 | 0.8 | 95.6 | 99.24 | 96.0 | 99.74 |
| 5 | 0.9 | 92.9 | 99.49 | 95.4 | 99.79 |
| 5 | 1.0 | 90.5 | 99.72 | 94.4 | 99.85 |
| 10 | 0.5 | 99.6 | 98.14 | 98.4 | 98.85 |
| 10 | 0.7 | 97.7 | 98.82 | 96.1 | 99.50 |
| 10 | 0.8 | 96.4 | 99.16 | 95.5 | 99.79 |
| 10 | 0.9 | 92.5 | 99.44 | 94.9 | 99.81 |
| 10 | 1.0 | 88.9 | 99.80 | 93.3 | 99.90 |

Per rank (at least two shared genomes):

| rank | threshold | hidden-genome queries | derived % | precision % |
|---|---|---|---|---|
| species | 0.7 | 17119 | 97.5 | 98.52 |
| species | 0.9 | 17119 | 95.2 | 98.99 |
| genus | 0.7 | 5656 | 97.3 | 99.51 |
| genus | 0.9 | 5656 | 96.0 | 99.65 |
| family | 0.7 | 2040 | 98.1 | 99.25 |
| family | 0.9 | 2040 | 95.8 | 99.54 |
| order | 0.7 | 1304 | 98.1 | 99.69 |
| order | 0.9 | 1304 | 97.5 | 99.92 |
| class | 0.7 | 529 | 98.1 | 99.61 |
| class | 0.9 | 529 | 98.1 | 99.61 |
| phylum | 0.7 | 449 | 96.7 | 99.54 |
| phylum | 0.9 | 449 | 96.7 | 99.54 |

By the number of shared genomes of the old node:

| shared genomes | threshold | hidden-genome queries | derived % | precision % |
|---|---|---|---|---|
| 2 | 0.7 | 4364 | 100.0 | 97.71 |
| 2 | 0.9 | 4364 | 100.0 | 97.71 |
| 3-4 | 0.7 | 4965 | 96.8 | 99.19 |
| 3-4 | 0.9 | 4965 | 96.8 | 99.19 |
| 5-9 | 0.7 | 6618 | 97.4 | 98.96 |
| 5-9 | 0.9 | 6618 | 95.0 | 99.68 |
| 10-29 | 0.7 | 7190 | 96.6 | 99.04 |
| 10-29 | 0.9 | 7190 | 93.2 | 99.58 |
| 30+ | 0.7 | 3960 | 97.5 | 99.38 |
| 30+ | 0.9 | 3960 | 94.5 | 99.71 |


### GTDB 226 → 232

| rank | nodes of the old release | no shared genome | name exists, same node is the answer | name exists, another node of the rank is the answer (changed meaning) | name exists, answer higher or none | name gone: alias possible | name gone: unresolved |
|---|---|---|---|---|---|---|---|
| species | 143614 | 665 | 134259 | 19 | 218 | 8425 | 28 |
| genus | 29405 | 30 | 28042 | 26 | 377 | 918 | 12 |
| family | 5932 | 1 | 5511 | 5 | 55 | 356 | 4 |
| order | 2164 | 0 | 1951 | 1 | 23 | 189 | 0 |
| class | 638 | 0 | 563 | 0 | 9 | 66 | 0 |
| phylum | 204 | 0 | 160 | 0 | 7 | 35 | 2 |
| domain | 2 | 0 | 2 | 0 | 0 | 0 | 0 |
| all ranks | 181959 | 696 | 170488 | 51 | 689 | 9989 | 46 |

#### GTDB 226 → 232: aliases by leave-out

Old nodes whose name is not a node of 232, with at least the given number of shared genomes; one genome hidden at a time (up to 10 per node), alias from the rest (`cap=True`, leaf weights, a node of the node's own rank).  *derived*: share of the hidden-genome queries that give an alias; *precision*: share of those whose alias is the hidden genome's node of that rank.

| at least shared genomes | threshold | A: derived % | A: precision % | B: derived % | B: precision % |
|---|---|---|---|---|---|
| 2 | 0.5 | 99.6 | 99.52 | 99.8 | 99.71 |
| 2 | 0.7 | 99.4 | 99.62 | 99.5 | 99.77 |
| 2 | 0.8 | 99.1 | 99.69 | 99.1 | 99.86 |
| 2 | 0.9 | 98.6 | 99.70 | 98.9 | 99.88 |
| 2 | 1.0 | 97.8 | 99.74 | 98.3 | 99.88 |
| 3 | 0.5 | 99.6 | 99.61 | 99.8 | 99.73 |
| 3 | 0.7 | 99.2 | 99.73 | 99.4 | 99.79 |
| 3 | 0.8 | 98.9 | 99.82 | 98.9 | 99.89 |
| 3 | 0.9 | 98.4 | 99.83 | 98.8 | 99.92 |
| 3 | 1.0 | 97.4 | 99.88 | 98.0 | 99.92 |
| 5 | 0.5 | 99.5 | 99.57 | 99.8 | 99.69 |
| 5 | 0.7 | 99.2 | 99.67 | 99.3 | 99.78 |
| 5 | 0.8 | 98.8 | 99.78 | 98.8 | 99.90 |
| 5 | 0.9 | 98.1 | 99.80 | 98.6 | 99.93 |
| 5 | 1.0 | 97.0 | 99.86 | 97.6 | 99.93 |
| 10 | 0.5 | 99.8 | 99.67 | 99.7 | 99.72 |
| 10 | 0.7 | 99.6 | 99.78 | 99.3 | 99.77 |
| 10 | 0.8 | 99.4 | 99.80 | 98.8 | 99.87 |
| 10 | 0.9 | 98.7 | 99.81 | 98.5 | 99.92 |
| 10 | 1.0 | 96.8 | 99.92 | 97.0 | 99.92 |

Per rank (at least two shared genomes):

| rank | threshold | hidden-genome queries | derived % | precision % |
|---|---|---|---|---|
| species | 0.7 | 13369 | 99.6 | 99.68 |
| species | 0.9 | 13369 | 99.0 | 99.77 |
| genus | 0.7 | 3791 | 98.4 | 99.68 |
| genus | 0.9 | 3791 | 97.8 | 99.81 |
| family | 0.7 | 1468 | 99.5 | 99.66 |
| family | 0.9 | 1468 | 98.7 | 99.65 |
| order | 0.7 | 955 | 100.0 | 100.00 |
| order | 0.9 | 955 | 100.0 | 100.00 |
| class | 0.7 | 371 | 100.0 | 100.00 |
| class | 0.9 | 371 | 100.0 | 100.00 |
| phylum | 0.7 | 257 | 99.2 | 98.04 |
| phylum | 0.9 | 257 | 95.3 | 99.18 |

By the number of shared genomes of the old node:

| shared genomes | threshold | hidden-genome queries | derived % | precision % |
|---|---|---|---|---|
| 2 | 0.7 | 2912 | 100.0 | 99.24 |
| 2 | 0.9 | 2912 | 100.0 | 99.24 |
| 3-4 | 0.7 | 3459 | 99.5 | 99.91 |
| 3-4 | 0.9 | 3459 | 99.5 | 99.91 |
| 5-9 | 0.7 | 5030 | 99.0 | 99.62 |
| 5-9 | 0.9 | 5030 | 97.9 | 99.84 |
| 10-29 | 0.7 | 5540 | 99.5 | 99.73 |
| 10-29 | 0.9 | 5540 | 98.4 | 99.85 |
| 30+ | 0.7 | 3270 | 99.4 | 99.85 |
| 30+ | 0.9 | 3270 | 98.8 | 99.88 |


### GTDB 232 → 226

| rank | nodes of the old release | no shared genome | name exists, same node is the answer | name exists, another node of the rank is the answer (changed meaning) | name exists, answer higher or none | name gone: alias possible | name gone: unresolved |
|---|---|---|---|---|---|---|---|
| species | 199923 | 56754 | 134421 | 7 | 57 | 8615 | 69 |
| genus | 37503 | 8132 | 28144 | 6 | 277 | 936 | 8 |
| family | 6747 | 994 | 5463 | 3 | 103 | 183 | 1 |
| order | 2351 | 274 | 1931 | 0 | 43 | 103 | 0 |
| class | 645 | 44 | 561 | 0 | 11 | 29 | 0 |
| phylum | 197 | 10 | 159 | 0 | 8 | 19 | 1 |
| domain | 2 | 0 | 2 | 0 | 0 | 0 | 0 |
| all ranks | 247368 | 66208 | 170681 | 16 | 499 | 9885 | 79 |

#### GTDB 232 → 226: aliases by leave-out

Old nodes whose name is not a node of 226, with at least the given number of shared genomes; one genome hidden at a time (up to 10 per node), alias from the rest (`cap=True`, leaf weights, a node of the node's own rank).  *derived*: share of the hidden-genome queries that give an alias; *precision*: share of those whose alias is the hidden genome's node of that rank.

| at least shared genomes | threshold | A: derived % | A: precision % | B: derived % | B: precision % |
|---|---|---|---|---|---|
| 2 | 0.5 | 99.7 | 99.33 | 98.8 | 98.96 |
| 2 | 0.7 | 99.3 | 99.58 | 97.5 | 99.60 |
| 2 | 0.8 | 98.9 | 99.64 | 97.0 | 99.71 |
| 2 | 0.9 | 98.6 | 99.67 | 96.8 | 99.74 |
| 2 | 1.0 | 98.2 | 99.68 | 96.1 | 99.74 |
| 3 | 0.5 | 99.7 | 99.48 | 98.6 | 99.00 |
| 3 | 0.7 | 99.2 | 99.78 | 97.1 | 99.75 |
| 3 | 0.8 | 98.7 | 99.86 | 96.6 | 99.88 |
| 3 | 0.9 | 98.4 | 99.89 | 96.3 | 99.91 |
| 3 | 1.0 | 97.8 | 99.90 | 95.5 | 99.91 |
| 5 | 0.5 | 99.8 | 99.56 | 98.4 | 99.03 |
| 5 | 0.7 | 99.4 | 99.80 | 96.8 | 99.70 |
| 5 | 0.8 | 98.7 | 99.90 | 96.2 | 99.87 |
| 5 | 0.9 | 98.4 | 99.94 | 95.8 | 99.91 |
| 5 | 1.0 | 97.6 | 99.96 | 94.9 | 99.91 |
| 10 | 0.5 | 100.0 | 99.45 | 98.2 | 98.87 |
| 10 | 0.7 | 99.5 | 99.75 | 96.1 | 99.77 |
| 10 | 0.8 | 98.6 | 99.91 | 95.7 | 99.97 |
| 10 | 0.9 | 98.1 | 99.98 | 95.2 | 99.97 |
| 10 | 1.0 | 97.0 | 100.00 | 93.9 | 99.97 |

Per rank (at least two shared genomes):

| rank | threshold | hidden-genome queries | derived % | precision % |
|---|---|---|---|---|
| species | 0.7 | 13917 | 98.3 | 99.51 |
| species | 0.9 | 13917 | 97.6 | 99.62 |
| genus | 0.7 | 3341 | 99.5 | 99.73 |
| genus | 0.9 | 3341 | 98.3 | 99.88 |
| family | 0.7 | 843 | 99.6 | 99.88 |
| family | 0.9 | 843 | 99.6 | 99.88 |
| order | 0.7 | 532 | 100.0 | 100.00 |
| order | 0.9 | 532 | 100.0 | 100.00 |
| class | 0.7 | 155 | 100.0 | 100.00 |
| class | 0.9 | 155 | 100.0 | 100.00 |
| phylum | 0.7 | 139 | 92.8 | 100.00 |
| phylum | 0.9 | 139 | 92.8 | 100.00 |

By the number of shared genomes of the old node:

| shared genomes | threshold | hidden-genome queries | derived % | precision % |
|---|---|---|---|---|
| 2 | 0.7 | 2910 | 100.0 | 98.63 |
| 2 | 0.9 | 2910 | 100.0 | 98.63 |
| 3-4 | 0.7 | 3350 | 98.4 | 99.79 |
| 3-4 | 0.9 | 3350 | 98.4 | 99.79 |
| 5-9 | 0.7 | 4617 | 98.9 | 99.76 |
| 5-9 | 0.9 | 4617 | 98.0 | 99.85 |
| 10-29 | 0.7 | 5050 | 98.0 | 99.82 |
| 10-29 | 0.9 | 5050 | 97.0 | 99.96 |
| 30+ | 0.7 | 3000 | 97.8 | 99.66 |
| 30+ | 0.9 | 3000 | 96.3 | 100.00 |


### The criterion

Pooled precision of the derived aliases (%), by the smallest evidence and the threshold, for each half of each pair, and the number of aliases derived by all the hidden-genome queries together:

| at least shared genomes | threshold | 214.1 → 232 A | 214.1 → 232 B | 226 → 232 A | 226 → 232 B | derived (queries) |
|---|---|---|---|---|---|---|
| 2 | 0.5 | 97.89 | 98.69 | 99.52 | 99.71 | 46971 |
| 2 | 0.7 | 98.59 | 99.14 | 99.62 | 99.77 | 46516 |
| 2 | 0.8 | 98.91 | 99.35 | 99.69 | 99.86 | 46212 |
| 2 | 0.9 | 99.07 | 99.38 | 99.70 | 99.88 | 45863 |
| 2 | 1.0 | 99.21 | 99.42 | 99.74 | 99.88 | 45423 |
| 3 | 0.5 | 98.02 | 98.79 | 99.61 | 99.73 | 39695 |
| 3 | 0.7 | 98.86 | 99.33 | 99.73 | 99.79 | 39240 |
| 3 | 0.8 | 99.25 | 99.59 | 99.82 | 99.89 | 38936 |
| 3 | 0.9 | 99.44 | 99.64 | 99.83 | 99.92 | 38587 |
| 3 | 1.0 | 99.62 | 99.68 | 99.88 | 99.92 | 38147 |
| 5 | 0.5 | 97.99 | 98.87 | 99.57 | 99.69 | 31363 |
| 5 | 0.7 | 98.76 | 99.40 | 99.67 | 99.78 | 30992 |
| 5 | 0.8 | 99.24 | 99.74 | 99.78 | 99.90 | 30688 |
| 5 | 0.9 | 99.49 | 99.79 | 99.80 | 99.93 | 30339 |
| 5 | 1.0 | 99.72 | 99.85 | 99.86 | 99.93 | 29899 |
| 10 | 0.5 | 98.14 | 98.85 | 99.67 | 99.72 | 19828 |
| 10 | 0.7 | 98.82 | 99.50 | 99.78 | 99.77 | 19569 |
| 10 | 0.8 | 99.16 | 99.79 | 99.80 | 99.87 | 19429 |
| 10 | 0.9 | 99.44 | 99.81 | 99.81 | 99.92 | 19132 |
| 10 | 1.0 | 99.80 | 99.90 | 99.92 | 99.92 | 18692 |

The rule with at least 98 % in all four cells and the most aliases: **2 shared genomes at least, threshold 0.7**.

### Across three releases

`gtdb_aliases` (the loader's function) for the names of 226 and of 214.1 that 232 lacks, at the rule of the summary (threshold 0.7, two genomes):

- names of 226 with shared genomes: 171,228 exist in 232 (no alias), 4,112 get an alias, 5,895 are gone and have fewer than two shared genomes, 28 are gone and split; names of 214.1: 94,916 exist, 5,636 get an alias, 8,340 have fewer than two shared genomes, 164 are split.
- aliases from 226: 4,112; from 214.1: 5,636; names that both give an alias: 2,063, with the same target for 2,055 (99.61 %).  (`gtdb:232+aliases:226+aliases:214.1` gives a name that both have the alias of 226, the release nearest to 232.)
- the chain 214.1 → 226 → 232 (a 214.1 name that 226 still has, whose 226 node has an alias in 232): 216 names, 215 of them with a direct alias from 214.1, and the chain gives the same target for 215 of those.
