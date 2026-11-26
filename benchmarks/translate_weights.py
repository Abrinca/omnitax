"""Leave-out benchmark: genome or leaf weights, with or without a cap, for placing a GTDB clade into NCBI.

Evaluates the options of ``Taxonomy.translate`` (see benchmarks/README.md):

* ``weight``: ``genome`` (every genome votes 1) or ``leaf`` (every GTDB species of the clade votes 1 in
  total, split among its genomes);
* ``cap``: never answer finer than the GTDB level of the clade (species, genus, ... on standard ranks).

The data, the scenarios and the nearest-taxon walk are those of ``consensus.py`` (leave-one-genome-out:
hide a genome, predict from its species, then genus, ...; leave-one-species-out: hide a species, predict
from its genus, ...).  Rules are re-implemented on precomputed per-clade weight tables, so hiding is a
subtraction; ``--verify`` cross-checks whole-clade placements against ``Taxonomy.translate``.

    uv run python benchmarks/translate_weights.py --taxdump scratch/cache/new_taxdump.tar.gz \
        --gtdb-dir scratch/gtdb232 --cache scratch/gtdb232/prepared.pkl --verify 300
"""

from __future__ import annotations

import argparse
import pickle
import random
import resource
import time
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

import consensus as base  # prepare(), the scoring helpers; imports omnitax
from consensus import LEVELS, STANDARD_RANKS, log, prepare, summary, table

THRESHOLDS = (0.9, 0.95)
MODES = ("genome", "leaf")
EPSILON = 1e-9  # omnitax.core.EPSILON
COMBOS = [(m, cap, t) for t in THRESHOLDS for cap in (False, True) for m in MODES]
LABEL = {("genome", False): "a genome", ("leaf", False): "c leaf", ("genome", True): "b genome+cap", ("leaf", True): "b+c leaf+cap"}


class Tables:
    """Weights of every GTDB clade ``(level, id)`` per mode, as counters over NCBI nodes (summed over the
    lifted taxids' lineages), and per species the genome counts they are made of."""

    def __init__(self, data: dict) -> None:
        self.paths, self.depth, self.ridx, self.lift = data["paths"], data["depth"], data["ridx"], data["lift"][False]
        self.lineage = data["lineage"]
        tax = defaultdict(Counter)  # species -> lifted taxid -> genomes (eligible ones only)
        for sid, node, elig in data["genomes"]:
            if elig:
                tax[sid][node] += 1
        self.tax, self.n = tax, {s: sum(c.values()) for s, c in tax.items()}
        self.gn: dict = {}  # species -> node -> genomes below it
        self.clade = {m: defaultdict(Counter) for m in MODES}
        self.total = {m: defaultdict(float) for m in MODES}
        for sid, tc in tax.items():
            gn: Counter = Counter()
            for t, c in tc.items():
                for n in self.paths[t]:
                    gn[n] += c
            self.gn[sid] = gn
            leaf = {n: c / self.n[sid] for n, c in gn.items()}
            for lvl, cid in enumerate(self.lineage[sid]):
                self.clade["genome"][lvl, cid].update(gn)
                self.clade["leaf"][lvl, cid].update(leaf)
                self.total["genome"][lvl, cid] += self.n[sid]
                self.total["leaf"][lvl, cid] += 1
        self.where: dict = {}  # any node on a lineage -> (a lineage through it, its index there)
        for path in self.paths.values():
            for i, n in enumerate(path):
                self.where.setdefault(n, (path, i))
        self._sorted: dict = {}
        self.memo: dict = {}

    def sorted_nodes(self, mode: str, key) -> list:
        k = (mode, key)
        if k not in self._sorted:
            counts = self.clade[mode][key]
            self._sorted[k] = sorted(counts, key=counts.__getitem__, reverse=True)
        return self._sorted[k]

    def place(self, mode: str, key, delta: dict, dtotal: float, thr: float):
        """The deepest node with more than ``thr`` of (clade weight + delta), lifted to a standard rank
        (None: no such node, or no standard rank at or above it)."""
        counts = self.clade[mode][key]
        total = self.total[mode][key] + dtotal
        if total <= 1e-12:
            return None
        limit = thr * total * (1 + EPSILON)
        rise = max([0.0, *delta.values()])
        best, bkey = None, None
        for n in self.sorted_nodes(mode, key):
            c = counts[n]
            if c + rise <= limit:
                break
            adj = c + delta.get(n, 0.0)
            if adj > limit and (bkey is None or (self.depth[n], adj) > bkey):
                best, bkey = n, (self.depth[n], adj)
        return (self.lift.get(best) or None) if best is not None else None

    def cap(self, node: int, lvl: int) -> int:
        """The nearest ancestor-or-self of a standard rank no finer than level ``lvl``."""
        if self.ridx[node] <= lvl:
            return node
        path, i = self.where[node]
        return next((n for n in reversed(path[: i + 1]) if self.ridx.get(n, 99) <= lvl), node)

    def walk(self, mode: str, start: int, sid, delta: dict, dtotal: float, thr: float, memo_key=None):
        """The first clade from level ``start`` upwards that predicts: ``(standard node, level)``."""
        for lvl in range(start, -1, -1):
            key = (lvl, self.lineage[sid][lvl])
            memo = (mode, thr, key, memo_key)
            if memo_key is not None and memo in self.memo:
                node = self.memo[memo]
            else:
                node = self.place(mode, key, delta, dtotal, thr)
                if memo_key is not None:
                    self.memo[memo] = node
            if node is not None:
                return node, lvl
        return None


def delta_species(t: Tables, sid) -> dict:
    """Hiding a whole species from its clades: its genomes, or its leaf, disappear."""
    gn, n = t.gn[sid], t.n[sid]
    return {"genome": {x: -c for x, c in gn.items()}, "leaf": {x: -c / n for x, c in gn.items()}}


def delta_genome(t: Tables, sid, node) -> dict:
    """Hiding one genome (of lifted taxid ``node``): genome weights lose one; the species' leaf weight
    is redistributed among its remaining genomes (or disappears with the last)."""
    hidden, gn, n = set(t.paths[node]), t.gn[sid], t.n[sid]
    if n > 1:
        leaf = {x: (c - (x in hidden)) / (n - 1) - c / n for x, c in gn.items()}
    else:
        leaf = {x: -c for x, c in gn.items()}
    return {"genome": {x: -1.0 for x in hidden}, "leaf": {x: v for x, v in leaf.items() if v}}


def score_query(cells, scenarios, results, truths, ns) -> None:
    """Score every combination of one query; ``results[(mode, thr)]`` is ``(std node, level)`` or None."""
    score = base.Score()
    score.cells = cells
    for mode, cap, thr in COMBOS:
        res = results[mode, thr]
        for truth, w in truths:
            for scenario in scenarios:
                key = (scenario, mode, cap, thr)
                if res is None:
                    score.add((*key, "none"), w, ns, None, truth)
                else:
                    node, lvl = res
                    score.add((*key, LEVELS[lvl]), w, ns, ns.tables.cap(node, lvl) if cap else node, truth)


def select_logo(genomes, rng: random.Random, n_sample: int):
    """The queries of consensus.py: all genomes of small species, plus a species-balanced sample."""
    by_species = defaultdict(list)
    for i, (sid, node, elig) in enumerate(genomes):
        if elig:
            by_species[sid].append(i)
    small = [i for g in by_species.values() if len(g) <= base.SMALL_SPECIES for i in g]
    big = [g for g in by_species.values() if len(g) > base.SMALL_SPECIES]
    rng.shuffle(big)
    picked: list[int] = []
    for _ in range(1 + n_sample // max(len(big), 1)):
        for g in big:
            if len(picked) >= n_sample:
                break
            picked.extend(rng.sample(g, min(2, len(g))))
    return small, picked[:n_sample]


def run(data: dict, n_sample: int, seed: int):
    t = Tables(data)
    log(f"tables: {len(t.tax)} species, {sum(t.n.values())} eligible genomes")
    ns = SimpleNamespace(paths=t.paths, ridx=t.ridx, tables=t)
    cells: dict = defaultdict(lambda: [0.0, 0.0, 0.0, [0.0] * 7, [0.0] * 7, 0.0])
    small, picked = select_logo(data["genomes"], random.Random(seed), n_sample)
    for stratum, members in (("logo_small", small), ("logo_sample", picked)):
        for i in members:  # leave-one-genome-out: the species minus the genome, then upwards
            sid, node, _ = data["genomes"][i]
            delta = delta_genome(t, sid, node)
            results = {}
            for mode in MODES:
                dtotal = -1.0 if mode == "genome" or t.n[sid] == 1 else 0.0
                for thr in THRESHOLDS:
                    results[mode, thr] = t.walk(mode, 6, sid, delta[mode], dtotal, thr, node if mode == "genome" else None)
            score_query(cells, (stratum, "logo"), results, [(node, 1.0)], ns)
    log("leave-one-genome-out done", len(small), len(picked))
    truths: dict = defaultdict(Counter)
    for sid, node, elig in data["genomes"]:
        if elig:
            truths[sid][node] += 1
    for sid, tr in truths.items():  # leave-one-species-out: the genus minus the species, then upwards
        delta = delta_species(t, sid)
        results = {(mode, thr): t.walk(mode, 5, sid, delta[mode], -float(t.n[sid]) if mode == "genome" else -1.0, thr) for mode in MODES for thr in THRESHOLDS}
        n = sum(tr.values())
        score_query(cells, ("lso",), results, [(node, k / n) for node, k in tr.items()], ns)
    log("leave-one-species-out done", len(truths))
    return cells, dict(logo_small=len(small), logo_sample=len(picked), species=len(truths)), t


def combine(cells, scenario, mode, cap, thr) -> list:
    out = [0.0, 0.0, 0.0, [0.0] * 7, [0.0] * 7, 0.0]
    for k, c in cells.items():
        if k[:4] == (scenario, mode, cap, thr):
            out[0] += c[0]
            out[1] += c[1]
            out[2] += c[2]
            out[5] += c[5]
            for j in range(7):
                out[3][j] += c[3][j]
                out[4][j] += c[4][j]
    return out


def report(cells, info, runtime: float, rss: float, outdir: Path) -> str:
    md = []
    for scenario, title in (
        ("lso", "Leave-one-species-out (source = the GTDB genus minus the hidden species)"),
        ("logo", "Leave-one-genome-out"),
        ("logo_sample", "Leave-one-genome-out, species-balanced sample"),
        ("logo_small", "Leave-one-genome-out, small species"),
    ):
        for thr in THRESHOLDS:
            rows = []
            for cap in (False, True):
                for mode in MODES:
                    s = summary(combine(cells, scenario, mode, cap, thr))
                    rows.append([LABEL[mode, cap], f"{s['n']:.0f}", f"{100 * s['precision']:.2f}", f"{100 * s['none']:.2f}", f"{s['mean_rank']:.2f}", f"{100 * s['species']:.1f}", f"{100 * s['genus_plus']:.1f}", f"{s['yield_']:.2f}", f"{100 * s['correct_genus_plus']:.1f}"])
            rows.sort(key=lambda r: r[0])
            md.append(f"### {title}, threshold={thr}\n\n" + table(rows, ["combo", "n", "precision %", "none %", "mean rank", "species %", "genus+ %", "yield", "correct genus+ %"]))
    md.append(f"Runtime {runtime:.0f} s, peak RSS {rss / 1024:.0f} MB.  Queries: {info}")
    text = "\n\n".join(md) + "\n"
    (outdir / "translate_weights.md").write_text(text)
    with open(outdir / "translate_weights.csv", "w") as out:
        out.write("scenario,weight,cap,threshold,level,n,correct,none,dist_sum," + ",".join(f"pred_{r}" for r in STANDARD_RANKS) + "," + ",".join(f"ok_{r}" for r in STANDARD_RANKS) + "\n")
        for (scenario, mode, cap, thr, lvl), c in sorted(cells.items(), key=str):
            out.write(f"{scenario},{mode},{int(cap)},{thr},{lvl},{c[0]:.4f},{c[1]:.4f},{c[2]:.4f},{c[5]:.4f}," + ",".join(f"{x:.4f}" for x in c[3] + c[4]) + "\n")
    return text


def verify(t: Tables, args, n: int, seed: int) -> None:
    """Whole-clade placements (nothing hidden) against ``Taxonomy.translate`` of omnitax."""
    from omnitax.loaders import gtdb_links, load

    gdir = Path(args.gtdb_dir)
    ncbi = load("ncbi", "current", files=[args.taxdump])
    gtdb = load("gtdb", "232", files=sorted(gdir.glob("*_taxonomy_r232.tsv.gz")))
    links = list(gtdb_links("232", files=sorted(gdir.glob("*_metadata_r232.tsv.gz"))))
    target = ncbi.with_genomes(links).prune(ncbi.uninformative)  # uninformative genomes never vote, as in the tables
    rng = random.Random(seed)
    clades = sorted(k for k in t.clade["leaf"] if k[0] >= 3 and t.total["genome"][k] >= 2)
    checked = bad = 0
    for lvl, cid in rng.sample(clades, min(n, len(clades))):
        for mode in MODES:
            for cap in (False, True):
                for thr in THRESHOLDS:
                    mine = t.place(mode, (lvl, cid), {}, 0.0, thr)
                    if mine is not None and cap:
                        mine = t.cap(mine, lvl)
                    ref = gtdb.translate(cid, target, weight=mode, cap=cap, threshold=thr, ranks=STANDARD_RANKS)
                    checked += 1
                    if (str(mine) if mine else None) != (ref.id if ref else None):
                        bad += 1
                        if bad <= 5:
                            log("MISMATCH", cid, mode, cap, thr, "omnitax", ref, "bench", mine)
    log(f"verify: {checked} comparisons, {bad} mismatches")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--taxdump", required=True, help="new_taxdump.tar.gz (or directory)")
    ap.add_argument("--gtdb-dir", required=True, help="directory with GTDB r232 {ar53,bac120}_{taxonomy,metadata}_r232.tsv.gz")
    ap.add_argument("--sample", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=str(Path(__file__).parent / "results"))
    ap.add_argument("--cache", help="pickle of the prepared tables (shared with consensus.py)")
    ap.add_argument("--verify", type=int, default=0, help="cross-check N random clades against Taxonomy.translate")
    args = ap.parse_args()
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    cache = Path(args.cache) if args.cache else None
    if cache and cache.exists():
        data = pickle.loads(cache.read_bytes())
    else:
        data = prepare(args)
        if cache:
            cache.write_bytes(pickle.dumps({k: v for k, v in data.items() if k != "ncbi"}))
    cells, info, tables = run(data, args.sample, args.seed)
    if args.verify:
        verify(tables, args, args.verify, args.seed)
    runtime, rss = time.perf_counter() - base.T0, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(report(cells, info, runtime, rss, outdir))
    log(f"runtime {runtime:.0f}s, peak RSS {rss / 1024:.0f} MB")


if __name__ == "__main__":
    main()
