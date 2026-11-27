"""Leave-out benchmark: which consensus rule places a GTDB clade into NCBI best?

Compares omnitax's majority rule (``threshold=t``) with multitax's ``top=p`` heuristic.
See experiments/consensus_rule/summary.md.  Run:

    uv run --with matplotlib python -m experiments.consensus_rule.consensus \
        --taxdump new_taxdump.tar.gz --gtdb-dir scratch/cache

The algorithms are re-implemented here on precomputed per-clade weight counters (so that
holding out a genome or species is a subtraction); ``--verify`` cross-checks them against
``Taxonomy.consensus`` of omnitax on random queries.
"""

# ruff: noqa: B023  (the lambdas of ``combine`` are called at once, inside the loop that binds their names)
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import pickle
import random
import resource
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

# omnitax imports live here only; phase B may re-export them from the top level.
from omnitax.core import GTDB_RANKS
from omnitax.links import genome_key
from omnitax.loaders import gtdb_links, load

THRESHOLDS = (0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99, 1.0)  # 0.95, 0.99 beyond the requested grid: fill the gap before strict LCA
TOPS = (0.8, 0.9, 0.95, 0.99)
RULES = [("thr", t) for t in THRESHOLDS] + [("top", p) for p in TOPS]
LEVELS = GTDB_RANKS  # the ladder of ranks that answers and truths are lifted to, domain .. species (``set_ladder`` changes it)
RIDX = {r: i for i, r in enumerate(GTDB_RANKS)}
SMALL_SPECIES = 3  # species with at most this many genomes are used completely in leave-one-genome-out


def set_ladder(ranks) -> None:
    """Use another ladder of ranks (coarse to fine, ending at species, e.g. with a kingdom) for every function here; call it before ``prepare``."""
    global LEVELS, RIDX
    LEVELS = tuple(ranks)
    RIDX = {r: i for i, r in enumerate(LEVELS)}


def rule_name(rule) -> str:
    return f"{'threshold' if rule[0] == 'thr' else 'top'}={rule[1]}"


def log(*a) -> None:
    print(f"[{time.perf_counter() - T0:7.1f}s]", *a, file=sys.stderr, flush=True)


# -- data ---------------------------------------------------------------------


def file_record(path: Path, source: str | None = None) -> dict:
    """Name, source, size, modification date and sha256 of an input file."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 24):
            digest.update(block)
    date = datetime.datetime.fromtimestamp(path.stat().st_mtime, datetime.UTC).date().isoformat()
    return {"file": path.name, "source": source, "size": path.stat().st_size, "modified": date, "sha256": digest.hexdigest()}


def download_urls() -> dict[str, str]:
    """File name -> the URL ``omnitax build`` downloads it from (NCBI's taxdump, GTDB 232's taxonomy and metadata files)."""
    from omnitax.loaders import NCBI_TAXDUMP, _gtdb_urls

    return {url.rsplit("/", 1)[1]: url for url in (NCBI_TAXDUMP, *_gtdb_urls("232"), *_gtdb_urls("232", metadata=True))}


def provenance(taxonomies: dict, extra: dict) -> dict:
    """The inputs of a run: for each loaded taxonomy the files that ``Taxonomy.provenance`` records (the size and sha256 are checked against
    the file), plus the files that were read directly (``extra``: label -> paths, e.g. GTDB's metadata, which holds the genome links).
    Each file has its URL, size, modification date (of the local copy) and sha256."""
    urls = download_urls()
    out: dict = {"omnitax": omnitax_version(), "taxonomies": {}, "other_files": {}}
    for label, tax in taxonomies.items():
        files = []
        for f in tax.provenance["files"]:
            rec = file_record(Path(f.get("path") or f["source"]), urls.get(Path(f["source"]).name))
            assert (rec["size"], rec["sha256"]) == (f["size"], f["sha256"]), f"{rec['file']} changed since it was loaded"
            files.append(rec)
        out["taxonomies"][label] = {"taxonomy": str(tax), "files": files}
    for label, paths in extra.items():
        out["other_files"][label] = [file_record(Path(p), urls.get(Path(p).name)) for p in paths]
    return out


def omnitax_version() -> str:
    from importlib.metadata import version

    return version("omnitax")


def prepare(args) -> dict:
    """Plain-python tables: NCBI lineages of the lifted taxids, GTDB lineages, genome records."""
    gdir = Path(args.gtdb_dir)
    ncbi = load("ncbi", "current", files=[args.taxdump])
    gtdb = load("gtdb", "232", files=sorted(gdir.glob("*_taxonomy_r232.tsv.gz")))
    metadata = sorted(gdir.glob("*_metadata_r232.tsv.gz"))
    links = [(genome_key(a), t) for a, t, *_ in gtdb_links("232", files=metadata)]
    prov = provenance({"ncbi": ncbi, "gtdb": gtdb}, {"gtdb metadata (the genome links)": metadata}) | {"genome links": len(links)}
    log(f"loaded ncbi {ncbi}, gtdb {gtdb}, {len(links)} links")
    genome_species = {g.key: g.node for g in gtdb.store.rows().links}
    unin = {int(r.id) for r in ncbi.store.nodes(list(ncbi.uninformative)).values()}

    species = sorted({genome_species[a] for a, _ in links if a in genome_species})
    lineage = {}  # species id -> clade ids domain..species
    for i in range(0, len(species), 20000):
        for sid, recs in gtdb.store.ancestors(species[i : i + 20000]).items():
            if len(recs) == 8:
                lineage[sid] = tuple(r.id for r in recs[1:])

    paths: dict[int, tuple[int, ...]] = {}  # lifted node -> lineage ids, root first
    depth: dict[int, int] = {}
    lift = {False: {}, True: {}}  # [formal] node -> nearest standard-rank ancestor-or-self (0: none)
    ridx: dict[int, int] = {}  # standard-rank node -> rank index
    taxid_info: dict[str, tuple[int, bool]] = {}  # raw taxid -> (lifted node or 0, uninformative)
    taxids = sorted({t for a, t in links if a in genome_species})
    for i in range(0, len(taxids), 20000):
        for tid, recs in ncbi.store.ancestors(taxids[i : i + 20000]).items():
            ids = [int(r.id) for r in recs]
            last = {False: 0, True: 0}
            lifted_pos = -1
            for pos, (n, rec) in enumerate(zip(ids, recs)):
                depth[n] = pos + 1
                if rec.rank in RIDX:
                    ridx[n] = RIDX[rec.rank]
                    last[False] = n
                    if not (rec.rank == "species" and rec.attrs.get("specified_species") == 0):
                        last[True] = n
                    lifted_pos = pos
                lift[False].setdefault(n, last[False])
                lift[True].setdefault(n, last[True])
            node = last[False]
            if node:
                paths.setdefault(node, tuple(ids[: lifted_pos + 1]))
            taxid_info[tid] = (node, any(n in unin for n in ids))
    log(f"{len(taxid_info)} distinct taxids, {len(paths)} lifted nodes")

    genomes = []  # (species id, lifted node, eligible)
    dropped = Counter()
    for acc, tid in links:
        sid = genome_species.get(acc)
        if sid is None or sid not in lineage:
            dropped["no gtdb species"] += 1
        elif tid not in taxid_info:
            dropped["taxid unknown/deleted in NCBI"] += 1
        elif not taxid_info[tid][0]:
            dropped["no standard-rank ancestor"] += 1
        else:
            node, bad = taxid_info[tid]
            genomes.append((sid, node, not bad))
            dropped["uninformative" if bad else "eligible"] += 1
    log("genomes:", dict(dropped))
    return dict(paths=paths, depth=depth, lift=lift, ridx=ridx, lineage=lineage, genomes=genomes, dropped=dict(dropped), ncbi=ncbi, provenance=prov | {"genomes": dict(dropped)})


# -- per-clade tables ---------------------------------------------------------


class Clade:
    """Weights of one GTDB clade: lifted taxid counts, node counts over all ancestors, sorted views."""

    def __init__(self, tax: Counter, paths) -> None:
        self.tax, self.total, self._paths = tax, sum(tax.values()), paths
        self._nodes = self._nsorted = self._tsorted = None

    @property
    def nodes(self) -> Counter:
        if self._nodes is None:
            nodes: Counter = Counter()
            for t, w in self.tax.items():
                for n in self._paths[t]:
                    nodes[n] += w
            self._nodes = nodes
        return self._nodes

    @property
    def nsorted(self) -> list[int]:
        if self._nsorted is None:
            self._nsorted = sorted(self.nodes, key=self.nodes.__getitem__, reverse=True)
        return self._nsorted

    @property
    def tsorted(self) -> list[tuple[int, int, str, int]]:
        """The votes as ``(-weight, -depth, id as text, taxid)``: the order of ``top=`` in omnitax (heavier, deeper, smaller id as text)."""
        if self._tsorted is None:
            self._tsorted = sorted((-w, -len(self._paths[t]), str(t), t) for t, w in self.tax.items())
        return self._tsorted


class Bench:
    def __init__(self, data: dict) -> None:
        self.__dict__.update({k: data[k] for k in ("paths", "depth", "lift", "ridx", "lineage", "genomes")})
        self.clades = {}  # (variant, level, id) -> Counter, later Clade
        for variant in ("excl", "all"):
            tab = defaultdict(Counter)
            for sid, node, elig in self.genomes:
                if variant == "all" or elig:
                    for lvl, cid in enumerate(self.lineage[sid]):
                        tab[lvl, cid][node] += 1
            self.clades[variant] = {k: Clade(c, self.paths) for k, c in tab.items()}
        self.memo: dict = {}
        self.judge = Judge(data)

    # -- the two rules on (clade - hidden) --

    def _threshold(self, clade: Clade, hn: dict, total: int, t: float) -> int | None:
        thr, best, bkey = t * total, None, None
        counts, depth = clade.nodes, self.depth
        for n in clade.nsorted:
            c = counts[n]
            if (c < total) if t >= 1.0 else (c <= thr):
                break
            adj = c - hn.get(n, 0)
            if (adj == total) if t >= 1.0 else (adj > thr):
                key = (depth[n], adj)
                if bkey is None or key > bkey:
                    best, bkey = n, key
        return best

    def _top(self, clade: Clade, hidden: Counter, total: int) -> list[int | None]:
        """multitax ``top``: for each p, the LCA of the most common nodes covering p of the weight."""
        tax, paths, lift = clade.tax, self.paths, self.lift[False]
        adj = sorted((-(tax[t] - w), -len(paths[t]), str(t), t) for t, w in hidden.items() if tax.get(t, 0) - w > 0)

        def stream():  # entries by decreasing weight (ties: deeper, then smaller id as text, as in omnitax), hidden weight subtracted
            j = 0
            for e in clade.tsorted:
                if e[3] in hidden:
                    continue
                while j < len(adj) and adj[j] < e:
                    yield adj[j]
                    j += 1
                yield e
            yield from adj[j:]

        goals = [p * total for p in TOPS]
        out: list[int | None] = []
        covered, cur = 0.0, None
        for negw, _, _, t in stream():
            covered -= negw
            path = paths[t]
            if cur is None:
                cur = path
            elif path[: len(cur)] != cur:
                size = 0
                for a, b in zip(cur, path):
                    if a != b:
                        break
                    size += 1
                cur = cur[:size]
                if not lift.get(cur[-1] if cur else 0):  # no standard-rank node left: every goal ends in "none"
                    break
            while len(out) < len(goals) and covered >= goals[len(out)]:
                out.append(cur[-1] if cur else None)
            if len(out) == len(goals):
                break
        out += [None] * (len(goals) - len(out))
        return out

    def level(self, variant, lvl, cid, hkey, hidden: Counter, hn: dict, htotal: int):
        """Rule results at one clade: per rule ``(std node, formal node)`` or ``None`` (fall through)."""
        key = (variant, lvl, cid, hkey)
        if key in self.memo:
            return self.memo[key]
        clade = self.clades[variant].get((lvl, cid))
        total = clade.total - htotal if clade else 0
        res: list = [None] * len(RULES)
        if total > 0:
            nodes = [self._threshold(clade, hn, total, t) for t in THRESHOLDS] + self._top(clade, hidden, total)
            for i, n in enumerate(nodes):
                if n is not None:
                    std, formal = self.lift[False][n], self.lift[True][n]
                    if std:
                        res[i] = (std, formal)
        self.memo[key] = res
        return res

    def walk(self, variant, sid, start, hkey, hidden, hn, htotal):
        """Per rule ``(std, formal, level)`` of the first clade, from ``start`` up, that predicts."""
        out: list = [None] * len(RULES)
        todo = set(range(len(RULES)))
        for lvl in range(start, -1, -1):
            res = self.level(variant, lvl, self.lineage[sid][lvl], hkey, hidden, hn, htotal)
            for i in list(todo):
                if res[i] is not None:
                    out[i] = (*res[i], lvl)
                    todo.discard(i)
            if not todo:
                break
        return out


# -- scoring ------------------------------------------------------------------


class Judge:
    """Scores a prediction against a truth, both nodes of standard rank.  The truth is lifted to its nearest *formal* ancestor
    first (an informal species such as "Xanthomonadaceae bacterium" only says its family), so a prediction is

    * ``correct``: an ancestor-or-self of the lifted truth;
    * ``deeper``: a descendant of it, which the truth cannot contradict ("consistent, more specific");
    * ``wrong``: in another branch.

    Per rank R: the truth is *eligible* when it has an ancestor-or-self of rank R; a prediction is *judged* when it reaches R
    and the truth is eligible, and *right* when its R-ancestor is the truth's."""

    def __init__(self, data: dict) -> None:
        self.paths, self.ridx, self.formal = data["paths"], data["ridx"], data["lift"][True]
        self.where: dict = {}  # any node on a lineage -> (a lineage through it, its index there)
        for path in self.paths.values():
            for i, n in enumerate(path):
                self.where.setdefault(n, (path, i))
        self._ranks: dict = {}
        self._memo: dict = {}
        self.outcomes: list = []  # the distinct outcomes, by id
        self._oid: dict = {}
        self._ids: dict = {}

    def ranks(self, n: int) -> tuple:
        """The standard-rank ancestor-or-self of ``n`` at each rank index (0: none)."""
        got = self._ranks.get(n)
        if got is None:
            path, i = self.where[n]
            arr = [0] * len(LEVELS)
            for m in path[: i + 1]:
                if (k := self.ridx.get(m)) is not None:
                    arr[k] = m
            got = self._ranks[n] = tuple(arr)
        return got

    def lifted(self, truth: int) -> int:
        return self.formal.get(truth) or truth

    def oid(self, pred: int, truth: int) -> int:
        """The id of the outcome of ``pred`` against ``truth`` (a few thousand distinct ones, so counting them is cheap)."""
        key = (pred, truth)
        got = self._oid.get(key)
        if got is None:
            outcome = self._compute(pred, truth)
            got = self._oid[key] = self._ids.setdefault(outcome, len(self._ids))
            if got == len(self.outcomes):
                self.outcomes.append(outcome)
        return got

    def outcome(self, pred: int, truth: int) -> tuple:
        """``(kind, predicted rank, truth rank, judged, right)``; kind 0 correct, 1 deeper, 2 wrong."""
        key = (pred, truth)
        got = self._memo.get(key)
        if got is None:
            got = self._memo[key] = self._compute(pred, truth)
        return got

    def _compute(self, pred: int, truth: int) -> tuple:
        tf = self.lifted(truth)
        pr, tr = self.ranks(pred), self.ranks(tf)
        pi, ti = self.ridx[pred], self.ridx[tf]
        kind = (0 if tr[pi] == pred else 2) if pi <= ti else (1 if pr[ti] == tf else 2)
        judged = tuple(int(r <= pi and r <= ti) for r in range(len(LEVELS)))
        return kind, pi, ti, judged, tuple(int(j and pr[r] == tr[r]) for r, j in enumerate(judged))


class Stats:
    """Weighted outcome counts of one group of queries."""

    @classmethod
    def from_outcomes(cls, judge: Judge, truths: Counter, outcomes: Counter) -> Stats:
        """From the weights of the truths' rank indexes (every query) and of the outcome ids of the predictions (``Judge.oid``)."""
        self = cls()
        self.n = sum(truths.values())
        self.elig = [sum(w for ti, w in truths.items() if ti >= r) for r in range(len(LEVELS))]
        self.none = self.n - sum(outcomes.values())
        for oid, w in outcomes.items():
            kind, pi, ti, judged, right = judge.outcomes[oid]
            self.ph[pi] += w
            if kind == 2:
                self.wrong += w
            else:
                self.ok += w * (kind == 0)
                self.deeper += w * (kind == 1)
                self.okhist[pi] += w
                self.dist += w * (ti - pi)
            for r in range(len(LEVELS)):
                if judged[r]:
                    self.judged[r] += w
                    self.right[r] += w * right[r]
        return self

    def __init__(self) -> None:
        n = len(LEVELS)
        self.n = self.none = self.ok = self.deeper = self.wrong = self.dist = 0.0
        self.ph, self.okhist, self.elig, self.judged, self.right = ([0.0] * n for _ in range(5))

    def add(self, judge: Judge, weight: float, pred: int | None, truth: int) -> None:
        self.n += weight
        ti = judge.ridx[judge.lifted(truth)]
        for r in range(ti + 1):
            self.elig[r] += weight
        if pred is None:
            self.none += weight
            return
        kind, pi, ti, judged, right = judge.outcome(pred, truth)
        self.ph[pi] += weight
        if kind == 2:
            self.wrong += weight
        else:
            self.ok += weight * (kind == 0)
            self.deeper += weight * (kind == 1)
            self.okhist[pi] += weight
            self.dist += weight * (ti - pi)
        for r in range(len(LEVELS)):
            if judged[r]:
                self.judged[r] += weight
                self.right[r] += weight * right[r]

    def __iadd__(self, other: Stats) -> Stats:
        for f in ("n", "none", "ok", "deeper", "wrong", "dist"):
            setattr(self, f, getattr(self, f) + getattr(other, f))
        for f in ("ph", "okhist", "elig", "judged", "right"):
            setattr(self, f, [a + b for a, b in zip(getattr(self, f), getattr(other, f))])
        return self


class Score:
    """Outcomes per (scenario, variant, rule, formal, level): weights of the distinct (prediction, truth) pairs, tallied at the end."""

    def __init__(self, judge: Judge) -> None:
        self.judge, self.counts = judge, Counter()

    def add(self, key, weight, pred: int | None, truth: int):
        self.counts[(*key, pred, truth)] += weight

    @property
    def cells(self) -> dict:
        cells: dict = defaultdict(Stats)
        for (*key, pred, truth), w in self.counts.items():
            cells[tuple(key)].add(self.judge, w, pred, truth)
        return cells


def run_logo(bench: Bench, score: Score, rng: random.Random, n_sample: int) -> dict:
    by_species = defaultdict(list)
    for i, (sid, _, elig) in enumerate(bench.genomes):
        if elig:
            by_species[sid].append(i)
    small = [i for g in by_species.values() if len(g) <= SMALL_SPECIES for i in g]
    big = [g for g in by_species.values() if len(g) > SMALL_SPECIES]
    rng.shuffle(big)
    picked = []
    for _ in range(1 + n_sample // max(len(big), 1)):  # species-balanced: two genomes per species per round
        for g in big:
            if len(picked) >= n_sample:
                break
            picked.extend(rng.sample(g, min(2, len(g))))
    picked = picked[:n_sample]
    info = dict(small_species_genomes=len(small), big_species=len(big), sampled=len(picked))
    for variant in ("excl", "all"):
        for stratum, members in (("logo_small", small), ("logo_sample", picked)):
            for i in members:
                sid, node, _ = bench.genomes[i]
                hn = {n: 1 for n in bench.paths[node]}
                res = bench.walk(variant, sid, 6, ("g", node), Counter({node: 1}), hn, 1)
                record(score, (stratum, variant), res, [(node, 1.0)], bench)
                record(score, ("logo", variant), res, [(node, 1.0)], bench)
    return info


def run_lso(bench: Bench, score: Score) -> dict:
    """Hide a GTDB species, predict from its genus (and upwards); per-species weight 1,
    scored against each genome's own truth (genomes weigh 1/n of the species)."""
    truths = defaultdict(Counter)
    for sid, node, elig in bench.genomes:
        if elig:
            truths[sid][node] += 1
    for variant in ("excl", "all"):
        for sid, tr in truths.items():
            sp = bench.clades[variant][(6, sid)]
            res = bench.walk(variant, sid, 5, ("s", sid), sp.tax, sp.nodes, sp.total)
            n = sum(tr.values())
            record(score, ("lso", variant), res, [(node, k / n) for node, k in tr.items()], bench)
    return dict(species=len(truths))


def record(score: Score, key, res, truths, bench: Bench) -> None:
    for i, rule in enumerate(RULES):
        for node, w in truths:
            for formal in (False, True):
                if res[i] is None:
                    score.add((*key, rule, formal, "none"), w, None, node)
                else:
                    std, fml, lvl = res[i]
                    score.add((*key, rule, formal, LEVELS[lvl]), w, fml if formal else std, node)


# -- reports ------------------------------------------------------------------


def combine(cells, pred) -> Stats:
    out = Stats()
    for k, c in cells.items():
        if pred(k):
            out += c
    return out


def summary(c: Stats) -> dict:
    """``precision``: (correct + deeper) / predicted, i.e. not wrong (a deeper prediction is consistent with a truth that is an
    informal placeholder); ``strict``: correct only; ``correct``: not wrong, of all queries."""
    n, pred = c.n, c.n - c.none
    ok, deeper = c.ok + c.deeper, c.deeper
    return dict(
        n=n,
        none=c.none / n if n else 0,
        precision=ok / pred if pred else 0,
        strict=c.ok / pred if pred else 0,
        deeper=deeper / pred if pred else 0,
        correct=ok / n if n else 0,
        wrong=c.wrong / n if n else 0,
        mean_rank=sum(i * w for i, w in enumerate(c.ph)) / pred if pred else 0,
        mean_rank_correct=sum(i * w for i, w in enumerate(c.okhist)) / ok if ok else 0,
        rank_dist=c.dist / ok if ok else 0,
        yield_=sum(i * w for i, w in enumerate(c.okhist)) / n if n else 0,
        correct_genus_plus=sum(c.okhist[LEVELS.index("genus") :]) / n if n else 0,
        species=c.ph[-1] / n if n else 0,
        genus_plus=sum(c.ph[LEVELS.index("genus") :]) / n if n else 0,
        hist=[w / pred if pred else 0 for w in c.ph],
        rank_precision=[r / j if j else 0 for r, j in zip(c.right, c.judged)],
        rank_recall=[r / e if e else 0 for r, e in zip(c.right, c.elig)],
    )


def rank_row(label: str, c: Stats) -> list[str]:
    """``precision / recall`` (%) at each rank, domain .. species."""
    s = summary(c)
    return [label] + [f"{100 * p:.1f} / {100 * r:.1f}" for p, r in zip(s["rank_precision"], s["rank_recall"])]


def table(rows, header) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines)


def report(score: Score, outdir: Path, runtime: float, rss: float, info: dict) -> str:  # noqa: C901
    cells = score.cells
    md = []
    best = {}
    for scenario, title in (("logo", "Leave-one-genome-out"), ("lso", "Leave-one-species-out")):
        for formal in (False, True):
            rows = []
            for rule in RULES:
                s = summary(combine(cells, lambda k: k[:2] == (scenario, "excl") and k[2] == rule and k[3] == formal))
                best[scenario, formal, rule] = s
                rows.append(
                    [
                        rule_name(rule),
                        f"{s['n']:.0f}",
                        f"{100 * s['precision']:.2f}",
                        f"{100 * s['strict']:.2f}",
                        f"{100 * s['deeper']:.2f}",
                        f"{100 * s['correct']:.2f}",
                        f"{100 * s['wrong']:.2f}",
                        f"{100 * s['none']:.2f}",
                        f"{s['mean_rank']:.2f}",
                        f"{100 * s['species']:.1f}",
                        f"{100 * s['genus_plus']:.1f}",
                        f"{s['rank_dist']:.2f}",
                        f"{s['yield_']:.2f}",
                        f"{100 * s['correct_genus_plus']:.1f}",
                    ]
                )
            md.append(
                f"### {title}{', formal=True' if formal else ''} (members under uninformative subtrees excluded)\n\n"
                + table(rows, ["rule", "n", "precision % (not wrong)", "strict % (correct only)", "deeper % (consistent, finer than a placeholder truth)", "correct %", "wrong %", "none %", "mean rank", "species %", "genus+ %", "rank dist (correct)", "yield", "correct genus+ %"])
            )
    for scenario, title in (("logo_sample", "Leave-one-genome-out, species-balanced sample"), ("logo_small", "Leave-one-genome-out, small species (all genomes)")):
        rows = []
        for rule in RULES:
            s = summary(combine(cells, lambda k: k[:2] == (scenario, "excl") and k[2] == rule and not k[3]))
            rows.append([rule_name(rule), f"{s['n']:.0f}", f"{100 * s['precision']:.2f}", f"{100 * s['none']:.2f}", f"{s['mean_rank']:.2f}", f"{s['yield_']:.2f}", f"{100 * s['correct_genus_plus']:.1f}"])
        md.append(f"### {title}\n\n" + table(rows, ["rule", "n", "precision %", "none %", "mean rank", "yield", "correct genus+ %"]))
    # pick best rule: highest mean_rank among rules with LSO precision >= 98 %, fall back to highest precision
    # per-level breakdown for every rule
    for scenario, title in (("logo", "Leave-one-genome-out"), ("lso", "Leave-one-species-out")):
        rows = []
        for rule in RULES:
            for lvl in (*LEVELS[::-1], "none"):
                c = combine(cells, lambda k: k[:2] == (scenario, "excl") and k[2] == rule and not k[3] and k[4] == lvl)
                if c.n:
                    s = summary(c)
                    rows.append([rule_name(rule), lvl, f"{c.n:.0f}", f"{100 * s['precision']:.2f}", f"{s['mean_rank']:.2f}", f"{s['rank_dist']:.2f}"])
        md.append(f"### {title}: by GTDB clade level used\n\n" + table(rows, ["rule", "level", "n", "precision %", "mean pred rank", "rank dist"]))
        rows = []
        for rule in RULES:
            s = summary(combine(cells, lambda k: k[:2] == (scenario, "excl") and k[2] == rule and not k[3]))
            rows.append([rule_name(rule)] + [f"{100 * h:.1f}" for h in s["hist"]])
        md.append(f"### {title}: predicted rank distribution (% of predictions)\n\n" + table(rows, ["rule", *GTDB_RANKS]))
    # exclusion ablation for every rule (the summary picks the best)
    rows = []
    for scenario in ("logo", "lso"):
        for rule in RULES:
            a = summary(combine(cells, lambda k: k[:2] == (scenario, "excl") and k[2] == rule and not k[3]))
            b = summary(combine(cells, lambda k: k[:2] == (scenario, "all") and k[2] == rule and not k[3]))
            rows.append([scenario, rule_name(rule), f"{100 * a['precision']:.2f}", f"{a['mean_rank']:.2f}", f"{100 * b['precision']:.2f}", f"{b['mean_rank']:.2f}"])
    md.append("### Without excluding uninformative members (`all`) vs excluding (`excl`)\n\n" + table(rows, ["scenario", "rule", "excl precision %", "excl mean rank", "all precision %", "all mean rank"]))
    for scenario, title in (("logo", "Leave-one-genome-out"), ("lso", "Leave-one-species-out")):
        rows = [rank_row(rule_name(rule), combine(cells, lambda k: k[:2] == (scenario, "excl") and k[2] == rule and not k[3])) for rule in RULES]
        md.append(f"### {title}: precision / recall (%) at each rank\n\nprecision = right / (predictions that reach the rank, truth has it); recall = right / (truths that have the rank).\n\n" + table(rows, ["rule", *GTDB_RANKS]))
    md.append(f"Runtime {runtime:.0f} s, peak RSS {rss / 1024:.0f} MB.  Sample: {info}")
    text = "\n\n".join(md) + "\n"
    (outdir / "consensus.md").write_text(text)
    with open(outdir / "consensus.csv", "w") as out:
        out.write("scenario,variant,rule,param,formal,level,n,correct,deeper,wrong,none,dist_sum," + ",".join(f"{f}_{r}" for f in ("pred", "ok", "elig", "judged", "right") for r in GTDB_RANKS) + "\n")
        for (scenario, variant, rule, formal, lvl), c in sorted(cells.items(), key=str):
            out.write(f"{scenario},{variant},{rule[0]},{rule[1]},{int(formal)},{lvl},{c.n:.4f},{c.ok:.4f},{c.deeper:.4f},{c.wrong:.4f},{c.none:.4f},{c.dist:.4f}," + ",".join(f"{x:.4f}" for f in (c.ph, c.okhist, c.elig, c.judged, c.right) for x in f) + "\n")
    plot(best, outdir)
    return text


def plot(best: dict, outdir: Path) -> None:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        log("matplotlib missing; run with `uv run --with matplotlib` for the plot")
        return
    fig, axes = plt.subplots(2, 2, figsize=(13, 10))
    for row, (xkey, xlabel) in zip(axes, (("mean_rank", "resolution: mean predicted rank (0 domain … 6 species)"), ("correct_genus_plus", "% of queries correct at genus or species"))):
        for ax, (scenario, title) in zip(row, (("logo", "leave-one-genome-out"), ("lso", "leave-one-species-out"))):
            scale = 100 if xkey == "correct_genus_plus" else 1
            for kind, color in (("thr", "tab:blue"), ("top", "tab:orange")):
                pts = [(scale * best[scenario, False, r][xkey], 100 * best[scenario, False, r]["precision"], r[1]) for r in RULES if r[0] == kind]
                ax.plot([p[0] for p in pts], [p[1] for p in pts], "o-", color=color, label="threshold (majority)" if kind == "thr" else "top (multitax)")
                for x, y, v in pts:
                    ax.annotate(str(v), (x, y), textcoords="offset points", xytext=(4, 4), fontsize=8)
            fml = [(scale * best[scenario, True, r][xkey], 100 * best[scenario, True, r]["precision"]) for r in RULES]
            ax.plot([p[0] for p in fml], [p[1] for p in fml], "x", color="gray", label="formal=True (same rules)")
            ax.set_title(title)
            ax.set_xlabel(xlabel)
            ax.set_ylabel("precision % (correct / predicted)")
            ax.grid(alpha=0.3)
            ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(outdir / "consensus_precision_resolution.png", dpi=130)


# -- verification against omnitax ---------------------------------------------


def verify(bench: Bench, ncbi, rng: random.Random, n: int) -> str:
    """Compare against ``Taxonomy.consensus`` on random genus-level leave-one-genome-out queries.  The benchmark is plain voting (no
    abstention), so the library is asked for exactly that (``min_informative=False``); ties among equal weights are ordered the same way."""
    elig = [(s, t) for s, t, e in bench.genomes if e]
    clades = bench.clades["excl"]
    checked = mismatches = 0
    for sid, node in rng.sample(elig, n):
        genus = bench.lineage[sid][5]
        clade = clades[5, genus]
        counts = Counter(clade.tax)
        counts[node] -= 1
        weights = {str(t): w for t, w in counts.items() if w > 0}
        if not weights:
            continue
        res = bench.level("excl", 5, genus, ("g", node), Counter({node: 1}), {x: 1 for x in bench.paths[node]}, 1)
        for i, rule in enumerate(RULES):
            for formal in (False, True):
                kw = {"threshold": rule[1]} if rule[0] == "thr" else {"top": rule[1]}
                ref = ncbi.consensus(weights, exclude=ncbi.uninformative, ranks=GTDB_RANKS, formal=formal, min_informative=False, **kw)
                mine = res[i][int(formal)] if res[i] else None
                checked += 1
                if (ref.id if ref else None) != (str(mine) if mine else None):
                    mismatches += 1
                    if mismatches <= 5:
                        log("MISMATCH", rule, formal, "omnitax", ref, "bench", mine)
    line = f"verify: {checked} comparisons ({n} queries, {len(RULES)} rules, formal and not), {mismatches} mismatches"
    log(line)
    return line


# -- main ---------------------------------------------------------------------


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--taxdump", required=True, help="new_taxdump.tar.gz (or directory)")
    ap.add_argument("--gtdb-dir", required=True, help="directory with GTDB r232 {ar53,bac120}_{taxonomy,metadata}_r232.tsv.gz")
    ap.add_argument("--sample", type=int, default=20000, help="stratified leave-one-genome-out sample size")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=str(Path(__file__).parent / "results"))
    ap.add_argument("--cache", help="pickle of the prepared tables (speeds up reruns)")
    ap.add_argument("--verify", type=int, default=0, help="cross-check N random queries against Taxonomy.consensus")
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
    bench = Bench(data)
    rng = random.Random(args.seed)
    score = Score(bench.judge)
    info = {}
    info["logo"] = run_logo(bench, score, rng, args.sample)
    log("leave-one-genome-out done", info["logo"])
    info["lso"] = run_lso(bench, score)
    log("leave-one-species-out done", info["lso"])
    if args.verify:
        if "ncbi" not in data:
            data["ncbi"] = load("ncbi", "current", files=[args.taxdump])
        info["verify"] = verify(bench, data["ncbi"], rng, args.verify)
    info["inputs"] = "results/provenance.json"
    (outdir / "provenance.json").write_text(json.dumps(data["provenance"], indent=1) + "\n")
    runtime, rss = time.perf_counter() - T0, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(report(score, outdir, runtime, rss, info))
    log(f"runtime {runtime:.0f}s, peak RSS {rss / 1024:.0f} MB")


T0 = time.perf_counter()

if __name__ == "__main__":
    main()
