## Held-out check: tuned on half of the phyla, judged on the other half

The GTDB phyla are split in two halves of about the same size (largest phylum to the smaller half, in turn; no randomness).  A query belongs to the half of its own phylum.
A clade of the walk may still contain genomes of both halves (at the domain, always), as in the other tables: what is held out is the *choice of the configuration*, which only sees the queries of one half.

- half A: 93 phyla, 93,211 species, 447,713 genomes; largest: p__Pseudomonadota (324,444), p__Actinomycetota (80,648), p__Desulfobacterota (8,814), p__Planctomycetota (7,405)
- half B: 99 phyla, 104,696 species, 447,712 genomes; largest: p__Bacillota (226,880), p__Bacteroidota (107,061), p__Patescibacteriota (15,341), p__Campylobacterota (14,390)

### Leave-one-species-out, by half

| half | config | precision % | strict % | deeper % | yield |
|---|---|---|---|---|---|
| half A | genome t=0.5 off | 85.82 | 52.27 | 33.55 | 3.80 |
| half A | leaf t=0.9 off | 96.30 | 87.85 | 8.45 | 2.54 |
| half A | leaf t=0.9 f=0.2 | 96.05 | 79.72 | 16.34 | 3.24 |
| half A | leaf t=0.9 f=0.3 cap | 96.49 | 81.75 | 14.73 | 3.21 |
| half B | genome t=0.5 off | 84.73 | 48.82 | 35.91 | 3.40 |
| half B | leaf t=0.9 off | 95.61 | 86.35 | 9.25 | 2.06 |
| half B | leaf t=0.9 f=0.2 | 95.53 | 80.26 | 15.27 | 2.50 |
| half B | leaf t=0.9 f=0.3 cap | 95.90 | 82.67 | 13.22 | 2.45 |

### Leave-one-genome-out, by half

| half | config | precision % | strict % | deeper % | yield |
|---|---|---|---|---|---|
| half A | genome t=0.5 off | 85.83 | 44.03 | 41.80 | 4.15 |
| half A | leaf t=0.9 off | 92.11 | 66.87 | 25.23 | 3.32 |
| half A | leaf t=0.9 f=0.2 | 94.61 | 78.92 | 15.70 | 3.44 |
| half A | leaf t=0.9 f=0.3 cap | 94.86 | 80.37 | 14.49 | 3.42 |
| half B | genome t=0.5 off | 83.83 | 39.94 | 43.89 | 3.73 |
| half B | leaf t=0.9 off | 90.69 | 64.38 | 26.31 | 2.86 |
| half B | leaf t=0.9 f=0.2 | 93.83 | 78.58 | 15.24 | 2.69 |
| half B | leaf t=0.9 f=0.3 cap | 94.05 | 80.24 | 13.81 | 2.66 |

### Leave-one-species-out, by half: precision / recall (%) at each rank

| config | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 off | 99.9 / 99.9 | 98.6 / 89.9 | 97.8 / 69.7 | 96.8 / 54.0 | 96.5 / 46.9 | 95.8 / 37.1 | 34.0 / 1.5 |
| half A: leaf t=0.9 f=0.2 | 99.9 / 99.9 | 98.6 / 91.4 | 98.6 / 86.6 | 98.2 / 81.2 | 97.8 / 74.4 | 97.2 / 61.7 | 47.0 / 2.2 |
| half A: leaf t=0.9 f=0.3 cap | 99.9 / 99.9 | 98.6 / 91.4 | 98.6 / 86.4 | 98.2 / 80.7 | 97.9 / 73.8 | 97.3 / 61.1 | 0.0 / 0.0 |
| half B: leaf t=0.9 off | 99.9 / 99.9 | 97.1 / 79.9 | 96.2 / 60.4 | 95.5 / 47.5 | 94.9 / 36.8 | 93.4 / 26.4 | 25.3 / 1.4 |
| half B: leaf t=0.9 f=0.2 | 99.9 / 99.9 | 97.1 / 82.0 | 97.6 / 77.8 | 97.4 / 71.7 | 97.1 / 61.9 | 96.8 / 49.9 | 43.5 / 2.5 |
| half B: leaf t=0.9 f=0.3 cap | 99.9 / 99.9 | 97.1 / 82.0 | 97.7 / 77.4 | 97.5 / 71.0 | 97.1 / 60.7 | 96.9 / 48.2 | 0.0 / 0.0 |

### Leave-one-genome-out, by half: precision / recall (%) at each rank

| config | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 off | 99.9 / 99.9 | 98.1 / 92.1 | 96.4 / 77.6 | 94.5 / 67.1 | 93.1 / 62.5 | 91.7 / 58.1 | 79.9 / 38.3 |
| half A: leaf t=0.9 f=0.2 | 99.9 / 99.9 | 98.3 / 93.1 | 98.3 / 88.8 | 97.8 / 84.4 | 97.3 / 79.7 | 96.4 / 73.1 | 91.9 / 45.8 |
| half A: leaf t=0.9 f=0.3 cap | 99.9 / 99.9 | 98.3 / 93.1 | 98.3 / 88.7 | 97.9 / 84.1 | 97.3 / 79.3 | 96.4 / 72.7 | 94.1 / 44.4 |
| half B: leaf t=0.9 off | 99.9 / 99.9 | 96.2 / 84.0 | 94.1 / 69.7 | 91.4 / 60.0 | 88.4 / 52.3 | 85.7 / 46.7 | 77.4 / 36.3 |
| half B: leaf t=0.9 f=0.2 | 99.9 / 99.9 | 96.8 / 85.8 | 97.2 / 81.7 | 96.7 / 76.8 | 95.4 / 69.1 | 95.3 / 62.8 | 90.5 / 44.0 |
| half B: leaf t=0.9 f=0.3 cap | 99.9 / 99.9 | 96.8 / 85.8 | 97.2 / 81.4 | 96.7 / 76.4 | 95.4 / 68.3 | 95.3 / 61.8 | 93.6 / 42.5 |

### The pick of each criterion, leave-one-species-out

The configuration with the highest yield among the 48 that keep the floor on the picking half; its numbers there, then on the held-out half (the other one), then those of the default on the held-out half.

| criterion | picked on | picked | pick: precision % | pick: strict % | pick: yield | held out: precision % | held out: strict % | held out: yield | default, held out: precision % | default: strict % | default: yield |
|---|---|---|---|---|---|---|---|---|---|---|---|
| precision >= 95 % | half A | leaf t=0.9 f=0.0 | 95.94 | 76.16 | 3.32 | 95.41 | 77.32 | 2.57 | 95.90 | 82.67 | 2.45 |
| precision >= 95 % | half B | genome t=0.9 f=0.0 | 95.01 | 76.87 | 2.58 | 95.53 | 76.24 | 3.28 | 96.49 | 81.75 | 3.21 |
| strict precision >= 80 % | half A | leaf t=0.8 f=0.5 | 94.86 | 81.28 | 3.25 | 94.30 | 81.86 | 2.56 | 95.90 | 82.67 | 2.45 |
| strict precision >= 80 % | half B | leaf t=0.8 f=0.5 | 94.30 | 81.86 | 2.56 | 94.86 | 81.28 | 3.25 | 96.49 | 81.75 | 3.21 |

## The guard of GTDB → NCBI (min_informative), threshold 0.9, leaf weights

Criterion (fixed in the summary before looking): leaving a species out, keep the guards with a strict precision of at least 80 %, take the highest yield.  The guard replaces 0.2 only if both halves and the full set pick the same value.

### Leave-one-species-out

| guard | A: strict % | A: precision % | A: yield | B: strict % | B: precision % | B: yield | all: strict % | all: precision % | all: yield |
|---|---|---|---|---|---|---|---|---|---|
| off | 87.85 | 96.30 | 2.54 | 86.35 | 95.61 | 2.06 | 87.06 | 95.93 | 2.29 |
| 0 | 76.16 | 95.94 | 3.32 | 77.32 | 95.41 | 2.57 | 76.77 | 95.66 | 2.92 |
| 0.05 | 77.03 | 95.97 | 3.29 | 78.10 | 95.43 | 2.55 | 77.59 | 95.68 | 2.90 |
| 0.1 | 77.61 | 96.00 | 3.28 | 78.71 | 95.46 | 2.54 | 78.19 | 95.71 | 2.89 |
| 0.2 | 79.72 | 96.05 | 3.24 | 80.26 | 95.53 | 2.50 | 80.01 | 95.78 | 2.85 |
| 0.3 | 81.08 | 96.15 | 3.21 | 82.10 | 95.64 | 2.45 | 81.62 | 95.88 | 2.81 |
| 0.5 | 83.96 | 96.32 | 3.12 | 85.11 | 95.81 | 2.38 | 84.57 | 96.05 | 2.73 |

### Leave-one-genome-out

| guard | A: strict % | A: precision % | A: yield | B: strict % | B: precision % | B: yield | all: strict % | all: precision % | all: yield |
|---|---|---|---|---|---|---|---|---|---|
| off | 66.87 | 92.11 | 3.32 | 64.38 | 90.69 | 2.86 | 65.56 | 91.36 | 3.07 |
| 0 | 76.63 | 94.56 | 3.49 | 76.53 | 93.76 | 2.74 | 76.58 | 94.14 | 3.10 |
| 0.05 | 77.19 | 94.57 | 3.48 | 77.05 | 93.77 | 2.73 | 77.12 | 94.15 | 3.08 |
| 0.1 | 77.56 | 94.58 | 3.47 | 77.47 | 93.78 | 2.72 | 77.52 | 94.16 | 3.07 |
| 0.2 | 78.92 | 94.61 | 3.44 | 78.58 | 93.83 | 2.69 | 78.74 | 94.20 | 3.05 |
| 0.3 | 79.99 | 94.68 | 3.42 | 79.91 | 93.90 | 2.66 | 79.95 | 94.27 | 3.02 |
| 0.5 | 82.10 | 94.78 | 3.36 | 82.06 | 94.02 | 2.60 | 82.08 | 94.38 | 2.96 |

### The picks

| picked on | guard |
|---|---|
| A | 0.3 |
| B | 0.2 |
| all | 0.2 |

Same value on both halves and the full set: **no**; the rule leaves the guard at 0.2.  The library's default is now 0.3 with `cap`, by the owner's decision (summary.md, "The guard, decided").

## `cap=True` against none

`cap` lifts an answer finer than the GTDB clade that was asked (a genus, a family, ...) to that rank.

| scenario | config | precision % | strict % | deeper % | mean rank | species % | yield | correct genus+ % |
|---|---|---|---|---|---|---|---|---|
| leaving a species out | genome t=0.5 off | 85.25 | 50.45 | 34.80 | 4.35 | 36.6 | 3.59 | 48.9 |
| leaving a species out | genome t=0.5 off cap | 90.71 | 77.86 | 12.85 | 3.25 | 0.0 | 2.94 | 28.4 |
| leaving a species out | leaf t=0.9 off | 95.93 | 87.06 | 8.87 | 2.48 | 9.3 | 2.29 | 18.3 |
| leaving a species out | leaf t=0.9 off cap | 97.28 | 93.81 | 3.47 | 2.16 | 0.0 | 2.08 | 12.4 |
| leaving a species out | leaf t=0.9 f=0.2 | 95.78 | 80.01 | 15.77 | 3.00 | 1.6 | 2.85 | 25.4 |
| leaving a species out | leaf t=0.9 f=0.2 cap | 96.11 | 80.80 | 15.32 | 2.98 | 0.0 | 2.85 | 25.5 |
| leaving a species out | leaf t=0.9 f=0.3 | 95.88 | 81.62 | 14.26 | 2.95 | 1.3 | 2.81 | 24.4 |
| leaving a species out | leaf t=0.9 f=0.3 cap | 96.18 | 82.24 | 13.93 | 2.93 | 0.0 | 2.81 | 24.4 |
| leaving a species out | leaf t=0.8 f=0.2 | 94.20 | 76.10 | 18.10 | 3.25 | 1.7 | 3.04 | 30.1 |
| leaving a species out | leaf t=0.8 f=0.2 cap | 94.56 | 76.98 | 17.58 | 3.22 | 0.0 | 3.04 | 30.1 |
| leaving a species out | genome t=0.9 f=0.2 | 95.38 | 79.80 | 15.57 | 3.00 | 2.0 | 2.83 | 24.4 |
| leaving a species out | genome t=0.9 f=0.2 cap | 95.82 | 80.94 | 14.88 | 2.97 | 0.0 | 2.84 | 24.5 |
| leaving a genome out | genome t=0.5 off | 84.78 | 41.88 | 42.90 | 4.76 | 55.7 | 3.93 | 57.2 |
| leaving a genome out | genome t=0.5 off cap | 87.80 | 58.16 | 29.65 | 4.08 | 34.0 | 3.51 | 44.1 |
| leaving a genome out | leaf t=0.9 off | 91.36 | 65.56 | 25.80 | 3.56 | 37.0 | 3.07 | 37.9 |
| leaving a genome out | leaf t=0.9 off cap | 92.20 | 70.02 | 22.18 | 3.35 | 30.9 | 2.94 | 33.9 |
| leaving a genome out | leaf t=0.9 f=0.2 | 94.20 | 78.74 | 15.46 | 3.26 | 9.6 | 3.05 | 30.5 |
| leaving a genome out | leaf t=0.9 f=0.2 cap | 94.38 | 79.18 | 15.20 | 3.25 | 8.6 | 3.05 | 30.5 |
| leaving a genome out | leaf t=0.9 f=0.3 | 94.27 | 79.95 | 14.32 | 3.23 | 9.2 | 3.02 | 29.8 |
| leaving a genome out | leaf t=0.9 f=0.3 cap | 94.43 | 80.30 | 14.13 | 3.22 | 8.5 | 3.02 | 29.8 |
| leaving a genome out | leaf t=0.8 f=0.2 | 93.27 | 76.46 | 16.82 | 3.41 | 9.8 | 3.16 | 33.0 |
| leaving a genome out | leaf t=0.8 f=0.2 cap | 93.47 | 76.95 | 16.52 | 3.39 | 8.8 | 3.16 | 32.9 |
| leaving a genome out | genome t=0.9 f=0.2 | 94.01 | 78.61 | 15.40 | 3.26 | 9.8 | 3.04 | 29.8 |
| leaving a genome out | genome t=0.9 f=0.2 cap | 94.22 | 79.20 | 15.01 | 3.24 | 8.6 | 3.04 | 29.8 |
