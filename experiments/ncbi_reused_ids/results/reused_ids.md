# Reused deleted NCBI taxids

Made by `experiments/ncbi_reused_ids/reused_ids.py` from NCBI's monthly archive and the taxid-changelog; `reused_ids.json` has the numbers and the provenance (URL, size, sha256) of every file.

Between the dumps of 2025-06-01 and 2026-11-01: 123,787 ids are in `delnodes.dmp` of the first and not nodes there, and are nodes in the second (`omnitax diff`'s `reused_deleted`); 95 are merged in the first and nodes in the second (`reused_merged`); 239,690 ids are new.

## Was the id a live node in an earlier dump?

Dumps of the archive, every half year from 2018-12-01 to 2025-01-01, for the reused deleted ids only:

| dump | live node | in delnodes.dmp | in merged.dmp | not mentioned |
|---|---|---|---|---|
| 2018-12-01 | 177 | 70,010 | 2 | 53,598 |
| 2019-07-01 | 209 | 73,031 | 2 | 50,545 |
| 2020-01-01 | 443 | 76,075 | 2 | 47,267 |
| 2020-07-01 | 456 | 77,452 | 2 | 45,877 |
| 2021-01-01 | 483 | 80,088 | 2 | 43,214 |
| 2021-07-01 | 477 | 84,012 | 2 | 39,296 |
| 2022-01-01 | 449 | 86,053 | 2 | 37,283 |
| 2022-07-01 | 349 | 88,509 | 2 | 34,927 |
| 2023-01-01 | 287 | 89,382 | 2 | 34,116 |
| 2023-07-01 | 242 | 90,489 | 2 | 33,054 |
| 2024-01-01 | 187 | 92,910 | 2 | 30,688 |
| 2024-07-01 | 125 | 97,145 | 2 | 26,515 |
| 2025-01-01 | 70 | 106,787 | 2 | 16,928 |

* Live in at least one of these dumps: **985**; in none of them: **122,802**.
* Of those live earlier, 927 had the name they have now in every dump where they were live, 27 another name in every one, the rest differ between dumps.
* Of those never live, 69,977 were already in `delnodes.dmp` of 2018-12-01.

## The taxid-changelog (every version from 2013-02-21, monthly since 2014-08, to 2026-05-01)

* Live in some version up to 2025-06-01: **1,244**; never: **122,543**.
* Of the never live: 48,622 were deleted already in the first version (they may have been live before it), 73,921 were first listed as deleted later without having been a node in any version before.
* Time from the id's last `DELETE` (up to the first dump) to the version where it is a node again, for the never live:

| time | ids |
|---|---|
| not yet in the changelog (it ends 2026-05) | 85,736 |
| 13 to 60 months | 14,682 |
| 4 to 12 months | 12,867 |
| more than 60 months | 1,818 |
| 1 month | 6,040 |
| 2 to 3 months | 1,400 |

## The 95 merged ids that are nodes again (`reused_merged`)

What the id led to in the first dump, and what it is in the second:

| id | merged into | name of that node then | name of the id now |
|---|---|---|---|
| 4962 | 604195 | Cyberlindnera | Williopsis |
| 6121 | 6120 | Heteractis sp. | Radianthus sp. |
| 7552 | 2250572 | Lithobius maqinensis | Lithobius forficatus |
| 31167 | 3279321 | Hormiphora cucumis | Beroe cucumis |
| 34359 | 4919 | Pichia | Hansenula |
| 34581 | 1912890 | Tritia | Ilyanassa |
| 35320 | 3052452 | Orthobunyavirus turlockense | Turlock virus |
| 36030 | 1194211 | Wickerhamomyces subpelliculosus | Hansenula subpelliculosa |
| 45146 | 389665 | Nemania diffusa | Herpotrichia diffusa |
| 47640 | 34587 | Katharina tunicata | Katharina sp. |
| 61401 | 146712 | Puma | Herpailurus |
| 62006 | 174156 | Narceus annularis | Glomeris marginata |
| 68427 | 39609 | Chiromantis | Chiromantis |
| 71918 | 2074862 | Rhodocollybia maculata | Rhodocollybia maculata |
| 97401 | 53446 | Streptomyces cinnamoneus | Streptomyces sapporonensis |
| 98969 | 41011 | Tineoidea | Gracillarioidea |
| 113627 | 124036 | Berkeleyomyces basicola | Thielavia basicola |
| 139099 | 409239 | Aegerita | Bulbillomyces |
| 145566 | 3210435 | Phoenicobius oblongus | Megalobulimus oblongus |
| 145640 | 928741 | Cochlostoma elegans | Pomatias elegans |
| 168776 | 168775 | Physalia physalis | Physalia megalista |
| 172958 | 269642 | Hydropuntia secunda | Gracilaria secunda |
| 174728 | 3148514 | Potamites ocellatus | Potamites ecpleopus |
| 176837 | 1982001 | Hebeloma nauseosum | Russula nauseosa |
| 186656 | 2074862 | Rhodocollybia maculata | Gomphidius maculatus |
| 280526 | 171330 | Amalophyllon divaricatum | Amalophyllon ecuadoranum |
| 295696 | 111406 | Oreina elongata | Tillus elongatus |
| 313519 | 41503 | Centaurea | Crocodilium |
| 317370 | 3372841 | Ranoidea papua | Nyctimystes papua |
| 317553 | 2932787 | Tegorhynchus | Illiosentis |
| 319663 | 175406 | Teline rosmarinifolia | Genista linifolia |
| 334440 | 3281232 | Cladiella tuberculosa | Palythoa tuberculosa |
| 351730 | 486202 | Danafungia horrida | Danafungia danai |
| 375149 | 297730 | Stelligera rigida | Verongula rigida |
| 377361 | 260129 | Acca | Feijoa |
| 379940 | 73184 | Pelargonium caffrum | Geranium afrum |
| 406276 | 52652 | Aphyosemion | Diapteron |
| 411359 | 322019 | Chlorovirus heliozoae | Acanthocystis turfacea chlorella virus 1 |
| 451456 | 451455 | Neocallimastigomycetes | Neocallimastigomycota |
| 451824 | 1264859 | Entomophthoromycotina | Entomophthoromycotina |
| 479602 | 335742 | Bothropoma | Neocollonia |
| 496414 | 117858 | Dipturus | Zearaja |
| 508948 | 500099 | Drupa | Ricinella |
| 516904 | 1550550 | Parthenope longimanus | Carcinoplax longimana |
| 596334 | 2493799 | Marasmius wettsteinii | Marasmiellus tenerrimus |
| 597952 | 597951 | Amegilla albigena | Amegilla albigenella |
| 597955 | 597956 | Amegilla andresi | Amegilla amymone |
| 611707 | 3052444 | Orthobunyavirus tacaiumaense | Tacaiuma virus |
| 619326 | 1332040 | Neourostylopsis flavicana | Metaurostylopsis eigneri |
| 715377 | 1499505 | Orthezia urticae | Aphis urticata |
| 942655 | 469328 | Callyspongia ramosa | Raspailia ramosa |
| 992344 | 3372073 | Limnonectes liui | Limnonectes limborgi |
| 1001065 | 130139 | Mammillaria | Cochemiea |
| 1134030 | 120029 | Scolecofusarium ciliatum | Volutellonectria ciliata |
| 1245232 | 199113 | Primulina subulata var. guilinensis | Primulina gueilinensis |
| 1304151 | 1214574 | Diaporthe phoenicicola | Diaporthe arecae |
| 1304240 | 856731 | Salinisphaera orenii | Salinisphaera orenii subsp. halophila |
| 1319981 | 3371589 | Chiromantis senapatiensis | Feihyla hansenae |
| 1394178 | 3103817 | Actinomadura welshii | Actinomadura madurae LIID-AJ290 |
| 1421204 | 3246657 | Eucithara turricula | Propebela turricula |
| 1586252 | 1284353 | Helenozyma baotianmanensis | Helenozyma baotianmanensis |
| 1659924 | 2569430 | Alopecosa moesta | Clubiona moesta |
| 1678226 | 3052395 | Orthobunyavirus guajaraense | Guajara virus |
| 1765646 | 448051 | Cytospora schulzeri | Cytospora parasitica |
| 1819305 | 3052449 | Orthobunyavirus thimiriense | Thimiri virus |
| 1884862 | 1911688 | Cyberlindnera sp. | Williopsis sp. |
| 1888695 | 1555500 | Antennodes setifera | Antepirrhoe semiatrata |
| 1891262 | 3196541 | Labyrinthus plicatus | Stenomelania plicaria |
| 1911708 | 1916385 | Leucheria suaveolens | Leucheria hahnii |
| 1955088 | 2040742 | Crocicreas sp. | Cyathicula sp. |
| 2109638 | 1794739 | Porcellanaster | Caulaster |
| 2508942 | 1385994 | Discina ancilis | Discina perlata |
| 2544870 | 143297 | Unio crassus | Unio nanus |
| 2545472 | 620023 | Buccinulum lineatum | Hinea lineata |
| 2651918 | 3071318 | Vibrio phage XacF13 | Xanthomonas phage XaF13 |
| 2804792 | 2079626 | Acroricnus peronatus | Exetastes peronatus |
| 2913465 | 2003340 | Agonita chinensis | Dactylispa chinensis |
| 2950568 | 3218773 | Smaragdia pulcherrima | Smaragdia souverbiana |
| 2951298 | 3187613 | Euglandina truncata | Retusa truncatula |
| 3020061 | 3414734 | Trechispora pileata | Trechispora bisterigmata |
| 3042048 | 1794740 | Porcellanaster ceruleus | Caulaster pedunculatus |
| 3102695 | 2109368 | Pourthiaea arguta | Pourthiaea magnoliifolia |
| 3109157 | 2754583 | Pholiotina microspora | Pholiotina micropora |
| 3111421 | 3179563 | Cochlitoma zuluensis | Cochlitoma churchilliana |
| 3112315 | 1594235 | Aphelia viburniana | Aphelia viburnana |
| 3133091 | 706562 | [Lactobacillus] rogosae | Lachnospira rogosae (ex Hitch et al. 2025) |
| 3137376 | 3250069 | Minnivola pyxidata | Anomiostrea coralliophila |
| 3193233 | 870545 | Hemicycla modesta | Helicostyla modesta |
| 3223197 | 649012 | Bostryx sordidus | Trachia sordida |
| 3230375 | 2840582 | Sakamotonia | Candidatus Copromonas (nom. illeg.) |
| 3248887 | 3248888 | Ascarosepion tullbergi | Ascarosepion rozella |
| 3350584 | 1266903 | Acanthocyclops americanus | Acanthocyclops americanus americanus |
| 3350586 | 415614 | Acanthocyclops robustus | Acanthocyclops robustus robustus |
| 3351171 | 298422 | Acanthocyclops viridis | Acanthocyclops viridis viridis |
| 3353856 | 1628151 | Coptodon camerunensis | Coptodon cameronensis |

A dump sees an id only if it was live on its day: an id that lived between two dumps is not seen (the half-yearly series misses most of them; the changelog's monthly versions miss those that lived less than a month).
