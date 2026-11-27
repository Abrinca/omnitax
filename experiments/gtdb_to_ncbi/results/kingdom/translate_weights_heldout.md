## Held-out check: tuned on half of the phyla, judged on the other half

The GTDB phyla are split in two halves of about the same size (largest phylum to the smaller half, in turn; no randomness).  A query belongs to the half of its own phylum.
A clade of the walk may still contain genomes of both halves (at the domain, always), as in the other tables: what is held out is the *choice of the configuration*, which only sees the queries of one half.

- half A: 93 phyla, 93,211 species, 447,713 genomes; largest: p__Pseudomonadota (324,444), p__Actinomycetota (80,648), p__Desulfobacterota (8,814), p__Planctomycetota (7,405)
- half B: 99 phyla, 104,696 species, 447,712 genomes; largest: p__Bacillota (226,880), p__Bacteroidota (107,061), p__Patescibacteriota (15,341), p__Campylobacterota (14,390)

### Leave-one-species-out, by half

| half | config | precision % | strict % | deeper % | yield |
|---|---|---|---|---|---|
| half A | genome t=0.5 off | 85.66 | 51.98 | 33.67 | 4.65 |
| half A | leaf t=0.9 off | 96.23 | 87.70 | 8.52 | 3.44 |
| half A | leaf t=0.9 f=0.2 | 95.97 | 79.39 | 16.57 | 4.16 |
| half A | leaf t=0.9 f=0.3 cap | 96.40 | 81.44 | 14.96 | 4.14 |
| half B | genome t=0.5 off | 84.70 | 48.73 | 35.97 | 4.20 |
| half B | leaf t=0.9 off | 95.51 | 86.15 | 9.36 | 2.88 |
| half B | leaf t=0.9 f=0.2 | 95.38 | 79.87 | 15.51 | 3.36 |
| half B | leaf t=0.9 f=0.3 cap | 95.75 | 82.28 | 13.47 | 3.30 |

### Leave-one-genome-out, by half

| half | config | precision % | strict % | deeper % | yield |
|---|---|---|---|---|---|
| half A | genome t=0.5 off | 85.69 | 43.82 | 41.87 | 5.00 |
| half A | leaf t=0.9 off | 92.04 | 66.76 | 25.28 | 4.20 |
| half A | leaf t=0.9 f=0.2 | 94.55 | 78.69 | 15.86 | 4.36 |
| half A | leaf t=0.9 f=0.3 cap | 94.79 | 80.14 | 14.65 | 4.34 |
| half B | genome t=0.5 off | 83.78 | 39.85 | 43.93 | 4.53 |
| half B | leaf t=0.9 off | 90.60 | 64.21 | 26.39 | 3.66 |
| half B | leaf t=0.9 f=0.2 | 93.71 | 78.30 | 15.41 | 3.55 |
| half B | leaf t=0.9 f=0.3 cap | 93.93 | 79.96 | 13.98 | 3.51 |

### Leave-one-species-out, by half: precision / recall (%) at each rank

| config | domain | kingdom | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 off | 99.9 / 99.9 | 99.3 / 93.9 | 98.6 / 89.9 | 97.8 / 69.7 | 96.8 / 54.0 | 96.5 / 46.9 | 95.8 / 37.1 | 34.0 / 1.5 |
| half A: leaf t=0.9 f=0.2 | 99.9 / 99.9 | 99.4 / 95.8 | 98.6 / 91.4 | 98.6 / 86.6 | 98.2 / 81.2 | 97.8 / 74.4 | 97.2 / 61.7 | 47.0 / 2.2 |
| half A: leaf t=0.9 f=0.3 cap | 99.9 / 99.9 | 99.4 / 95.8 | 98.6 / 91.4 | 98.6 / 86.4 | 98.2 / 80.7 | 97.9 / 73.8 | 97.3 / 61.1 | 0.0 / 0.0 |
| half B: leaf t=0.9 off | 99.9 / 99.9 | 98.5 / 86.6 | 97.1 / 79.9 | 96.2 / 60.4 | 95.5 / 47.5 | 94.9 / 36.8 | 93.4 / 26.4 | 25.3 / 1.4 |
| half B: leaf t=0.9 f=0.2 | 99.9 / 99.9 | 98.5 / 89.7 | 97.1 / 82.0 | 97.6 / 77.8 | 97.4 / 71.7 | 97.1 / 61.9 | 96.8 / 49.9 | 43.5 / 2.5 |
| half B: leaf t=0.9 f=0.3 cap | 99.9 / 99.9 | 98.5 / 89.6 | 97.1 / 82.0 | 97.7 / 77.4 | 97.5 / 71.0 | 97.1 / 60.7 | 96.9 / 48.2 | 0.0 / 0.0 |

### Leave-one-genome-out, by half: precision / recall (%) at each rank

| config | domain | kingdom | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 off | 99.9 / 99.9 | 99.1 / 95.5 | 98.1 / 92.1 | 96.4 / 77.6 | 94.5 / 67.1 | 93.1 / 62.5 | 91.7 / 58.1 | 79.9 / 38.3 |
| half A: leaf t=0.9 f=0.2 | 99.9 / 99.9 | 99.3 / 96.8 | 98.3 / 93.1 | 98.3 / 88.8 | 97.8 / 84.4 | 97.3 / 79.7 | 96.4 / 73.1 | 91.9 / 45.8 |
| half A: leaf t=0.9 f=0.3 cap | 99.9 / 99.9 | 99.3 / 96.7 | 98.3 / 93.1 | 98.3 / 88.7 | 97.9 / 84.1 | 97.3 / 79.3 | 96.4 / 72.7 | 94.1 / 44.4 |
| half B: leaf t=0.9 off | 99.9 / 99.9 | 98.3 / 89.8 | 96.2 / 84.0 | 94.1 / 69.7 | 91.4 / 60.0 | 88.4 / 52.3 | 85.7 / 46.7 | 77.4 / 36.3 |
| half B: leaf t=0.9 f=0.2 | 99.9 / 99.9 | 98.5 / 91.8 | 96.8 / 85.8 | 97.2 / 81.7 | 96.7 / 76.8 | 95.4 / 69.1 | 95.3 / 62.8 | 90.5 / 44.0 |
| half B: leaf t=0.9 f=0.3 cap | 99.9 / 99.9 | 98.5 / 91.7 | 96.8 / 85.8 | 97.2 / 81.4 | 96.7 / 76.4 | 95.4 / 68.3 | 95.3 / 61.8 | 93.6 / 42.5 |

### The pick of each criterion, leave-one-species-out

The configuration with the highest yield among the 48 that keep the floor on the picking half; its numbers there, then on the held-out half (the other one), then those of the default on the held-out half.

| criterion | picked on | picked | pick: precision % | pick: strict % | pick: yield | held out: precision % | held out: strict % | held out: yield | default, held out: precision % | default: strict % | default: yield |
|---|---|---|---|---|---|---|---|---|---|---|---|
| precision >= 95 % | half A | leaf t=0.9 f=0.0 | 95.86 | 75.84 | 4.24 | 95.26 | 76.92 | 3.42 | 95.75 | 82.28 | 3.30 |
| precision >= 95 % | half B | leaf t=0.9 f=0.0 | 95.26 | 76.92 | 3.42 | 95.86 | 75.84 | 4.24 | 96.40 | 81.44 | 4.14 |
| strict precision >= 80 % | half A | leaf t=0.8 f=0.5 | 94.76 | 80.95 | 4.17 | 94.16 | 81.57 | 3.42 | 95.75 | 82.28 | 3.30 |
| strict precision >= 80 % | half B | leaf t=0.8 f=0.5 | 94.16 | 81.57 | 3.42 | 94.76 | 80.95 | 4.17 | 96.40 | 81.44 | 4.14 |

## The guard of GTDB → NCBI (min_informative), threshold 0.9, leaf weights

Criterion (fixed in the summary before looking): leaving a species out, keep the guards with a strict precision of at least 80 %, take the highest yield.  The guard replaces 0.2 only if both halves and the full set pick the same value.

### Leave-one-species-out

| guard | A: strict % | A: precision % | A: yield | B: strict % | B: precision % | B: yield | all: strict % | all: precision % | all: yield |
|---|---|---|---|---|---|---|---|---|---|
| off | 87.70 | 96.23 | 3.44 | 86.15 | 95.51 | 2.88 | 86.88 | 95.85 | 3.14 |
| 0 | 75.84 | 95.86 | 4.24 | 76.92 | 95.26 | 3.42 | 76.41 | 95.54 | 3.81 |
| 0.05 | 76.71 | 95.89 | 4.21 | 77.70 | 95.28 | 3.40 | 77.23 | 95.57 | 3.78 |
| 0.1 | 77.29 | 95.92 | 4.20 | 78.32 | 95.31 | 3.39 | 77.83 | 95.59 | 3.77 |
| 0.2 | 79.39 | 95.97 | 4.16 | 79.87 | 95.38 | 3.36 | 79.65 | 95.66 | 3.74 |
| 0.3 | 80.76 | 96.07 | 4.13 | 81.71 | 95.49 | 3.30 | 81.26 | 95.76 | 3.69 |
| 0.5 | 83.64 | 96.23 | 4.04 | 84.72 | 95.66 | 3.23 | 84.21 | 95.93 | 3.61 |

### Leave-one-genome-out

| guard | A: strict % | A: precision % | A: yield | B: strict % | B: precision % | B: yield | all: strict % | all: precision % | all: yield |
|---|---|---|---|---|---|---|---|---|---|
| off | 66.76 | 92.04 | 4.20 | 64.21 | 90.60 | 3.66 | 65.42 | 91.28 | 3.92 |
| 0 | 76.41 | 94.49 | 4.41 | 76.25 | 93.65 | 3.59 | 76.32 | 94.05 | 3.98 |
| 0.05 | 76.96 | 94.51 | 4.39 | 76.77 | 93.66 | 3.58 | 76.86 | 94.06 | 3.97 |
| 0.1 | 77.34 | 94.52 | 4.38 | 77.19 | 93.67 | 3.57 | 77.26 | 94.07 | 3.96 |
| 0.2 | 78.69 | 94.55 | 4.36 | 78.30 | 93.71 | 3.55 | 78.49 | 94.11 | 3.93 |
| 0.3 | 79.77 | 94.62 | 4.33 | 79.63 | 93.79 | 3.51 | 79.70 | 94.18 | 3.90 |
| 0.5 | 81.88 | 94.72 | 4.27 | 81.78 | 93.91 | 3.46 | 81.83 | 94.29 | 3.84 |

### The picks

| picked on | guard |
|---|---|
| A | 0.3 |
| B | 0.3 |
| all | 0.3 |

Same value on both halves and the full set: **yes**; the rule replaces the guard 0.2 by 0.3.  The library's default is now 0.3 with `cap`, by the owner's decision (summary.md, "The guard, decided").

## `cap=True` against none

`cap` lifts an answer finer than the GTDB clade that was asked (a genus, a family, ...) to that rank.

| scenario | config | precision % | strict % | deeper % | mean rank | species % | yield | correct genus+ % |
|---|---|---|---|---|---|---|---|---|
| leaving a species out | genome t=0.5 off | 85.15 | 50.26 | 34.89 | 5.32 | 36.6 | 4.41 | 48.9 |
| leaving a species out | genome t=0.5 off cap | 90.63 | 77.68 | 12.95 | 4.21 | 0.0 | 3.81 | 28.4 |
| leaving a species out | leaf t=0.9 off | 95.85 | 86.88 | 8.97 | 3.38 | 9.3 | 3.14 | 18.3 |
| leaving a species out | leaf t=0.9 off cap | 97.20 | 93.63 | 3.57 | 3.05 | 0.0 | 2.95 | 12.4 |
| leaving a species out | leaf t=0.9 f=0.2 | 95.66 | 79.65 | 16.01 | 3.92 | 1.6 | 3.74 | 25.4 |
| leaving a species out | leaf t=0.9 f=0.2 cap | 96.00 | 80.44 | 15.56 | 3.90 | 0.0 | 3.74 | 25.5 |
| leaving a species out | leaf t=0.9 f=0.3 | 95.76 | 81.26 | 14.50 | 3.87 | 1.3 | 3.69 | 24.4 |
| leaving a species out | leaf t=0.9 f=0.3 cap | 96.06 | 81.88 | 14.17 | 3.86 | 0.0 | 3.70 | 24.4 |
| leaving a species out | leaf t=0.8 f=0.2 | 94.08 | 75.79 | 18.29 | 4.19 | 1.7 | 3.92 | 30.1 |
| leaving a species out | leaf t=0.8 f=0.2 cap | 94.44 | 76.68 | 17.77 | 4.16 | 0.0 | 3.93 | 30.1 |
| leaving a species out | genome t=0.9 f=0.2 | 95.24 | 79.43 | 15.81 | 3.93 | 2.0 | 3.72 | 24.4 |
| leaving a species out | genome t=0.9 f=0.2 cap | 95.68 | 80.56 | 15.12 | 3.90 | 0.0 | 3.72 | 24.5 |
| leaving a genome out | genome t=0.5 off | 84.69 | 41.73 | 42.96 | 5.73 | 55.7 | 4.75 | 57.2 |
| leaving a genome out | genome t=0.5 off cap | 87.72 | 58.01 | 29.71 | 5.05 | 34.0 | 4.36 | 44.1 |
| leaving a genome out | leaf t=0.9 off | 91.28 | 65.42 | 25.86 | 4.49 | 37.0 | 3.92 | 37.9 |
| leaving a genome out | leaf t=0.9 off cap | 92.13 | 69.87 | 22.25 | 4.27 | 30.9 | 3.79 | 33.9 |
| leaving a genome out | leaf t=0.9 f=0.2 | 94.11 | 78.49 | 15.63 | 4.21 | 9.6 | 3.93 | 30.5 |
| leaving a genome out | leaf t=0.9 f=0.2 cap | 94.29 | 78.93 | 15.36 | 4.19 | 8.6 | 3.93 | 30.5 |
| leaving a genome out | leaf t=0.9 f=0.3 | 94.18 | 79.70 | 14.49 | 4.17 | 9.2 | 3.90 | 29.8 |
| leaving a genome out | leaf t=0.9 f=0.3 cap | 94.34 | 80.05 | 14.30 | 4.16 | 8.5 | 3.90 | 29.8 |
| leaving a genome out | leaf t=0.8 f=0.2 | 93.18 | 76.23 | 16.95 | 4.36 | 9.8 | 4.05 | 33.0 |
| leaving a genome out | leaf t=0.8 f=0.2 cap | 93.37 | 76.72 | 16.65 | 4.35 | 8.8 | 4.04 | 32.9 |
| leaving a genome out | genome t=0.9 f=0.2 | 93.90 | 78.33 | 15.57 | 4.20 | 9.8 | 3.92 | 29.8 |
| leaving a genome out | genome t=0.9 f=0.2 cap | 94.10 | 78.93 | 15.18 | 4.19 | 8.6 | 3.92 | 29.8 |
