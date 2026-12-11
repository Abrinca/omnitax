"""Taxonomy and Taxon on small trees: lineage, consensus, translation, copies, export.

Every test runs on the three backends (memory, SQLite file, server) and must give the same answers."""

from __future__ import annotations

from pathlib import Path

import pytest

import omnitax
from omnitax import GTDB_RANKS, Taxonomy
from omnitax.overlay import OverlayError

DATA = Path(__file__).parent / "data"


@pytest.fixture(scope="module")
def ncbi(backend):
    return backend("ncbi:current")


@pytest.fixture(scope="module")
def ncbi_linked(backend):
    return backend("ncbi:linked")


@pytest.fixture(scope="module")
def gtdb(backend):
    return backend("gtdb:232")


@pytest.fixture(scope="module")
def tree(backend):
    return backend("custom:t")


# -- taxa ---------------------------------------------------------------------


def test_lookup_and_aliases(ncbi) -> None:
    assert ncbi[562] == ncbi["562"] and ncbi[562] is not ncbi["562"]
    assert ncbi.get("nope") is None and "562" in ncbi and "nope" not in ncbi and True not in ncbi and None not in ncbi
    with pytest.raises(KeyError):
        ncbi["nope"]
    assert [t and t.id for t in ncbi.many([562, "12", "777", 9606])] == ["562", "562", None, "9606"]
    assert hash(ncbi[562]) == hash(ncbi["562"]) and ncbi[562] != ncbi[561]


def test_lineage_and_rank_slots(ncbi) -> None:
    coli = ncbi[562]
    assert [t.id for t in coli.lineage()] == ["1", "2", "561", "562"]
    slots = coli.lineage(ranks=GTDB_RANKS)
    assert [t and t.id for t in slots] == ["2", None, None, None, None, "561", "562"]
    assert ncbi[83333].lineage(GTDB_RANKS)[-1].id == "562"  # a strain sits in its species slot
    assert coli.at("genus").id == "561" and coli.at("class") is None and coli.at("species") == coli


def test_closest_and_formal(ncbi) -> None:
    strain, informal = ncbi[83333], ncbi[999]
    assert strain.closest(["species", "genus"]).id == "562"
    assert strain.closest().id == "83333"
    assert informal.closest(["species", "genus"]).id == "999"
    assert informal.closest(["species", "genus"], formal=True).id == "561"
    assert informal.closest(["class"]) is None


def test_names(ncbi, tree) -> None:
    assert ncbi[562].names == [("Escherichia coli", "name"), ("E. coli", "common name"), ("Bacterium coli", "synonym")]
    assert ncbi["12"].names[0] == ("Escherichia coli", "name") and ncbi[2].names[0] == ("Bacteria", "name") and ("Bacteria <bacteria>", "unique name") in ncbi[2].names and ("eubacteria", "genbank common name") in ncbi[2].names
    assert tree["a1"].names == [("Alpha one", "name")]


def test_lineages_and_names_of_match_single_id_calls(ncbi, tree) -> None:
    assert ncbi.lineages([]) == [] and ncbi.lineages([], GTDB_RANKS) == [] and ncbi.names_of([]) == []
    batch = ["562", "12", "777", "nope", 562, 12, ncbi["562"], ncbi["12"], "83333", "562", "nope"]
    for ranks in (None, GTDB_RANKS, ()):
        got = ncbi.lineages(batch, ranks=ranks)
        expected = [ncbi[i].lineage(ranks) if ncbi.get(i) is not None else None for i in batch]
        assert got == expected
        assert got[0] == got[1] == got[4] == got[5] == got[6] == got[7] == got[9]  # current, merged, int, Taxon, duplicates
        assert got[2] is None and got[3] is None and got[10] is None  # deleted and unknown
    assert ncbi.lineages(i for i in ["562", "12", "nope"]) == ncbi.lineages(["562", "12", "nope"])
    assert ncbi.lineages(["562"])[0][-1].attrs["genetic_code"] == 11

    names = ncbi.names_of(batch)
    assert names == [ncbi[i].names if ncbi.get(i) is not None else None for i in batch]
    assert names[0] == names[1] == names[4] == names[5] == names[6] == names[7] == names[9]
    assert names[2] is None and names[3] is None and names[10] is None
    assert names[0] is not names[4]  # duplicate entries are independent lists
    assert tree.names_of(["a1", "nope"]) == [[("Alpha one", "name")], None]

    # A node with no names at all (empty name and no extra names) gives [], not None
    from omnitax.store import Rec, Rows

    blank = Taxonomy.build(Rows([Rec("blank", None, "no rank", "")]), "empty", "t")
    assert blank.names_of(["blank", "nope"]) == [[], None] and blank["blank"].names == []
    blank.close()


def test_lineages_and_names_of_make_one_store_call(ncbi, monkeypatch) -> None:
    calls: list[tuple[str, list[str]]] = []
    for method in ("nodes", "ancestors", "names"):
        orig = getattr(ncbi.store, method)

        def spy(ids, _m=method, _orig=orig):
            calls.append((_m, list(ids)))
            return _orig(ids)

        monkeypatch.setattr(ncbi.store, method, spy)

    batch = ["562", "12", "777", "nope", "562", 12]
    ncbi.lineages(batch, ranks=GTDB_RANKS)
    assert calls == [("ancestors", ["562", "12", "777", "nope"])]
    calls.clear()
    ncbi.names_of(batch)
    assert calls == [("names", ["562", "12", "777", "nope"])]


def test_lineages_and_names_of_large_batches_over_max_batch(ncbi) -> None:
    # More than RemoteStore.max_batch (1000) distinct ids, with real/merged/deleted ids across every chunk
    batch = [f"missing-{i}" for i in range(2500)]
    if hasattr(ncbi.store, "max_batch"):
        assert len(batch) > ncbi.store.max_batch
    for pos, ident in ((0, "562"), (500, "12"), (999, "777"), (1000, "83333"), (1500, "12"), (2000, "9606"), (2499, "561")):
        batch[pos] = ident
    expected_lineages = {i: ncbi[i].lineage(GTDB_RANKS) if ncbi.get(i) is not None else None for i in ("562", "12", "777", "83333", "9606", "561")}
    expected_names = {i: ncbi[i].names if ncbi.get(i) is not None else None for i in ("562", "12", "777", "83333", "9606", "561")}
    got_lineages = ncbi.lineages(batch, ranks=GTDB_RANKS)
    got_names = ncbi.names_of(batch)
    assert len(got_lineages) == 2500 and len(got_names) == 2500
    for pos, ident in enumerate(batch):
        assert got_lineages[pos] == expected_lineages.get(ident)
        assert got_names[pos] == expected_names.get(ident)


def test_tree_walks(ncbi) -> None:
    assert ncbi[561].parent.id == "2" and ncbi[1].parent is None
    assert ncbi[561].parent_id == "2" and ncbi[1].parent_id is None  # the id of the parent, without fetching it
    assert {t.id for t in ncbi[561].children} == {"562", "564", "999"}
    assert {t.id for t in ncbi[561].descendants()} == {"562", "83333", "564", "999"}
    assert {t.id for t in ncbi[561].leaves()} == {"83333", "564", "999"}
    assert ncbi[83333].leaves() == [ncbi[83333]] and ncbi[83333].descendants() == []


def test_search(ncbi) -> None:
    assert [t.id for t in ncbi.search("ESCHERICHIA", rank="genus")] == ["561"]
    assert [t.id for t in ncbi.search("e. coli")] == ["562", "83333"]  # an abbreviated binomial
    assert [t.id for t in ncbi.search("escherichia", limit=2)] == ["561", "562"]
    assert ncbi.search("escherichia colli") == []


def test_search_ranks_exact_then_prefix_and_dedupes(ncbi) -> None:
    assert [t.id for t in ncbi.search("Escherichia coli", limit=3)] == ["562", "83333"]  # exact first, then names that start with it
    assert [t.id for t in ncbi.search("escherichia coli")].count("562") == 1  # one hit per taxon
    assert [t.id for t in ncbi.search("bacterium coli")] == ["562"]  # a synonym finds the node
    assert [t.id for t in ncbi.search("e", rank="species")] == ["562", "999", "564"]  # shorter names first
    assert ncbi.search("") == [] and ncbi.search(" \t") == [] and ncbi.search("zzz") == []


@pytest.fixture(scope="module")
def names(backend):
    return backend("names:t")


def found(tax, text, **kw):
    return [t.id for t in tax.search(text, **kw)]


@pytest.mark.parametrize("text", ["Escherichia coli", "escherichia_coli", "Escherichia-coli", "ESCHERICHIA  COLI", "\tescherichia\u00a0coli", "Eschérichia\u200bcoli", "  escherichia coli"])
def test_search_compares_names_and_text_the_same_way(names, text) -> None:
    assert found(names, text)[0] == "13" and found(names, text, match="exact") == ["13"]


def test_search_ignores_punctuation_diacritics_and_the_hybrid_sign(names) -> None:
    assert found(names, "bakers yeast") == found(names, "baker's yeast") == ["7"]
    assert found(names, "Mentha × piperita") == found(names, "mentha x pip") == ["5"]
    assert found(names, "müller") == found(names, "MULLER", match="exact") == ["8"]
    assert found(names, "[clost") == found(names, "clostridium scindens") == ["11"] and found(names, "gram negative") == ["6"]
    assert found(names, "negative") == ["6"]  # a word after a hyphen


def test_empty_text_finds_nothing_and_a_trailing_space_ends_the_word(names) -> None:
    assert found(names, "") == found(names, " \t\u00a0") == found(names, "\U0010ffff") == []
    assert found(names, "homo") == ["3", "2", "4"]  # the exact name, then what starts with it, shorter first
    assert found(names, "homo ") == ["2", "4"]  # the next word: not the genus itself


def test_search_finds_words_and_abbreviated_binomials(names) -> None:
    assert found(names, "sapiens") == ["2", "4"] and found(names, "neander") == ["4"]
    assert found(names, "h. sapiens") == found(names, "h sapiens") == found(names, "h.sapiens") == ["2", "4"]
    assert found(names, "e. coli") == ["13", "14"] and found(names, "e. coli k") == ["14"] and found(names, "x. coli") == []


def test_search_says_which_name_matched(names) -> None:
    hit = names.search("human", details=True)[0]
    assert (hit.taxon.id, hit.name, hit.name_class) == ("2", "human", "common name")
    assert [(m.name, m.name_class) for m in names.search("e. c", details=True)] == [("E. coli", "synonym"), ("Escherichia coli K-12", "name")]  # the name that starts with the text, else the abbreviation
    homonyms = names.search("morus", details=True)
    assert sorted(m.taxon.id for m in homonyms) == ["10", "9"] and {m.name for m in homonyms} == {"Morus"}
    bird = names.search("morus bird", details=True)
    assert [(m.taxon.id, m.name, m.name_class) for m in bird] == [("9", "Morus <bird>", "unique name")]


def test_search_ranks_the_scientific_name_before_synonyms_and_authorities_only_match_exactly(names) -> None:
    assert found(names, "e. coli", match="exact") == ["13"] and found(names, "escherichia coli (migula 1895) castellani and chalmers 1919", match="exact") == ["13"]
    assert found(names, "escherichia coli (m") == [] and found(names, "castellani") == []  # authorities are not suggested ...
    assert found(names, "escherichia coli (m", classes=["authority"]) == ["13"]  # ... unless asked for
    assert found(names, "escherichia coli", limit=3) == ["13", "14"]


def test_search_in_the_classes_asked_for(names) -> None:
    assert found(names, "human") == ["2"] and found(names, "human", classes=["name"]) == [] and found(names, "human", classes="common name") == ["2"]
    assert found(names, "e. coli", classes=["synonym"], match="exact") == ["13"] and found(names, "homo", classes=["name"], match="substring") == ["3", "2", "4"]
    assert found(names, "escherichia", classes=["equivalent name"]) == ["14"]
    assert found(names, "homo sapiens linnaeus, 1758", match="exact") == ["2"] and found(names, "homo sapiens linnaeus, 1758", match="exact", classes=["name"]) == []
    assert "authority" in names.name_classes and names.name_classes["name"] == 14 and "species" in names.ranks
    with pytest.raises(ValueError, match="no name class 'nope'"):
        names.search("homo", classes=["name", "nope"])


def test_search_rank_filter_and_limits(names) -> None:
    assert found(names, "e", rank="strain") == ["14"] and found(names, "homo", rank="genus") == ["3"] and found(names, "homo", limit=1) == ["3"]
    with pytest.raises(ValueError, match="no rank 'nope'"):
        names.search("homo", rank="nope")
    with pytest.raises(ValueError, match="at most 200"):
        names.search("x" * 201)


def test_search_within_a_subtree(names, ncbi) -> None:
    assert found(names, "homo", within="2") == ["2", "4"] and found(names, "homo", within=names["2"]) == ["2", "4"]  # an id or a taxon: the node and below
    assert found(names, "homo", within="4") == ["4"] and found(names, "homo", within="3") == ["3"] and found(names, "morus", within="9") == ["9"]
    assert found(names, "sapiens", within="4") == ["4"] and found(names, "e. coli", within="13") == ["13", "14"] and found(names, "e", within="13", rank="strain") == ["14"]
    assert found(names, "coli", within="13", match="exact") == [] and found(names, "cherichia c", match="substring", within="14") == ["14"]
    assert found(names, "homo", within="1") == found(names, "homo") and found(names, "homo", within="9") == []
    assert found(names, "homo", within=()) == found(names, "homo")  # an empty iterable is no filter
    # Multiple branches (ids, ints, Taxon objects, overlapping clades, fuzzy)
    assert found(names, "morus", within=["9"]) == ["9"] and found(names, "morus", within=["10"]) == ["10"]
    assert found(names, "morus", within=["9", "10"]) == found(names, "morus")
    assert found(names, "c", within=[names["7"], 13], limit=20) == ["13", "7", "14"]  # unified ranking across branches: species (13, 7) before strain (14)
    assert [t.id for t in ncbi.search("escherichia colli", match="fuzzy", within=["561", "9605"])][:1] == ["562"]
    assert ncbi.search("homo sapeins", match="fuzzy", within=["561", "2242"]) == []
    assert [t.id for t in ncbi.search("homo sapeins", match="fuzzy", within=["561", "9605"])][:1] == ["9606"]
    with pytest.raises(KeyError):
        names.search("homo", within="nope")
    with pytest.raises(KeyError):
        names.search("homo", within=["2", "nope"])
    with pytest.raises(ValueError, match="belongs to"):
        names.search("homo", within=ncbi["2"])  # a Taxon from another taxonomy is refused even if its id exists here
    with pytest.raises(TypeError, match="bool"):
        names.search("homo", within=True)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="bool"):
        names.search("homo", within=[False])  # type: ignore[list-item]
    inside = ncbi.search("e", within="561", limit=50)
    assert {t.id for t in inside} == {"561", "562", "564", "999", "83333"} and "9606" not in {t.id for t in ncbi.search("h", within="9605")} - {"9606"}


def test_within_revalidates_taxon_after_hot_reload(tmp_path) -> None:
    from omnitax.dbwrite import write_taxonomy
    from omnitax.store import Rec, Rows

    path = tmp_path / "hot.sqlite"
    write_taxonomy(path, Rows([Rec("1", None, "no rank", "root"), Rec("2", "1", "genus", "Old"), Rec("3", "1", "genus", "Target")]), "custom", "t")
    with omnitax.open(path) as tax:
        t2 = tax["2"]
        # Replace file: delete "2"
        write_taxonomy(path, Rows([Rec("1", None, "no rank", "root"), Rec("3", "1", "genus", "Target")], aliases=[("2", None)]), "custom", "t")
        with pytest.raises(KeyError):
            tax.search("target", within=t2)
        with pytest.raises(KeyError):
            tax.lookup(["Target"], within=t2)
        # Replace file: merge "2" -> "3"
        write_taxonomy(path, Rows([Rec("1", None, "no rank", "root"), Rec("3", "1", "genus", "Target")], aliases=[("2", "3")]), "custom", "t")
        assert [t.id for t in tax.search("target", within=t2)] == ["3"]
        assert [t.id for t in tax.lookup(["Target"], within=t2)["Target"]] == ["3"]


def test_lookup_within_disambiguates_homonyms(names, ncbi) -> None:
    assert {k: [t.id for t in v] for k, v in names.lookup(["Morus", "Homo sapiens", "baker's yeast"]).items()} == {
        "Morus": ["9", "10"], "Homo sapiens": ["2"], "baker's yeast": ["7"],
    }
    # Restricting to yeast (7), angiosperm Morus (10), and E. coli (13) drops bird Morus (9) and Homo sapiens (2)
    scoped = names.lookup(["Morus", "Homo sapiens", "baker's yeast", "Escherichia coli str. K-12"], within=["7", 10, names["13"]])
    assert {k: [t.id for t in v] for k, v in scoped.items()} == {
        "Morus": ["10"], "baker's yeast": ["7"], "Escherichia coli str. K-12": ["14"],
    }
    assert names.lookup(["Morus"], within=()) == names.lookup(["Morus"])
    assert ncbi.lookup(["Escherichia coli"], within="12")["Escherichia coli"][0].id == "562"  # merged alias in within
    with pytest.raises(KeyError):
        names.lookup(["Morus"], within=["9", "nope"])
    with pytest.raises(KeyError):
        names.lookup([], within="nope")


def test_substring_needs_a_word_of_three_letters(names) -> None:
    assert found(names, "cherichia c", match="substring") == ["13", "14"]
    assert found(names, "o s", match="substring") == found(names, "o s")  # no word of three letters to narrow by: as prefix
    assert found(names, "apien", match="substring") == ["2", "4"]


def test_fuzzy_search_tolerates_typos(ncbi) -> None:
    assert ncbi.search("homo sapeins", match="fuzzy")[0].id == "9606"
    assert [t.id for t in ncbi.search("escherichia colli", match="fuzzy", rank="species")][:1] == ["562"]


def test_uninformative(ncbi, gtdb) -> None:
    assert ncbi.uninformative == ("12908", "28384", "48479") and gtdb.uninformative == ()


# -- consensus ----------------------------------------------------------------


def test_lca(tree, ncbi) -> None:
    assert tree.lca(["a1", "a2"]).id == "A"
    assert tree.lca(["a1", "b1"]).id == "root"
    assert tree.lca("a1").id == "a1" and tree.lca([]) is None
    assert ncbi.lca([83333, 564]).id == "561"
    assert ncbi.lca([83333, "12"]).id == "562"  # aliases are resolved


def test_consensus_threshold_60_40(tree) -> None:
    votes = {"a1": 60, "a2": 40}
    assert tree.consensus(votes, 0.5).id == "a1"  # 60 > 50
    assert tree.consensus(votes, 0.6).id == "A"  # 60 is not more than 60
    assert tree.consensus(votes, 1.0).id == "A"  # strict LCA


def test_consensus_sums_siblings(tree) -> None:
    votes = {"a1": 3, "a2": 3, "b1": 4}
    assert tree.consensus(votes, 0.5).id == "A"  # together a1 and a2 hold 60%
    assert tree.consensus(votes, 0.6).id == "root"
    assert tree.consensus({"a1": 5, "b1": 5}, 0.5).id == "root"  # 50% is not more than 50%
    assert tree.consensus(["a1", "a1", "a2"], 0.5).id == "a1"  # repeated ids count


def test_consensus_top(tree) -> None:
    votes = {"a1": 60, "a2": 40}
    assert tree.consensus(votes, top=0.5).id == "a1"  # the most common node covers 50%
    assert tree.consensus(votes, top=0.95).id == "A"  # both are needed, then their LCA
    assert tree.consensus({"a1": 3, "a2": 3, "b1": 4}, top=0.5).id == "root"  # b1, then a1
    assert tree.consensus({"a1": 3, "a2": 3, "b1": 4}, top=0.4).id == "b1"


def test_top_ties_do_not_depend_on_the_input_order(tree) -> None:
    import itertools

    votes = [("a1", 2), ("a2", 2), ("b1", 2), ("U", 2)]  # four equal weights: ties decide
    answers = {tree.consensus(dict(order), top=0.25).id for order in itertools.permutations(votes)}
    assert answers == {"a1"}  # the smallest id among the equally deep
    deeper = {tree.consensus(dict(order), top=0.25).id for order in itertools.permutations([("A", 1), ("a1", 1)])}
    assert deeper == {"a1"}  # the deeper wins a tie


def test_threshold_and_top_exclude_each_other_and_the_default_is_0_9(tree) -> None:
    with pytest.raises(ValueError, match="not both"):
        tree.consensus(["a1"], threshold=0.5, top=0.9)
    assert tree.consensus({"a1": 91, "a2": 9}).id == "a1" and tree.consensus({"a1": 90, "a2": 10}).id == "A"


def test_ranks_give_none_when_nothing_has_one(tree) -> None:
    assert tree.consensus(["a1", "b1"], ranks=["species"]) is None  # their LCA is the root
    assert tree.consensus(["a1", "a2"], ranks=["genus"]).id == "A"


def test_consensus_exclude_and_unknown(tree, ncbi) -> None:
    assert tree.consensus({"a1": 1, "U": 5}, exclude=["U"]).id == "a1"
    assert tree.consensus({"a1": 1, "U": 5}, 0.5).id == "U"
    assert tree.consensus(["U"], exclude="U") is None
    assert tree.consensus(["nope"]) is None and tree.consensus({}) is None
    assert ncbi.consensus({562: 1, 12908: 9}, exclude=ncbi.uninformative).id == "562"


def test_consensus_lifts_to_ranks_and_formal(ncbi) -> None:
    assert ncbi.consensus([83333, 83333, 562], 0.5).id == "83333"
    assert ncbi.consensus([83333], ranks=GTDB_RANKS).id == "562"
    assert ncbi.consensus([999], ranks=["species", "genus"], formal=True).id == "561"
    assert ncbi.consensus([999], formal=True).id == "561"
    assert ncbi.consensus([2242, 9606], ranks=GTDB_RANKS) is None  # only the root in common


# -- translation --------------------------------------------------------------


def test_translate_both_directions(ncbi_linked, gtdb) -> None:
    ncbi = ncbi_linked
    # GTDB -> NCBI: the genomes of the GTDB node sit at NCBI nodes 83333 (strain), 562, 564, 561
    assert gtdb.translate("s__Escherichia coli", ncbi, min_informative=False).id == "562"  # plain voting: 562 holds 3 of 4 genomes below it
    assert gtdb.translate("s__Escherichia coli", ncbi, ranks=()).id == "83333"  # abstention (the measured default) without its ladder: the votes on 562 say nothing below it
    assert gtdb.translate("s__Escherichia coli", ncbi).id == "562"  # the measured default has the ladder too: the strain votes for its species
    assert gtdb.translate("g__Escherichia", ncbi, min_informative=False).id == "561"  # 562 holds 2 of 4: not more than half
    assert gtdb.translate("g__Escherichia", ncbi, weight="genome", threshold=0.4, min_informative=False, cap=False).id == "562"  # the species is finer than the genus asked: the default cap would lift it
    assert gtdb.translate("g__Escherichia", ncbi, weight="genome", threshold=0.4, min_informative=False).id == "561"
    # NCBI -> GTDB: the genomes below the NCBI node, at GTDB species coli (2), fergusonii, and the genus
    assert ncbi.translate(562, gtdb, min_informative=False).id == "s__Escherichia coli"
    assert ncbi.translate(83333, gtdb, min_informative=False).id == "s__Escherichia coli"
    assert ncbi.translate(561, gtdb, min_informative=False).id == "g__Escherichia"
    assert ncbi.translate(561, gtdb, threshold=0.4, min_informative=False).id == "s__Escherichia coli"
    assert ncbi.translate(561, gtdb, top=0.5, min_informative=False).id == "s__Escherichia coli"
    assert ncbi.translate(561, gtdb, top=0.99, min_informative=False).id == "g__Escherichia"
    assert ncbi.translate(2242, gtdb, min_informative=False).id == "s__Halobacterium salinarum"
    assert ncbi.translate(9606, gtdb, min_informative=False) is None  # no genomes
    assert ncbi.translate(564, gtdb, ranks=["genus"], min_informative=False).id == "g__Escherichia"  # options go to consensus
    with pytest.raises(KeyError):
        ncbi.translate("nope", gtdb)


# -- translation weights and caps ---------------------------------------------


@pytest.fixture(scope="module")
def src(backend):
    return backend("src:t")


@pytest.fixture(scope="module")
def dst(backend):
    return backend("dst:t")


@pytest.fixture(scope="module")
def plain(backend):
    return backend("plain:t")


def test_leaf_weight_stops_a_heavily_sequenced_species_from_deciding(src, dst) -> None:
    # genus G: species S1 has 8 of its 11 genomes, S2..S4 one each
    assert src.translate("G", dst, weight="genome", threshold=0.5).id == "T1"  # 8/11 of the genomes
    assert src.translate("G", dst, weight="leaf", threshold=0.5).id == "G2"  # each species is a quarter
    assert src.translate("G", dst, threshold=0.5).id == "G2"  # leaf is the default
    assert src.translate("G", dst).id == "G2" and src.translate("G", dst, weight="genome").id == "G2"  # 0.9: 8/11 is not enough
    assert src.translate("S1", dst, weight="leaf").id == src.translate("S1", dst, weight="genome").id == "T1"  # one leaf: the same
    with pytest.raises(ValueError, match="weight"):
        src.translate("G", dst, weight="species")


def test_leaf_weights_are_fractions_and_ties_are_deterministic(src, dst, tree) -> None:
    import itertools

    answers = {src.translate("G", dst, top=0.5).id for _ in range(3)}
    assert answers == {"G2"}  # four equal weights of a quarter: ties settle the same way every time
    thirds = [("a1", 1 / 3), ("a2", 1 / 3), ("b1", 1 / 3)]
    assert {tree.consensus(dict(p), top=0.6).id for p in itertools.permutations(thirds)} == {"A"}  # a1 and a2 win the three-way tie
    assert {tree.consensus(dict(p), 2 / 3).id for p in itertools.permutations(thirds)} == {"root"}  # 2/3 is not more than 2/3
    assert tree.consensus({"a1": 0.1, "a2": 0.2, "U": 0.7}, 0.3).id == "U"
    assert tree.consensus({"a1": 0.1, "a2": 0.2, "b1": 0.7}, 0.7).id == "root"  # 0.1 + 0.2 + 0.7 against 0.7 of 1.0


def test_cap_never_returns_something_finer_than_the_source(src, dst) -> None:
    assert src.translate("G", dst, weight="genome", threshold=0.5).id == "T1"
    assert src.translate("G", dst, weight="genome", threshold=0.5, cap=True).id == "G2"  # species lifted to the genus
    assert src.translate("S1", dst, weight="genome", cap=True).id == "T1"  # a species source may get a species
    assert src.translate("F", dst, threshold=0.5, cap=True).id == "F2"  # the genus lifted to the family
    assert src.translate("G", dst, cap=True).id == "G2"  # not finer already: unchanged


def test_cap_places_a_non_standard_source_by_its_nearest_standard_ancestor(src, dst) -> None:
    assert src.translate("C2", dst).id == "T7"  # the clade has one species
    assert src.translate("C2", dst, cap=True).id == "F2"  # a clade of family F counts as a family


def test_cap_falls_back_to_no_cap_without_standard_ranks(src, dst, plain) -> None:
    assert plain.translate("Q1", dst, weight="genome", threshold=0.5, cap=True).id == "T1"  # the source has no standard rank
    assert src.translate("G", plain, weight="genome", threshold=0.5, cap=True).id == "Q1"  # nor has the result
    assert src.translate("G", plain, weight="genome", threshold=0.5).id == "Q1"


def test_excluded_genomes_do_not_share_a_leafs_weight(src, dst) -> None:
    # S1's eight genomes: seven now in T5, one in T1; S2, S3, S4 have one each (T2, T3, T4)
    rows = dst.apply(nodes=[{"id": "T5", "parent": "G2", "rank": "species"}]).store.rows()
    moved = Taxonomy.build(rows._replace(links=[g._replace(node="T5") if g.node == "T1" and g.key != "GCF_100000001.1" else g for g in rows.links]), "dst", "t")
    assert src.translate("G", moved, threshold=0.3).id == "G2"
    # excluding T5: S1 keeps its whole vote for the genome that still votes, so four leaves weigh 1/4 each
    # (sharing S1's weight with the excluded genomes would leave T2, T3, T4 at 0.32 each, and T4 would win)
    assert src.translate("G", moved, threshold=0.3, exclude=["T5"]).id == "G2"
    assert src.translate("G", moved, weight="genome", threshold=0.3, exclude=["T5"]).id == "G2"  # 1/4 each as well
    # a leaf without a voting genome contributes nothing; with all of them excluded there is no vote
    assert src.translate("G", moved, exclude=["T2", "T3", "T4", "T5"]).id == "T1"
    assert src.translate("G", moved, exclude=["G2"]) is None


def test_translate_options_still_reach_consensus(src, dst) -> None:
    assert src.translate("G", dst, weight="genome", threshold=0.5, ranks=["genus"]).id == "G2"
    with pytest.raises(ValueError, match="not both"):
        src.translate("G", dst, threshold=0.5, top=0.5)


def test_translate_between_versions_of_one_taxonomy(gtdb) -> None:
    other = gtdb.apply(nodes=[{"id": "g__Esch", "parent": "f__Enterobacteriaceae", "rank": "genus"}])  # the same genomes, grouped elsewhere
    assert gtdb.translate("g__Escherichia", other).id == "g__Escherichia"


def test_accessions_are_accepted_raw_everywhere(ncbi, backend) -> None:
    linked = ncbi.with_links([("RS_GCF_000009999.3", "562"), ("GCA_000008888", "564")])
    assert linked.link("GCF_000009999").taxon.id == "562" and linked.link("gcf_000009999.1").taxon.id == "562"  # the one version stored
    assert linked.link("GCA_000009999.1") is None and linked.link("GCA_000009999.1", gca_gcf=True).taxon.id == "562"
    assert linked.link("RS_GCA_000008888.7").taxon.id == "564"
    assert linked.translate("561", linked, threshold=0.4) is not None


def test_unversioned_and_versioned_accessions(ncbi_linked, gtdb) -> None:
    assert ncbi_linked.link("GCF_000005845.2").taxon.id == "83333"
    assert ncbi_linked.link("GCF_000005845").taxon.id == "83333"
    assert ncbi_linked.link("GCA_000005845.1") is None and ncbi_linked.link("GCA_000005845.1", gca_gcf=True).taxon.id == "83333"
    assert ncbi_linked.link("RS_GCF_000005845.2") == ncbi_linked.link("gcf_000005845.2")
    assert ncbi_linked.link("GCF_999") is None
    assert ncbi_linked.link("GCA_000000005.1").taxon.id == "562"  # its taxid 12 was merged into 562
    assert ncbi_linked.link("GCA_000000006") is None  # no taxid


# -- genome accessions: versions, sources ---------------------------------------


@pytest.fixture(scope="module")
def gen(backend):
    return backend("gen:t")


@pytest.fixture(scope="module")
def gen2(backend):
    return backend("gen2:t")


def at(tax, accession, **options):
    found = tax.link(accession, **options)
    return found.taxon.id if found else None


def test_versions_of_a_genome_coexist(gen) -> None:
    assert (at(gen, "GCF_000000001.1"), at(gen, "GCF_000000001.2")) == ("B", "C")
    assert at(gen, "rs_gcf_000000001.2") == "C"  # a database prefix and the case do not matter
    found = gen.link("GCF_000000001.2")
    assert found.key == "GCF_000000001.2" and found.taxon.id == "C"


def test_a_missing_version_finds_the_only_one_stored(gen) -> None:
    assert (at(gen, "GCF_000000002"), at(gen, "GCF_000000002.5"), at(gen, "GCF_000000002.1")) == ("B", "B", "B")
    assert gen.link("GCF_000000002").key == "GCF_000000002.1"


def test_several_versions_are_ambiguous(gen) -> None:
    for query in ("GCF_000000001", "GCF_000000001.3"):
        assert at(gen, query) is None
        assert [g.key for g in gen.links([query, "GCF_000000002"])[query]] == ["GCF_000000001.1", "GCF_000000001.2"]  # the answer says so
    assert gen.links(["GCF_9"]) == {}  # unknown: nothing


def test_gca_and_gcf_are_two_genomes_unless_asked(gen) -> None:
    assert (at(gen, "GCA_000000003.1"), at(gen, "GCF_000000003.1")) == ("B", "C")
    assert at(gen, "GCF_000000004.1") is None and at(gen, "GCA_000000004") == "B"
    assert at(gen, "GCF_000000004.1", gca_gcf=True) == "B"  # the other source, the same version
    assert at(gen, "GCA_000000003.1", gca_gcf=True) == "B" and at(gen, "GCF_000000003.1", gca_gcf=True) == "C"  # the exact accession wins
    assert at(gen, "GCA_000000003", gca_gcf=True) is None  # but versionless it is both
    assert [g.key for g in gen.links(["GCA_000000003"], gca_gcf=True)["GCA_000000003"]] == ["GCA_000000003.1", "GCF_000000003.1"]


def test_translate_joins_genomes_by_the_same_rule(gen, gen2) -> None:
    # under B: GCF_1.1 (not in gen2), GCF_2.1 (gen2 has .2: the only version), GCA_3.1, GCA_4.1 (gen2 has it as GCF)
    assert gen.translate("B", gen2, weight="genome", threshold=0.9).id == "X"  # GCF_2 and GCA_3 vote X; GCA_4 does not join
    assert gen.translate("B", gen2, weight="genome", threshold=0.9, gca_gcf=True).id == "R2"  # GCA_4 votes Y
    assert gen.translate("R", gen2, weight="genome", threshold=0.9).id == "X"  # GCF_1.1 and .2 are ambiguous in gen2 (.7 and .8): they do not vote


def test_a_genome_listed_twice_by_one_source_is_an_error(ncbi) -> None:
    with pytest.raises(ValueError, match="twice"):
        ncbi.with_links([("GCF_1.1", "562"), ("RS_GCF_1.1", "564")])
    ncbi.with_links([("GCF_1.1", "562"), ("GCF_1.2", "564")])  # versions are different genomes
    ncbi.with_links([("GCF_1.1", "562")], source="a").with_links([("GCF_1.1", "564")], source="b")  # sources may repeat each other


# -- genome sources ---------------------------------------------------------------


@pytest.fixture(scope="module")
def multi(backend):
    return backend("multi:t")


@pytest.fixture(scope="module")
def tgt(backend):
    return backend("tgt:t")


def test_sources_that_agree_give_one_genome_and_that_disagree_are_ambiguous(multi) -> None:
    assert list(multi.store.link_sources) == ["A", "B"]  # in the order they were built
    found = multi.link("GCF_000000001.1")
    assert (found.taxon.id, found.source) == ("X", "A")  # they agree: the first is reported
    assert (at(multi, "GCF_000000003.1"), at(multi, "GCF_000000004.1")) == ("X", "Z")  # one source has it
    assert at(multi, "GCF_000000002.1") is None
    candidates = multi.links(["GCF_000000002"])["GCF_000000002"]  # ambiguous, like versions are
    assert [(g.key, g.node, g.source) for g in candidates] == [("GCF_000000002.1", "X", "A"), ("GCF_000000002.1", "Y", "B")]


def test_links_below_a_node_are_asked_for_in_chunks(multi, monkeypatch) -> None:
    whole = multi._links_under("R", ["genome"], ["B", "A"])  # A's links are all later than B's or the same: they are asked for
    monkeypatch.setattr("omnitax.core.MATCH_BATCH", 1)
    assert multi._links_under("R", ["genome"], ["B", "A"]) == whole and whole["genome"]


def test_sources_by_precedence(multi) -> None:
    assert at(multi, "GCF_000000002.1", sources="A") == "X" and at(multi, "GCF_000000002.1", sources="B") == "Y"
    assert at(multi, "GCF_000000002.1", sources=["A", "B"]) == "X" and at(multi, "GCF_000000002.1", sources=["B", "A"]) == "Y"  # the first that has it
    assert at(multi, "GCF_000000003.1", sources=["B"]) is None and at(multi, "GCF_000000003.1", sources=["B", "A"]) == "X"
    with pytest.raises(ValueError, match="no link source C"):
        multi.link("GCF_000000001.1", sources="C")


def test_translate_counts_a_genome_of_several_sources_once(multi, tgt) -> None:
    kwargs = {"weight": "genome", "threshold": 0.5, "details": True}
    both = multi.translate("R", tgt, **kwargs)  # GCF_2 by A (X), GCF_4 by B only: four genomes, each once
    assert (both.taxon.id, both.total) == ("U", 4)
    assert multi.translate("X", tgt, **kwargs).total == 3  # GCF_1, GCF_2 and GCF_3 are at X by A, GCF_2 first
    assert multi.translate("X", tgt, sources=["B", "A"], **kwargs).total == 2  # B puts GCF_2 at Y
    assert multi.translate("Y", tgt, **kwargs).taxon is None and multi.translate("Y", tgt, sources="B", **kwargs).taxon.id == "U"
    votes = tgt.translate("T", multi, other_sources="B", **kwargs).votes  # into B's links only: GCF_3 has none
    assert sorted((t.id, w) for t, w in votes) == [("X", 1), ("Y", 1), ("Z", 1)]
    assert sorted((t.id, w) for t, w in tgt.translate("T", multi, **kwargs).votes) == [("X", 3), ("Z", 1)]  # all sources: A first


# -- copies -------------------------------------------------------------------


def test_subset(ncbi) -> None:
    small = ncbi.subset([562, "12"])  # ids and aliases
    assert [t.id for t in small[562].lineage()] == ["1", "2", "561", "562"]
    assert "564" not in small and "83333" not in small
    with_below = ncbi.subset("561", descendants=True)
    assert {t.id for t in with_below[1].descendants()} == {"2", "561", "562", "83333", "564", "999"}
    assert "9606" not in with_below and ncbi.get("9606") is not None  # the source is untouched


def test_prune_and_apply_return_new_taxonomies(ncbi_linked, gtdb) -> None:
    ncbi = ncbi_linked
    pruned = ncbi.prune(562)
    assert "562" not in pruned and "83333" not in pruned and "561" in pruned
    assert pruned.link("GCF_000005845") is None and pruned.link("GCF_000000002").taxon.id == "564"
    kept = ncbi.prune(562, keep=True)
    assert "562" in kept and kept[562].leaves() == [kept[562]]
    added = ncbi.apply(nodes=[{"id": "my_strain", "parent": 562, "name": "Mine", "rank": "strain", "color": "red"}])
    assert added["my_strain"].parent.id == "562" and added["my_strain"].attrs["color"] == "red"
    assert "my_strain" not in ncbi and added.apply(nodes=[{"id": "x", "parent": None}])["x"].parent is None  # None: a root
    assert ncbi.apply(nodes=[{"id": 562, "parent": 561}]).stats() == ncbi.stats()  # an existing id is changed (here: to what it is): applying is idempotent
    with pytest.raises(OverlayError, match="is unknown"):
        ncbi.apply(nodes=[{"id": "y", "parent": "nope"}])
    with pytest.raises(OverlayError, match="is a number"):
        ncbi.apply(nodes=[{"id": "99999", "parent": "561"}])  # numbers are NCBI's
    with pytest.raises(OverlayError, match="children without a parent"):
        ncbi.apply(remove=[562])  # unlike the old remove(), a node with children is not removed silently
    genome = ncbi.link("GCA_000000001")
    moved = {"key": genome.key, "node": "561", "name": genome.name or "", "source": genome.source}
    removed = ncbi.apply(nodes=[{"id": "83333", "parent": "561"}], remove=[562])  # what remove() did, said in full: the children to the parent ...
    assert removed[83333].parent.id == "561" and "562" not in removed
    assert removed.link("GCA_000000001") is None  # ... and the links of the node are dropped, unless they are given a node
    assert ncbi.apply(nodes=[{"id": "83333", "parent": "561"}], links=[moved], remove=[562]).link("GCA_000000001").taxon.id == "561"
    assert "562" in ncbi and ncbi[562].parent.id == "561"
    assert ncbi.stats()["nodes"] == 13 and pruned.stats()["nodes"] == 11


def test_edits_keep_names_aliases_and_kind(ncbi) -> None:
    copy = ncbi.apply(nodes=[{"id": "z", "parent": 1}])
    assert copy.kind == "ncbi" and copy["12"].id == "562" and copy.search("bacterium coli")[0].id == "562"


# -- reports ------------------------------------------------------------------


def test_stats(tree) -> None:
    stats = tree.stats()
    assert stats["nodes"] == 7 and stats["leaves"] == 4  # a1 a2 b1 U
    assert stats["ranks"]["species"] == 3 and stats["leaf_ranks"]["no rank"] == 1


def test_write_columns(tree, ncbi, tmp_path: Path) -> None:
    out = tmp_path / "tree.tsv"
    tree.write(str(out), ["id", "parent", "rank", "name"])
    lines = out.read_text().splitlines()
    assert "a1\tA\tspecies\tAlpha one" in lines and "root\t\tno rank\troot" in lines and len(lines) == 7

    tree.write(str(out), ["id", "lineage", "name_lineage", "rank_lineage", "leaves", "children"])
    row = dict((line.split("\t")[0], line.split("\t")) for line in out.read_text().splitlines())
    assert row["a1"][1:] == ["root|A|a1", "root|Alpha|Alpha one", "no rank|genus|species", "a1", ""]
    assert row["A"][4:] == ["a1|a2", "a1|a2"] and row["root"][5].split("|") == ["A", "B", "U"]

    ncbi.write(str(out), ["id", "name", "lineage"], ranks=GTDB_RANKS)  # only nodes of these ranks, one slot per rank
    rows = [line.split("\t") for line in out.read_text().splitlines()]
    assert {r[0] for r in rows} == {"2", "561", "562", "564", "999", "2157", "2242", "2759", "9605", "9606"}
    assert dict((r[0], r[2]) for r in rows)["562"] == "2|||||561|562"

    ncbi.write(str(tmp_path / "ncbi.tsv.gz"), ["id"])
    import gzip

    with gzip.open(tmp_path / "ncbi.tsv.gz", "rt") as written:
        assert "562" in written.read().split()
    with pytest.raises(ValueError):
        tree.write(str(out), ["nope"])


# -- details, organisms, ranks, roots, search modes, metadata ------------------


def test_consensus_details(tree) -> None:
    placement = tree.consensus({"a1": 6, "a2": 3, "b1": 1}, 0.7, details=True)
    assert placement.taxon.id == "A" and (placement.support, placement.total) == (9, 10) and placement.share == 0.9
    assert [(t.id, w) for t, w in placement.votes] == [("a1", 6), ("a2", 3), ("b1", 1)]  # heaviest first
    assert tree.consensus({"a1": 6, "a2": 3, "b1": 1}, 0.7).id == "A"  # the default is still the taxon
    assert tree.consensus({"a1": 1, "U": 3}, 0.5, exclude=["U"], details=True).total == 1  # excluded votes are no votes
    empty = tree.consensus(["nope"], details=True)
    assert empty.taxon is None and empty.support == 0 and empty.total == 0 and empty.votes == [] and empty.share == 0
    assert empty.reason == "no votes" and placement.reason is None  # no reason when there is an answer
    lifted = tree.consensus({"A": 1}, 1.0, ranks=["species"], details=True)  # A's lineage has no species
    assert lifted.taxon is None and lifted.total == 1 and lifted.reason == "no node of the ranks"  # found, then lifted to no species
    top = tree.consensus({"a1": 5, "a2": 4, "b1": 1}, top=0.5, details=True)
    assert top.taxon.id == "a1" and top.support == 5 and top.total == 10  # the whole distribution, not only the kept votes


def test_reason_says_why_there_is_no_taxon(tmp_path) -> None:
    """Each way to have no taxon has its reason: no votes; votes that hold no node of the ranks (``unplaced``); answers on two roots, none reaching the threshold."""
    from omnitax.store import Rec, Rows

    tax = Taxonomy.build(Rows([Rec("R", None, "domain", "R"), Rec("GG", "R", "genus", "GG")]), "custom", "p", path=tmp_path / "a.db")
    unplaced = tax.consensus({"GG": 1}, ranks=["species"], min_informative=0.0, details=True)  # a genus has no species: the vote says nothing
    assert unplaced.taxon is None and (unplaced.total, unplaced.unplaced) == (0, 1) and unplaced.reason == "no node of the ranks"
    src = Taxonomy.build(Rows([Rec("X", None, "species", "X")], links=[("k1", "X", None, "s", "genome"), ("k2", "X", None, "s", "genome")]), "custom", "s", path=tmp_path / "s.db")
    dst = Taxonomy.build(
        Rows([Rec("D", None, "domain", "D"), Rec("E", "D", "species", "E"), Rec("H", None, "domain", "H"), Rec("F", "H", "species", "F")],
             links=[("k1", "E", None, "d", "genome"), ("k2", "F", None, "d", "genome")]),
        "custom", "d", path=tmp_path / "d.db")
    split = src.translate("X", dst, threshold=0.9, weight="genome", details=True)  # half on each root: no node reaches 0.9
    assert split.taxon is None and split.total == 2 and split.reason == "below threshold"
    assert src.translate("X", tax, details=True).reason == "no votes"  # no key of X is in tax


def test_translate_details_are_the_distribution_over_the_target(src, dst) -> None:
    placement = src.translate("G", dst, weight="genome", threshold=0.5, details=True)
    assert placement.taxon.id == "T1" and (placement.support, placement.total) == (8, 11)
    assert (placement.votes[0][0].id, placement.votes[0][1]) == ("T1", 8) and {t.id for t, _ in placement.votes} == {"T1", "T2", "T3", "T4"}
    leaf = src.translate("G", dst, threshold=0.5, details=True)  # leaf weights are fractions
    assert leaf.taxon.id == "G2" and (leaf.support, leaf.total) == (4, 4)  # four leaves, a vote each
    capped = src.translate("G", dst, weight="genome", threshold=0.5, cap=True, details=True)
    assert capped.taxon.id == "G2" and capped.support == 11  # the support of the capped answer
    assert src.translate("G", dst, weight="genome", threshold=0.5, cap=True).id == "G2"


def test_genomes_carry_their_organism(ncbi_linked) -> None:
    found = ncbi_linked.links(["GCF_000005845.2", "RS_GCA_000000001", "GCF_999", "GCA_000000006.1"])  # the last has no taxid
    assert set(found) == {"GCF_000005845.2", "RS_GCA_000000001"}  # unknown ones are left out
    assert found["GCF_000005845.2"].taxon.id == "83333" and found["GCF_000005845.2"].name == "Escherichia coli str. K-12 substr. MG1655"
    assert found["RS_GCA_000000001"].taxon.id == "562" and ncbi_linked.link("GCF_000005845.2").taxon.id == "83333"
    plain = ncbi_linked.with_links([("GCF_100000999.1", "562")]).links(["GCF_100000999"])  # a genome without organism
    assert plain["GCF_100000999"].name is None
    named = ncbi_linked.with_links([("GCF_100000998.1", "562", "Some organism")]).links(["GCF_100000998"])
    assert named["GCF_100000998"].name == "Some organism"


def test_lineage_string_is_gtdbs_format_and_parses_back(gtdb) -> None:
    from omnitax import loaders

    lines = [line.split("\t") for n in ("bac120", "ar53") for line in (DATA / "gtdb" / f"{n}_taxonomy_r232.tsv").read_text().splitlines()]
    for accession, lineage in lines:
        assert gtdb.link(accession).taxon.lineage_string() == lineage  # a missing rank stays empty: s__
    parsed = omnitax.Taxonomy.build(loaders._lineages([(a, gtdb.link(a).taxon.lineage_string()) for a, _ in lines], ";", links=True))
    assert sorted(t.id for t in parsed.of_rank("species")) == sorted(t.id for t in gtdb.of_rank("species"))
    assert all(parsed.link(a).taxon.id == gtdb.link(a).taxon.id for a, _ in lines)


def test_lineage_string_options(ncbi) -> None:
    coli = ncbi["562"]
    assert coli.lineage_string() == "d__Bacteria;p__;c__;o__;f__;g__Escherichia;s__Escherichia coli"  # prefixes come from the rank
    assert coli.lineage_string(prefixes=False) == "Bacteria;;;;;Escherichia;Escherichia coli"
    assert coli.lineage_string(["genus", "species"], sep="|") == "g__Escherichia|s__Escherichia coli"
    assert ncbi["2759"].lineage_string(["domain"]) == "d__" + ncbi["2759"].name


def test_lineage_string_fill_leaves_the_ranks_after_the_last_named_one_empty(ncbi, gtdb) -> None:
    coli, genus = ncbi["562"], ncbi["561"]
    above = "d__Bacteria;p__unclassified Bacteria phylum;c__unclassified Bacteria class;o__unclassified Bacteria order;f__unclassified Bacteria family"
    assert coli.lineage_string(fill=True) == f"{above};g__Escherichia;s__Escherichia coli"
    assert coli.lineage_string() == "d__Bacteria;p__;c__;o__;f__;g__Escherichia;s__Escherichia coli"  # off by default
    assert genus.lineage_string(fill=True) == f"{above};g__Escherichia;s__"  # a genus has no species: nothing is unclassified below it
    assert ncbi["2"].lineage_string(fill=True) == "d__Bacteria;p__;c__;o__;f__;g__;s__"
    assert coli.lineage_string(prefixes=False, fill=True) == "Bacteria;unclassified Bacteria phylum;unclassified Bacteria class;unclassified Bacteria order;unclassified Bacteria family;Escherichia;Escherichia coli"
    assert coli.lineage_string(["phylum", "family", "genus"], sep="|", fill=True) == "p__unclassified Bacteria phylum|f__unclassified Bacteria family|g__Escherichia"  # a gap at the top: the first node below the root, as TaxonKit
    assert coli.lineage_string(["domain", "family", "genus"], sep="|", fill=True) == "d__Bacteria|f__unclassified Bacteria family|g__Escherichia"
    assert gtdb["g__Escherichia"].lineage_string(fill=True) == gtdb["g__Escherichia"].lineage_string()  # GTDB has no gaps above a node


def test_of_rank(ncbi, gtdb) -> None:
    assert sorted(t.id for t in ncbi.of_rank("genus")) == ["2242", "561", "9605"] and list(ncbi.of_rank("nope")) == []
    assert sorted(t.id for t in ncbi.of_rank("domain")) == ["2", "2157", "2759"]  # superkingdom is a domain
    assert {t.name for t in gtdb.of_rank("species")} == {"Escherichia coli", "Escherichia fergusonii", "Halobacterium salinarum"}


def test_lineage_can_start_at_an_ancestor(ncbi) -> None:
    coli = ncbi[562]
    assert [t.id for t in coli.lineage(root="2")] == ["2", "561", "562"] and [t.id for t in coli.lineage(root=ncbi[562])] == ["562"]
    assert [t and t.id for t in coli.lineage(ranks=GTDB_RANKS, root=561)] == [None] * 5 + ["561", "562"]
    assert coli.lineage(root="9606") == [] and coli.lineage(ranks=["genus"], root="9606") == [None]  # not an ancestor


def test_search_modes(ncbi) -> None:
    ids = lambda text, **kw: [t.id for t in ncbi.search(text, **kw)]  # noqa: E731
    assert ids("escherichia", match="exact") == ["561"] and ids("E. COLI", match="exact") == ["562"]
    assert ids("escherichia", match="prefix")[0] == "561" and "562" in ids("escherichia")  # prefix is the default
    assert ids("coli") == ["562", "83333"] and ids("coli", match="exact") == []  # a word of the name starts with it
    assert ids("coli", match="substring") == ["562", "83333"]  # shortest name first, each node once
    assert ids("ichia col", match="substring") == ["562", "83333"]  # across words, through the word index
    assert ids("e. c", match="substring") == ["562", "83333"]  # an abbreviation, found without the index
    assert ids("escherichia", match="substring")[0] == "561" and ids("colli", match="substring") == []
    assert ids("coli", match="substring", rank="species") == ["562"] and ids("coli", match="substring", limit=1) == ["562"]
    with pytest.raises(ValueError, match="match is one of"):
        ncbi.search("x", match="regex")


def test_meta_tables(ncbi, gtdb) -> None:
    assert ncbi.meta["divisions"]["0"] == {"code": "BCT", "name": "Bacteria"}
    assert ncbi.meta["genetic_codes"]["11"]["name"].startswith("Bacterial")
    assert ncbi[562].attrs["genetic_code"] == 11 and str(ncbi[562].attrs["genetic_code"]) in ncbi.meta["genetic_codes"]
    assert dict(gtdb.meta) == {}
    assert ncbi.subset(["562"]).meta == ncbi.meta and ncbi.apply(nodes=[{"id": "x", "parent": 1}]).meta == ncbi.meta  # copies keep them


# -- ported from multitax: mixed-depth tree, skipped ranks, copies on odd input, real-file translation ---------------
# unit tree: 1 > (2.1 > (3.1 > 4.1, 3.2 > 4.2, 4.3), 2.2 > (3.4 > 4.4 > 5.1, 5.2; 4.5), 4.6); ranks "rank-N" by depth,
# so 4.5 and 4.6 skip ranks, and the root's parent "0" is no node.


def ids(taxa) -> list:
    return [t and t.id for t in taxa]


@pytest.fixture(scope="module")
def unit(backend):
    return backend("custom:unit")


@pytest.fixture(scope="module")
def mt_ncbi(backend):
    return backend("ncbi:mt")


@pytest.fixture(scope="module")
def mt_gtdb(backend):
    return backend("gtdb:mt")


@pytest.fixture(scope="module")
def v1(backend):  # only its species representatives
    return backend("gtdb:v1")


@pytest.fixture(scope="module")
def v2(backend):
    return backend("gtdb:v2")


def test_walks_over_leaves_of_mixed_depth(unit) -> None:
    assert unit["1"].parent is None and unit.get("XXX") is None
    assert sorted(ids(unit["2.2"].children)) == ["3.4", "4.5"] and unit["5.2"].children == []
    assert sorted(ids(unit["1"].leaves())) == ["4.1", "4.2", "4.3", "4.5", "4.6", "5.1", "5.2"]
    assert sorted(ids(unit["2.2"].leaves())) == ["4.5", "5.1", "5.2"] and ids(unit["5.1"].leaves()) == ["5.1"]
    assert sorted(ids(unit["2.2"].descendants())) == ["3.4", "4.4", "4.5", "5.1", "5.2"]


def test_lineage_ranks_keep_their_order_and_leave_gaps(unit) -> None:
    slots = lambda node, ranks=None, **kw: ids(unit[node].lineage(ranks, **kw))  # noqa: E731
    assert slots("5.2", ["rank-3", "rank-5", "rank-1"]) == ["3.4", "5.2", "1"]
    assert slots("4.5", [f"rank-{i}" for i in range(1, 6)]) == ["1", "2.2", None, "4.5", None]  # 4.5 skips rank 3
    assert slots("3.2", ["rank-4", "rank-5"]) == slots("4.6", ["xxxx", "yyy"]) == [None, None]
    assert slots("5.2", root="2.2") == ["2.2", "3.4", "4.4", "5.2"] and slots("4.5", root="2.2") == ["2.2", "4.5"]
    assert slots("5.2", ["rank-3", "rank-4"], root="2.2") == ["3.4", "4.4"]
    assert slots("4.1", ["rank-1", "rank-2", "rank-3", "rank-5"], root="2.1") == [None, "2.1", "3.1", None]  # the root cuts rank-1 off
    assert slots("4.1", ["XXXXX"], root="2.1") == [None]
    for root in ("5.1", "XXX"):  # not an ancestor, or no node
        assert slots("4.1", root=root) == [] and slots("4.1", ["rank-1", "rank-2"], root=root) == [None, None]


def test_closest_and_at_across_skipped_ranks(unit) -> None:
    closest = lambda node, ranks: unit[node].closest(ranks) and unit[node].closest(ranks).id  # noqa: E731
    assert closest("5.2", ["rank-1", "rank-3"]) == "3.4" and closest("5.2", ["rank-1", "rank-3", "rank-4"]) == "4.4"
    assert closest("5.2", ["rank-3", "rank-5", "XXXXX"]) == "5.2"  # itself, unknown ranks ignored
    assert closest("3.4", ["rank-1", "rank-4", "rank-5"]) == "1" and closest("4.6", ["rank-1", "rank-2", "rank-5"]) == "1"
    assert closest("4.6", ["rank-2", "rank-3", "rank-5"]) is None and closest("3.4", ["X", "Y"]) is None
    assert unit["5.2"].at("rank-3").id == "3.4" and unit["3.2"].at("rank-4") is None and unit["4.6"].at("rank-3") is None


def test_search_rank_filters(unit) -> None:
    found = lambda text, **kw: sorted(ids(unit.search(text, **kw)))  # noqa: E731
    assert found("Node1") == ["1"] and found("Node2") == ["2.1", "2.2"] and found("Node2", match="exact") == []
    assert found("Node2.", match="exact") == [] and found("NotThere") == []
    assert found("Node2.1", rank="rank-2") == ["2.1"] and found("Node2.1", rank="rank-3") == [] and found("Node4.4", rank="rank-1") == []
    assert found("Node", rank="rank-5") == ["5.1", "5.2"] and found("Node5", rank="rank-5") == ["5.1", "5.2"]
    with pytest.raises(ValueError, match="no rank 'rank-XXX'"):
        unit.search("Node5", rank="rank-XXX")


def test_lca_of_mixed_depth_nodes(unit) -> None:
    lca = lambda *nodes: unit.lca(nodes).id  # noqa: E731
    assert lca("5.1", "5.2") == "4.4" and lca("4.1", "4.2", "4.3") == "2.1" and lca("4.1", "4.4", "4.3") == "1"
    assert lca("4.4", "3.4") == "3.4"  # a node and its ancestor
    assert lca("4.6") == "4.6" and lca("4.6", "5.1") == "1" and lca("5.2", "5.2") == "5.2"


def test_subset_ignores_unknown_ids_and_overlaps(unit) -> None:
    assert unit.subset(["4.5", "XXXX"]).stats()["nodes"] == 3 and unit.subset(["XXXX"]).stats()["nodes"] == 0
    few = unit.subset(["4.1", "5.1", "5.2"])
    assert few.stats()["nodes"] == 9 and sorted(ids(few["1"].leaves())) == ["4.1", "5.1", "5.2"]
    below = unit.subset(["XXXXX", "3.4"], descendants=True)
    assert below.stats()["nodes"] == 6 and ids(below["3.4"].lineage()) == ["1", "2.2", "3.4"] and sorted(ids(below["1"].leaves())) == ["5.1", "5.2"]  # ancestors stay, unlike multitax's filter
    assert unit.subset(["3.2", "4.4"], descendants=True).stats()["nodes"] == 10 and unit.subset(["3.2", "3.2", "4.2"]).stats()["nodes"] == 4


def test_prune_overlapping_ids_and_leaves(unit) -> None:
    assert unit.prune("XXX").stats()["nodes"] == 14 and unit.prune("1").stats()["nodes"] == 0
    leaf = unit.prune("4.6", keep=True)
    assert leaf.stats() == unit.stats() and unit.prune("4.6").stats()["nodes"] == 13
    for order in (["2.1", "3.2"], ["3.2", "2.1"]):  # the inner node is below the outer one, whatever the order
        gone = unit.prune(order)
        assert "3.2" not in gone and "2.1" not in gone and sorted(ids(gone["1"].leaves())) == ["4.5", "4.6", "5.1", "5.2"]


def test_prune_keep_with_nested_ids_keeps_only_the_outer_one(unit) -> None:
    pruned = unit.prune(["2.1", "3.2"], keep=True)  # multitax: 2.1 is a leaf, 3.2 is gone
    assert pruned["2.1"].leaves() == [pruned["2.1"]] and "3.2" not in pruned


def test_apply_defaults_and_removal_edge_cases(unit) -> None:
    grown = unit.apply(nodes=[{"id": "6.1", "parent": "5.3", "name": "Node6.1", "rank": "rank-6"}, {"id": "5.3", "parent": "4.4"}])  # a child before its parent
    assert (grown["5.3"].name, grown["5.3"].rank) == ("5.3", "no rank")  # the id names a node, no rank: "no rank"
    assert ids(grown["6.1"].lineage()) == ["1", "2.2", "3.4", "4.4", "5.3", "6.1"] and grown["6.1"].rank == "rank-6"
    assert grown.apply(nodes=[{"id": "5.1", "parent": "4.4"}]).stats() == grown.stats()  # an existing id: changed, here to what it is
    assert unit.apply(remove=["XXX"]).stats() == unit.stats()  # no such node: a warning, nothing to remove
    headless = unit.apply(nodes=[{"id": t.id, "parent": None} for t in unit["1"].children], remove=["1"])  # its children become roots: no tree-wide LCA, but every subtree is intact
    assert headless.stats()["nodes"] == 13 and headless["2.1"].parent is None and headless["4.6"].parent is None
    assert headless.lca(["4.1", "4.6"]) is None and headless.lca(["4.1", "4.2"]).id == "2.1"
    assert unit.apply(remove=["5.2"]).stats()["nodes"] == 13 and "5.2" not in unit.apply(remove=["5.2"])


def test_write_separators(unit, tmp_path: Path) -> None:
    out = tmp_path / "unit.csv"
    unit.write(str(out), ["id", "lineage", "children", "leaves"], sep=",", sep_multi="_")
    rows = {line.split(",")[0]: line.split(",") for line in out.read_text().splitlines()}
    assert rows["5.2"] == ["5.2", "1_2.2_3.4_4.4_5.2", "", "5.2"] and sorted(rows["2.2"][2].split("_")) == ["3.4", "4.5"]
    assert sorted(rows["2.2"][3].split("_")) == ["4.5", "5.1", "5.2"] and rows["1"][1] == "1"


def test_search_finds_ncbi_names_of_every_class(mt_ncbi) -> None:
    assert ids(mt_ncbi.search("Xylariaceae", match="exact")) == ["37990"]
    assert ids(mt_ncbi.search("mitosporic Xylariaceae", match="exact")) == ["37990"]  # an "includes" name
    assert ids(mt_ncbi.search("Xylariaceae sp.")) == ["363999"] and ids(mt_ncbi.search("Xylariaceae")) == ["37990", "363999"]
    assert ("Xylariaceae sp. 5129", "includes") in mt_ncbi["363999"].names and mt_ncbi["37990"].names[0] == ("Xylariaceae", "name")
    assert mt_ncbi.get("1235230").id == "459525" and mt_ncbi["459525"].rank == "species"  # a merged id


def test_translate_on_real_pair_lifts_unranked_leaves_and_reports_the_distribution(mt_ncbi, mt_gtdb) -> None:
    assert mt_ncbi["696749"].rank == "no rank" and mt_ncbi.translate("696749", mt_gtdb).id == "s__Saccharolobus solfataricus"
    assert mt_gtdb.translate("g__Paenibacillus", mt_ncbi, cap=False).id == "1406"  # the species holding its genome (the default of GTDB -> NCBI is cap) ...
    assert mt_gtdb.translate("g__Paenibacillus", mt_ncbi).id == "44249"
    assert mt_gtdb.translate("g__Paenibacillus", mt_ncbi, cap=True).id == "44249"  # ... or the genus, as multitax answers
    spread = mt_ncbi.translate("2", mt_gtdb, weight="genome", details=True)  # five species of two domains
    assert spread.taxon.id == "root" and spread.total == 5 and {w for _, w in spread.votes} == {1}
    assert mt_ncbi.translate("2", mt_gtdb, weight="genome", top=0.6).id == "d__Bacteria"  # multitax's top_perc
    assert mt_ncbi.translate("2", mt_gtdb, weight="genome", top=0.7).id == "root"  # Bacteria and Archaea both needed
    shared = mt_ncbi.translate("44249", mt_gtdb, details=True)  # taxid 1406 holds genomes of two GTDB species
    assert shared.taxon.id == "d__Bacteria" and {t.id for t, _ in shared.votes} == {"s__Escherichia coli", "s__Paenibacillus polymyxa"}


def test_translate_between_gtdb_releases(v1, v2) -> None:
    assert v1.translate("s__H", v2).id == "s__H"  # unchanged
    assert v1.translate("s__HH", v2).id == "s__HH new"  # renamed; a non-representative joining it changes nothing
    assert v1.translate("s__HHH", v2) is None  # its representative is no longer in v2
    assert v1.translate("g__GG", v2, cap=True).id == "g__GG new"  # a renamed genus, through its species
    split = v1.translate("g__GGG", v2, details=True)  # one genus split in two
    assert split.taxon.id == "f__F" and {t.id for t, _ in split.votes} == {"s__GGG 1 H", "s__GGG 2 H"}
    assert v1.translate("g__GGG", v2, top=0.5, cap=True).id == "g__GGG 1"  # the tie goes to the smaller id


# -- abstention ---------------------------------------------------------------


@pytest.fixture(scope="module")
def absrc(backend):
    return backend("absrc:t")


@pytest.fixture(scope="module")
def abdst(backend):
    return backend("abdst:t")


def test_without_abstention_placeholders_vote_against_the_lower_ranks(absrc, abdst) -> None:
    kw = {"ranks": GTDB_RANKS, "min_informative": False}  # False: plain voting
    assert absrc.translate("Sg1", abdst, **kw).id == "XF"  # 3 of 10 are in the genus
    assert absrc.translate("Sg2", abdst, **kw).id == "CC"  # the family has 6 of 8, the class all
    assert absrc.translate("So", abdst, **kw).id == "D2"  # 6 of 10 under the phylum


def test_plain_voting_is_the_default_of_unmeasured_conversions_and_top_has_no_abstention(absrc, abdst) -> None:
    kw = {"ranks": GTDB_RANKS}
    assert absrc.translate("Sg1", abdst, **kw).id == "XF" and absrc.translate("Sg1", abdst, min_informative=0.2, **kw).id == "AG"  # abstention is asked for
    assert absrc.translate("Sg1", abdst, top=0.9, **kw).id == absrc.translate("Sg1", abdst, top=0.9, min_informative=False, **kw).id  # top= has no abstention
    assert abdst.consensus({"A1": 1, "PX1": 1}, 0.5).id == "XF" and abdst.consensus({"A1": 1, "PX1": 1}, 0.5, min_informative=0.2).id == "A1"  # consensus: plain too
    assert abdst.lca(["A1", "PX1"]).id == "XF"  # the LCA is plain


def test_values_out_of_range_and_clashing_options_are_errors(abdst) -> None:
    votes = {"A1": 1, "A2": 1, "PX1": 1}
    for bad in (0, -0.5, 1.5, float("nan")):
        with pytest.raises(ValueError, match="threshold"):
            abdst.consensus(votes, bad)
        with pytest.raises(ValueError, match="top"):
            abdst.consensus(votes, top=bad)
    for bad in (-0.1, 1.1, True):
        with pytest.raises(ValueError, match="min_informative"):
            abdst.consensus(votes, min_informative=bad)
    with pytest.raises(ValueError, match="no abstention"):
        abdst.consensus(votes, top=0.9, min_informative=0.0)  # not silently ignored
    with pytest.raises(ValueError, match="not both"):
        abdst.consensus(votes, 0.9, top=0.9)
    with pytest.raises(ValueError, match="finite numbers"):
        abdst.consensus({"A1": 1, "A2": -1})
    with pytest.raises(ValueError, match="finite numbers"):
        abdst.consensus({"A1": float("inf")})
    assert abdst.consensus(votes, top=0.9, min_informative=False) is not None  # False is no abstention, so no clash
    assert abdst.consensus(votes, 1.0, min_informative=False).id == "XF"


def test_votes_of_weight_zero_do_not_vote_and_no_weight_is_no_answer(abdst) -> None:
    assert abdst.lca({"A1": 1, "r1": 0}).id == "A1"  # the vote of weight 0 is no vote, so it cannot widen the LCA
    for kw in ({}, {"threshold": 1.0}, {"threshold": 1.0, "min_informative": False}, {"min_informative": 0.0}, {"min_informative": 0.0, "threshold": 1.0}):
        assert abdst.consensus({"A1": 0, "A2": 0}, **kw) is None and abdst.consensus({}, **kw) is None, kw
    assert abdst.consensus({"A1": 2, "A2": 1, "nope": 5}).id == "AG"  # an id that is no node does not vote either


def test_votes_above_a_node_abstain_there_and_the_guard_keeps_thin_evidence_out(absrc, abdst) -> None:
    kw = {"ranks": GTDB_RANKS}
    assert absrc.translate("Sg1", abdst, min_informative=0.2, **kw).id == "AG"  # g__Arenimonas: the 7 placeholders say nothing below the family
    assert absrc.translate("Sg1", abdst, min_informative=0.3, **kw).id == "AG" and absrc.translate("Sg1", abdst, min_informative=0.31, **kw).id == "XF"  # 3 of 10 informative
    assert absrc.translate("Sg2", abdst, min_informative=0.2, **kw).id == "RG"  # g__Ruminococcoides, not the class
    assert absrc.translate("So", abdst, min_informative=0.5, **kw).id == "AP"  # o__Aenigmatarchaeales: the phylum, not the domain
    assert absrc.translate("So", abdst, min_informative=0.7, **kw).id == "D2"  # only 6 of 10 informative at the phylum
    assert absrc.translate("Sg1", abdst, threshold=0.5, min_informative=0.0, **kw).id == "AG" and absrc.translate("Sg1", abdst, weight="genome", min_informative=0.0, **kw).id == "AG"


def test_a_vote_in_another_branch_still_counts_against(abdst) -> None:
    votes = {"A1": 3, "A2": 3, "A3": 2, "St1": 2, "PX1": 5}  # St1 is a sibling genus: against Arenimonas; the family vote abstains
    assert abdst.consensus(votes, 0.5, min_informative=0.0).id == "AG"  # 8 of the 10 that do not abstain at the genus
    assert abdst.consensus(votes, 0.9, min_informative=0.0).id == "XF"  # 8 of 10 is not 0.9
    thin = {"A1": 1, "A2": 1, "PX1": 98}
    assert abdst.consensus(thin, 0.9, min_informative=0.0).id == "AG" and abdst.consensus(thin, 0.9, min_informative=0.05).id == "XF"
    assert abdst.consensus(thin, 0.9, formal=True, min_informative=False).id == "XF"  # plain voting: the placeholder (98 of 100) is the answer, lifted by formal
    assert abdst.consensus(thin, 0.9, min_informative=0.2).id == "XF"  # the guard: 2 of 100 are informative at the genus
    assert abdst.consensus(thin, 0.9).id == "PX1"  # plain voting is the default of consensus: the placeholder itself holds 98 of 100


def test_abstention_details_and_options(absrc, abdst) -> None:
    placement = absrc.translate("Sg1", abdst, min_informative=0.2, details=True)
    assert placement.taxon.id == "AG" and (placement.support, placement.total, placement.abstained) == (3, 3, 7) and placement.share == 1
    assert sum(w for _, w in placement.votes) == 10 and {t.id for t, _ in placement.votes} == {"A1", "A2", "A3", "XF"}  # informal votes are lifted to the family
    plain = absrc.translate("Sg1", abdst, min_informative=False, details=True)
    assert plain.taxon.id == "XF" and plain.abstained == 0 and plain.total == 10 and {t.id for t, _ in plain.votes} >= {"PX1", "PX2"}
    assert abdst.consensus({"A1": 1, "PX1": 1}, min_informative=0.5, details=True).abstained == 1  # at the genus the family vote abstains
    with pytest.raises(ValueError, match="no abstention"):
        abdst.consensus({"A1": 1, "PX1": 1}, top=0.9, min_informative=0.1, ranks=GTDB_RANKS)  # top= has no abstention: not silently ignored
    lost = abdst.consensus({"A1": 3, "PD1": 2, "nope": 7, "r1": 0}, min_informative=0.0, ranks=["genus"], details=True)  # PD1 has no genus above it
    assert lost.taxon.id == "AG" and (lost.support, lost.total, lost.abstained, lost.unplaced) == (3, 3, 0, 2)  # no weight is lost: 3 + 0 + 2 are the votes cast
    assert {t.id for t, _ in lost.votes} == {"AG"}  # (unknown ids and weight 0 do not vote)
    assert abdst.consensus({"A1": 1, "r1": 1}, 1.0, min_informative=0.0).id == "D1"  # strict: the votes agree on the domain only
    assert abdst.consensus({"A1": 1, "PX1": 1}, 1.0, min_informative=0.0).id == "A1"  # strict, and the family vote abstains


# -- defaults per conversion, ladders --------------------------------------------


def test_defaults_come_from_the_table_by_conversion(absrc, abdst, gtdb, ncbi_linked, monkeypatch) -> None:
    from omnitax import core

    assert gtdb.defaults_for(ncbi_linked) == core.Defaults(0.9, 0.3, GTDB_RANKS, True, True)  # measured: experiments/gtdb_to_ncbi/translate_weights.py, with its ladder and exclusion
    assert core.Defaults(0.9, False, None, False) == core.FALLBACK  # plain voting, no ladder, nothing excluded, no cap
    assert gtdb.defaults_for(gtdb) == core.Defaults(0.8, False, None, False, True)  # one GTDB release into another: experiments/gtdb_release_to_release
    assert ncbi_linked.defaults_for(gtdb) == core.FALLBACK and absrc.defaults_for(abdst) == core.FALLBACK
    assert absrc.translate("Sg1", abdst).id == "XF"  # unmeasured: plain voting, the genus holds 3 of 10
    monkeypatch.setitem(core.DEFAULTS, ("absrc", "abdst"), core.Defaults(0.5, 0.2, GTDB_RANKS))  # an entry for this pair: 0.5, abstention, a ladder
    assert absrc.defaults_for(abdst) == core.Defaults(0.5, 0.2, GTDB_RANKS)
    assert absrc.translate("Sg1", abdst).id == "AG"  # the table's rule: informal species lifted to the family, abstaining under it
    assert absrc.translate("Sg1", abdst, min_informative=False).id == "XF"  # what is asked wins over the table (the ladder stays)
    assert absrc.translate("Sg1", abdst, ranks=()).id == "AG" and absrc.translate("Sg1", abdst, ranks=(), details=True).unplaced == 0  # a ladder is off with ()
    assert absrc.translate("Sg1", abdst, threshold=0.9, min_informative=False).id == "XF"
    assert absrc.translate("Sg1", abdst, top=0.9).id == "XF"
    monkeypatch.setitem(core.DEFAULTS, ("absrc", "abdst"), core.Defaults(0.9, False, ("domain", "phylum", "class", "family"), True))  # a ladder without genus; the exclusion of the target's own list
    assert absrc.translate("Sg1", abdst).id == "XF" and absrc.translate("Sg1", abdst, ranks=GTDB_RANKS).id == "XF"
    assert absrc.translate("Sg1", abdst, ranks=GTDB_RANKS, min_informative=0.2).id == "AG"
    assert abdst.consensus({"A1": 1, "PX1": 1}, 0.5).id == "XF"  # consensus uses FALLBACK, whatever the table says


def test_cap_comes_from_the_conversion_and_can_be_turned_off(src, dst, monkeypatch) -> None:
    from omnitax import core

    plain = src.translate("G", dst, weight="genome", threshold=0.5)
    capped = src.translate("G", dst, weight="genome", threshold=0.5, cap=True)
    assert plain.id != capped.id  # the data tell the two apart
    monkeypatch.setitem(core.DEFAULTS, (src.kind, dst.kind), core.Defaults(0.5, False, None, False, True))
    assert src.translate("G", dst, weight="genome").id == capped.id  # cap=None: the conversion's default, here on
    assert src.translate("G", dst, weight="genome", cap=False).id == plain.id  # False turns it off
    assert src.translate("G", dst, weight="genome", cap=GTDB_RANKS).id == capped.id  # a ladder is an explicit cap


def test_cap_uses_a_ladder_you_give(src, dst) -> None:
    base = {"weight": "genome", "threshold": 0.5}
    assert src.translate("G", dst, cap=True, **base).id == "G2" and src.translate("G", dst, cap=GTDB_RANKS, **base).id == "G2"
    assert src.translate("G", dst, cap=("domain", "family", "species"), **base).id == "F2"  # genus is not on this ladder: G counts as its family
    assert src.translate("G", dst, cap=("domain", "family"), **base).id == "T1"  # the result is a family on this ladder too: not finer, no cap
    assert src.translate("G", dst, cap=("domain", "genus", "species"), **base).id == "G2"
    assert src.translate("G", dst, cap=("class",), **base).id == "T1"  # nothing of the lineages on the ladder: no cap


# -- links of other kinds: the ids of a taxonomy, sequence accessions --------------


@pytest.fixture(scope="module")
def ott(backend):
    return backend("ott:t")


@pytest.fixture(scope="module")
def ncbi_cur(backend):
    return backend("ncbi:current")


def test_every_taxonomy_carries_its_own_ids_as_implicit_links(ott, ncbi_cur, ncbi_linked) -> None:
    from omnitax.core import IMPLICIT

    assert ncbi_cur.link_kinds == ("ncbi",) and ncbi_linked.link_kinds == ("genome", "ncbi") and ott.link_kinds == ("ncbi", "ott")
    merged = ncbi_cur.link("12", "ncbi")  # 12 was merged into 562
    assert merged.taxon.id == "562" and merged.source == IMPLICIT and merged.kind == "ncbi" and merged.key == "12"
    assert ncbi_cur.link("nope", "ncbi") is None and set(ncbi_cur.links(["562", "nope", "564"], "ncbi")) == {"562", "564"}
    assert set(ncbi_cur.links((k for k in ["562", "nope", "564"]), "ncbi")) == {"562", "564"}  # keys from a generator
    stored = ott.link("12", "ncbi")  # an OTT node that carries the taxid
    assert stored.taxon.id == "O4" and stored.source == "ott:t/ncbi" and ott.link("562", "ncbi").taxon.id == "O3"
    assert ott.links(["O3"], "ott")["O3"].taxon.id == "O3"  # and its own ids
    assert ott.link("562", "genome") is None and ncbi_cur.link("562", "genome") is None  # no links of that kind


def test_translate_through_the_ids_of_a_taxonomy_both_ways(ott, ncbi_cur) -> None:
    assert ott.translate("O2", ncbi_cur).id == "561"  # 562 (twice: 562 and the merged 12), 564, and the informal 999, all below Escherichia
    assert ott.translate("O3", ncbi_cur).id == "562" and ott.translate("O4", ncbi_cur).id == "562"  # the merged taxid reaches its current node
    assert ncbi_cur.translate("561", ott).id == "O2" and ncbi_cur.translate("562", ott).id == "O3"
    assert ncbi_cur.translate("2", ott).id == "O2"  # the bacteria that OTT has are all in its genus
    placement = ott.translate("O2", ncbi_cur, details=True, min_informative=False)
    assert placement.taxon.id == "561" and placement.total == 4 and {t.id for t, _ in placement.votes} == {"562", "564", "999"}  # four nodes, one key each
    assert ott.translate("O2", ncbi_cur, via="ncbi").id == "561" and ott.translate("O2", ncbi_cur, via=["ncbi"], weight="genome").id == "561"
    with pytest.raises(ValueError, match="share no links of kind genome"):
        ott.translate("O2", ncbi_cur, via="genome")
    assert ott.defaults_for(ncbi_cur) == ncbi_cur.defaults_for(ott)


def test_translate_through_sequence_accessions_with_and_without_regions(backend) -> None:
    slv, slvn = backend("slv:t"), backend("slvn:t")
    assert slv.link("AB000278", "seq").taxon.id == "S2" and slv.link("AB000278.9.9", "seq").taxon.id == "S2"  # an accession finds its region, so does another region
    assert slvn.link("CP001251.1.1000", "seq").taxon.id == "N6" and slvn.link("CP001251", "seq").taxon.id == "N6"
    assert slv.translate("S2", slvn).id == "N2"  # its two sequences sit in two species of one genus
    assert slv.translate("S3", slvn).id == "N6"  # CP001251 (no region) finds CP001251.5.1000, AB000001.1.500 finds AB000001
    assert slvn.translate("N2", slv).id == "S2" and slvn.translate("N6", slv).id == "S3" and slv.translate("S1", slvn).id == "N1"
    assert slv.translate("S2", slvn, via="seq").id == "N2" and slv.link_kinds == ("seq", "slv")


# -- review round: gaps ---------------------------------------------------------------


def test_no_classes_is_no_filter_on_every_store(backend) -> None:
    ncbi = backend("ncbi:current")
    assert [t.id for t in ncbi.search("escherichia", classes=[])] == [t.id for t in ncbi.search("escherichia")] and ncbi.search("escherichia")  # a server used to refuse it


def test_the_own_kind_of_a_taxonomy_has_no_sources_and_no_gca_gcf(backend) -> None:
    ncbi = backend("ncbi:current")
    assert ncbi.links(["12"], "ncbi")["12"].taxon.id == "562"
    with pytest.raises(ValueError, match="own kind"):
        ncbi.links(["12"], "ncbi", sources="x")
    with pytest.raises(ValueError, match="own kind"):
        ncbi.link("12", "ncbi", gca_gcf=True)


def test_a_threshold_of_one_with_abstention_is_not_the_strict_lca() -> None:
    from omnitax.consensus import decide
    from omnitax.store import Rec

    root, a, x = Rec("r", None, "no rank", "r"), Rec("a", "r", "genus", "a"), Rec("x", "a", "species", "x")
    votes = [([root, a, x], 1.0), ([root, a], 1.0)]  # one vote on the species, one that only says its genus
    assert decide(votes, 1.0, None) == "a"  # the strict LCA
    assert decide(votes, 1.0, None, min_informative=0.0) == "x"  # the genus vote abstains below its node: nobody contradicts the species
    assert decide(votes, 1.0, None, min_informative=0.9) == "a"  # but only 0.5 of the weight is informative at x: the guard stops it
