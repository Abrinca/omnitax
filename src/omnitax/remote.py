"""``RemoteStore``: a taxonomy served by ``omnitax serve``, over :class:`omnitax.client.Client`.

One request per batch (batches over the server's limit are split), never one per node.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from types import MappingProxyType
from typing import Any
from urllib.parse import quote

from .client import Client
from .store import NO_ATTRS, GenomeRow, Rec, Rows, pick


def _rec(wire: Sequence[Any]) -> Rec:
    return Rec(wire[0], wire[1], wire[2], wire[3], MappingProxyType(wire[4]) if wire[4] else NO_ATTRS)


class RemoteStore:
    def __init__(self, client: Client, taxonomy: str | None = None) -> None:
        self.client = client
        answer = client.get("taxonomies")
        self.max_batch: int = answer["max_batch"]
        entry = pick(answer["taxonomies"], taxonomy, "on the server")
        self.kind, self.version, self.sources, self.label = entry["kind"], entry["version"], entry["sources"], entry["label"]
        self._path = quote(self.label, safe="")  # a colon would read as a URL scheme

    def close(self) -> None:
        self.client.close()

    def _post(self, call: str, key: str, items: Sequence[str], **extra: Any) -> list[dict[str, Any]]:
        """The answers to ``items``, a batch at a time."""
        return [
            self.client.post(f"{self._path}/{call}", {key: list(items[i : i + self.max_batch]), **extra})
            for i in range(0, len(items), self.max_batch)
        ]

    def nodes(self, ids: Sequence[str]) -> dict[str, Rec]:
        return {i: _rec(w) for a in self._post("nodes", "ids", ids) for i, w in a["nodes"].items()}

    def ancestors(self, ids: Sequence[str], attrs: bool = True) -> dict[str, list[Rec]]:
        out = {}
        for answer in self._post("ancestors", "ids", ids, attrs=attrs):
            recs = {i: _rec(w) for i, w in answer["nodes"].items()}
            out.update({i: [recs[j] for j in chain] for i, chain in answer["lineages"].items()})
        return out

    def children(self, ids: Sequence[str]) -> dict[str, list[Rec]]:
        return {i: [_rec(w) for w in ws] for a in self._post("children", "ids", ids) for i, ws in a["children"].items()}

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        return {i: [tuple(n) for n in ns] for a in self._post("names", "ids", ids) for i, ns in a["names"].items()}  # type: ignore[misc]

    def search(self, text: str, rank: str | None, match: str, limit: int) -> list[Rec]:
        answer = self.client.post(f"{self._path}/search", {"text": text, "rank": rank, "match": match, "limit": limit})
        return [_rec(w) for w in answer["hits"]]

    def of_rank(self, rank: str) -> Iterator[Rec]:
        return (_rec(w) for w in self.client.lines(f"{self._path}/rank/{quote(rank, safe='')}"))

    def meta(self) -> dict:
        return self.client.get(f"{self._path}/meta")

    def organisms(self, keys: Sequence[str]) -> dict[str, str]:
        return {k: o for a in self._post("organisms", "keys", keys) for k, o in a["organisms"].items()}

    def genomes(self, keys: Sequence[str]) -> dict[str, str]:
        return {k: n for a in self._post("genomes", "keys", keys) for k, n in a["genomes"].items()}

    def genomes_under(self, id: str) -> dict[str, str]:
        answer = self.client.post(f"{self._path}/genomes_under", {"id": id})
        if answer["truncated"]:
            raise ValueError(f"too many genomes under {id} for the server to list them; translate on a local copy")
        return answer["genomes"]

    def rows(self) -> Rows:
        def part(name: str) -> Iterator[Any]:
            return self.client.lines(f"{self._path}/rows/{name}")

        return Rows((_rec(w) for w in part("nodes")), (tuple(n) for n in part("names")), (tuple(a) for a in part("aliases")), (GenomeRow(*g) for g in part("genomes")), self.meta())  # type: ignore[arg-type]
