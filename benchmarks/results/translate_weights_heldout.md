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
| half B | genome t=0.5 off | 84.73 | 48.82 | 35.91 | 3.40 |
| half B | leaf t=0.9 off | 95.61 | 86.35 | 9.25 | 2.06 |
| half B | leaf t=0.9 f=0.2 | 95.53 | 80.26 | 15.27 | 2.50 |

### Leave-one-genome-out, by half

| half | config | precision % | strict % | deeper % | yield |
|---|---|---|---|---|---|
| half A | genome t=0.5 off | 85.83 | 44.03 | 41.80 | 4.15 |
| half A | leaf t=0.9 off | 92.11 | 66.87 | 25.23 | 3.32 |
| half A | leaf t=0.9 f=0.2 | 94.61 | 78.92 | 15.70 | 3.44 |
| half B | genome t=0.5 off | 83.83 | 39.94 | 43.89 | 3.73 |
| half B | leaf t=0.9 off | 90.69 | 64.38 | 26.31 | 2.86 |
| half B | leaf t=0.9 f=0.2 | 93.83 | 78.58 | 15.24 | 2.69 |

### Leave-one-species-out, by half: precision / recall (%) at each rank

| config | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 off | 99.9 / 99.9 | 98.6 / 89.9 | 97.8 / 69.7 | 96.8 / 54.0 | 96.5 / 46.9 | 95.8 / 37.1 | 34.0 / 1.5 |
| half A: leaf t=0.9 f=0.2 | 99.9 / 99.9 | 98.6 / 91.4 | 98.6 / 86.6 | 98.2 / 81.2 | 97.8 / 74.4 | 97.2 / 61.7 | 47.0 / 2.2 |
| half B: leaf t=0.9 off | 99.9 / 99.9 | 97.1 / 79.9 | 96.2 / 60.4 | 95.5 / 47.5 | 94.9 / 36.8 | 93.4 / 26.4 | 25.3 / 1.4 |
| half B: leaf t=0.9 f=0.2 | 99.9 / 99.9 | 97.1 / 82.0 | 97.6 / 77.8 | 97.4 / 71.7 | 97.1 / 61.9 | 96.8 / 49.9 | 43.5 / 2.5 |

### Leave-one-genome-out, by half: precision / recall (%) at each rank

| config | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 off | 99.9 / 99.9 | 98.1 / 92.1 | 96.4 / 77.6 | 94.5 / 67.1 | 93.1 / 62.5 | 91.7 / 58.1 | 79.9 / 38.3 |
| half A: leaf t=0.9 f=0.2 | 99.9 / 99.9 | 98.3 / 93.1 | 98.3 / 88.8 | 97.8 / 84.4 | 97.3 / 79.7 | 96.4 / 73.1 | 91.9 / 45.8 |
| half B: leaf t=0.9 off | 99.9 / 99.9 | 96.2 / 84.0 | 94.1 / 69.7 | 91.4 / 60.0 | 88.4 / 52.3 | 85.7 / 46.7 | 77.4 / 36.3 |
| half B: leaf t=0.9 f=0.2 | 99.9 / 99.9 | 96.8 / 85.8 | 97.2 / 81.7 | 96.7 / 76.8 | 95.4 / 69.1 | 95.3 / 62.8 | 90.5 / 44.0 |

### The pick of each criterion, leave-one-species-out

The configuration with the highest yield among the 48 that keep the floor on the picking half; its numbers there, then on the held-out half (the other one), then those of the default on the held-out half.

| criterion | picked on | picked | pick: precision % | pick: strict % | pick: yield | held out: precision % | held out: strict % | held out: yield | default, held out: precision % | default: strict % | default: yield |
|---|---|---|---|---|---|---|---|---|---|---|---|
| precision >= 95 % | half A | leaf t=0.9 f=0.0 | 95.94 | 76.16 | 3.32 | 95.41 | 77.32 | 2.57 | 95.53 | 80.26 | 2.50 |
| precision >= 95 % | half B | genome t=0.9 f=0.0 | 95.01 | 76.87 | 2.58 | 95.53 | 76.24 | 3.28 | 96.05 | 79.72 | 3.24 |
| strict precision >= 80 % | half A | leaf t=0.8 f=0.5 | 94.86 | 81.28 | 3.25 | 94.30 | 81.86 | 2.56 | 95.53 | 80.26 | 2.50 |
| strict precision >= 80 % | half B | leaf t=0.8 f=0.5 | 94.30 | 81.86 | 2.56 | 94.86 | 81.28 | 3.25 | 96.05 | 79.72 | 3.24 |
