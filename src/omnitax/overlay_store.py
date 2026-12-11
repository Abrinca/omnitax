"""``OverlayStore``: a live overlay SQLite database mounted over a read-only :class:`~omnitax.sqlite.SqliteStore`.

The base taxonomy file is never modified and never rebuilt.  Every query merges the base store with the small overlay SQLite file:

* **Delta-Interval Algebra** for ``subtree``, ``links_under`` and ``search(within=...)``: any base node's effective descendants are computed
  as a tiny sorted list of disjoint ``(lft, rgt)`` intervals in the base taxonomy (subtracting removed and reparented-out cut points and
  adding reparented-in fragments, including arbitrary nested moves) plus a traversal of the small overlay adjacency map.
* **Query-split search** for ``search`` and ``by_name``: runs separate prepared statements against the base FTS5/trigram indexes and the
  overlay's own FTS5/trigram indexes, skipping masked base rows on the fly and merge-ranking by ``(tier, name_pref, lc, node_key)``.

Both files are watched by inode: replacing either the base taxonomy file or the overlay SQLite file hot-reloads transparently on the next call.
"""

from __future__ import annotations

import difflib
import heapq
import logging
import os
import re
import sqlite3
import threading
import weakref
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from itertools import batched, chain
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .dbwrite import name_pref
from .links import link_id, link_key, split_key
from .names import abbreviated, normalize, query_text
from .overlay import Overlay, _Check, open_overlay_db, overlay_entries, read_overlay_sqlite
from .sqlite import (
    _HIT,
    CHUNK,
    END,
    FUZZY_CANDIDATES,
    FUZZY_CUTOFF,
    FUZZY_QUERY_WORDS,
    FUZZY_SHORT,
    FUZZY_WORD_CUTOFF,
    FUZZY_WORDS,
    IDLE_CONNECTIONS,
    MAX_SEARCH,
    SUBSTRING_WORDS,
    FileChanged,
    SqliteStore,
    _close_all,
    _coalesce,
    _edits,
    _identity,
    _in_spans,
    _narrowing,
    _phrases,
    _View,
)
from .store import EMPTY, GTDB_RANKS, MATCHES, MAX_DEPTH, MAX_QUERY, Hit, Link, LinkSource, Rec, Rows

log = logging.getLogger("omnitax")


def _node_sort_key(node: str) -> tuple[int, int, str]:
    """Same tie-break order as :data:`omnitax.dbwrite._NODE_ORDER`: numeric ids by value, then text."""
    return (0, int(node), node) if node.isascii() and node.isdigit() and len(node) <= 18 else (1, 0, node)


def _subtract_intervals(base: tuple[int, int], cuts: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """``[base[0], base[1]]`` with every interval in ``cuts`` (strictly inside ``base[0] < lo <= base[1]``) removed, as sorted disjoint intervals."""
    lo, hi = base
    relevant = sorted((c_lo, c_hi) for c_lo, c_hi in cuts if lo < c_lo <= hi)
    if not relevant:
        return [(lo, hi)]
    out: list[tuple[int, int]] = []
    cur = lo
    for c_lo, c_hi in relevant:
        if c_lo > cur:
            out.append((cur, min(c_lo - 1, hi)))
        cur = max(cur, c_hi + 1)
        if cur > hi:
            break
    if cur <= hi:
        out.append((cur, hi))
    return out


def _in_intervals(lft: int, intervals: Sequence[tuple[int, int]]) -> bool:
    return _in_spans(lft, intervals)


def _word_terms(text: str) -> str | None:
    tokens = re.findall(r"[^\W_]+", text)
    if not tokens:
        return None
    terms = [f'"{tok}"' for tok in tokens]
    if text[-1].isalnum():
        if len(tokens) == 1 or len(tokens[-1]) >= 3:
            terms[-1] += "*"
        else:
            terms.pop()
    return " AND ".join(terms)


def _fuzzy_score(query: str, ordered: str, lc: str) -> float:
    return max(
        difflib.SequenceMatcher(None, query, lc).ratio(),
        difflib.SequenceMatcher(None, ordered, " ".join(sorted(re.findall(r"[^\W_]+", lc)))).ratio(),
    )


def _is_numeric_taxonomy(base_view: _View, db: sqlite3.Connection) -> bool:
    """Whether more than half of the base taxonomy's node ids are ASCII digits (only queried if the overlay adds a numeric id)."""
    total = sum(base_view.ranks.values())
    if not total:
        return False
    (digits,) = db.execute(
        "SELECT count(*) FROM node WHERE taxonomy = ? AND id != '' AND id NOT GLOB '*[^0-9]*'",
        (base_view.id,),
    ).fetchone()
    return 2 * digits > total


def _touched_ids(ov: Overlay, base_meta: Mapping[str, object]) -> set[str]:
    touched: set[str] = {n.id for n in ov.nodes}
    touched.update(n.parent for n in ov.nodes if n.parent)
    touched.update(i for i, _ in ov.remove)
    touched.update(link.node for link in ov.links)
    touched.update(i for i, _ in ov.uninformative)
    touched.update(str(i) for i in base_meta.get("uninformative", ()))  # type: ignore[attr-defined]
    return touched


class _BoundView:
    """Validated overlay bound to one immutable ``(base_view, overlay_identity)`` pair."""

    def __init__(
        self,
        base_view: _View,
        overlay_path: Path,
        overlay: Overlay | None = None,
        provenance_files: tuple[Path, ...] | None = None,
    ) -> None:
        self.base = base_view
        self.overlay_path = overlay_path
        self.ov_identity = _identity(overlay_path) if overlay is None else None
        self.provenance_files = provenance_files
        self.retired = False
        self._idle: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        weakref.finalize(self, _close_all, self._idle)

        ov = read_overlay_sqlite(overlay_path) if overlay is None else overlay
        if self.ov_identity is not None and _identity(overlay_path) != self.ov_identity:
            raise FileChanged(f"{overlay_path} was replaced")
        self.overlay = ov
        self._bind(ov)

    @contextmanager
    def ov_conn(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            db = self._idle.pop() if self._idle else None
        if db is None:
            db = open_overlay_db(self.overlay_path)
            if self.ov_identity is not None and _identity(self.overlay_path) != self.ov_identity:
                db.close()
                raise FileChanged(f"{self.overlay_path} was replaced")
        try:
            yield db
        finally:
            with self._lock:
                keep = not self.retired and len(self._idle) < IDLE_CONNECTIONS
                if keep:
                    self._idle.append(db)
            if not keep:
                db.close()

    def close(self) -> None:
        with self._lock:
            _close_all(self._idle)

    def retire(self) -> None:
        self.retired = True
        self.close()

    # -- Binding & validation ------------------------------------------------

    def _bind(self, ov: Overlay) -> None:
        check = _Check()
        touched = _touched_ids(ov, self.base.meta)
        with self.base.conn() as db:
            base_direct = self.base._fetch(db, touched)
            base_aliases = self.base.aliases(db, list(touched))
            alias_targets = self.base.nodes(db, list(touched - base_direct.keys()))
            removed = self._stage_removals(ov, base_direct)
            added, modified, base_old, changed_log = self._stage_nodes(db, ov, base_direct, base_aliases, alias_targets, removed, check)
            self._check_cycles(db, ov, added, modified, removed, check)
            self._check_orphans(db, ov, added, modified, removed, check)
            resolved_links = self._stage_links(ov, base_direct, base_aliases, alias_targets, removed, set(added), check)
            eff_meta = self._stage_meta(ov, base_direct, base_aliases, alias_targets, removed, set(added), check)
            check.raise_any()
            self._report_changes(changed_log)
            self.removed, self.added, self.modified, self.base_old, self.meta = removed, added, modified, base_old, eff_meta
            self._build_delta_index(db, resolved_links)
            self._compute_stats(db, ov, resolved_links)

    def _stage_removals(self, ov: Overlay, base_direct: Mapping[str, Rec]) -> set[str]:
        removed: set[str] = set()
        for i, where in ov.remove:
            if i in base_direct:
                removed.add(i)
            else:
                log.warning("%s: %s is no node (removed already?)", where, i)
        return removed

    @staticmethod
    def _is_removed_ref(ref: str, alias_targets: Mapping[str, Rec], removed: set[str]) -> bool:
        return ref in removed or (ref in alias_targets and alias_targets[ref].id in removed)

    def _resolve_ref(
        self,
        ref: str,
        base_direct: Mapping[str, Rec],
        alias_targets: Mapping[str, Rec],
        removed: set[str],
        new_ids: set[str],
    ) -> tuple[str | None, bool]:
        if ref in removed:
            return None, False
        if ref in base_direct or ref in new_ids:
            return ref, False
        if ref in alias_targets and alias_targets[ref].id not in removed:
            return alias_targets[ref].id, True
        return None, False

    def _stage_nodes(
        self,
        db: sqlite3.Connection,
        ov: Overlay,
        base_direct: Mapping[str, Rec],
        base_aliases: Mapping[str, str | None],
        alias_targets: Mapping[str, Rec],
        removed: set[str],
        check: _Check,
    ) -> tuple[dict[str, Rec], dict[str, Rec], dict[str, Rec], list[tuple[str, str, str]]]:
        new_ids = {n.id for n in ov.nodes if n.id not in base_direct}
        added_names = {n.id: n.name or n.id for n in ov.nodes if n.id in new_ids}
        numbers = _is_numeric_taxonomy(self.base, db) if any(i.isascii() and i.isdigit() for i in new_ids) else False

        def resolve_parent(where: str, parent: str, parent_name: str) -> str | None:
            if self._is_removed_ref(parent, alias_targets, removed):
                check.add(where, f"the parent {parent} is removed by the overlay")
                return None
            found, merged = self._resolve_ref(parent, base_direct, alias_targets, removed, new_ids)
            if found is None:
                check.add(where, f"the parent {parent} is {'deleted' if parent in base_aliases else 'unknown'}")
                return None
            if merged:
                log.info("%s: the parent %s was merged into %s", where, parent, found)
            called = added_names[found] if found in new_ids else (base_direct[found].name if found in base_direct else alias_targets[parent].name)
            if parent_name and called != parent_name:
                check.add(where, f"the parent {found} is called {called!r} here, not {parent_name!r} (was the id reused?)")
            return found

        added: dict[str, Rec] = {}
        modified: dict[str, Rec] = {}
        base_old: dict[str, Rec] = {i: base_direct[i] for i in removed}
        changed_log: list[tuple[str, str, str]] = []
        for row in ov.nodes:
            if row.id in new_ids:
                if row.id in base_aliases:
                    check.add(row.where, f"the id {row.id} is a {'merged' if base_aliases[row.id] else 'deleted'} id of this taxonomy")
                elif numbers and row.id.isascii() and row.id.isdigit():
                    check.add(row.where, f"the new id {row.id} is a number, which are NCBI's: use an id of your own such as <slug>:{row.id}")
                if row.parent == "":
                    check.add(row.where, f"the new node {row.id} needs a parent")
                parent_id = resolve_parent(row.where, row.parent, row.parent_name) if row.parent else None
                added[row.id] = Rec(row.id, parent_id, row.rank or "no rank", row.name or row.id, MappingProxyType(dict(row.attrs)) if row.attrs else EMPTY)
            else:
                old = base_direct[row.id]
                base_old[row.id] = old
                before = None if old.parent in (None, old.id) else old.parent
                parent_id = resolve_parent(row.where, row.parent, row.parent_name) if row.parent else before if row.parent == "" else None
                rec = Rec(row.id, parent_id, row.rank or old.rank, row.name or old.name, MappingProxyType({**old.attrs, **row.attrs}) if row.attrs else old.attrs)
                modified[row.id] = rec
                changes = [f"{what} {a!r} -> {b!r}" for what, a, b in (("parent", before, parent_id), ("rank", old.rank, rec.rank), ("name", old.name, rec.name)) if a != b]
                changes += [f"{k} {old.attrs.get(k)!r} -> {v!r}" for k, v in row.attrs.items() if old.attrs.get(k) != v]
                if changes:
                    changed_log.append((row.where, row.id, "; ".join(changes)))
        return added, modified, base_old, changed_log

    def _check_cycles(
        self,
        db: sqlite3.Connection,
        ov: Overlay,
        added: Mapping[str, Rec],
        modified: Mapping[str, Rec],
        removed: set[str],
        check: _Check,
    ) -> None:
        all_recs = {**added, **modified}
        landing = {r.parent for r in all_recs.values() if r.parent and r.parent not in all_recs and r.parent not in removed}
        base_chains = self.base.ancestors(db, list(landing), attrs=False) if landing else {}
        base_parent_of = {rec.id: (None if rec.parent in (None, rec.id) else rec.parent) for recs in base_chains.values() for rec in recs}
        where_by_id = {n.id: n.where for n in ov.nodes}
        for nid in all_recs:
            seen: set[str] = set()
            at: str | None = nid
            while at is not None and at not in removed:
                if at in seen:
                    check.add(where_by_id[nid], f"{nid} would be its own ancestor")
                    break
                seen.add(at)
                at = all_recs[at].parent if at in all_recs else base_parent_of.get(at)

    def _check_orphans(
        self,
        db: sqlite3.Connection,
        ov: Overlay,
        added: Mapping[str, Rec],
        modified: Mapping[str, Rec],
        removed: set[str],
        check: _Check,
    ) -> None:
        if not removed:
            return
        orphans = [nid for nid, rec in added.items() if rec.parent in removed]
        for kids in self.base.children(db, list(removed)).values():
            for kid in kids:
                if kid.id not in removed and (modified[kid.id].parent if kid.id in modified else kid.parent) in removed:
                    orphans.append(kid.id)
        if orphans:
            orphans.sort()
            more = "..." if len(orphans) > 5 else ""
            check.add(ov.remove[0][1], f"removing a node leaves its children without a parent: {', '.join(orphans[:5])}{more} (remove them too, or give them another parent in nodes)")

    def _stage_links(
        self,
        ov: Overlay,
        base_direct: Mapping[str, Rec],
        base_aliases: Mapping[str, str | None],
        alias_targets: Mapping[str, Rec],
        removed: set[str],
        new_ids: set[str],
        check: _Check,
    ) -> list[Link]:
        kinds = {label: source.kind for label, source in self.base.link_sources.items()}
        resolved: list[Link] = []
        for link in ov.links:
            node, merged = self._resolve_ref(link.node, base_direct, alias_targets, removed, new_ids)
            if node is None:
                why = "removed" if self._is_removed_ref(link.node, alias_targets, removed) else "deleted" if link.node in base_aliases else "unknown"
                check.add(link.where, f"the node {link.node} of the link {link.key} is {why}")
            else:
                if merged:
                    log.info("%s: the node %s of the link %s was merged into %s", link.where, link.node, link.key, node)
                resolved.append(Link(link_key(link.kind, link.key), node, link.name or None, link.source, link.kind, dict(link.attrs) if link.attrs else None))
            if kinds.setdefault(link.source, link.kind) != link.kind:
                check.add(link.where, f"the source {link.source} has links of two kinds ({kinds[link.source]}, {link.kind}): give them a source each")
        return resolved

    def _stage_meta(
        self,
        ov: Overlay,
        base_direct: Mapping[str, Rec],
        base_aliases: Mapping[str, str | None],
        alias_targets: Mapping[str, Rec],
        removed: set[str],
        new_ids: set[str],
        check: _Check,
    ) -> Mapping[str, object]:
        base_meta = self.base.meta
        if not ov.uninformative and not removed:
            return base_meta
        found = [i for i in base_meta.get("uninformative", ()) if i in base_direct and i not in removed]  # type: ignore[attr-defined]
        for i, where in ov.uninformative:
            node, _ = self._resolve_ref(i, base_direct, alias_targets, removed, new_ids)
            if node is None:
                why = "removed" if self._is_removed_ref(i, alias_targets, removed) else "deleted" if i in base_aliases else "unknown"
                check.add(where, f"the uninformative node {i} is {why}")
            elif node not in found:
                found.append(node)
        return {**base_meta, "uninformative": found} if found or "uninformative" in base_meta else base_meta

    def _report_changes(self, changed_log: list[tuple[str, str, str]]) -> None:
        if changed_log:
            examples = "; ".join(f"{id}: {what}" for _, id, what in changed_log[:3])
            log.warning("the overlay changes %s of the taxonomy's own nodes (%s%s)", f"{len(changed_log):,}", examples, ", ..." if len(changed_log) > 3 else "")
            for where, id, what in changed_log:
                log.debug("%s: the overlay changes the node %s of the taxonomy: %s", where, id, what)

    def _build_delta_index(self, db: sqlite3.Connection, resolved_links: list[Link]) -> None:
        self.reparented: dict[str, tuple[str | None, str | None]] = {}
        for nid, rec in self.modified.items():
            old_p = None if self.base_old[nid].parent in (None, nid) else self.base_old[nid].parent
            if rec.parent != old_p:
                self.reparented[nid] = (old_p, rec.parent)

        self.overlay_children_by_parent: dict[str | None, list[str]] = {}
        for nid, rec in self.added.items():
            self.overlay_children_by_parent.setdefault(rec.parent, []).append(nid)
        for nid, (_, new_p) in self.reparented.items():
            self.overlay_children_by_parent.setdefault(new_p, []).append(nid)
        for kids_list in self.overlay_children_by_parent.values():
            kids_list.sort()

        self.cut_children_by_old_parent: dict[str | None, set[str]] = {}
        for nid in self.removed:
            old_p = None if self.base_old[nid].parent in (None, nid) else self.base_old[nid].parent
            self.cut_children_by_old_parent.setdefault(old_p, set()).add(nid)
        for nid, (old_p, _) in self.reparented.items():
            self.cut_children_by_old_parent.setdefault(old_p, set()).add(nid)

        span_needed: set[str] = set(self.removed) | set(self.reparented) | set(self.modified)
        span_needed |= {p for p in self.overlay_children_by_parent if p is not None and p not in self.added}
        span_needed |= {link.node for link in resolved_links if link.node not in self.added}
        self.base_spans: dict[str, tuple[int, int]] = self.base._spans(db, span_needed) if span_needed else {}
        self.cut_spans: list[tuple[int, int]] = [self.base_spans[nid] for nid in (self.removed | self.reparented.keys()) if nid in self.base_spans]

        self.became_leaf: set[str] = set()
        cut_parents = [p for p in self.cut_children_by_old_parent if p is not None and p not in self.removed]
        if cut_parents:
            base_kids = self.base.children(db, cut_parents)
            for p in cut_parents:
                kids = base_kids.get(p, ())
                if kids and all(k.id in self.cut_children_by_old_parent[p] for k in kids):
                    self.became_leaf.add(p)
        self._index_changes(resolved_links)

    def _index_changes(self, resolved_links: list[Link]) -> None:
        self.renamed: set[str] = {nid for nid, rec in self.modified.items() if rec.name != self.base_old[nid].name}
        self.rank_changed: dict[str, tuple[str, str]] = {nid: (self.base_old[nid].rank, rec.rank) for nid, rec in self.modified.items() if rec.rank != self.base_old[nid].rank}
        self.rank_gained: dict[str, list[str]] = {}
        self.rank_standard_changed: list[str] = []
        self.rank_demoted: set[str] = set()
        for nid, (old_r, new_r) in self.rank_changed.items():
            self.rank_gained.setdefault(new_r, []).append(nid)
            if (old_r in GTDB_RANKS) != (new_r in GTDB_RANKS):
                self.rank_standard_changed.append(nid)
                if old_r in GTDB_RANKS:
                    self.rank_demoted.add(nid)

        self.overlay_links = resolved_links
        self.replaced_links: set[tuple[str, str]] = {link_id(link) for link in resolved_links}
        self.links_by_base: dict[tuple[str, str], list[Link]] = {}
        for link in resolved_links:
            self.links_by_base.setdefault((link.kind, split_key(link.kind, link.key)[0]), []).append(link)

    def _compute_stats(self, db: sqlite3.Connection, ov: Overlay, resolved_links: list[Link]) -> None:
        base = self.base
        ranks = dict(base.ranks)
        for nid in self.removed:
            ranks[self.base_old[nid].rank] = ranks.get(self.base_old[nid].rank, 0) - 1
        for old_r, new_r in self.rank_changed.values():
            ranks[old_r] = ranks.get(old_r, 0) - 1
            ranks[new_r] = ranks.get(new_r, 0) + 1
        for rec in self.added.values():
            ranks[rec.rank] = ranks.get(rec.rank, 0) + 1
        self.ranks: dict[str, int] = {r: c for r, c in ranks.items() if c > 0}

        name_classes = dict(base.name_classes)
        if self.removed:
            for cls_id, cnt in base._in(db, "SELECT class, count(*) FROM name WHERE taxonomy = ? AND node IN ({marks}) GROUP BY class", self.removed):
                cname = base._class_name[cls_id]
                name_classes[cname] = name_classes.get(cname, 0) - cnt
        named_new = sum(1 for r in self.added.values() if r.name) + sum(1 for nid, rec in self.modified.items() if not self.base_old[nid].name and rec.name)
        if named_new:
            name_classes["name"] = name_classes.get("name", 0) + named_new
        self.name_classes: dict[str, int] = {c: n for c, n in name_classes.items() if n > 0}
        self._compute_link_sources(db, resolved_links)

        if self.provenance_files is not None:
            entries = overlay_entries(ov._replace(files=self.provenance_files)) if self.provenance_files else []
        else:
            entries = overlay_entries(ov) if (ov.files and self.ov_identity is not None) else []
        self.provenance: dict[str, Any] = {**base.provenance, "files": [*base.provenance.get("files", ()), *entries]}

    def _compute_link_sources(self, db: sqlite3.Connection, resolved_links: list[Link]) -> None:
        base = self.base
        src_counts: dict[str, int] = {label: s.links for label, s in base.link_sources.items()}
        src_kinds: dict[str, str] = {label: s.kind for label, s in base.link_sources.items()}
        src_prov: dict[str, Mapping[str, object]] = {label: s.provenance for label, s in base.link_sources.items()}
        if self.removed:
            for sid, cnt in base._in(db, "SELECT source, count(*) FROM link WHERE taxonomy = ? AND node IN ({marks}) GROUP BY source", self.removed):
                src_counts[base._source_label[sid]] = src_counts.get(base._source_label[sid], 0) - cnt
        replaced_by_source: dict[str, list[str]] = {}
        for key, label in self.replaced_links:
            if label in base._source_ids:
                replaced_by_source.setdefault(label, []).append(key)
        for label, keys in replaced_by_source.items():
            sid = base._source_ids[label]
            for chunk in batched(keys, CHUNK):
                marks = ",".join("?" * len(chunk))
                for (node,) in db.execute(f"SELECT node FROM link WHERE taxonomy = ? AND source = ? AND key IN ({marks})", [base.id, sid, *chunk]):
                    if node not in self.removed:
                        src_counts[label] = src_counts.get(label, 0) - 1
        for link in resolved_links:
            src_kinds.setdefault(link.source, link.kind)
            src_prov.setdefault(link.source, {})
            src_counts[link.source] = src_counts.get(link.source, 0) + 1
        self.link_sources: dict[str, LinkSource] = {label: LinkSource(src_kinds[label], cnt, src_prov[label]) for label, cnt in src_counts.items() if cnt > 0}
        self._source_order: dict[str, int] = {label: idx for idx, label in enumerate(self.link_sources)}

    # -- Delta-Interval Algebra ----------------------------------------------

    def _enqueue_children(self, parent_id: str, ov_queue: list[str], base_queue: list[tuple[str, tuple[int, int]]], seen_frags: set[str]) -> None:
        for child in self.overlay_children_by_parent.get(parent_id, ()):
            if child in self.added:
                ov_queue.append(child)
            elif child not in seen_frags and child in self.base_spans:
                base_queue.append((child, self.base_spans[child]))

    def _effective_subtree_spec(self, db: sqlite3.Connection, root_id: str) -> tuple[list[tuple[int, int]], set[str]]:
        """Compute ``(disjoint_base_intervals, overlay_node_ids)`` for the effective subtree of resolved node ``root_id``."""
        pieces: list[tuple[int, int]] = []
        ov_nodes: set[str] = set()
        seen_frags: set[str] = set()
        ov_queue: list[str] = [root_id] if root_id in self.added else []
        base_queue: list[tuple[str, tuple[int, int]]] = []
        if root_id not in self.added and (span := self.base_spans.get(root_id) or self.base._span(db, root_id)) is not None:
            base_queue.append((root_id, span))
        attached = [(p, self.base_spans[p][0]) for p in self.overlay_children_by_parent if p is not None and p not in self.added and p in self.base_spans]

        while ov_queue or base_queue:
            while ov_queue:
                nid = ov_queue.pop()
                if nid not in ov_nodes:
                    ov_nodes.add(nid)
                    self._enqueue_children(nid, ov_queue, base_queue, seen_frags)
            while base_queue:
                bid, span = base_queue.pop()
                if bid in seen_frags:
                    continue
                seen_frags.add(bid)
                frag_pieces = _subtract_intervals(span, self.cut_spans)
                pieces.extend(frag_pieces)
                for p, p_lft in attached:
                    if _in_intervals(p_lft, frag_pieces):
                        self._enqueue_children(p, ov_queue, base_queue, seen_frags)
        return _coalesce(pieces), ov_nodes

    def _resolve_id(self, db: sqlite3.Connection, id: str) -> str | None:
        if id in self.added:
            return id
        if id in self.removed:
            return None
        found = self.base.nodes(db, [id])
        if id not in found:
            return None
        cur = found[id].id
        return None if cur in self.removed else cur

    # -- Store primitives ----------------------------------------------------

    def nodes(self, db: sqlite3.Connection, ids: Sequence[str]) -> dict[str, Rec]:
        out: dict[str, Rec] = {}
        need_base: list[str] = []
        for i in ids:
            if i in self.added:
                out[i] = self.added[i]
            elif i in self.removed:
                continue
            elif i in self.modified:
                out[i] = self.modified[i]
            else:
                need_base.append(i)
        if need_base:
            for asked, rec in self.base.nodes(db, need_base).items():
                if rec.id not in self.removed:
                    out[asked] = self.modified.get(rec.id, rec)
        return out

    def aliases(self, db: sqlite3.Connection, ids: Sequence[str]) -> dict[str, str | None]:
        raw = self.base.aliases(db, ids)
        return {old: (None if new in self.removed else new) for old, new in raw.items()}

    def ancestors(self, db: sqlite3.Connection, ids: Sequence[str], attrs: bool = True) -> dict[str, list[Rec]]:
        start = self.nodes(db, ids)
        if not start:
            return {}
        known: dict[str, Rec] = {rec.id: rec for rec in start.values()}
        frontier = {r.parent for r in known.values() if r.parent} - known.keys()
        while frontier:
            need_base = [i for i in frontier if i not in self.added and i not in self.modified and i not in self.removed]
            for i in frontier:
                if i in self.added:
                    known[i] = self.added[i]
                elif i in self.modified:
                    known[i] = self.modified[i]
            if need_base:
                for i, rec in self.base._fetch(db, need_base).items():
                    if i not in self.removed:
                        known[i] = self.modified.get(i, rec)
            frontier = {r.parent for r in known.values() if r.parent and r.parent not in self.removed} - known.keys()
        if not attrs:
            known = {i: rec._replace(attrs=EMPTY) for i, rec in known.items()}
        out: dict[str, list[Rec]] = {}
        for asked, rec in start.items():
            chain_recs = [known[rec.id]]
            while chain_recs[-1].parent in known:
                chain_recs.append(known[chain_recs[-1].parent])
                if len(chain_recs) > MAX_DEPTH:
                    raise ValueError(f"{asked}: the lineage never ends (a cycle?)")
            out[asked] = chain_recs[::-1]
        return out

    def roots(self, db: sqlite3.Connection) -> list[Rec]:
        base_roots = [self.modified.get(r.id, r) for r in self.base.roots(db) if r.id not in self.removed and r.id not in self.reparented]
        extra = [self.added[i] if i in self.added else self.modified[i] for i in self.overlay_children_by_parent.get(None, ())]
        by_id = {r.id: r for r in base_roots}
        for r in extra:
            by_id.setdefault(r.id, r)
        return [by_id[k] for k in sorted(by_id)]

    def children(self, db: sqlite3.Connection, ids: Sequence[str]) -> dict[str, list[Rec]]:
        start = self.nodes(db, ids)
        if not start:
            return {}
        base_parents = sorted({rec.id for rec in start.values() if rec.id not in self.added})
        base_kids = self.base.children(db, base_parents) if base_parents else {}
        out: dict[str, list[Rec]] = {}
        for asked, rec in start.items():
            pid = rec.id
            cut = self.cut_children_by_old_parent.get(pid, ())
            kids = [self.modified.get(k.id, k) for k in base_kids.get(pid, ()) if k.id not in cut]
            kids += [self.added[cid] if cid in self.added else self.modified[cid] for cid in self.overlay_children_by_parent.get(pid, ())]
            if kids:
                out[asked] = kids
        return out

    def names(self, db: sqlite3.Connection, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        start = self.nodes(db, ids)
        if not start:
            return {}
        base_ids = sorted({rec.id for rec in start.values() if rec.id not in self.added})
        base_names = self.base.names(db, base_ids) if base_ids else {}
        out: dict[str, list[tuple[str, str]]] = {}
        for asked, rec in start.items():
            nid = rec.id
            if nid in self.added:
                out[asked] = [(rec.name, "name")] if rec.name else []
            elif nid in self.renamed:
                out[asked] = ([(rec.name, "name")] if rec.name else []) + [(n, c) for n, c in base_names.get(nid, ()) if c != "name"]
            else:
                out[asked] = base_names.get(nid, [])
        return out

    def links(self, db: sqlite3.Connection, kind: str, bases: Sequence[str], attrs: bool = True) -> dict[str, list[Link]]:
        raw = self.base.links(db, kind, bases, attrs=attrs)
        out: dict[str, list[Link]] = {}
        for bkey, items in raw.items():
            kept = [g for g in items if g.node not in self.removed and link_id(g) not in self.replaced_links]
            if kept:
                out[bkey] = kept
        for bkey in set(bases):
            if extra := self.links_by_base.get((kind, bkey)):
                dest = out.setdefault(bkey, [])
                dest.extend(g if attrs else g._replace(attrs=None) for g in extra)
                dest.sort(key=lambda g: (g.key, self._source_order.get(g.source, len(self._source_order))))
        return out

    def _overlay_by_name(
        self,
        lcs: list[str],
        within_intervals: Sequence[tuple[int, int]] | None = None,
        within_ov: set[str] | None = None,
    ) -> dict[str, list[Hit]]:
        ov_hits: dict[str, list[Hit]] = {}
        with self.ov_conn() as odb:
            for chunk in batched(lcs, CHUNK):
                marks = ",".join("?" * len(chunk))
                for node, name, lc, fallback in odb.execute(f"SELECT node, name, lc, fallback FROM overlay_name INDEXED BY overlay_name_by_lc WHERE lc IN ({marks})", chunk):
                    if (rec := self._overlay_rec(node, fallback)) is None:
                        continue
                    if within_intervals is not None:
                        if node in self.added:
                            if within_ov is None or node not in within_ov:
                                continue
                        elif (span := self.base_spans.get(node)) is None or not _in_intervals(span[0], within_intervals):
                            continue
                    ov_hits.setdefault(lc, []).append(Hit(rec, name, "name"))
        return ov_hits

    def _base_by_name_raw(
        self,
        db: sqlite3.Connection,
        lcs: list[str],
        within_intervals: Sequence[tuple[int, int]] | None = None,
    ) -> dict[str, list[Hit]]:
        """Query base ``name_by_lc`` without pre-deduplicating masked scientific names, so surviving synonyms with the same ``lc`` are kept."""
        if within_intervals == []:
            return {}
        sql = _HIT.replace("m.class", "m.class, m.lc", 1).replace("name m", "name m INDEXED BY name_by_lc", 1) + " WHERE m.taxonomy = ? AND m.lc IN ({marks}) ORDER BY m.id"
        found: dict[str, list[Hit]] = {}
        for row in self.base._in(db, sql, lcs):
            if within_intervals is not None and (row[-1] is None or not _in_intervals(row[-1], within_intervals)):
                continue
            nid, cls = row[0], self.base._class_name[row[6]]
            if nid in self.removed or (nid in self.renamed and cls == "name"):
                continue
            found.setdefault(row[7], []).append(Hit(self.modified.get(nid, self.base._rec(row)), row[5], cls))
        return found

    def by_name(self, db: sqlite3.Connection, texts: Sequence[str], within: str | Sequence[str] | None = None) -> dict[str, list[Hit]]:
        within_intervals, within_ov = self._within_spec(db, within)
        by_lc: dict[str, list[str]] = {}
        for text in texts:
            if lc := normalize(text):
                by_lc.setdefault(lc, []).append(text)
        if not by_lc:
            return {}
        lcs = list(by_lc)
        base_hits = self._base_by_name_raw(db, lcs, within_intervals)
        ov_hits = self._overlay_by_name(lcs, within_intervals, within_ov)
        out: dict[str, list[Hit]] = {}
        for lc, asked_texts in by_lc.items():
            best: dict[str, tuple[tuple, Hit]] = {}
            for hit in chain(base_hits.get(lc, ()), ov_hits.get(lc, ())):
                key = (name_pref(lc, hit.name_class, hit.rec.rank), lc, _node_sort_key(hit.rec.id))
                if hit.rec.id not in best or key < best[hit.rec.id][0]:
                    best[hit.rec.id] = (key, hit)
            if best:
                ordered = [hit for _, hit in sorted(best.values(), key=lambda x: x[0])]
                for text in asked_texts:
                    out[text] = ordered
        return out

    # -- Streams -------------------------------------------------------------

    def of_rank(self, rank: str) -> Iterator[Rec]:
        for rec in self.base.of_rank(rank):
            if rec.id not in self.removed:
                eff = self.modified.get(rec.id, rec)
                if eff.rank == rank:
                    yield eff
        for nid in self.rank_gained.get(rank, ()):
            yield self.modified[nid]
        for rec in self.added.values():
            if rec.rank == rank:
                yield rec

    def _emit_children(self, db: sqlite3.Connection, parent_id: str) -> Iterator[tuple[Rec, bool]]:
        for cid in self.overlay_children_by_parent.get(parent_id, ()):
            if cid in self.added:
                yield from self._emit_overlay(db, cid)
            elif cid in self.base_spans:
                yield from self._emit_base(db, self.base_spans[cid])

    def _emit_overlay(self, db: sqlite3.Connection, nid: str) -> Iterator[tuple[Rec, bool]]:
        kids = self.overlay_children_by_parent.get(nid, ())
        yield self.added[nid], not kids
        yield from self._emit_children(db, nid)

    def _emit_base(self, db: sqlite3.Connection, span: tuple[int, int]) -> Iterator[tuple[Rec, bool]]:
        sql = (
            "SELECT n.id, n.parent, n.rank, o.name, n.attrs, n.rgt = n.lft "
            "FROM node n INDEXED BY node_by_lft LEFT JOIN name o ON o.id = n.name "
            "WHERE n.taxonomy = ? AND n.lft BETWEEN ? AND ? ORDER BY n.lft"
        )
        for lo, hi in _subtract_intervals(span, self.cut_spans):
            cursor = db.execute(sql, (self.base.id, lo, hi))
            try:
                for row in cursor:
                    rec = self.modified.get(row[0], self.base._rec(row))
                    ov_kids = self.overlay_children_by_parent.get(rec.id, ())
                    yield rec, (not ov_kids) and (bool(row[5]) or rec.id in self.became_leaf)
                    if ov_kids:
                        yield from self._emit_children(db, rec.id)
            finally:
                cursor.close()

    def subtree(self, id: str) -> Iterator[tuple[Rec, bool]]:
        with self.base.conn() as db:
            root_id = self._resolve_id(db, id)
            if root_id is None:
                return
            root_span = None if root_id in self.added else (self.base_spans.get(root_id) or self.base._span(db, root_id))
            if root_id in self.added:
                yield from self._emit_overlay(db, root_id)
            elif root_span is not None:
                yield from self._emit_base(db, root_span)

    def links_under(self, id: str) -> Iterator[tuple[str, str, str]]:
        sql = (
            "SELECT g.key, g.node, g.source FROM node n INDEXED BY node_by_lft "
            "CROSS JOIN link g INDEXED BY link_by_node ON g.taxonomy = n.taxonomy AND g.node = n.id "
            "WHERE n.taxonomy = ? AND n.lft BETWEEN ? AND ?"
        )
        with self.base.conn() as db:
            root_id = self._resolve_id(db, id)
            if root_id is None:
                return
            intervals, ov_nodes = self._effective_subtree_spec(db, root_id)
            for lo, hi in intervals:
                cursor = db.execute(sql, (self.base.id, lo, hi))
                try:
                    for key, node, src_id in cursor:
                        label = self.base._source_label[src_id]
                        if (key, label) not in self.replaced_links:
                            yield key, node, label
                finally:
                    cursor.close()

        for link in self.overlay_links:
            if link.node in ov_nodes or ((span := self.base_spans.get(link.node)) is not None and _in_intervals(span[0], intervals)):
                yield link.key, link.node, link.source

    def rows(self) -> Rows:
        base_rows = self.base.rows()
        base_nodes = (self.modified.get(r.id, r) for r in base_rows.nodes if r.id not in self.removed)
        nodes = heapq.merge(base_nodes, sorted(self.added.values(), key=lambda r: r.id), key=lambda r: r.id)
        names = base_rows.names if not self.removed else (n for n in base_rows.names if n[0] not in self.removed)
        aliases = base_rows.aliases if not self.removed else ((old, None if new in self.removed else new) for old, new in base_rows.aliases)
        base_links = (g for g in base_rows.links if g.node not in self.removed and link_id(g) not in self.replaced_links)
        return Rows(nodes, names, aliases, chain(base_links, self.overlay_links), self.meta)

    # -- Query-Split Search (base FTS5/trigram + overlay FTS5/trigram) -------

    def _overlay_rec(self, nid: str, fallback: int) -> Rec | None:
        if nid in self.added:
            return self.added[nid]
        return self.modified[nid] if nid in self.renamed and not fallback else None

    def _overlay_similar_words(self, odb: sqlite3.Connection, word: str) -> list[str]:
        n = len(word)
        exact = odb.execute("SELECT w FROM overlay_fw WHERE w = ?", (word,)).fetchone()
        grams = sorted({word[i : i + 3] for i in range(n - 2)})
        halves = {word[: (n + 1) // 2 + 1], word[max(0, n // 2 - 1) :]}
        candidates = {
            w
            for (w,) in odb.execute(
                "SELECT w FROM overlay_fw WHERE id IN (SELECT rowid FROM overlay_fg WHERE overlay_fg MATCH ? ORDER BY rank LIMIT ?)",
                (_phrases(grams), FUZZY_WORDS),
            )
        }
        candidates.update(
            w
            for (w,) in odb.execute(
                "SELECT w FROM overlay_fw WHERE id IN (SELECT rowid FROM overlay_fg WHERE overlay_fg MATCH ?) ORDER BY abs(length(w) - ?) LIMIT ?",
                (_phrases(halves), n, FUZZY_WORDS),
            )
        )
        if n <= FUZZY_SHORT:
            for chunk in batched(_edits(word), CHUNK):
                marks = ",".join("?" * len(chunk))
                candidates.update(w for (w,) in odb.execute(f"SELECT w FROM overlay_fw WHERE w IN ({marks})", chunk))
        candidates.discard(word)
        scored = sorted(((difflib.SequenceMatcher(None, word, w).ratio(), w) for w in candidates), reverse=True)
        close = [w for score, w in scored if score >= FUZZY_WORD_CUTOFF]
        return ([word] if exact else []) + close[: 4 if exact else 5]

    def _in_search_scope(
        self,
        nid: str,
        eff_rec: Rec,
        cls: str,
        rank: str | None,
        classes: Sequence[str] | None,
        within_intervals: Sequence[tuple[int, int]] | None,
        within_ov: set[str] | None,
        *,
        exact: bool = False,
    ) -> bool:
        if rank is not None and eff_rec.rank != rank:
            return False
        if classes is not None:
            if cls not in classes:
                return False
        elif not exact and cls == "authority":
            return False
        if within_intervals is not None:
            if nid in self.added:
                return within_ov is not None and nid in within_ov
            span = self.base_spans.get(nid)
            return span is not None and _in_intervals(span[0], within_intervals)
        return True

    def _search_overlay_fuzzy(
        self,
        odb: sqlite3.Connection,
        query: str,
        in_scope: Callable[[str, Rec, str, bool], bool],
        record: Callable[[int, float, Rec, str, str], None],
    ) -> None:
        words = re.findall(r"[^\W_]+", query)
        groups = [(self._overlay_similar_words(odb, w) if len(w) >= 3 and i < FUZZY_QUERY_WORDS else []) or [w] for i, w in enumerate(words)]
        if not groups:
            return
        scoped_rows: list[tuple[Rec, str, str]] = []
        for joiner in (" AND ", " OR "):
            expr = joiner.join(f"({_phrases(group)})" for group in groups)
            cursor = odb.execute(
                "SELECT m.node, m.name, m.lc, m.fallback FROM (SELECT rowid FROM overlay_ft WHERE overlay_ft MATCH ?) f "
                "JOIN overlay_name m ON m.id = f.rowid ORDER BY abs(length(m.lc) - ?)",
                (expr, len(query)),
            )
            try:
                scoped_rows = []
                for nid, name, lc, fallback in cursor:
                    if (rec := self._overlay_rec(nid, fallback)) is not None and in_scope(nid, rec, "name", False):
                        scoped_rows.append((rec, name, lc))
                        if len(scoped_rows) >= FUZZY_CANDIDATES:
                            break
            finally:
                cursor.close()
            if scoped_rows or len(groups) == 1:
                break
        ordered = " ".join(sorted(words))
        for rec, name, lc in scoped_rows:
            if (score := _fuzzy_score(query, ordered, lc)) >= FUZZY_CUTOFF:
                record(6, score, rec, name, "name")

    def _search_overlay_db(
        self,
        query: str,
        match: str,
        in_scope: Callable[[str, Rec, str, bool], bool],
        record: Callable[[int, float, Rec, str, str], None],
    ) -> None:
        with self.ov_conn() as odb:

            def take_ov(tier: int, sql: str, *params: Any, exact: bool = False) -> None:
                for nid, name, _lc, fallback in odb.execute(sql, params):
                    if (rec := self._overlay_rec(nid, fallback)) is not None and in_scope(nid, rec, "name", exact):
                        record(tier, 0.0, rec, name, "name")

            take_ov(0, "SELECT node, name, lc, fallback FROM overlay_name INDEXED BY overlay_name_by_lc WHERE lc = ?", query, exact=True)
            if match != "exact":
                if not query.endswith(" "):
                    take_ov(1, "SELECT node, name, lc, fallback FROM overlay_name INDEXED BY overlay_name_by_lc WHERE lc >= ? AND lc <= ?", query + " ", query + " " + END)
                take_ov(2, "SELECT node, name, lc, fallback FROM overlay_name INDEXED BY overlay_name_by_lc WHERE lc >= ? AND lc <= ?", query, query + END)
                if expr := _word_terms(query):
                    take_ov(3, "SELECT m.node, m.name, m.lc, m.fallback FROM overlay_ft f CROSS JOIN overlay_name m ON m.id = f.rowid WHERE overlay_ft MATCH ? AND instr(m.lc, ?) > 0", expr, " " + query)
                if (initial := abbreviated(query)) and (expr := _word_terms(initial[1])):
                    take_ov(
                        4,
                        "SELECT m.node, m.name, m.lc, m.fallback FROM overlay_ft f CROSS JOIN overlay_name m ON m.id = f.rowid WHERE overlay_ft MATCH ? AND substr(m.lc, 1, 1) = ? AND instr(m.lc, ?) = instr(m.lc, ' ') AND instr(m.lc, ' ') > 0",
                        expr,
                        initial[0],
                        " " + initial[1],
                    )
            if match == "substring" and self.base.fuzzy and (words := _narrowing(query)):
                matched = [w for (w,) in odb.execute(f"SELECT w FROM overlay_fw WHERE id IN (SELECT rowid FROM overlay_fg WHERE overlay_fg MATCH ? LIMIT {SUBSTRING_WORDS})", (_phrases([max(words, key=len)]),))]
                if matched:
                    take_ov(5, "SELECT m.node, m.name, m.lc, m.fallback FROM overlay_ft f CROSS JOIN overlay_name m ON m.id = f.rowid WHERE overlay_ft MATCH ? AND instr(m.lc, ?) > 0", _phrases(matched), query)
            if match == "fuzzy":
                self._search_overlay_fuzzy(odb, query, in_scope, record)

    def _search_rank_gained(
        self,
        db: sqlite3.Connection,
        query: str,
        node_ids: Sequence[str],
        match: str,
        in_scope: Callable[[str, Rec, str, bool], bool],
        record: Callable[[int, float, Rec, str, str], None],
    ) -> None:
        if not node_ids:
            return
        ordered = " ".join(sorted(re.findall(r"[^\W_]+", query)))
        for nid, name, cls_id, lc in self.base._in(db, "SELECT node, name, class, lc FROM name WHERE taxonomy = ? AND node IN ({marks}) ORDER BY id", node_ids):
            cls = self.base._class_name[cls_id]
            if nid in self.renamed and cls == "name":
                continue
            rec = self.modified[nid]
            if not in_scope(nid, rec, cls, lc == query):
                continue
            if (tier := _classify_match(lc, query, match, cls, self.base.fuzzy)) is not None:
                record(tier, 0.0, rec, name, cls)
            elif match == "fuzzy" and cls != "authority" and (score := _fuzzy_score(query, ordered, lc)) >= FUZZY_CUTOFF:
                record(6, score, rec, name, cls)

    def _search_overlay(
        self,
        db: sqlite3.Connection,
        query: str,
        rank: str | None,
        match: str,
        classes: Sequence[str] | None,
        within_intervals: Sequence[tuple[int, int]] | None,
        within_ov: set[str] | None,
    ) -> list[tuple[int, float, Hit]]:
        found: list[tuple[int, float, Hit]] = []

        def in_scope(nid: str, rec: Rec, cls: str, exact: bool) -> bool:
            return self._in_search_scope(nid, rec, cls, rank, classes, within_intervals, within_ov, exact=exact)

        def record(tier: int, score: float, rec: Rec, name: str, cls: str) -> None:
            found.append((tier, score, Hit(rec, name, cls)))

        if (classes is None or "name" in classes) and (self.added or self.renamed):
            self._search_overlay_db(query, match, in_scope, record)
        rank_nodes = self.rank_gained.get(rank, ()) if rank is not None else self.rank_standard_changed
        if rank_nodes:
            self._search_rank_gained(db, query, rank_nodes, match, in_scope, record)
        return found

    def _within_spec(self, db: sqlite3.Connection, within: str | Sequence[str] | None) -> tuple[list[tuple[int, int]] | None, set[str] | None]:
        ids = [within] if isinstance(within, str) else list(within or ())
        if not ids:
            return None, None
        keys = list(dict.fromkeys(ids))
        found = self.nodes(db, keys)
        if bad := [k for k in keys if k not in found]:
            raise ValueError(f"no node {bad[0]!r} to search within")
        pieces: list[tuple[int, int]] = []
        ov_nodes: set[str] = set()
        for root_id in dict.fromkeys(rec.id for rec in found.values()):
            iv, ov = self._effective_subtree_spec(db, root_id)
            pieces.extend(iv)
            ov_nodes |= ov
        return _coalesce(pieces), ov_nodes

    def _check_search_args(self, db: sqlite3.Connection, rank: str | None, classes: Sequence[str] | None, within: str | Sequence[str] | None) -> tuple[list[tuple[int, int]] | None, set[str] | None]:
        for what, given, known in (("rank", [rank] if rank is not None else [], self.ranks), ("name class", classes or [], self.name_classes)):
            if bad := [g for g in given if g not in known]:
                raise ValueError(f"no {what} {', '.join(map(repr, bad))} (there are: {', '.join(known)})")
        return self._within_spec(db, within)

    def search(self, db: sqlite3.Connection, text: str, rank: str | None, match: str, limit: int, classes: Sequence[str] | None, within: str | Sequence[str] | None = None) -> list[Hit]:
        within_intervals, within_ov = self._check_search_args(db, rank, classes, within)
        query = query_text(text)
        if not query:
            return []
        if match == "fuzzy" and not self.base.fuzzy:
            raise ValueError("this taxonomy has no fuzzy-search index; save it with fuzzy=True")

        def skip_base(nid: str, cls: str) -> bool:
            if nid in self.removed or (nid in self.renamed and cls == "name"):
                return True
            if rank is None:
                return nid in self.rank_demoted
            return nid in self.rank_changed and self.rank_changed[nid][1] != rank

        base_raw: list[tuple[int, float, Hit]] = []
        if (rank is None or rank in self.base.ranks) and (classes is None or any(c in self.base.name_classes for c in classes)) and within_intervals != []:
            base_classes = [c for c in classes if c in self.base.name_classes] if classes else None
            base_raw = self.base._search_tiered(db, text, rank, match, limit, base_classes, within_intervals, skip=skip_base)
            if self.modified:
                base_raw = [(tier, score, Hit(self.modified.get(hit.rec.id, hit.rec), hit.name, hit.name_class)) for tier, score, hit in base_raw]

        ov_raw = self._search_overlay(db, query, rank, match, classes, within_intervals, within_ov)
        return _merge_search_hits(chain(base_raw, ov_raw), limit)


def _merge_search_hits(items: Iterable[tuple[int, float, Hit]], limit: int) -> list[Hit]:
    non_fuzzy: dict[str, tuple[tuple, Hit]] = {}
    fuzzy_map: dict[str, tuple[tuple, Hit]] = {}
    for tier, score, hit in items:
        lc = normalize(hit.name)
        pref = name_pref(lc, hit.name_class, hit.rec.rank)
        nkey = _node_sort_key(hit.rec.id)
        if tier < 6:
            key = (tier, pref, lc, nkey)
            if hit.rec.id not in non_fuzzy or key < non_fuzzy[hit.rec.id][0]:
                non_fuzzy[hit.rec.id] = (key, hit)
        else:
            key = (-score, pref, lc, nkey)
            if hit.rec.id not in fuzzy_map or key < fuzzy_map[hit.rec.id][0]:
                fuzzy_map[hit.rec.id] = (key, hit)
    ordered = [hit for _, hit in sorted(non_fuzzy.values(), key=lambda x: x[0])][:limit]
    if len(ordered) < limit and fuzzy_map:
        seen = {hit.rec.id for hit in ordered}
        for _, hit in sorted(fuzzy_map.values(), key=lambda x: x[0]):
            if hit.rec.id not in seen:
                ordered.append(hit)
                seen.add(hit.rec.id)
                if len(ordered) >= limit:
                    break
    return ordered


def _classify_match(lc: str, query: str, match: str, cls: str, fuzzy: bool) -> int | None:
    if lc == query:
        return 0
    if match == "exact":
        return None
    if not query.endswith(" ") and lc.startswith(query + " "):
        return 1
    if lc.startswith(query):
        return 2
    if cls != "authority":
        if " " + query in lc:
            return 3
        if (initial := abbreviated(query)) and lc.startswith(initial[0]) and lc.find(" " + initial[1]) == lc.find(" ") >= 0:
            return 4
        if match == "substring" and fuzzy and _narrowing(query) and query in lc:
            return 5
    return None


def validate_overlay(base: SqliteStore, overlay: Overlay) -> None:
    """Validate ``overlay`` against an indexed ``base`` store using batched lookups (no full scan or rebuild)."""
    for attempt in (0, 1):
        view = None
        try:
            view = base._view()
            _BoundView(view, Path("<memory>"), overlay=overlay)
            return
        except FileChanged:
            base._drop(view)
            if attempt:
                raise


class OverlayStore:
    """A live overlay SQLite file mounted over a read-only :class:`SqliteStore`.

    Both files are followed across atomic replacements without a restart.  The base file is never written to.
    """

    def __init__(
        self,
        base: SqliteStore,
        overlay_path: str | os.PathLike[str],
        *,
        provenance_files: tuple[Path, ...] | None = None,
    ) -> None:
        self.base = base
        self.overlay_path = Path(overlay_path)
        self._provenance_files = provenance_files
        self.kind, self.version = base.kind, base.version
        self._lock = threading.Lock()
        self._b: _BoundView | None = None
        self._bound()

    def _bound(self) -> _BoundView:
        base_view = self.base._view()
        ov_id = _identity(self.overlay_path)
        bound = self._b
        if bound is not None and bound.base is base_view and bound.ov_identity == ov_id:
            return bound
        with self._lock:
            if self._b is not bound:
                cur = self._b
                if cur is not None and cur.base is base_view and cur.ov_identity == ov_id:
                    return cur
            new = _BoundView(base_view, self.overlay_path, provenance_files=self._provenance_files)
            old = self._b
            self._b = new
        if old is not None:
            old.retire()
        return new

    def _drop(self, bound: _BoundView | None) -> None:
        with self._lock:
            if bound is not None and self._b is bound:
                self._b = None
        if bound is not None:
            bound.retire()

    def _drop_if_changed(self, bound: _BoundView | None) -> None:
        self._drop(bound)
        if bound is not None:
            try:
                if _identity(self.base.path) != bound.base.identity:
                    self.base._drop(bound.base)
            except OSError:
                self.base._drop(bound.base)

    def _call(self, method: str, *args: Any) -> Any:
        for attempt in (0, 1):
            bound = None
            try:
                bound = self._bound()
                with bound.base.conn() as db:
                    return getattr(bound, method)(db, *args)
            except FileChanged:
                self._drop_if_changed(bound)
                if attempt:
                    raise

    def _stream(self, make: Callable[[_BoundView], Iterable[Any]]) -> Iterator[Any]:
        for attempt in (0, 1):
            bound, yielded = None, False
            try:
                bound = self._bound()
                for item in make(bound):
                    yielded = True
                    yield item
                return
            except FileChanged:
                self._drop_if_changed(bound)
                if yielded or attempt:
                    raise

    @property
    def fuzzy(self) -> bool:
        return self._bound().base.fuzzy

    @property
    def provenance(self) -> Mapping[str, object]:
        return self._bound().provenance

    @property
    def link_sources(self) -> dict[str, LinkSource]:
        return self._bound().link_sources

    @property
    def ranks(self) -> dict[str, int]:
        return self._bound().ranks

    @property
    def name_classes(self) -> dict[str, int]:
        return self._bound().name_classes

    @property
    def meta(self) -> Mapping[str, object]:
        return self._bound().meta

    def close(self) -> None:
        self._drop(self._b)
        self.base.close()

    def nodes(self, ids: Sequence[str]) -> dict[str, Rec]:
        return self._call("nodes", ids)

    def aliases(self, ids: Sequence[str]) -> dict[str, str | None]:
        return self._call("aliases", ids)

    def ancestors(self, ids: Sequence[str], attrs: bool = True) -> dict[str, list[Rec]]:
        return self._call("ancestors", ids, attrs)

    def roots(self) -> list[Rec]:
        return self._call("roots")

    def children(self, ids: Sequence[str]) -> dict[str, list[Rec]]:
        return self._call("children", ids)

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        return self._call("names", ids)

    def links(self, kind: str, bases: Sequence[str], attrs: bool = True) -> dict[str, list[Link]]:
        return self._call("links", kind, bases, attrs)

    def by_name(self, texts: Sequence[str], within: str | Sequence[str] | None = None) -> dict[str, list[Hit]]:
        return self._call("by_name", texts, within)

    def search(self, text: str, rank: str | None, match: str, limit: int, classes: Sequence[str] | None, within: str | Sequence[str] | None = None) -> list[Hit]:
        if match not in MATCHES:
            raise ValueError(f"match is one of {', '.join(MATCHES)}")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_SEARCH:
            raise ValueError(f"limit is a number from 1 to {MAX_SEARCH}")
        if len(text) > MAX_QUERY:
            raise ValueError(f"search text is at most {MAX_QUERY} characters")
        return self._call("search", text, rank, match, limit, list(classes) if classes else None, within)

    def of_rank(self, rank: str) -> Iterator[Rec]:
        return self._stream(lambda b: b.of_rank(rank))

    def subtree(self, id: str) -> Iterator[tuple[Rec, bool]]:
        return self._stream(lambda b: b.subtree(id))

    def links_under(self, id: str) -> Iterator[tuple[str, str, str]]:
        return self._stream(lambda b: b.links_under(id))

    def rows(self) -> Rows:
        """One consistent snapshot across all four streams and ``meta``."""
        bound = self._bound()
        return bound.rows()
