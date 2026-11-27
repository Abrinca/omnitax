## NCBI → GTDB: tuned on half of the phyla, judged on the other half

The halves are those of `translate_weights_heldout.md` (GTDB phyla of the truths; a query belongs to the half of its truth's phylum).

- half A: 93 phyla, 93,211 species, 447,713 genomes; largest: p__Pseudomonadota (324,444), p__Actinomycetota (80,648), p__Desulfobacterota (8,814), p__Planctomycetota (7,405)
- half B: 99 phyla, 104,696 species, 447,712 genomes; largest: p__Bacillota (226,880), p__Bacteroidota (107,061), p__Patescibacteriota (15,341), p__Campylobacterota (14,390)

Criterion (fixed in the summary before looking): leave-one-genome-out, among the 32 configurations with a strict precision of at least 95 % on the picking half, the highest yield (ties: higher threshold, leaf, no ladder, no cap); the fallback is `leaf t=0.9`, no ranks, no cap.

### The pick on each half, leave-one-genome-out

| picked on | picked | pick: strict % | pick: yield | held out: strict % | held out: lenient % | held out: yield | fallback held out: strict % | fallback: yield |
|---|---|---|---|---|---|---|---|---|
| half A | leaf t=0.9 ranks cap | 95.08 | 4.51 | 93.90 | 95.27 | 3.70 | 92.52 | 3.75 |
| half B | leaf t=0.9 cap | 93.91 | 3.70 | 95.10 | 96.20 | 4.51 | 94.45 | 4.52 |

### The decision rule

1. Both halves and the full set pick the same configuration: **no** (half A: `leaf t=0.9 ranks cap`, half B: `leaf t=0.9 cap`, all: `leaf t=0.9 cap`).
2. On each held-out half the pick has a strict precision of at least 95 % and a yield at least 0.1 above the fallback's: **no**.
3. So the default of (ncbi, gtdb) is **the fallback (nothing is entered)**.

### Leave-one-species-out, by half

| config | strict precision % | lenient precision % | none % | mean rank | species % | genus+ % | yield |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 | 94.52 | 95.08 | 0.00 | 4.64 | 3.6 | 66.4 | 4.34 |
| half A: leaf t=0.5 | 83.27 | 86.24 | 0.00 | 4.99 | 8.6 | 91.5 | 4.08 |
| half A: genome t=0.5 | 76.88 | 79.63 | 0.00 | 5.05 | 15.7 | 91.5 | 3.76 |
| half A: leaf t=0.9 ranks cap | 97.57 | 98.23 | 0.00 | 4.60 | 0.0 | 65.9 | 4.48 |
| half A: leaf t=0.9 cap | 97.57 | 98.23 | 0.00 | 4.60 | 0.0 | 65.9 | 4.48 |
| half B: leaf t=0.9 | 92.35 | 92.89 | 0.00 | 4.30 | 5.3 | 53.4 | 3.88 |
| half B: leaf t=0.5 | 78.13 | 82.54 | 0.00 | 4.85 | 10.0 | 80.5 | 3.70 |
| half B: genome t=0.5 | 71.56 | 76.63 | 0.00 | 4.90 | 15.8 | 80.0 | 3.37 |
| half B: leaf t=0.9 ranks cap | 96.53 | 97.30 | 0.00 | 4.24 | 0.0 | 52.9 | 4.08 |
| half B: leaf t=0.9 cap | 96.53 | 97.30 | 0.00 | 4.24 | 0.0 | 52.9 | 4.08 |

### Leave-one-genome-out, by half

| config | strict precision % | lenient precision % | none % | mean rank | species % | genus+ % | yield |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 | 94.45 | 95.54 | 0.00 | 4.83 | 26.4 | 71.4 | 4.52 |
| half A: leaf t=0.5 | 86.12 | 88.47 | 0.00 | 5.16 | 33.5 | 89.6 | 4.42 |
| half A: genome t=0.5 | 80.59 | 82.91 | 0.00 | 5.22 | 39.6 | 89.5 | 4.14 |
| half A: leaf t=0.9 ranks cap | 95.08 | 96.18 | 0.00 | 4.78 | 22.3 | 71.3 | 4.51 |
| half A: leaf t=0.9 cap | 95.10 | 96.20 | 0.00 | 4.78 | 22.3 | 71.2 | 4.51 |
| half B: leaf t=0.9 | 92.52 | 93.86 | 0.00 | 4.13 | 24.6 | 47.4 | 3.75 |
| half B: leaf t=0.5 | 77.68 | 81.67 | 0.00 | 4.74 | 31.2 | 67.1 | 3.67 |
| half B: genome t=0.5 | 77.17 | 80.91 | 0.00 | 4.72 | 31.8 | 66.3 | 3.60 |
| half B: leaf t=0.9 ranks cap | 93.90 | 95.27 | 0.00 | 4.00 | 23.4 | 47.2 | 3.70 |
| half B: leaf t=0.9 cap | 93.91 | 95.28 | 0.00 | 4.00 | 23.4 | 47.2 | 3.70 |

### Leave-one-species-out, by half: strict precision / recall (%) at each rank

| config | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 | 100.0 / 100.0 | 99.8 / 99.4 | 99.7 / 99.0 | 99.5 / 97.9 | 99.2 / 96.0 | 96.3 / 63.9 | 6.6 / 0.2 |
| half A: leaf t=0.5 | 100.0 / 100.0 | 99.8 / 99.7 | 99.7 / 99.5 | 99.3 / 99.0 | 98.7 / 97.9 | 89.6 / 82.0 | 7.0 / 0.6 |
| half A: leaf t=0.9 cap | 100.0 / 100.0 | 99.8 / 99.4 | 99.7 / 99.0 | 99.6 / 97.8 | 99.3 / 95.9 | 96.9 / 63.9 | 0.0 / 0.0 |
| half B: leaf t=0.9 | 100.0 / 100.0 | 99.5 / 98.1 | 99.4 / 96.5 | 98.9 / 91.5 | 98.3 / 81.8 | 94.7 / 50.6 | 7.5 / 0.4 |
| half B: leaf t=0.5 | 100.0 / 100.0 | 99.4 / 99.2 | 99.1 / 98.7 | 97.9 / 96.2 | 94.3 / 91.3 | 85.4 / 68.7 | 8.7 / 0.9 |
| half B: leaf t=0.9 cap | 100.0 / 100.0 | 99.5 / 98.1 | 99.4 / 96.2 | 98.9 / 91.3 | 98.3 / 81.7 | 95.3 / 50.5 | 0.0 / 0.0 |

### Leave-one-genome-out, by half: strict precision / recall (%) at each rank

| config | domain | phylum | class | order | family | genus | species |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 | 100.0 / 99.9 | 99.7 / 98.4 | 99.6 / 97.4 | 99.4 / 95.0 | 99.2 / 92.4 | 96.9 / 69.2 | 85.8 / 22.6 |
| half A: leaf t=0.5 | 100.0 / 100.0 | 99.6 / 99.1 | 99.3 / 98.4 | 98.4 / 96.4 | 98.2 / 94.1 | 92.3 / 82.7 | 79.4 / 26.6 |
| half A: leaf t=0.9 cap | 100.0 / 99.9 | 99.7 / 98.4 | 99.7 / 97.2 | 99.4 / 94.7 | 99.2 / 92.0 | 97.1 / 69.2 | 86.1 / 19.2 |
| half B: leaf t=0.9 | 100.0 / 99.9 | 98.9 / 95.4 | 98.4 / 91.3 | 98.3 / 81.5 | 97.6 / 66.4 | 94.4 / 44.8 | 82.5 / 20.3 |
| half B: leaf t=0.5 | 100.0 / 100.0 | 98.3 / 96.8 | 97.0 / 94.3 | 94.6 / 88.0 | 90.4 / 78.5 | 85.5 / 57.4 | 75.0 / 23.4 |
| half B: leaf t=0.9 cap | 100.0 / 99.9 | 98.9 / 95.4 | 98.7 / 85.6 | 98.3 / 78.2 | 97.7 / 65.3 | 94.6 / 44.7 | 86.2 / 20.2 |
