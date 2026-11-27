## GTDB release → release: the pick of the criterion, per pair

- 214.1 → 232: picks `genome t=0.8 cap` (A), `leaf t=0.8 cap` (B), `leaf t=0.8 cap` (all); supports a default: **no**
- 226 → 232: picks `leaf t=0.8 cap` (A), `leaf t=0.8 cap` (B), `leaf t=0.8 cap` (all); supports a default: **yes**
- 232 → 226: picks `leaf t=0.8 cap` (A), `leaf t=0.8 cap` (B), `leaf t=0.8 cap` (all); supports a default: **yes**

The three pairs pick the same configuration on the full set: **yes**.  The rule written in advance (the same pick on both halves of every pair, strict precision of at least 95 % and a yield at least 0.1 above the fallback's on each held-out half) is **not met**.  `DEFAULTS[("gtdb", "gtdb")]` is entered nonetheless, by the owner's decision: threshold 0.8, leaf weights, `cap` (the configuration of the full set in all three pairs; a half whose pick differs is listed above, and the fallback means threshold 0.9, leaf weights, no cap).

### GTDB 214.1 → 232: tuned on half of the phyla, judged on the other half

- half A: 86 phyla, 35,526 species, 189,609 genomes; largest: p__Pseudomonadota (164,940), p__Patescibacteriota (5,780), p__Verrucomicrobiota (3,493), p__Chloroflexota (2,901)
- half B: 89 phyla, 47,365 species, 189,608 genomes; largest: p__Bacillota (99,560), p__Actinomycetota (31,976), p__Bacteroidota (27,195), p__Campylobacterota (7,873)

| picked on | picked | pick: strict % | pick: yield | held out: strict % | held out: lenient % | held out: yield | fallback held out: strict % | fallback: yield |
|---|---|---|---|---|---|---|---|---|
| half A | genome t=0.8 cap | 98.68 | 5.28 | 98.67 | 98.81 | 5.36 | 94.60 | 5.15 |
| half B | leaf t=0.8 cap | 98.78 | 5.36 | 98.69 | 98.83 | 5.28 | 92.68 | 4.98 |

Both halves and the full set pick the same configuration (ignoring the ladder): **no** (half A `genome t=0.8 cap`, half B `leaf t=0.8 cap`, all `leaf t=0.8 cap`).  On each held-out half the pick has a strict precision of at least 95 % and a yield at least 0.1 above the fallback's: **yes**.  So this pair does not support a default other than the fallback.

#### Leave-one-species-out, by half

| config | strict precision % | lenient precision % | none % | mean rank | species % | genus+ % | yield |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 | 88.10 | 88.23 | 0.00 | 4.87 | 10.8 | 80.3 | 4.17 |
| half A: leaf t=0.5 | 84.73 | 85.18 | 0.00 | 4.93 | 10.9 | 85.2 | 4.07 |
| half A: leaf t=1.0 | 88.29 | 88.41 | 0.00 | 4.80 | 10.8 | 79.1 | 4.11 |
| half A: same name (baseline) | 96.57 | 98.01 | 0.00 | 4.75 | 0.0 | 80.5 | 4.59 |
| half A: genome t=0.8 cap | 99.05 | 99.15 | 0.00 | 4.75 | 0.0 | 79.2 | 4.70 |
| half A: leaf t=0.8 cap | 99.07 | 99.15 | 0.00 | 4.75 | 0.0 | 79.1 | 4.70 |
| half B: leaf t=0.9 | 91.23 | 91.37 | 0.00 | 4.91 | 7.9 | 85.2 | 4.40 |
| half B: leaf t=0.5 | 88.55 | 89.01 | 0.00 | 4.97 | 7.9 | 90.2 | 4.32 |
| half B: leaf t=1.0 | 91.41 | 91.54 | 0.00 | 4.82 | 7.9 | 81.4 | 4.32 |
| half B: same name (baseline) | 97.42 | 98.05 | 0.00 | 4.84 | 0.0 | 86.6 | 4.72 |
| half B: genome t=0.8 cap | 99.03 | 99.16 | 0.00 | 4.83 | 0.0 | 85.5 | 4.79 |
| half B: leaf t=0.8 cap | 99.25 | 99.32 | 0.00 | 4.83 | 0.0 | 85.1 | 4.79 |

#### Leave-one-genome-out, by half

| config | strict precision % | lenient precision % | none % | mean rank | species % | genus+ % | yield |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 | 92.68 | 92.84 | 0.00 | 5.42 | 54.9 | 89.2 | 4.98 |
| half A: leaf t=0.5 | 90.58 | 90.98 | 0.00 | 5.46 | 55.8 | 91.7 | 4.92 |
| half A: leaf t=1.0 | 92.80 | 92.94 | 0.00 | 5.38 | 54.6 | 88.6 | 4.95 |
| half A: same name (baseline) | 95.83 | 97.33 | 0.00 | 5.30 | 50.5 | 83.7 | 5.09 |
| half A: genome t=0.8 cap | 98.68 | 98.82 | 0.00 | 5.35 | 49.1 | 88.5 | 5.28 |
| half A: leaf t=0.8 cap | 98.69 | 98.83 | 0.00 | 5.35 | 49.1 | 88.4 | 5.28 |
| half B: leaf t=0.9 | 94.60 | 94.74 | 0.00 | 5.47 | 56.1 | 92.3 | 5.15 |
| half B: leaf t=0.5 | 92.86 | 93.19 | 0.00 | 5.51 | 57.0 | 94.7 | 5.10 |
| half B: leaf t=1.0 | 94.71 | 94.84 | 0.00 | 5.43 | 55.9 | 90.8 | 5.12 |
| half B: same name (baseline) | 96.40 | 97.27 | 0.00 | 5.43 | 56.0 | 88.4 | 5.24 |
| half B: genome t=0.8 cap | 98.67 | 98.81 | 0.00 | 5.43 | 52.2 | 92.2 | 5.36 |
| half B: leaf t=0.8 cap | 98.78 | 98.89 | 0.00 | 5.43 | 52.2 | 92.1 | 5.36 |


### GTDB 226 → 232: tuned on half of the phyla, judged on the other half

- half A: 92 phyla, 71,354 species, 363,453 genomes; largest: p__Pseudomonadota (264,702), p__Actinomycetota (59,159), p__Cyanobacteriota (7,033), p__Desulfobacterota (6,569)
- half B: 95 phyla, 71,815 species, 363,452 genomes; largest: p__Bacillota (191,667), p__Bacteroidota (91,633), p__Bacillota_I (12,535), p__Campylobacterota (12,401)

| picked on | picked | pick: strict % | pick: yield | held out: strict % | held out: lenient % | held out: yield | fallback held out: strict % | fallback: yield |
|---|---|---|---|---|---|---|---|---|
| half A | leaf t=0.8 cap | 99.62 | 5.38 | 99.71 | 99.73 | 5.38 | 94.90 | 5.15 |
| half B | leaf t=0.8 cap | 99.71 | 5.38 | 99.62 | 99.69 | 5.38 | 95.43 | 5.17 |

Both halves and the full set pick the same configuration (ignoring the ladder): **yes** (half A `leaf t=0.8 cap`, half B `leaf t=0.8 cap`, all `leaf t=0.8 cap`).  On each held-out half the pick has a strict precision of at least 95 % and a yield at least 0.1 above the fallback's: **yes**.  So this pair supports a default other than the fallback.

#### Leave-one-species-out, by half

| config | strict precision % | lenient precision % | none % | mean rank | species % | genus+ % | yield |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 | 92.38 | 92.46 | 0.00 | 4.95 | 7.0 | 89.1 | 4.50 |
| half A: leaf t=0.5 | 90.67 | 91.01 | 0.00 | 4.98 | 7.0 | 91.9 | 4.45 |
| half A: leaf t=1.0 | 92.50 | 92.58 | 0.00 | 4.91 | 7.0 | 86.7 | 4.47 |
| half A: same name (baseline) | 98.24 | 99.29 | 0.00 | 4.86 | 0.0 | 87.4 | 4.78 |
| half A: leaf t=0.8 cap | 99.56 | 99.65 | 0.00 | 4.87 | 0.0 | 89.0 | 4.85 |
| half B: leaf t=0.9 | 91.28 | 91.33 | 0.00 | 4.93 | 8.0 | 86.8 | 4.42 |
| half B: leaf t=0.5 | 89.00 | 89.26 | 0.00 | 4.97 | 8.0 | 90.4 | 4.35 |
| half B: leaf t=1.0 | 91.40 | 91.44 | 0.00 | 4.91 | 8.0 | 85.2 | 4.40 |
| half B: same name (baseline) | 98.31 | 98.63 | 0.00 | 4.87 | 0.0 | 89.1 | 4.79 |
| half B: leaf t=0.8 cap | 99.57 | 99.60 | 0.00 | 4.84 | 0.0 | 86.3 | 4.82 |

#### Leave-one-genome-out, by half

| config | strict precision % | lenient precision % | none % | mean rank | species % | genus+ % | yield |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 | 95.43 | 95.49 | 0.00 | 5.44 | 51.7 | 93.3 | 5.17 |
| half A: leaf t=0.5 | 94.40 | 94.62 | 0.00 | 5.46 | 51.8 | 94.9 | 5.14 |
| half A: leaf t=1.0 | 95.50 | 95.56 | 0.00 | 5.42 | 51.7 | 92.3 | 5.16 |
| half A: same name (baseline) | 98.29 | 99.30 | 0.00 | 5.36 | 47.6 | 90.0 | 5.29 |
| half A: leaf t=0.8 cap | 99.62 | 99.69 | 0.00 | 5.40 | 47.6 | 93.2 | 5.38 |
| half B: leaf t=0.9 | 94.90 | 94.94 | 0.00 | 5.45 | 53.5 | 92.3 | 5.15 |
| half B: leaf t=0.5 | 93.59 | 93.69 | 0.00 | 5.47 | 53.6 | 94.2 | 5.11 |
| half B: leaf t=1.0 | 94.98 | 95.00 | 0.00 | 5.44 | 53.5 | 91.6 | 5.14 |
| half B: same name (baseline) | 98.30 | 98.67 | 0.00 | 5.41 | 50.0 | 92.3 | 5.32 |
| half B: leaf t=0.8 cap | 99.71 | 99.73 | 0.00 | 5.40 | 48.9 | 92.0 | 5.38 |


### GTDB 232 → 226: tuned on half of the phyla, judged on the other half

- half A: 101 phyla, 72,400 species, 363,453 genomes; largest: p__Pseudomonadota (264,702), p__Actinomycetota (59,159), p__Cyanobacteriota (7,033), p__Acidobacteriota (5,457)
- half B: 103 phyla, 70,549 species, 363,452 genomes; largest: p__Bacillota (204,202), p__Bacteroidota (88,753), p__Campylobacterota (12,447), p__Patescibacteriota (10,828)

| picked on | picked | pick: strict % | pick: yield | held out: strict % | held out: lenient % | held out: yield | fallback held out: strict % | fallback: yield |
|---|---|---|---|---|---|---|---|---|
| half A | leaf t=0.8 cap | 99.73 | 5.37 | 99.75 | 99.77 | 5.39 | 94.79 | 5.15 |
| half B | leaf t=0.8 cap | 99.75 | 5.39 | 99.73 | 99.74 | 5.37 | 95.75 | 5.17 |

Both halves and the full set pick the same configuration (ignoring the ladder): **yes** (half A `leaf t=0.8 cap`, half B `leaf t=0.8 cap`, all `leaf t=0.8 cap`).  On each held-out half the pick has a strict precision of at least 95 % and a yield at least 0.1 above the fallback's: **yes**.  So this pair supports a default other than the fallback.

#### Leave-one-species-out, by half

| config | strict precision % | lenient precision % | none % | mean rank | species % | genus+ % | yield |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 | 92.92 | 92.98 | 0.00 | 4.92 | 6.5 | 87.8 | 4.51 |
| half A: leaf t=0.5 | 90.81 | 91.01 | 0.00 | 4.97 | 6.5 | 91.4 | 4.45 |
| half A: leaf t=1.0 | 93.05 | 93.11 | 0.00 | 4.88 | 6.5 | 84.5 | 4.47 |
| half A: same name (baseline) | 97.62 | 97.80 | 0.00 | 4.84 | 0.0 | 86.6 | 4.72 |
| half A: leaf t=0.8 cap | 99.61 | 99.63 | 0.00 | 4.86 | 0.0 | 87.6 | 4.84 |
| half B: leaf t=0.9 | 90.99 | 91.04 | 0.00 | 4.93 | 8.3 | 86.8 | 4.40 |
| half B: leaf t=0.5 | 89.12 | 89.21 | 0.00 | 4.97 | 8.3 | 89.5 | 4.34 |
| half B: leaf t=1.0 | 91.16 | 91.20 | 0.00 | 4.91 | 8.3 | 85.5 | 4.39 |
| half B: same name (baseline) | 98.62 | 98.76 | 0.00 | 4.83 | 0.0 | 86.0 | 4.77 |
| half B: leaf t=0.8 cap | 99.62 | 99.62 | 0.00 | 4.84 | 0.0 | 86.5 | 4.82 |

#### Leave-one-genome-out, by half

| config | strict precision % | lenient precision % | none % | mean rank | species % | genus+ % | yield |
|---|---|---|---|---|---|---|---|
| half A: leaf t=0.9 | 95.75 | 95.79 | 0.00 | 5.42 | 50.9 | 92.8 | 5.17 |
| half A: leaf t=0.5 | 94.54 | 94.65 | 0.00 | 5.45 | 50.9 | 94.7 | 5.14 |
| half A: leaf t=1.0 | 95.83 | 95.87 | 0.00 | 5.40 | 50.9 | 91.3 | 5.16 |
| half A: same name (baseline) | 97.72 | 97.88 | 0.00 | 5.31 | 43.5 | 90.0 | 5.20 |
| half A: leaf t=0.8 cap | 99.73 | 99.74 | 0.00 | 5.38 | 47.1 | 92.6 | 5.37 |
| half B: leaf t=0.9 | 94.79 | 94.81 | 0.00 | 5.45 | 54.3 | 92.4 | 5.15 |
| half B: leaf t=0.5 | 93.71 | 93.76 | 0.00 | 5.47 | 54.4 | 93.8 | 5.11 |
| half B: leaf t=1.0 | 94.89 | 94.91 | 0.00 | 5.44 | 54.3 | 91.8 | 5.14 |
| half B: same name (baseline) | 98.68 | 98.82 | 0.00 | 5.36 | 47.4 | 90.4 | 5.30 |
| half B: leaf t=0.8 cap | 99.75 | 99.77 | 0.00 | 5.40 | 49.6 | 92.1 | 5.39 |
