"""The stores answer alike on raw loader output, not only on what a store has normalised.

One adversarial :class:`~omnitax.store.Rows` goes, through ``write_taxonomy``, into a ``SqliteStore`` and a ``RemoteStore`` over it; every primitive is
compared between the two.  The name searches are also compared with ``reference_search``, a plain Python ranking, in both of their SQL strategies.
"""

from __future__ import annotations

import pytest
from conftest import client_for_app
from reference_search import ReferenceSearch

from omnitax.dbwrite import write_taxonomy
from omnitax.remote import RemoteStore
from omnitax.server import create_app
from omnitax.sqlite import SqliteStore
from omnitax.store import MAX_ALIAS_HOPS, Link, Rec, Rows


def adversarial_rows() -> Rows:
    nodes = [
        Rec("1", "1", "no rank", "root"),  # parent == id: a root
        Rec("2", "1", "domain", "Two", {"x": 1}),
        Rec("3", "2", "genus", "Three"),
        Rec("4", "3", "species", "Four"),
        Rec("5", "3", "species", "Five"),
        Rec("6", None, "domain", ""),  # no name, another root
        Rec("7", "nowhere", "species", "Seven"),  # a parent that does not exist
        Rec("m1", "3", "species", "Müller's Escherichia-coli"),  # names to normalise, and a homonym
        Rec("m2", "3", "strain", "Escherichia coli K-12"),
        Rec("m3", "3", "no rank", "Escherichia coli"),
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
    names = [("3", "Tres", "synonym"), ("3", "Drei", "common name"), ("5", "Cinco", "synonym"), ("nope", "Ghost", "synonym"), ("A", "Alias name", "synonym"), ("4", "Four", "synonym"), ("5", "Strain 91234", "synonym"), ("m1", "Mueller <fly>", "unique name"), ("m2", "E. coli str. K-12", "equivalent name"), ("m3", "Escherichia coli (Migula) Castellani", "authority"), ("m3", "Cinco de mayo", "common name")]
    genomes = [
        ("RS_GCF_1.1", "A"),  # through a chain
        ("GCF_1.2", "4", "Organism 1"),
        ("GCF_2.1", "D"),  # deleted
        ("GCF_3.1", "nope"),  # unknown
        ("GCA_4.1", "E"),  # a cycle
        ("GCF_5.1", "l0"),  # a chain one hop too long
        ("GCF_6.1", "s0", None, "taxonomy", "genome", {"assembly_level": "Complete Genome", "genome_size": 5000}),  # a chain of exactly the longest length; with attributes
        ("GCF_7.1", "G", ""),  # the last alias
        ("gcf_8.1", "5", "Organism 8"),
        ("GCF_9", "c0", None, "taxonomy", "genome", {"assembly_level": "Complete Genome", "genome_size": 6000}),  # the same attribute set as GCF_6.1 but for a number
        ("GCF_1.1", "3", None, "second"),  # a second source: it agrees (through the alias chain), and another one disagrees
        ("GCF_9", "c1", None, "second"),
        ("GCF_10.1", "nope", None, "third"),  # a source whose only link is dropped
        ("a16379.1.1485", "3", "Haemophilus", "silva", "seq", None),  # a sequence with a region (the key is upper case), and another region of it
        ("A16379.1486.2000", "5", None, "silva", "seq", None),
        ("AB000278", "A", None, "silva", "seq", None),  # an accession without a region, on a merged node
        ("X1", "D", None, "silva", "seq", None),  # on a deleted node
        ("562", "3", None, "xrefs", "ncbi", None),  # keys that are the ids of another taxonomy
        ("12", "A", "merged there", "xrefs", "ncbi", None),
    ]
    return Rows(nodes, names, aliases, genomes, {"table": {"k": [1, 2]}})


@pytest.fixture(scope="module")
def stores(tmp_path_factory):
    path = tmp_path_factory.mktemp("stores") / "t.sqlite"
    write_taxonomy(path, adversarial_rows(), "custom", "t")
    sqlite, remote = SqliteStore(path), RemoteStore(client_for_app(create_app(path)))
    yield {"sqlite": sqlite, "remote": remote}
    sqlite.close()
    remote.close()


IDS = ["1", "2", "3", "4", "5", "6", "7", "A", "B", "C", "D", "E", "G", "H", "l0", "l1", f"l{MAX_ALIAS_HOPS}", f"l{MAX_ALIAS_HOPS + 1}", "s0", "s1", "nowhere", "nope", "c0"]
BASES = ["GCF_1", "GCF_2", "GCF_3", "GCA_4", "GCF_5", "GCF_6", "GCF_7", "GCF_8", "GCF_9", "GCF_nope"]


@pytest.fixture(scope="module")
def reference() -> ReferenceSearch:
    return ReferenceSearch(adversarial_rows())


def compare(stores, call):
    """``call`` on the file and on the server: the same answer, which is returned."""
    results = {name: call(store) for name, store in stores.items()}
    assert results["remote"] == results["sqlite"], "remote differs from sqlite"
    return results["sqlite"]


def test_nodes(stores) -> None:
    found = compare(stores, lambda s: s.nodes(IDS))
    assert found["A"].id == "3" and found["B"].id == "3" and found["G"].id == "5"  # a chain, the last alias
    assert found["1"].parent is None and found["7"].parent is None  # a parent that is no node: a root
    assert found[f"l{MAX_ALIAS_HOPS}"].id == "4" and "l1" not in found  # the tail of the long chain is short enough, its head is not
    assert "l0" not in found and "C" not in found and "D" not in found and "E" not in found and "H" not in found  # too long, deleted, a cycle, unknown
    assert found["s0"].id == "5"  # as many hops as allowed
    assert found["4"].id == "4"  # the old id of a live node is ignored


def test_roots_are_the_same_in_every_store(stores) -> None:
    assert compare(stores, lambda s: [r.id for r in s.roots()]) == ["1", "6", "7"]  # "7" has a parent that is no node: a root, as at the build


def test_ancestors_children_names(stores, reference) -> None:
    lineages = compare(stores, lambda s: s.ancestors(IDS))
    assert [r.id for r in lineages["A"]] == ["1", "2", "3"] and [r.id for r in lineages["7"]] == ["7"]
    children = compare(stores, lambda s: {k: sorted(v) for k, v in s.children(["1", "3", "B", "4", "nope"]).items()})  # in no particular order
    assert [r.id for r in children["B"]][:2] == ["4", "5"] and "4" not in children
    names = compare(stores, lambda s: s.names(["3", "A", "6", "4", "nope"]))
    assert names == reference.names(["3", "A", "6", "4", "nope"])
    assert names["3"] == [("Three", "name"), ("Drei", "common name"), ("Tres", "synonym")] == names["A"]  # a name of an alias goes with the alias
    assert names["6"] == [] and names["4"] == [("Four", "name"), ("Four", "synonym")] and "nope" not in names


QUERIES = ["three", "t", "ur", "tres", "x", "", " ", "t ", "e. coli", "e coli k", "escherichia coli", "escherichia ", "escherichia-coli", "mueller", "müller", "muller s", "mayo", "de mayo", "cinco de", "four", "f", "o s", "coli k 12", "k-12", "m", "\U0010ffff", "migula", "castellani", "escherichia coli m", "e. coli m", "1234", "91234", "strain 1234", "12345 four"]  # (an authority's word inside; digits only)


@pytest.mark.parametrize(
    "cap",
    [
        (3000, 20_000, 1500, 60_000),
        (3000, 20_000, 0, 60_000),  # TINY = 0: 3-letter words use FTS even in tiny scopes while <3-letter/authority queries use _small
        (1, 0, 0, 60_000),  # CAP_STARTS = 1: exercises Tier-1 _lc_range followed by _fts_prefix_pass((2, 3)) and _bloom_in on 1 and >=2 spans
        (0, 0, 0, 0),  # every prefix >= CAP_STARTS, _small off, BLOOM_NODES off
        (3000, 0, 0, 60_000),
    ],
)
@pytest.mark.parametrize("match", ["exact", "prefix", "substring"])  # fuzzy has no reference
def test_search_agrees_with_the_reference(stores, reference, match, cap, monkeypatch) -> None:
    monkeypatch.setattr("omnitax.sqlite.CAP_STARTS", cap[0])
    monkeypatch.setattr("omnitax.sqlite.SMALL", cap[1])
    monkeypatch.setattr("omnitax.sqlite.TINY", cap[2])
    monkeypatch.setattr("omnitax.sqlite.BLOOM_NODES", cap[3])
    for text in QUERIES:
        for rank, classes in ((None, None), ("species", None), (None, ["name"]), ("strain", ["equivalent name", "authority"]), (None, ["synonym", "unique name"]), (None, ["authority"]), ("species", ["authority", "synonym"])):
            for limit in (1, 10):
                assert stores["sqlite"].search(text, rank, match, limit, classes, None) == reference.search(text, rank, match, limit, classes, None), (text, rank, classes, limit)
        for within in ("3", "2", "c0", ["4", "7"], ["A", "7"], ["2", "4"], []):  # inside one or several subtrees, also with rank, classes and limit
            for rank, classes, limit in ((None, None, 10), ("species", None, 1), (None, ["authority"], 1), (None, ["authority", "synonym"], 10), (None, ["name"], 1)):
                assert stores["sqlite"].search(text, rank, match, limit, classes, within) == reference.search(text, rank, match, limit, classes, within), (text, rank, classes, limit, within)


def test_the_server_searches_as_the_file_does(stores, reference) -> None:
    for text in QUERIES:
        for match in ("exact", "prefix", "substring"):
            compare(stores, lambda s, text=text, match=match: s.search(text, None, match, 10, None, None))
        compare(stores, lambda s, text=text: s.search(text, "species", "prefix", 10, ["name", "synonym"], "2"))
        compare(stores, lambda s, text=text: s.search(text, None, "prefix", 10, None, ["4", "7", "m2"]))
    assert compare(stores, lambda s: s.by_name(["Three", "escherichia coli", "x"])) == reference.by_name(["Three", "escherichia coli", "x"])
    for within in ("3", ["4", "7"], ["B", "7"], ["m2"], []):
        assert compare(stores, lambda s, w=within: s.by_name(["Three", "Four", "Seven", "escherichia coli", "Cinco", "x"], w)) == reference.by_name(["Three", "Four", "Seven", "escherichia coli", "Cinco", "x"], within)


def same_outcome(stores, call):
    """``call`` on the file and on the server: both answer alike, or both fail with the same kind of error (the server's is the file's, as a client says it).
    Returns the answer, or the error of the file."""
    results = {}
    for name, store in stores.items():
        try:
            results[name] = (True, call(store))
        except Exception as error:
            results[name] = (False, error)
    (ok, here), (remote_ok, there) = results["sqlite"], results["remote"]
    assert ok == remote_ok, results
    if ok:
        assert here == there
    else:
        assert isinstance(there, type(here)), (here, there)
        assert str(here).strip("'\"") in str(there)
    return here


def test_the_stores_say_the_same_of_themselves(stores) -> None:
    for attribute in ("kind", "version", "provenance", "ranks", "name_classes", "link_sources", "meta"):
        assert compare(stores, lambda s, attribute=attribute: dict(getattr(s, attribute)) if attribute != "kind" and attribute != "version" else getattr(s, attribute)), attribute
    assert stores["sqlite"].kind == "custom" and stores["sqlite"].version == "t" and "species" in stores["remote"].ranks and "synonym" in stores["remote"].name_classes


def test_lineages_leave_the_attributes_out_when_asked_to_in_every_store(stores) -> None:
    with_attrs = compare(stores, lambda s: s.ancestors(["4", "A", "nope"], attrs=True))
    assert with_attrs["4"][1].attrs == {"x": 1}  # node 2
    without = compare(stores, lambda s: s.ancestors(["4", "A", "nope"], attrs=False))
    assert [r.id for r in without["4"]] == [r.id for r in with_attrs["4"]] and not any(r.attrs for chain in without.values() for r in chain)


def test_fuzzy_search_agrees(stores) -> None:
    found = same_outcome(stores, lambda s: s.search("thre", None, "fuzzy", 10, None, None))
    assert [h.rec.id for h in found][:1] == ["3"]
    for rank, classes, within in ((None, None, None), ("species", None, None), (None, ["synonym"], None), (None, None, "2"), (None, None, "B"), (None, None, ["4", "m2", "7"]), ("strain", ["name", "equivalent name"], "3")):
        same_outcome(stores, lambda s, a=(rank, classes, within): s.search("escherichai coli", a[0], "fuzzy", 10, a[1], a[2]))
    assert [h.rec.id for h in same_outcome(stores, lambda s: s.search("escherichai coli", None, "fuzzy", 10, None, None))][:1] != []


def test_search_arguments_mean_the_same_in_every_store(stores) -> None:
    plain = same_outcome(stores, lambda s: s.search("t", None, "prefix", 10, None, None))
    assert plain and same_outcome(stores, lambda s: s.search("t", None, "prefix", 10, [], None)) == plain  # no classes (an empty list too) is no filter
    assert same_outcome(stores, lambda s: s.search("t", None, "prefix", 10, None, [])) == plain  # an empty within list is no filter
    inside = same_outcome(stores, lambda s: s.search("f", None, "prefix", 10, None, "3"))
    assert inside and same_outcome(stores, lambda s: s.search("f", None, "prefix", 10, None, "B")) == inside  # an alias of a node is the node
    assert same_outcome(stores, lambda s: s.search("f", None, "prefix", 10, None, ["B", "4"])) == inside  # nested clades are unioned without duplicates
    assert same_outcome(stores, lambda s: s.search("", None, "prefix", 10, None, None)) == []
    assert len(same_outcome(stores, lambda s: s.search("e", None, "prefix", 100, None, None))) > 1


@pytest.mark.parametrize(
    "arguments",
    [
        ("t", "genus-no", "prefix", 10, None, None),  # a rank the taxonomy has not
        ("t", None, "prefix", 10, ["no such class"], None),
        ("t", None, "prefix", 10, None, "nope"),  # a node that is none
        ("t", None, "prefix", 10, None, ""),  # an empty id
        ("t", None, "prefix", 10, None, ["3", ""]),  # an empty id inside a list (must not raise OlderServer)
        ("t", None, "prefix", 10, None, ["3", "nope"]),  # one valid and one unknown node
        ("t", None, "prefix", 10, None, ["3", "C"]),  # one valid and one deleted id
        ("t", None, "prefix", 10, None, "C"),  # a deleted id
        ("t", None, "regex", 10, None, None),
        ("t", None, "prefix", 0, None, None),
        ("t", None, "prefix", 101, None, None),
        ("x" * 201, None, "prefix", 10, None, None),
    ],
)
def test_a_search_that_is_refused_is_refused_by_every_store(stores, arguments) -> None:
    assert isinstance(same_outcome(stores, lambda s: s.search(*arguments)), ValueError)


@pytest.mark.parametrize("within", ["nope", "", ["3", ""], ["3", "nope"], "C", ["3", "C"]])
def test_by_name_with_unknown_within_is_refused_by_every_store(stores, within) -> None:
    assert isinstance(same_outcome(stores, lambda s: s.by_name(["Three"], within)), ValueError)
    assert isinstance(same_outcome(stores, lambda s: s.by_name([], within)), ValueError)


def test_many_thousands_of_disjoint_within_spans_stay_fast_and_under_sqlite_variable_limit(tmp_path, monkeypatch) -> None:
    """16,500+ disjoint spans (> 32,766 / 2 SQL variables) work in ``by_name``, ``_small`` and ``MAX_SQL_SPANS`` paths."""
    nodes = [Rec("000000", None, "no rank", "root")] + [Rec(f"{i:06d}", "000000", "species", f"Species {i}") for i in range(1, 33_201)]
    path = tmp_path / "big.sqlite"
    write_taxonomy(path, Rows(nodes), "custom", "big", fuzzy=True)
    panel = [f"{i:06d}" for i in range(1, 33_200, 2)]  # 16,600 disjoint single-node spans!
    assert len(panel) * 2 > 32_766
    import contextlib

    with contextlib.closing(SqliteStore(path)) as store:
        found = store.by_name(["Species 1", "Species 2", "Species 33199", "Species 33200"], panel)
        assert {k: [h.rec.id for h in v] for k, v in found.items()} == {"Species 1": ["000001"], "Species 33199": ["033199"]}
        # Covered nodes (16,600) < SMALL (20,000): exercises json_each CTE in _small
        expected = ["003319", "033191", "033193", "033195", "033197", "033199"]
        assert [h.rec.id for h in store.search("species 3319", None, "prefix", 6, None, panel)] == expected
        # Fuzzy path: exercises py_spans bisect filtering in _fuzzy_scored
        assert "033199" in [h.rec.id for h in store.search("speces 33199", None, "fuzzy", 5, None, panel)]
        # SMALL = 0: exercises py_spans bisect filtering in non-_small tiers
        monkeypatch.setattr("omnitax.sqlite.SMALL", 0)
        assert [h.rec.id for h in store.search("species 3319", None, "prefix", 6, None, panel)] == expected


def test_long_texts_are_ids_that_do_not_exist_and_a_search_text_has_a_limit(stores) -> None:
    long = "x" * 300
    assert same_outcome(stores, lambda s: s.nodes([long])) == {} and same_outcome(stores, lambda s: s.by_name([long])) == {}
    assert same_outcome(stores, lambda s: s.children([long])) == {} and same_outcome(stores, lambda s: list(s.subtree(long))) == []
    assert same_outcome(stores, lambda s: s.search("e" * 200, None, "fuzzy", 10, None, None)) == []  # the longest text is answered


def test_fuzzy_search_without_its_index_is_refused_alike(tmp_path) -> None:
    write_taxonomy(tmp_path / "t.sqlite", adversarial_rows(), "custom", "t", fuzzy=False)
    both = {"sqlite": SqliteStore(tmp_path / "t.sqlite"), "remote": RemoteStore(client_for_app(create_app(tmp_path / "t.sqlite")))}
    assert isinstance(same_outcome(both, lambda s: s.search("three", None, "fuzzy", 10, None, None)), ValueError)
    assert same_outcome(both, lambda s: s.search("three", None, "substring", 10, None, None))  # the others do not need it
    assert both["sqlite"].fuzzy is False


def test_search_finds_what_it_should(stores) -> None:
    ask = lambda text, match="prefix", classes=None: [h.rec.id for h in stores["sqlite"].search(text, None, match, 10, classes, None)]  # noqa: E731
    assert [h.rec.id for h in stores["sqlite"].search("four", "species", "exact", 10, None, None)] == ["4"]  # a name and a synonym of one node: once
    assert ask("e. coli") == ["m2", "m3"] and ask("mullers") == ["m1"] and ask("mayo") == ["m3"]
    assert ask("escherichia coli (m") == [] and ask("escherichia coli (m", classes=["authority"]) == ["m3"] and ask("escherichia coli (migula) castellani", "exact") == ["m3"]


def test_subtrees_in_pre_order(stores) -> None:
    def everywhere(s):
        return {i: [(r.id, leaf) for r, leaf in s.subtree(i)] for i in ("1", "2", "3", "4", "7", "6", "c0", "nope", "B")}

    trees = compare(stores, everywhere)
    assert trees["1"][:5] == [("1", False), ("2", False), ("3", False), ("4", True), ("5", True)] and len(trees["1"]) == 10
    assert [i for i, _ in trees["3"]] == ["3", "4", "5", "c0", "c1", "m1", "m2", "m3"]  # children in the order of their ids
    assert trees["B"] == trees["3"] and trees["nope"] == [] and trees["7"] == [("7", True)]


def test_of_rank_and_meta(stores) -> None:
    assert sorted(r.id for r in compare(stores, lambda s: sorted(s.of_rank("species")))) == ["4", "5", "7", "m1"]
    assert compare(stores, lambda s: dict(s.meta)) == {"table": {"k": [1, 2]}}


def test_genomes(stores) -> None:
    found = compare(stores, lambda s: s.links("genome", BASES))
    assert {b: [tuple(g) for g in gs] for b, gs in found.items()} == {
        "GCF_1": [("GCF_1.1", "3", None, "taxonomy", "genome", None), ("GCF_1.1", "3", None, "second", "genome", None), ("GCF_1.2", "4", "Organism 1", "taxonomy", "genome", None)],  # RS_ goes, a chain is followed
        "GCF_6": [("GCF_6.1", "5", None, "taxonomy", "genome", {"assembly_level": "Complete Genome", "genome_size": 5000})],
        "GCF_7": [("GCF_7.1", "5", None, "taxonomy", "genome", None)],
        "GCF_8": [("GCF_8.1", "5", "Organism 8", "taxonomy", "genome", None)],
        "GCF_9": [("GCF_9", "c0", None, "taxonomy", "genome", {"assembly_level": "Complete Genome", "genome_size": 6000}), ("GCF_9", "c1", None, "second", "genome", None)],
    }  # deleted, unknown, cycle and too long: gone
    under = compare(stores, lambda s: sorted(s.links_under("2")))
    assert sorted(under) == sorted([("GCF_1.1", "3", "taxonomy"), ("GCF_1.1", "3", "second"), ("GCF_1.2", "4", "taxonomy"), ("GCF_6.1", "5", "taxonomy"), ("GCF_7.1", "5", "taxonomy"), ("GCF_8.1", "5", "taxonomy"), ("GCF_9", "c0", "taxonomy"), ("GCF_9", "c1", "second"),
                                    ("A16379.1.1485", "3", "silva"), ("A16379.1486.2000", "5", "silva"), ("AB000278", "3", "silva"), ("562", "3", "xrefs"), ("12", "3", "xrefs")])  # every kind
    assert compare(stores, lambda s: list(s.links_under("nope"))) == [] and compare(stores, lambda s: sorted(s.links_under("A"))) == sorted(under)


def test_link_attrs_come_with_the_links_unless_not_wanted(stores) -> None:
    with_attrs = compare(stores, lambda s: {b: [g.attrs for g in gs] for b, gs in s.links("genome", ["GCF_6", "GCF_1"]).items()})
    assert with_attrs == {"GCF_6": [{"assembly_level": "Complete Genome", "genome_size": 5000}], "GCF_1": [None, None, None]}
    without = compare(stores, lambda s: {b: [g.attrs for g in gs] for b, gs in s.links("genome", ["GCF_6"], attrs=False).items()})
    assert without == {"GCF_6": [None]}
    rows = compare(stores, lambda s: sorted(g.attrs["genome_size"] for g in s.rows().links if g.attrs))
    assert rows == [5000, 6000]  # exported too


def test_links_come_back_in_the_order_they_went_in(tmp_path) -> None:
    rows = lambda: Rows([Rec("1", None, "no rank", "r")], links=[("Z_1.1", "1"), ("A_1.1", "1"), ("M_1.1", "1", None, "second"), ("A_1.1", "1", None, "second")])  # noqa: E731
    write_taxonomy(tmp_path / "t.sqlite", rows(), "custom", "t")
    for store in (SqliteStore(tmp_path / "t.sqlite"), RemoteStore(client_for_app(create_app(tmp_path / "t.sqlite")))):
        assert [(g.source, g.key) for g in store.rows().links] == [("taxonomy", "Z_1.1"), ("taxonomy", "A_1.1"), ("second", "M_1.1"), ("second", "A_1.1")]  # not sorted by key


def test_links_of_other_kinds_have_their_own_bases(stores) -> None:
    seq = compare(stores, lambda s: {b: [tuple(g) for g in gs] for b, gs in s.links("seq", ["A16379", "AB000278", "X1", "GCF_1", "562"]).items()})
    assert seq == {"A16379": [("A16379.1.1485", "3", "Haemophilus", "silva", "seq", None), ("A16379.1486.2000", "5", None, "silva", "seq", None)],  # the regions of one accession; case folded
                   "AB000278": [("AB000278", "3", None, "silva", "seq", None)]}  # a merged node followed; the deleted one's link and the other kinds' keys are not here
    xref = compare(stores, lambda s: {b: [tuple(g) for g in gs] for b, gs in s.links("ncbi", ["562", "12", "GCF_1"]).items()})
    assert xref == {"562": [("562", "3", None, "xrefs", "ncbi", None)], "12": [("12", "3", "merged there", "xrefs", "ncbi", None)]}
    assert compare(stores, lambda s: s.links("gbif", ["562"])) == {}  # no source of that kind


def test_matching_by_kind() -> None:
    from omnitax.links import link_bases, match_link
    from omnitax.store import Link

    def match(kind, key, *stored):
        by_base: dict = {}
        for k in stored:
            by_base.setdefault(link_bases(kind, [k])[0], []).append(Link(k, "n", None, "s", kind))
        return [g.key for g in match_link(kind, key, by_base)]

    assert match("seq", "AB000278", "AB000278.1.100", "AB000278.5.90") == ["AB000278.1.100", "AB000278.5.90"]  # an accession stands for all its regions: ambiguous
    assert match("seq", "AB000278.1.100", "AB000278.1.100", "AB000278.5.90") == ["AB000278.1.100"]  # a region matches itself
    assert match("seq", "AB000278.9.9", "AB000278.1.100") == ["AB000278.1.100"]  # another region finds the accession's only one, as a version finds a genome's
    assert match("seq", "AB000278.9.9", "AB000278.1.100", "AB000278.5.90") == ["AB000278.1.100", "AB000278.5.90"] and match("seq", "CP1", "AB000278") == []  # ambiguous, or unknown
    assert match("seq", "ab000278.1.100", "AB000278.1.100") == ["AB000278.1.100"] and match("seq", "AB000278", "AB000278") == ["AB000278"]
    assert match("ncbi", "562", "562") == ["562"] and match("ncbi", "563", "562") == []
    assert match("genome", "GCF_1", "GCF_1.2") == ["GCF_1.2"] and match("genome", "GCF_1.3", "GCF_1.2") == ["GCF_1.2"]  # genomes: a version stands for its number


def test_matching_with_versions_databases_and_sources() -> None:
    from omnitax.links import link_bases, match_link

    def match(key, links, **options):
        by_base: dict = {}
        for k, node, source in links:
            by_base.setdefault(link_bases("genome", [k])[0], []).append(Link(k, node, None, source, "genome"))
        return [(g.key, g.node, g.source) for g in match_link("genome", key, by_base, **options)]

    both = [("GCF_1.1", "x", "A"), ("GCA_1.1", "y", "A")]
    assert match("GCF_1.1", both) == [("GCF_1.1", "x", "A")] and match("GCA_1.1", both) == [("GCA_1.1", "y", "A")]  # rule 1: the same key
    assert match("GCF_1.1", both, gca_gcf=True) == [("GCF_1.1", "x", "A")]  # ... also when the other database is joined
    assert match("GCF_1.2", both, gca_gcf=True) == [("GCA_1.1", "y", "A"), ("GCF_1.1", "x", "A")]  # no same key or version: every key of the number, so ambiguous
    assert match("GCF_1.2", [("GCA_1.2", "y", "A"), ("GCF_1.1", "x", "A")], gca_gcf=True) == [("GCA_1.2", "y", "A")]  # rule 2: the same version, of the other database
    assert match("GCF_1.2", [("GCA_1.2", "y", "A")]) == []  # without gca_gcf the other database is another genome

    two = [("GCF_1.1", "x", "A"), ("GCF_1.1", "y", "B")]  # one key, two sources that disagree
    assert match("GCF_1.1", two) == [("GCF_1.1", "x", "A")]  # first=True: the best source
    assert match("GCF_1.1", two, first=False) == two  # first=False: they must agree, so it is ambiguous
    assert match("GCF_1.1", two, sources=["B", "A"]) == [("GCF_1.1", "y", "B")] and match("GCF_1.1", two, sources=["B"]) == [("GCF_1.1", "y", "B")]
    assert match("GCF_1.1", two, sources=["C"]) == []
    assert match("GCF_1.1", [("GCF_1.1", "x", "A"), ("GCF_1.1", "x", "B")], first=False) == [("GCF_1.1", "x", "A")]  # they agree: the best


def test_a_source_has_one_kind(tmp_path) -> None:
    rows = Rows([Rec("1", None, "no rank", "r")], links=[("GCF_1.1", "1", None, "s"), ("AB1", "1", None, "s", "seq", None)])
    with pytest.raises(ValueError, match="two kinds"):
        write_taxonomy(tmp_path / "t.sqlite", rows, "custom", "t")


def test_rows_come_back_the_same(stores) -> None:
    def everything(s):
        rows = s.rows()
        return (sorted(rows.nodes), sorted(rows.names), sorted(rows.aliases, key=str), sorted(rows.links), dict(rows.meta))

    _, names, aliases, genomes, meta = compare(stores, everything)
    assert "4" not in dict(aliases) and ("nope", "Ghost", "synonym") not in names  # normalised
    assert all(isinstance(g, Link) for g in genomes) and meta == {"table": {"k": [1, 2]}}


def test_link_sources_are_listed_in_build_order(stores) -> None:
    assert compare(stores, lambda s: [(label, g.kind) for label, g in s.link_sources.items()]) == [("taxonomy", "genome"), ("second", "genome"), ("third", "genome"), ("silva", "seq"), ("xrefs", "ncbi")]  # also the one whose links were dropped


def test_a_genome_listed_twice_by_one_source_is_an_error_in_every_store(tmp_path) -> None:
    rows = Rows([Rec("1", None, "no rank", "r")], links=[("RS_GCF_1.1", "1"), ("GCF_1.1", "1")])  # one source lists it twice
    with pytest.raises(ValueError, match="twice"):
        write_taxonomy(tmp_path / "t.sqlite", rows, "custom", "t")
    assert not (tmp_path / "t.sqlite").exists()  # nothing is left behind
