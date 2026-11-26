"""``RemoteStore``: a taxonomy served by ``omnitax serve``, over :class:`omnitax.client.Client`.

One request per batch (batches over the server's limit are split), never one per node.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from functools import cached_property
from typing import Any
from urllib.parse import quote

from .client import Client
from .sqlite import pick
from .store import API_VERSION, GenomeRow, GenomeSource, Hit, Rec, Rows, from_wire


class RemoteStore:
    def __init__(self, client: Client, taxonomy: str | None = None) -> None:
        self.client = client
        answer = client.get("taxonomies")
        if answer.get("api_version") != API_VERSION:
            raise ValueError(f"the server speaks API version {answer.get('api_version')}, this client {API_VERSION}: upgrade the older one")
        self.max_batch: int = answer["max_batch"]
        entry = pick(answer["taxonomies"], taxonomy, "on the server")
        self.kind, self.version, self.provenance, self.label = entry["kind"], entry["version"], entry["provenance"], entry["label"]
        self.genome_sources = {label: GenomeSource(g["links"], g["provenance"]) for label, g in entry["genome_sources"].items()}
        self.ranks: dict[str, int] = entry["ranks"]
        self.name_classes: dict[str, int] = entry["name_classes"]
        self._path = quote(self.label, safe="")  # a colon would read as a URL scheme

    def close(self) -> None:
        self.client.close()

    @cached_property
    def meta(self) -> dict:
        return self.client.get(f"{self._path}/meta")

    def _post(self, call: str, key: str, items: Sequence[str], **extra: Any) -> list[dict[str, Any]]:
        """The answers to ``items``, a batch at a time."""
        return [
            self.client.post(f"{self._path}/{call}", {key: list(items[i : i + self.max_batch]), **extra})
            for i in range(0, len(items), self.max_batch)
        ]

    def nodes(self, ids: Sequence[str]) -> dict[str, Rec]:
        return {i: from_wire(w) for a in self._post("nodes", "ids", ids) for i, w in a["nodes"].items()}

    def ancestors(self, ids: Sequence[str], attrs: bool = True) -> dict[str, list[Rec]]:
        out = {}
        for answer in self._post("ancestors", "ids", ids, attrs=attrs):
            recs = {i: from_wire(w) for i, w in answer["nodes"].items()}
            out.update({i: [recs[j] for j in chain] for i, chain in answer["lineages"].items()})
        return out

    def children(self, ids: Sequence[str]) -> dict[str, list[Rec]]:
        return {i: [from_wire(w) for w in ws] for a in self._post("children", "ids", ids) for i, ws in a["children"].items()}

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        return {i: [tuple(n) for n in ns] for a in self._post("names", "ids", ids) for i, ns in a["names"].items()}  # type: ignore[misc]

    def search(self, text: str, rank: str | None, match: str, limit: int, classes: Sequence[str] | None, within: str | None) -> list[Hit]:
        body = {"text": text, "rank": rank, "match": match, "limit": limit, "classes": classes and list(classes), "within": within}
        answer = self.client.post(f"{self._path}/search", body)
        return [Hit(from_wire(w), w[5], w[6]) for w in answer["hits"]]

    def by_name(self, texts: Sequence[str]) -> dict[str, list[Hit]]:
        return {t: [Hit(from_wire(w), w[5], w[6]) for w in ws] for a in self._post("by_name", "texts", texts) for t, ws in a["hits"].items()}

    def of_rank(self, rank: str) -> Iterator[Rec]:
        return (from_wire(w) for w in self.client.lines(f"{self._path}/rank/{quote(rank, safe='')}"))

    def genomes(self, bases: Sequence[str]) -> dict[str, list[GenomeRow]]:
        return {b: [GenomeRow(*g) for g in gs] for a in self._post("genomes", "bases", bases) for b, gs in a["genomes"].items()}

    def subtree(self, id: str) -> Iterator[tuple[Rec, bool]]:
        return ((from_wire(w), w[5]) for w in self.client.lines(f"{self._path}/subtree?id={quote(id, safe='')}"))

    def genomes_under(self, id: str, limit: int | None = None) -> list[tuple[str, str, str]]:
        answer = self.client.post(f"{self._path}/genomes_under", {"id": id})
        if answer["truncated"]:
            raise ValueError(f"too many genomes under {id} for the server to list them; translate on a local copy")
        return [tuple(g) for g in answer["genomes"]]  # type: ignore[misc]

    def rows(self) -> Rows:
        def part(name: str) -> Iterator[Any]:
            return self.client.lines(f"{self._path}/rows/{name}")

        return Rows((from_wire(w) for w in part("nodes")), (tuple(n) for n in part("names")), (tuple(a) for a in part("aliases")), (GenomeRow(*g) for g in part("genomes")), self.meta)  # type: ignore[arg-type]
