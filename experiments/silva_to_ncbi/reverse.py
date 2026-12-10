"""NCBI -> SILVA 138.2 SSU: how well does ``translate`` agree with held-out sequences?

The same sequences and halves as ``measure.py`` (half 0: the links; half 1: the truth), but the translation goes the other way.
The NCBI side has the links of half 0 only; the SILVA side has all of them (the links that map a key to a SILVA node are not
the truth for half 1 when the NCBI side only offers half 0's keys to vote).  The truth of an NCBI node is the SILVA nodes of
the half-1 sequences whose current NCBI taxid is that node (each sequence once).  A held-out sequence is a hit when the
answer is its SILVA node or an ancestor of it.  Yield and thresholds as in ``measure.py``.

Run from the repository root::

    uv run --with numpy python -m experiments.silva_to_ncbi.reverse --data scratch/mappings/silva --ncbi scratch/cache/new_taxdump.tar.gz --out experiments/silva_to_ncbi/results/reverse-split-a
"""

from __future__ import annotations

import argparse
import collections
import json
import zlib
from pathlib import Path

import omnitax
from omnitax.loaders import ena_seq_links, silva_seq_links

from .measure import LADDER, THRESHOLDS, taxmap

SILVA_TAXMAP = "taxmap_slv_ssu_ref_nr_138.2.txt.gz"
ENA_TAXMAP = "taxmap_embl-ebi_ena_ssu_ref_nr99_138.2.txt.gz"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--data", required=True)
    p.add_argument("--ncbi", required=True)
    p.add_argument("--salt", default="")
    p.add_argument("--out", required=True)
    args = p.parse_args()
    data = Path(args.data)

    silva_node = taxmap(data / SILVA_TAXMAP)
    ena_taxid = taxmap(data / ENA_TAXMAP)
    keys = sorted(silva_node.keys() & ena_taxid.keys())
    half = {k: zlib.crc32(f"{args.salt}{k}".encode()) % 2 for k in keys}

    silva = omnitax.load("silva", "ssu_138.2", files=[data / "tax_slv_ssu_138.2.txt.gz"])
    ncbi = omnitax.load("ncbi", files=[args.ncbi])
    silva_all = silva.with_links(silva_seq_links([data / SILVA_TAXMAP]))
    ncbi_a = ncbi.with_links(link for link in ena_seq_links([data / ENA_TAXMAP], ncbi) if half[link.key] == 0)

    truth: dict[str, list[str]] = collections.defaultdict(list)  # current NCBI taxid -> SILVA nodes of its half-1 sequences
    resolved = {link.key: link.node for link in ena_seq_links([data / ENA_TAXMAP], ncbi)}
    for k in keys:
        if half[k] == 1 and k in resolved:
            truth[resolved[k]].append(silva_node[k])
    scored = sum(len(v) for v in truth.values())
    silva_ids = sorted({s for v in truth.values() for s in v})
    lineage: dict[str, dict[str, int]] = {}  # SILVA node -> ancestor-or-self id -> depth on the ladder
    for s, chain in zip(silva_ids, silva.lineages(silva_ids)):
        depth = 0
        lineage[s] = {}
        for r in chain:
            depth += r.rank in LADDER
            lineage[s][r.id] = depth

    results = {
        "sequences": len(keys),
        "held_out_with_ncbi_taxid": scored,
        "scored_ncbi_nodes": len(truth),
        "ncbi_source": ncbi.version,
        "silva_source": silva.version,
        "salt": args.salt,
        "thresholds": {},
    }
    for threshold in THRESHOLDS:
        answered = answered_seqs = hits = 0
        depth_sum = 0
        by_rank: collections.Counter[str] = collections.Counter()
        for node, silva_here in truth.items():
            placement = ncbi_a.translate(node, silva_all, threshold=threshold, details=True)
            if placement.taxon is None:
                continue
            answered += 1
            answered_seqs += len(silva_here)
            by_rank[placement.taxon.rank] += 1
            for s in silva_here:
                if placement.taxon.id in lineage[s]:
                    hits += 1
                    depth_sum += lineage[s][placement.taxon.id]
        results["thresholds"][str(threshold)] = {
            "answered_nodes": answered,
            "answered_share_of_nodes": answered / len(truth),
            "answered_share_of_sequences": answered_seqs / scored,
            "hit_share_of_answered_sequences": hits / answered_seqs if answered_seqs else None,
            "hit_share_of_all_sequences": hits / scored,
            "yield": depth_sum / scored,
            "answer_ranks": dict(by_rank.most_common()),
        }
        print(f"threshold {threshold}: {answered}/{len(truth)} nodes answered, hits {hits}/{scored} sequences", flush=True)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "measure.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
