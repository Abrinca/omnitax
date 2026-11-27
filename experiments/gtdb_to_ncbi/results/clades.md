## Real clades, GTDB 232 into NCBI

What `gtdb.translate(clade, ncbi, ...)` answers; nothing but the options named is given.  `genomes` and `species` are what votes at all (leaf weights split a species' vote among its genomes).

### Answers

| clade | old (0.5, genome, no abstention) | leaf 0.9, no abstention | previous default (0.9, guard 0.2, no cap) | default (0.9, guard 0.3, cap) | 0.8, guard 0.3, cap | default without ladder and exclusion |
|---|---|---|---|---|---|---|
| g__Arenimonas | Arenimonas (genus) | Gammaproteobacteria (class) | Arenimonas (genus) | Arenimonas (genus) | Arenimonas (genus) | Gammaproteobacteria (class) |
| g__Ruminococcoides | Ruminococcus (genus) | Clostridia (class) | Ruminococcus (genus) | Ruminococcus (genus) | Ruminococcus (genus) | Clostridia (class) |
| o__Aenigmatarchaeales | Candidatus Aenigmatarchaeota archaeon (species) | Archaea (domain) | Archaea (domain) | Archaea (domain) | Candidatus Aenigmatarchaeota (phylum) | Archaea (domain) |
| g__Thiolapillus | Thiolapillus sp. (species) | Gammaproteobacteria (class) | Sedimenticolaceae (family) | Sedimenticolaceae (family) | Sedimenticola (genus) | Gammaproteobacteria (class) |

### Other named clades

| clade | old (0.5, genome, no abstention) | leaf 0.9, no abstention | previous default (0.9, guard 0.2, no cap) | default (0.9, guard 0.3, cap) | 0.8, guard 0.3, cap | default without ladder and exclusion |
|---|---|---|---|---|---|---|
| g__Micavibrio | Micavibrio aeruginosavorus (species) | Micavibrio (genus) | Micavibrio aeruginosavorus (species) | Micavibrio (genus) | Micavibrio (genus) | Micavibrio (genus) |
| g__Pseudomonas | Pseudomonas aeruginosa (species) | Pseudomonas (genus) | Pseudomonas (genus) | Pseudomonas (genus) | Pseudomonas (genus) | Pseudomonas (genus) |
| o__Woesearchaeales | Candidatus Woesearchaeota (phylum) | Archaea (domain) | Archaea (domain) | Archaea (domain) | Archaea (domain) | Archaea (domain) |
| f__Micavibrionaceae | Alphaproteobacteria (class) | Bacteria (domain) | Bacteria (domain) | Bacteria (domain) | Bacteria (domain) | Pseudomonadati (kingdom) |
| g__Escherichia | Escherichia coli (species) | Escherichia (genus) | Escherichia (genus) | Escherichia (genus) | Escherichia (genus) | Escherichia (genus) |
| s__Escherichia coli | Escherichia coli (species) | Escherichia coli (species) | Escherichia coli (species) | Escherichia coli (species) | Escherichia coli (species) | Escherichia coli (species) |

### Answers that the guard 0.3 and `cap` changed

Previous default (guard 0.2, no cap) against the default, with the weight behind each answer and the votes of the default placement (leaf weights, shares of all the weight) at the genus and the family.

| clade | previous default | default | genus votes | family votes |
|---|---|---|---|---|
| g__Micavibrio | Micavibrio aeruginosavorus (species); support 4 of 4, abstained 3 | Micavibrio (genus); support 7 of 7, abstained 0 | Micavibrio 100.0 % | Pseudobdellovibrionaceae 100.0 % |

### What the default answer rests on

`details=True`, nothing else given: `support` is the weight at or below the answer, `total` the weight that did not abstain there, `abstained` the votes above it, `unplaced` the votes with no node of the ladder.

| clade | genomes | species | answer | support | total | abstained | unplaced | all votes |
|---|---|---|---|---|---|---|---|---|
| g__Arenimonas | 120 | 83 | Arenimonas (genus) | 56.9762 | 57.9762 | 25.0238 | 0 | 83 |
| g__Ruminococcoides | 1531 | 222 | Ruminococcus (genus) | 152.798 | 155.218 | 66.7821 | 0 | 222 |
| o__Aenigmatarchaeales | 58 | 42 | Archaea (domain) | 42 | 42 | 0 | 0 | 42 |
| g__Thiolapillus | 221 | 20 | Sedimenticolaceae (family) | 17 | 18 | 2 | 0 | 20 |

### The votes by node, per rank

The default placement's votes (after the lift, in leaf weights) grouped by their ancestor at each rank, the heaviest four, and the votes above the rank as `(above RANK)`.

| clade | rank | weight by node |
|---|---|---|
| g__Arenimonas | phylum | Pseudomonadota 83 |
| g__Arenimonas | class | Gammaproteobacteria 79.7619; (above class) 2.2381; Alphaproteobacteria 1 |
| g__Arenimonas | order | Lysobacterales 64.619; (above order) 17.381; Hyphomicrobiales 1 |
| g__Arenimonas | family | Lysobacteraceae 61.119; (above family) 20.881; Rhizobiaceae 1 |
| g__Arenimonas | genus | Arenimonas 56.9762; (above genus) 25.0238; Rhizobium 1 |
| g__Ruminococcoides | phylum | Bacillota 217.873; (above phylum) 3.94714; Actinomycetota 0.113083; Bacteroidota 0.0644632 |
| g__Ruminococcoides | class | Clostridia 217.761; (above class) 4.04266; Coriobacteriia 0.113083; Bacteroidia 0.0644632 |
| g__Ruminococcoides | order | Eubacteriales 178.535; (above order) 42.9192; Lachnospirales 0.348707; Eggerthellales 0.111111 |
| g__Ruminococcoides | family | Oscillospiraceae 165.425; (above family) 54.2336; Eubacteriaceae 1.2084; Acutalibacteraceae 0.517143 |
| g__Ruminococcoides | genus | Ruminococcus 152.798; (above genus) 67.8229; Eubacterium 0.862242; Lachnoclostridium 0.333333 |
| o__Aenigmatarchaeales | phylum | Candidatus Aenigmatarchaeota 24.5; (above phylum) 13.5; Nanobdellota 3; Microcaldota 1 |
| o__Aenigmatarchaeales | class | (above class) 41; Candidatus Aenigmatarchaeia 1 |
| o__Aenigmatarchaeales | order | (above order) 41; Candidatus Aenigmatarchaeales 1 |
| o__Aenigmatarchaeales | family | (above family) 41; Candidatus Aenigmatarchaeaceae 1 |
| o__Aenigmatarchaeales | genus | (above genus) 41; Candidatus Aenigmatarchaeum 1 |
| g__Thiolapillus | phylum | Pseudomonadota 20 |
| g__Thiolapillus | class | Gammaproteobacteria 20 |
| g__Thiolapillus | order | Chromatiales 18; (above order) 2 |
| g__Thiolapillus | family | Sedimenticolaceae 17; (above family) 2; Chromatiaceae 1 |
| g__Thiolapillus | genus | Sedimenticola 15; (above genus) 3; Thiolapillus 2 |

## Real NCBI species, NCBI into GTDB 232

`ncbi.translate(taxid, gtdb, ...)` with nothing hidden: the genomes under the NCBI node vote with their GTDB species.

| NCBI species | default (the pair's defaults) | 0.9, leaf, no ranks | 0.8 | 0.7 | 0.5 | 0.5, genome weights |
|---|---|---|---|---|---|---|
| Escherichia coli (562) | Enterobacteriaceae (family) | Enterobacteriaceae (family) | Enterobacteriaceae (family) | Escherichia coli (species) | Escherichia coli (species) | Escherichia coli (species) |
| Staphylococcus aureus (1280) | Staphylococcus aureus (species) | Staphylococcus aureus (species) | Staphylococcus aureus (species) | Staphylococcus aureus (species) | Staphylococcus aureus (species) | Staphylococcus aureus (species) |
| Mycobacterium tuberculosis (1773) | Mycobacterium tuberculosis (species) | Mycobacterium tuberculosis (species) | Mycobacterium tuberculosis (species) | Mycobacterium tuberculosis (species) | Mycobacterium tuberculosis (species) | Mycobacterium tuberculosis (species) |
| Pseudomonas aeruginosa (287) | Pseudomonas aeruginosa (species) | Pseudomonas aeruginosa (species) | Pseudomonas aeruginosa (species) | Pseudomonas aeruginosa (species) | Pseudomonas aeruginosa (species) | Pseudomonas aeruginosa (species) |
| Bacillus subtilis (1423) | Bacillus subtilis (species) | Bacillus subtilis (species) | Bacillus subtilis (species) | Bacillus subtilis (species) | Bacillus subtilis (species) | Bacillus subtilis (species) |
| Salmonella enterica (28901) | Salmonella enterica (species) | Salmonella enterica (species) | Salmonella enterica (species) | Salmonella enterica (species) | Salmonella enterica (species) | Salmonella enterica (species) |
| Klebsiella pneumoniae (573) | Klebsiella pneumoniae (species) | Klebsiella pneumoniae (species) | Klebsiella pneumoniae (species) | Klebsiella pneumoniae (species) | Klebsiella pneumoniae (species) | Klebsiella pneumoniae (species) |
| Streptococcus pneumoniae (1313) | Streptococcus pneumoniae (species) | Streptococcus pneumoniae (species) | Streptococcus pneumoniae (species) | Streptococcus pneumoniae (species) | Streptococcus pneumoniae (species) | Streptococcus pneumoniae (species) |
| Helicobacter pylori (210) | Helicobacter (genus) | Helicobacter (genus) | Helicobacter (genus) | Helicobacter (genus) | Helicobacter (genus) | Helicobacter (genus) |
| Vibrio cholerae (666) | Vibrio cholerae (species) | Vibrio cholerae (species) | Vibrio cholerae (species) | Vibrio cholerae (species) | Vibrio cholerae (species) | Vibrio cholerae (species) |

### What the NCBI answers rest on

The votes of each NCBI species by GTDB node (leaf weights, so a node with many genomes does not outvote the rest; `genomes` is the number of genomes that vote): the three heaviest GTDB species, the two heaviest genera and the heaviest family, as a share of the weight.

| NCBI species | genomes | leaf weight | GTDB species | GTDB genera | GTDB family |
|---|---|---|---|---|---|
| Escherichia coli (562) | 48713 | 2403 | Escherichia coli 72.3 %; ECMA0423 sp047199055 24.8 %; G047199095 sp047199095 1.4 % | Escherichia 72.8 %; ECMA0423 24.8 % | Enterobacteriaceae 100.0 % |
| Staphylococcus aureus (1280) | 19447 | 4151 | Staphylococcus aureus 100.0 %; Mammaliicoccus sciuri_A 0.0 %; Staphylococcus haemolyticus 0.0 % | Staphylococcus 100.0 %; Mammaliicoccus 0.0 % | Staphylococcaceae 100.0 % |
| Mycobacterium tuberculosis (1773) | 7692 | 1803 | Mycobacterium tuberculosis 100.0 %; Mycobacterium simiae 0.0 %; Mycobacterium avium 0.0 % | Mycobacterium 100.0 %; Bifidobacterium 0.0 % | Mycobacteriaceae 100.0 % |
| Pseudomonas aeruginosa (287) | 12397 | 269 | Pseudomonas aeruginosa 100.0 %; Pseudomonas paraeruginosa 0.0 %; Aquipseudomonas juntendi 0.0 % | Pseudomonas 100.0 %; Aquipseudomonas 0.0 % | Pseudomonadaceae 100.0 % |
| Bacillus subtilis (1423) | 1212 | 43 | Bacillus subtilis 95.2 %; Bacillus inaquosorum 2.4 %; Bacillus atrophaeus 2.3 % | Bacillus 100.0 %; Stenotrophomonas 0.0 % | Bacillaceae 100.0 % |
| Salmonella enterica (28901) | 19470 | 1600 | Salmonella enterica 94.9 %; Salmonella arizonae 2.2 %; Salmonella diarizonae 1.7 % | Salmonella 100.0 %; Escherichia 0.0 % | Enterobacteriaceae 100.0 % |
| Klebsiella pneumoniae (573) | 28153 | 371 | Klebsiella pneumoniae 99.5 %; Klebsiella quasipneumoniae 0.3 %; Klebsiella ornithinolytica 0.3 % | Klebsiella 100.0 %; CAIOHZ01 0.0 % | Enterobacteriaceae 100.0 % |
| Streptococcus pneumoniae (1313) | 9658 | 299 | Streptococcus pneumoniae 100.0 %; Bacillus_A cereus 0.0 %; Streptococcus pneumoniae_F 0.0 % | Streptococcus 100.0 %; Bacillus_A 0.0 % | Streptococcaceae 100.0 % |
| Helicobacter pylori (210) | 2764 | 422 | Helicobacter pylori_BU 42.2 %; Helicobacter pylori_C 19.5 %; Helicobacter pylori 12.6 % | Helicobacter 100.0 %; CAIJNA01 0.0 % | Helicobacteraceae 100.0 % |
| Vibrio cholerae (666) | 2212 | 202 | Vibrio cholerae 100.0 %; Vibrio cholerae_D 0.0 %; Arthrobacter_D sp009728235 0.0 % | Vibrio 100.0 %; Arthrobacter_D 0.0 % | Vibrionaceae 100.0 % |

## GTDB 214.1 into 232, threshold 0.9 (weights and `cap` as each column says; no abstention, no ladder)

Genome weights (a), leaf weights (c), and each with `cap=True` (b: never finer than the source node).

| 214.1 node | a genome | c leaf | b genome+cap | b+c leaf+cap |
|---|---|---|---|---|
| g__Pseudomonas | Pseudomonas aeruginosa (species) | Pseudomonas (genus) | Pseudomonas (genus) | Pseudomonas (genus) |
| g__Escherichia | Enterobacteriaceae (family) | Escherichia (genus) | Enterobacteriaceae (family) | Escherichia (genus) |
| g__Streptomyces | Streptomyces (genus) | Streptomyces (genus) | Streptomyces (genus) | Streptomyces (genus) |
| g__Lactobacillus | Lactobacillus (genus) | Lactobacillus (genus) | Lactobacillus (genus) | Lactobacillus (genus) |
| g__Bacillus | Bacillus (genus) | Bacillus (genus) | Bacillus (genus) | Bacillus (genus) |
| g__Clostridium | Clostridium (genus) | Clostridium (genus) | Clostridium (genus) | Clostridium (genus) |
| f__Lachnospiraceae | Lachnospiraceae (family) | Lachnospiraceae (family) | Lachnospiraceae (family) | Lachnospiraceae (family) |

Inputs:

```json
{
 "gtdb": "Taxonomy(gtdb:232)",
 "ncbi": "Taxonomy(ncbi:2026-11-26)",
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
 "releases": [
  "Taxonomy(gtdb:214.1)",
  "Taxonomy(gtdb:232)"
 ],
 "gtdb 214.1 files": [
  {
   "source": "https://data.gtdb.ecogenomic.org/releases/release214/214.1/ar53_taxonomy_r214.tsv.gz",
   "size": 119958,
   "sha256": "7043b59f6026f7da416484cc744b557b8ae90519e824e04253bdd9d70d4ec22d",
   "verified": null,
   "modified": "2026-11-26"
  },
  {
   "source": "https://data.gtdb.ecogenomic.org/releases/release214/214.1/bac120_taxonomy_r214.tsv.gz",
   "size": 4211682,
   "sha256": "7d45f99de329707d146a2423579ad224cf8d4eeb31dcb5833d51d8cb37402c1b",
   "verified": null,
   "modified": "2026-11-26"
  }
 ],
 "gtdb 232 files (releases file)": [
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
 ]
}
```
