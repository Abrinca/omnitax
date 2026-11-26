"""The nearest-NCBI-taxon walk of sylphd, with any setting of ``translate``: the rank distribution of the answers.

For each lineage of a table (``key<TAB>d__...;p__...;s__...``), walk the GTDB clades from the species upwards and take the first
clade with a placement: ``gtdb.translate(clade, ncbi, details=True, exclude=ncbi.uninformative, ranks=GTDB_RANKS, **options)``
(one translation per clade).  Prints the rank distribution as JSON.  Read only.  See benchmarks/README.md ("GlobDB").

    uv run python benchmarks/nearest_walk.py lineages.tsv taxonomies.sqlite --threshold 0.8   # abstention is the default; --min-informative off for plain voting
"""

from __future__ import annotations

import argparse
import json
from collections import Counter

import omnitax
from omnitax import GTDB_RANKS


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("lineages", help="tab separated: key, GTDB lineage string")
    ap.add_argument("db", help="an omnitax file with gtdb:232 (or --gtdb) and ncbi, linked by genomes (kind genome)")
    ap.add_argument("--gtdb", default="gtdb:232")
    ap.add_argument("--ncbi", default="ncbi")
    ap.add_argument("--threshold", type=float)
    ap.add_argument("--weight", default="leaf", choices=("leaf", "genome"))
    ap.add_argument("--min-informative", help="a share, or off [the library default]")
    args = ap.parse_args()
    gtdb, ncbi = omnitax.open(args.db, args.gtdb), omnitax.open(args.db, args.ncbi)
    options = {} if args.threshold is None else {"threshold": args.threshold}
    if args.min_informative is not None:
        options["min_informative"] = False if args.min_informative == "off" else float(args.min_informative)
    cache: dict = {}

    def place(clade: str):
        if clade not in cache:
            node = gtdb.get(clade)
            p = gtdb.translate(node, ncbi, details=True, exclude=ncbi.uninformative, ranks=GTDB_RANKS, weight=args.weight, **options) if node else None
            cache[clade] = (p.taxon.rank, p.taxon.rank == "species" and p.taxon._rec.attrs.get("specified_species") == 0) if p and p.taxon else None
        return cache[clade]

    ranks, informal, none = Counter(), 0, 0
    with open(args.lineages) as table:
        for line in table:
            clades = [c for c in reversed(line.rstrip("\n").split("\t")[1].split(";")) if len(c) > 3]
            found = next((p for p in map(place, clades) if p), None)
            if found:
                ranks[found[0]] += 1
                informal += found[1]
            else:
                none += 1
    print(json.dumps({"ranks": ranks, "informal_species": informal, "no_answer": none}))


if __name__ == "__main__":
    main()
