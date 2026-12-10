"""SILVA 138.2 SSU -> GTDB 232: how well does ``translate`` agree with held-out genomes?

The genome links to SILVA come from GTDB's own SSU hits (``ssu_silva_blast_subject_id``, identity ``ssu_silva_blast_perc_identity``,
the metadata of r232).  The genomes that have a hit are split in two halves by ``crc32(salt + accession) % 2``.  The SILVA side gets
the links of half 0 only; half 1 is the truth: for each SILVA node, the GTDB nodes of its held-out genomes (each genome once),
only for genomes whose hit passes the strictest identity cut-off (99%), so that every cut-off is scored on the same genomes.  A translation is a hit for a genome when the answer is its GTDB
node or an ancestor of it.  Internal SILVA nodes with no held-out genome of their own are not scored.

The direction is SILVA -> GTDB: the votes come from the source side's links, and GTDB's own genome links cannot be held back
(they come with its taxonomy file).  GTDB -> SILVA is therefore not measured here.

Run from the repository root::

    uv run --with numpy python -m experiments.gtdb_silva.measure --data scratch/mappings/silva --cache scratch/cache --out experiments/gtdb_silva/results/phylum-a
    (the commands for every result are in experiments/gtdb_silva/summary.md)
"""

from __future__ import annotations

import argparse
import collections
import json
import zlib
from pathlib import Path

import omnitax
from omnitax.loaders import gtdb_silva_links

from ..silva_to_ncbi.measure import LADDER, THRESHOLDS

CUTOFFS = (None, 97.0, 99.0)  # percent identity of the SSU hit; None keeps every hit


def phylum_of(gtdb: omnitax.Taxonomy, nodes: dict[str, str | None]) -> dict[str, str | None]:
    """The GTDB phylum (its node id) of each genome's node: one batch of lineages."""
    ids = sorted({n for n in nodes.values() if n})
    phylum_node = {node: next((r.id for r in chain if r.rank == "phylum"), None) for node, chain in zip(ids, gtdb.lineages(ids))}
    return {k: phylum_node.get(n) if n else None for k, n in nodes.items()}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--data", required=True, help="directory with SILVA's taxmap and taxonomy files")
    p.add_argument("--cache", required=True, help="directory with GTDB r232's metadata and taxonomy files")
    p.add_argument("--salt", default="", help="the key of the halves: another salt is another split")
    p.add_argument("--split", choices=("phylum", "random"), default="phylum", help="phylum: whole phyla on one side (the decision); random: genomes at random (stability only)")
    p.add_argument("--in-sample", action="store_true", help="the full set: every genome is a link and a truth, nothing is held out (reported, not a pass)")
    p.add_argument("--out", required=True)
    args = p.parse_args()
    data, cache = Path(args.data), Path(args.cache)

    metadata = [cache / "ar53_metadata_r232.tsv.gz", cache / "bac120_metadata_r232.tsv.gz"]
    taxmap = [data / "taxmap_slv_ssu_ref_nr_138.2.txt.gz"]
    silva = omnitax.load("silva", "ssu_138.2", files=[data / "tax_slv_ssu_138.2.txt.gz"])
    gtdb = omnitax.load("gtdb", "232", files=[cache / "ar53_taxonomy_r232.tsv.gz", cache / "bac120_taxonomy_r232.tsv.gz"])

    hits = {link.key: link for link in gtdb_silva_links(metadata, taxmap)}  # every genome with a SILVA hit, with its node
    found = gtdb.links(list(hits), "genome")  # one batch: key -> Linked (or the candidates, when ambiguous)
    gtdb_node = {k: getattr(found.get(k), "taxon", None) and found[k].taxon.id for k in hits}  # the genome's GTDB node, None when unknown or ambiguous
    if args.split == "phylum":  # every genome of a phylum on the same side
        clade = phylum_of(gtdb, gtdb_node)
        half = {k: zlib.crc32(f"{args.salt}{clade.get(k) or ''}".encode()) % 2 for k in hits}
    else:
        half = {k: zlib.crc32(f"{args.salt}{k}".encode()) % 2 for k in hits}
    lineage_cache: dict[str, dict[str, int]] = {}

    results = {
        "genomes_with_a_silva_hit": len(hits),
        "split": "in-sample" if args.in_sample else args.split,
        "held_out": sum(args.in_sample or half[k] == 1 for k in hits),
        "held_out_with_a_gtdb_node": sum((args.in_sample or half[k] == 1) and gtdb_node[k] is not None for k in hits),
        "gtdb_source": gtdb.version,
        "silva_source": silva.version,
        "salt": args.salt,
        "cutoffs": {},
    }
    # one truth for every cut-off: the held-out genomes that pass the strictest cut (99%), so the cut-offs are scored on the same genomes
    strictest = list(gtdb_silva_links(metadata, taxmap, min_identity=max(c for c in CUTOFFS if c is not None)))
    truth: dict[str, list[str]] = collections.defaultdict(list)  # SILVA node -> GTDB nodes of its held-out genomes
    for link in strictest:
        if (args.in_sample or half[link.key] == 1) and gtdb_node[link.key] is not None:
            truth[link.node].append(gtdb_node[link.key])
    scored = sum(len(v) for v in truth.values())
    for cutoff in CUTOFFS:
        links = list(gtdb_silva_links(metadata, taxmap, min_identity=cutoff))
        passing = {link.key for link in links}
        silva_a = silva.with_links(link for link in links if args.in_sample or half[link.key] == 0)
        need = sorted({t for v in truth.values() for t in v} - lineage_cache.keys())
        for t, chain in zip(need, gtdb.lineages(need)):
            depth = 0
            lineage_cache[t] = {}
            for r in chain:
                depth += r.rank in LADDER
                lineage_cache[t][r.id] = depth
        grid: dict[str, dict] = {}
        for threshold in THRESHOLDS:
            answered = answered_seqs = hits_n = 0
            depth_sum = 0
            by_rank: collections.Counter[str] = collections.Counter()
            for node, gtdb_here in truth.items():
                placement = silva_a.translate(node, gtdb, threshold=threshold, details=True)
                if placement.taxon is None:
                    continue
                answered += 1
                answered_seqs += len(gtdb_here)
                by_rank[placement.taxon.rank] += 1
                for g in gtdb_here:
                    if placement.taxon.id in lineage_cache[g]:
                        hits_n += 1
                        depth_sum += lineage_cache[g][placement.taxon.id]
            grid[str(threshold)] = {
                "answered_nodes": answered,
                "answered_share_of_nodes": answered / len(truth) if truth else None,
                "answered_share_of_genomes": answered_seqs / scored if scored else None,
                "hit_share_of_all_genomes": hits_n / scored if scored else None,
                "precision_among_answers": hits_n / answered_seqs if answered_seqs else None,
                "yield": depth_sum / scored if scored else None,
                "answer_ranks": dict(by_rank.most_common()),
            }
            print(f"cutoff {cutoff} threshold {threshold}: {answered}/{len(truth)} nodes answered, hits {hits_n}/{scored} genomes", flush=True)
        results["cutoffs"][str(cutoff)] = {"links_passing": len(passing), "scored_silva_nodes": len(truth), "scored_genomes": scored, "thresholds": grid}

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "measure.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps({k: v for k, v in results.items() if k != "cutoffs"}, indent=2))


if __name__ == "__main__":
    main()
