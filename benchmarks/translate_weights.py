"""Leave-out benchmark: weights, thresholds and abstention for placing a GTDB clade into NCBI.

Evaluates the options of ``Taxonomy.translate`` (see benchmarks/README.md):

* ``weight``: ``genome`` (every genome votes 1) or ``leaf`` (every GTDB species of the clade votes 1 in
  total, split among its genomes);
* ``threshold``: the share of the weight a node needs;
* ``min_informative`` (abstention): ``off`` (every vote counts against every node it is not below), or ``f``: votes on
  informal species are lifted to their nearest formal ancestor, the votes on the proper ancestors of a node abstain
  there, and the weight that did not abstain must be at least ``f`` of all the weight (``f`` = 0: no guard).

The data, the scenarios and the nearest-taxon walk are those of ``consensus.py`` (leave-one-genome-out:
hide a genome, predict from its species, then genus, ...; leave-one-species-out: hide a species, predict
from its genus, ...), and so is the scoring (``Judge``: the truth is lifted to its nearest formal ancestor; a prediction is
correct, consistent-but-deeper or wrong; precision and recall per rank).  Every clade is a set of numpy arrays, so hiding is an
adjustment of them and all thresholds and guards of a query are judged at once; ``--verify`` cross-checks whole
clades against ``Taxonomy.translate``.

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

import consensus as base  # prepare(), the scoring; imports omnitax
import numpy as np
from consensus import LEVELS, GTDB_RANKS, Judge, Stats, log, prepare, summary, table

THRESHOLDS = (0.5, 0.7, 0.8, 0.9)
GUARDS = (0.0, 0.05, 0.1, 0.2, 0.3, 0.5)  # min_informative values; "off" is the plain rule
MODES = ("genome", "leaf")
EPSILON = 1e-9  # omnitax.core.EPSILON
SMALL = 1e-12


class Tables:
    """Every GTDB clade ``(level, id)`` per weight mode as numpy arrays over the NCBI nodes of its votes' lineages: the weight
    of the votes at or below each node, and of the votes at its proper ancestors (the ones that abstain there).
    ``lifted``: votes on informal species are first lifted to their nearest formal ancestor."""

    def __init__(self, data: dict, judge: Judge, lifted: bool) -> None:
        self.judge, self.depth, self.lift = judge, data["depth"], data["lift"][False]
        self.lineage = data["lineage"]
        up = data["lift"][True]
        tax = defaultdict(Counter)  # species -> vote node -> genomes (eligible ones only)
        for sid, node, elig in data["genomes"]:
            if elig:
                tax[sid][(up.get(node) or node) if lifted else node] += 1
        self.tax, self.n = tax, {s: sum(c.values()) for s, c in tax.items()}
        self.parent: dict[int, int] = {}
        for path, i in judge.where.values():
            if i:
                self.parent[path[i]] = path[i - 1]
        self.lft, self.rgt = self._intervals()
        self.members: dict = defaultdict(list)
        for sid in tax:
            for lvl, cid in enumerate(self.lineage[sid]):
                self.members[lvl, cid].append(sid)
        self.gn = {sid: self._below(tc) for sid, tc in tax.items()}  # species -> node -> genomes at or below it
        self._clades: dict = {}

    def _intervals(self) -> tuple[dict, dict]:
        kids = defaultdict(list)
        for n, p in self.parent.items():
            kids[p].append(n)
        lft, rgt, tick = {}, {}, 0
        for root in (n for n in self.judge.where if n not in self.parent):
            stack = [(root, iter(kids[root]))]
            lft[root] = tick = tick + 1
            while stack:
                n, it = stack[-1]
                for k in it:
                    lft[k] = tick = tick + 1
                    stack.append((k, iter(kids[k])))
                    break
                else:
                    rgt[n] = tick
                    stack.pop()
        return lft, rgt

    def _below(self, tc: Counter) -> Counter:
        gn: Counter = Counter()
        for t, c in tc.items():
            path, i = self.judge.where[t]
            for n in path[: i + 1]:
                gn[n] += c
        return gn

    def weights(self, mode: str, sid) -> tuple[Counter, Counter]:
        """``(below, own)`` weights of one species: the genomes at or below each node, and at it."""
        gn, tc, n = self.gn[sid], self.tax[sid], self.n[sid]
        if mode == "genome":
            return gn, tc
        return Counter({x: c / n for x, c in gn.items()}), Counter({x: c / n for x, c in tc.items()})

    def clade(self, mode: str, key):
        got = self._clades.get((mode, key))
        if got is None:
            below, own, total = Counter(), Counter(), 0.0
            for sid in self.members[key]:
                b, o = self.weights(mode, sid)
                below.update(b)
                own.update(o)
                total += self.n[sid] if mode == "genome" else 1.0
            nodes = sorted(below, key=lambda n: self.depth[n])
            above: dict[int, float] = {}
            for n in nodes:  # the weight at the proper ancestors, from the parent's
                p = self.parent.get(n)
                above[n] = above[p] + own.get(p, 0.0) if p in above else 0.0
            got = self._clades[mode, key] = Clade(
                {n: i for i, n in enumerate(nodes)},
                np.array([self.depth[n] for n in nodes], dtype=float),
                np.array([below[n] for n in nodes]),
                np.array([above[n] for n in nodes]),
                np.array([self.lft[n] for n in nodes]),
                np.array([self.rgt[n] for n in nodes]),
                np.array([self.lift.get(n, 0) for n in nodes]),
                total,
            )
        return got


class Clade:
    def __init__(self, idx, depth, below, above, lft, rgt, std, total) -> None:
        self.idx, self.depth, self.below, self.above, self.lft, self.rgt, self.std, self.total = idx, depth, below, above, lft, rgt, std, total

    def place(self, tables: Tables, delta: dict, own: dict, dtotal: float, thresholds, guards, abstain: bool) -> np.ndarray:
        """The standard-rank node (0: none) of every ``(threshold, guard)``: the deepest node that more than the threshold of the
        weight that does not abstain there has at or below it, and at least ``guard`` of all the weight does not abstain."""
        total = self.total + dtotal
        out = np.zeros((len(thresholds), len(guards)), dtype=np.int64)
        if total <= SMALL:
            return out
        below, above = self.below, self.above
        if delta:
            below = below.copy()
            for n, v in delta.items():
                below[self.idx[n]] += v
        if abstain and own:  # the hidden votes at h no longer abstain at the nodes under h
            above = above.copy()
            for h, v in own.items():
                i = self.idx[h]
                above[(self.lft > self.lft[i]) & (self.lft <= self.rgt[i])] += v
        informative = total - above if abstain else np.full_like(below, total)
        th, g = np.asarray(thresholds)[:, None, None], np.asarray(guards)[None, :, None]
        mask = (below > SMALL) & (below > th * informative * (1 + EPSILON)) & (informative >= g * total * (1 - EPSILON))
        key = np.where(mask, self.depth * 1e7 + below, -1.0)  # the deeper node, then the heavier
        best = key.argmax(-1)
        found = np.take_along_axis(key, best[..., None], -1)[..., 0] >= 0
        return np.where(found, self.std[best], 0)


def delta_species(t: Tables, mode: str, sid) -> tuple[dict, dict, float]:
    """Hiding a whole species: its weights disappear."""
    below, own = t.weights(mode, sid)
    return {x: -c for x, c in below.items()}, {x: -c for x, c in own.items()}, -(float(t.n[sid]) if mode == "genome" else 1.0)


def delta_genome(t: Tables, mode: str, sid, node) -> tuple[dict, dict, float]:
    """Hiding one genome (a vote at ``node``): genome weights lose one; the species' leaf weight is redistributed among its
    remaining genomes (or disappears with the last)."""
    path, i = t.judge.where[node]
    hidden, n = set(path[: i + 1]), t.n[sid]
    if mode == "genome":
        return {x: -1.0 for x in hidden}, {node: -1.0}, -1.0
    if n == 1:
        return delta_species(t, mode, sid)
    gn, tc = t.gn[sid], t.tax[sid]
    below = {x: (c - (x in hidden)) / (n - 1) - c / n for x, c in gn.items()}
    own = {x: (c - (x == node)) / (n - 1) - c / n for x, c in tc.items()}
    return {x: v for x, v in below.items() if v}, {x: v for x, v in own.items() if v}, 0.0


def walk(t: Tables, mode: str, start: int, sid, delta, own, dtotal, thresholds, guards, abstain: bool):
    """Per ``(threshold, guard)`` the standard node of the first clade, from level ``start`` upwards, that predicts."""
    out = np.zeros((len(thresholds), len(guards)), dtype=np.int64)
    for lvl in range(start, -1, -1):
        found = t.clade(mode, (lvl, t.lineage[sid][lvl])).place(t, delta, own, dtotal, thresholds, guards, abstain)
        take = (out == 0) & (found > 0)
        out[take] = found[take]
        if out.all():
            break
    return out


class Results:
    """Outcome ids of the predictions per (scenario, config), and the truths' ranks per scenario."""

    def __init__(self, judge: Judge) -> None:
        self.judge = judge
        self.truths: dict = defaultdict(Counter)
        self.outcomes: dict = defaultdict(Counter)

    def truth(self, scenarios, truths) -> None:
        for scenario in scenarios:
            for node, w in truths:
                self.truths[scenario][self.judge.ridx[self.judge.lifted(node)]] += w

    def add(self, scenarios, config, pred: int, truths) -> None:
        if pred:
            for scenario in scenarios:
                counter = self.outcomes[scenario, config]
                for node, w in truths:
                    counter[self.judge.oid(pred, node)] += w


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


def run(data: dict, judge: Judge, n_sample: int, seed: int, abstain: bool, res: Results, limit: int | None = None):
    """One pass: plain votes (``abstain`` False, one guard: off) or lifted votes with abstention (every guard)."""
    t = Tables(data, judge, lifted=abstain)
    first = not res.truths  # the truths are the same in every pass: record them once
    guards = GUARDS if abstain else (-1.0,)
    log(f"tables ({'abstention' if abstain else 'plain'}): {len(t.tax)} species, {sum(t.n.values())} eligible genomes")
    small, picked = select_logo(data["genomes"], random.Random(seed), n_sample)
    small = small[:limit]

    def record(scenarios, mode, found, truths) -> None:
        for ti, thr in enumerate(THRESHOLDS):
            for gi, g in enumerate(guards):
                res.add(scenarios, (mode, thr, g if abstain else None), int(found[ti, gi]), truths)

    for stratum, members in (("logo_small", small), ("logo_sample", picked)):
        for i in members:  # leave-one-genome-out: the species minus the genome, then upwards
            sid, node, _ = data["genomes"][i]
            vote = (data["lift"][True].get(node) or node) if abstain else node
            if first:
                res.truth((stratum, "logo"), [(node, 1.0)])
            for mode in MODES:
                delta, own, dtotal = delta_genome(t, mode, sid, vote)
                record((stratum, "logo"), mode, walk(t, mode, 6, sid, delta, own, dtotal, THRESHOLDS, guards, abstain), [(node, 1.0)])
    log("leave-one-genome-out done", len(small), len(picked))
    truths: dict = defaultdict(Counter)
    for sid, node, elig in data["genomes"]:
        if elig:
            truths[sid][node] += 1
    for sid, tr in list(truths.items())[:limit]:  # leave-one-species-out: the genus minus the species, then upwards
        n = sum(tr.values())
        queries = [(node, k / n) for node, k in tr.items()]
        if first:
            res.truth(("lso",), queries)
        for mode in MODES:
            delta, own, dtotal = delta_species(t, mode, sid)
            record(("lso",), mode, walk(t, mode, 5, sid, delta, own, dtotal, THRESHOLDS, guards, abstain), queries)
    log("leave-one-species-out done", len(truths))
    return t


# -- reports ------------------------------------------------------------------


def configs() -> list[tuple]:
    return [(mode, thr, g) for g in (None, *GUARDS) for thr in THRESHOLDS for mode in MODES]


def label(config: tuple) -> str:
    mode, thr, g = config
    return f"{mode} t={thr} " + ("off" if g is None else f"f={g}")


def stats(res: Results, judge: Judge, scenario: str, config: tuple) -> Stats:
    return Stats.from_outcomes(judge, res.truths[scenario], res.outcomes[scenario, config])


def report(res: Results, judge: Judge, info: dict, runtime: float, rss: float, outdir: Path) -> str:
    md = []
    titles = (("lso", "Leave-one-species-out (source = the GTDB genus minus the hidden species)"), ("logo", "Leave-one-genome-out"), ("logo_sample", "Leave-one-genome-out, species-balanced sample"), ("logo_small", "Leave-one-genome-out, small species"))
    header = ["config", "precision %", "strict %", "deeper %", "none %", "mean rank", "species %", "genus+ %", "yield", "correct genus+ %"]
    for scenario, title in titles:
        rows = []
        for config in configs():
            s = summary(stats(res, judge, scenario, config))
            rows.append([label(config), f"{100 * s['precision']:.2f}", f"{100 * s['strict']:.2f}", f"{100 * s['deeper']:.2f}", f"{100 * s['none']:.2f}", f"{s['mean_rank']:.2f}", f"{100 * s['species']:.1f}", f"{100 * s['genus_plus']:.1f}", f"{s['yield_']:.2f}", f"{100 * s['correct_genus_plus']:.1f}"])
        md.append(f"### {title}\n\nn = {sum(res.truths[scenario].values()):.0f}; precision = not wrong (correct + deeper) / predicted.\n\n" + table(rows, header))
    for scenario, title in titles[:2]:
        rows = [base.rank_row(label(c), stats(res, judge, scenario, c)) for c in configs()]
        md.append(f"### {title}: precision / recall (%) at each rank\n\nprecision = right / (predictions that reach the rank, truth has it); recall = right / (truths that have the rank).\n\n" + table(rows, ["config"] + list(GTDB_RANKS)))
    md.append(f"Runtime {runtime:.0f} s, peak RSS {rss / 1024:.0f} MB.  Queries: {info}")
    text = "\n\n".join(md) + "\n"
    (outdir / "translate_weights.md").write_text(text)
    with open(outdir / "translate_weights.csv", "w") as out:
        out.write("scenario,weight,threshold,min_informative,n,correct,deeper,wrong,none," + ",".join(f"{f}_{r}" for f in ("pred", "elig", "judged", "right") for r in GTDB_RANKS) + "\n")
        for scenario, _ in titles:
            for config in configs():
                c = stats(res, judge, scenario, config)
                out.write(f"{scenario},{config[0]},{config[1]},{'off' if config[2] is None else config[2]},{c.n:.4f},{c.ok:.4f},{c.deeper:.4f},{c.wrong:.4f},{c.none:.4f}," + ",".join(f"{x:.4f}" for f in (c.ph, c.elig, c.judged, c.right) for x in f) + "\n")
    return text


def verify(tables: dict, args, n: int, seed: int) -> None:
    """Whole-clade placements (nothing hidden) against ``Taxonomy.translate`` of omnitax."""
    from omnitax.loaders import gtdb_links, load

    gdir = Path(args.gtdb_dir)
    ncbi = load("ncbi", "current", files=[args.taxdump])
    gtdb = load("gtdb", "232", files=sorted(gdir.glob("*_taxonomy_r232.tsv.gz")))
    links = list(gtdb_links("232", files=sorted(gdir.glob("*_metadata_r232.tsv.gz"))))
    target = ncbi.with_genomes(links)
    rng = random.Random(seed)
    plain = tables[False]
    clades = sorted(k for k in plain.members if k[0] >= 3 and sum(plain.n[s] for s in plain.members[k]) >= 2)
    checked = bad = 0
    for lvl, cid in rng.sample(clades, min(n, len(clades))):
        for mode in MODES:
            for abstain, guards in ((False, (None,)), (True, (0.0, 0.2))):
                for thr in (0.5, 0.9):
                    for g in guards:
                        t = tables[abstain]
                        mine = int(t.clade(mode, (lvl, cid)).place(t, {}, {}, 0.0, [thr], [g if g is not None else -1.0], abstain)[0, 0])
                        ref = gtdb.translate(cid, target, weight=mode, threshold=thr, min_informative=False if g is None else g, ranks=GTDB_RANKS, exclude=ncbi.uninformative)
                        if abstain and g == 0.2:  # the library default is this configuration
                            default = gtdb.translate(cid, target, weight=mode, threshold=thr, ranks=GTDB_RANKS, exclude=ncbi.uninformative)
                            checked += 1
                            if (default.id if default else None) != (ref.id if ref else None):
                                bad += 1
                                log("MISMATCH default", cid, mode, thr, "omnitax default", default, "min_informative=0.2", ref)
                        checked += 1
                        if (str(mine) if mine else None) != (ref.id if ref else None):
                            bad += 1
                            if bad <= 8:
                                log("MISMATCH", cid, mode, thr, g, "omnitax", ref, "bench", mine)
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
    ap.add_argument("--limit", type=int, help="only the first N queries of the small-species and species scenarios (a quick look)")
    ap.add_argument("--only", choices=("plain", "abstention"), help="run one pass only (for a quick look)")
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
    judge = Judge(data)
    res = Results(judge)
    tables = {}
    for abstain in (False, True):
        if args.only and (args.only == "abstention") != abstain:
            continue
        tables[abstain] = run(data, judge, args.sample, args.seed, abstain, res, args.limit)
        if not args.verify:
            tables[abstain] = None  # free the memory
    if args.verify:
        verify(tables, args, args.verify, args.seed)
    info = dict(species=len(tables[False].tax) if tables.get(False) else None)
    runtime, rss = time.perf_counter() - base.T0, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(report(res, judge, info, runtime, rss, outdir))
    log(f"runtime {runtime:.0f}s, peak RSS {rss / 1024:.0f} MB")


if __name__ == "__main__":
    main()
