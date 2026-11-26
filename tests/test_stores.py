"""The three stores answer alike on raw loader output, not only on what a store has normalised.

One adversarial :class:`~omnitax.store.Rows` goes into ``MemoryStore`` and, through
``write_taxonomy``, into ``SqliteStore`` and a ``RemoteStore`` over it; every primitive is compared.
"""

from __future__ import annotations

import pytest
from conftest import client_for_app

from omnitax.dbwrite import write_taxonomy
from omnitax.memory import MemoryStore
from omnitax.remote import RemoteStore
from omnitax.server import create_app
from omnitax.sqlite import SqliteStore
from omnitax.store import EMPTY, MAX_ALIAS_HOPS, GenomeRow, Rec, Rows


def adversarial_rows() -> Rows:
    nodes = [
        Rec("1", "1", "no rank", "root"),  # parent == id: a root
        Rec("2", "1", "domain", "Two", {"x": 1}),
        Rec("3", "2", "genus", "Three"),
        Rec("4", "3", "species", "Four"),
        Rec("5", "3", "species", "Five"),
        Rec("6", None, "domain", ""),  # no name, another root
        Rec("7", "nowhere", "species", "Seven"),  # a parent that does not exist
        *(Rec(f"c{i}", "3", "strain", f"Chain {i}") for i in range(2)),
    ]
    long_chain = [(f"l{i}", f"l{i + 1}") for i in range(MAX_ALIAS_HOPS + 1)] + [(f"l{MAX_ALIAS_HOPS + 1}", "4")]  # one hop too many
    aliases = [
        ("A", "B"), ("B", "3"),  # a chain
        ("C", None), ("D", "C"),  # a deleted id, and an id merged into it
        ("E", "F"), ("F", "E"),  # a cycle
        ("4", "5"),  # an old id that is a live node: ignored
        ("G", "4"), ("G", "5"),  # a repeated alias: the last wins
        ("H", "nowhere"),
        *long_chain,
        *((f"s{i}", f"s{i + 1}") for i in range(MAX_ALIAS_HOPS - 1)), (f"s{MAX_ALIAS_HOPS - 1}", "5"),  # exactly as many hops as allowed
    ]
    names = [("3", "Tres", "synonym"), ("3", "Drei", "common name"), ("5", "Cinco", "synonym"), ("nope", "Ghost", "synonym"), ("A", "Alias name", "synonym"), ("4", "Four", "synonym")]
    genomes = [
        ("RS_GCF_1.1", "A"),  # through a chain
        ("GCF_1.2", "4", "Organism 1"),
        ("GCF_2.1", "D"),  # deleted
        ("GCF_3.1", "nope"),  # unknown
        ("GCA_4.1", "E"),  # a cycle
        ("GCF_5.1", "l0"),  # a chain one hop too long
        ("GCF_6.1", "s0"),  # a chain of exactly the longest length
        ("GCF_7.1", "G", ""),  # the last alias
        ("gcf_8.1", "5", "Organism 8"),
        ("GCF_9", "c0"),
    ]
    return Rows(nodes, names, aliases, genomes, {"table": {"k": [1, 2]}})


@pytest.fixture(scope="module")
def stores(tmp_path_factory):
    path = tmp_path_factory.mktemp("stores") / "t.sqlite"
    write_taxonomy(path, adversarial_rows(), "custom", "t")
    sqlite, remote = SqliteStore(path), RemoteStore(client_for_app(create_app(path)))
    yield {"memory": MemoryStore(adversarial_rows()), "sqlite": sqlite, "remote": remote}
    sqlite.close()
    remote.close()


IDS = ["1", "2", "3", "4", "5", "6", "7", "A", "B", "C", "D", "E", "G", "H", "l0", "l1", f"l{MAX_ALIAS_HOPS}", f"l{MAX_ALIAS_HOPS + 1}", "s0", "s1", "nowhere", "nope", "c0"]
BASES = ["GCF_1", "GCF_2", "GCF_3", "GCA_4", "GCF_5", "GCF_6", "GCF_7", "GCF_8", "GCF_9", "GCF_nope"]


def compare(stores, call):
    results = {name: call(store) for name, store in stores.items()}
    assert results["sqlite"] == results["memory"], "sqlite differs from memory"
    assert results["remote"] == results["memory"], "remote differs from memory"
    return results["memory"]


def test_nodes(stores) -> None:
    found = compare(stores, lambda s: s.nodes(IDS))
    assert found["A"].id == "3" and found["B"].id == "3" and found["G"].id == "5"  # a chain, the last alias
    assert found["1"].parent is None and found["7"].parent == "nowhere"
    assert found[f"l{MAX_ALIAS_HOPS}"].id == "4" and "l1" not in found  # the tail of the long chain is short enough, its head is not
    assert "l0" not in found and "C" not in found and "D" not in found and "E" not in found and "H" not in found  # too long, deleted, a cycle, unknown
    assert found["s0"].id == "5"  # as many hops as allowed


def test_ancestors_children_names(stores) -> None:
    lineages = compare(stores, lambda s: s.ancestors(IDS))
    assert [r.id for r in lineages["A"]] == ["1", "2", "3"] and [r.id for r in lineages["7"]] == ["7"]
    children = compare(stores, lambda s: s.children(["1", "3", "B", "4", "nope"]))
    assert sorted(r.id for r in children["B"]) == ["4", "5", "c0", "c1"] and "4" not in children
    names = compare(stores, lambda s: s.names(["3", "A", "6", "4", "nope"]))
    assert names["3"] == [("Three", "name"), ("Tres", "synonym"), ("Drei", "common name")] == names["A"]  # a name of an alias goes with the alias
    assert names["6"] == [] and names["4"] == [("Four", "name"), ("Four", "synonym")] and "nope" not in names


def test_names_of_unknown_nodes_are_dropped_and_aliases_of_live_nodes_ignored(stores) -> None:
    for store in stores.values():
        assert "Ghost" not in [n for ns in store.names(["nope", "A", "3"]).values() for n, _ in ns]
        assert store.nodes(["4"])["4"].id == "4"  # the old id of "4" is a live node


def test_search(stores) -> None:
    for match in ("exact", "prefix", "substring"):
        for text in ("three", "t", "ur", "tres", "x", ""):
            compare(stores, lambda s, match=match, text=text: s.search(text, None, match, 10))
    assert [r.id for r in stores["memory"].search("four", "species", "exact", 10)] == ["4"]  # a name and a synonym of one node: once


def test_of_rank_and_meta(stores) -> None:
    assert sorted(r.id for r in compare(stores, lambda s: sorted(s.of_rank("species")))) == ["4", "5", "7"]
    assert compare(stores, lambda s: dict(s.meta)) == {"table": {"k": [1, 2]}}


def test_genomes(stores) -> None:
    found = compare(stores, lambda s: s.genomes(BASES))
    assert {b: [(g.accession, g.node, g.organism) for g in gs] for b, gs in found.items()} == {
        "GCF_1": [("GCF_1.1", "3", None), ("GCF_1.2", "4", "Organism 1")],  # RS_ goes, a chain is followed
        "GCF_6": [("GCF_6.1", "5", None)],
        "GCF_7": [("GCF_7.1", "5", None)],
        "GCF_8": [("GCF_8.1", "5", "Organism 8")],
        "GCF_9": [("GCF_9", "c0", None)],
    }  # deleted, unknown, cycle and too long: gone
    under = compare(stores, lambda s: s.genomes_under("2"))
    assert under == {"GCF_1.1": "3", "GCF_1.2": "4", "GCF_6.1": "5", "GCF_7.1": "5", "GCF_8.1": "5", "GCF_9": "c0"}
    assert compare(stores, lambda s: s.genomes_under("nope")) == {} and compare(stores, lambda s: s.genomes_under("A")) == under


def test_rows_come_back_the_same(stores) -> None:
    def everything(s):
        rows = s.rows()
        return (sorted(rows.nodes), sorted(rows.names), sorted(rows.aliases, key=str), sorted(rows.genomes), dict(rows.meta))

    _, names, aliases, genomes, meta = compare(stores, everything)
    assert "4" not in dict(aliases) and ("nope", "Ghost", "synonym") not in names  # normalised
    assert all(isinstance(g, GenomeRow) for g in genomes) and meta == {"table": {"k": [1, 2]}}


def test_a_genome_listed_twice_is_an_error_in_every_store(tmp_path) -> None:
    rows = Rows([Rec("1", None, "no rank", "r")], genomes=[("RS_GCF_1.1", "1"), ("GCF_1.1", "1")])
    with pytest.raises(ValueError, match="twice"):
        MemoryStore(rows)
    with pytest.raises(ValueError, match="twice"):
        write_taxonomy(tmp_path / "t.sqlite", rows, "custom", "t")
    assert not (tmp_path / "t.sqlite").exists()  # nothing is left behind
    assert EMPTY == {}
