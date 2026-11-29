"""NCBI-style taxdumps: TaxonKit's ids, writing any taxonomy (on every store), and reading dumps back."""

from __future__ import annotations

from pathlib import Path

import pytest

import omnitax
from omnitax import cli, taxdump
from omnitax.store import Rec, Rows
from omnitax.taxdump import Assigner, taxid_hash, xxh64


def dmp(path: Path) -> list[list[str]]:
    """The rows of a ``.dmp`` file."""
    return [line.removesuffix("\t|").split("\t|\t") for line in path.read_text().splitlines()]


def mapping(path: Path) -> dict[str, str]:
    return dict(line.split("\t") for line in path.read_text().splitlines())


# -- the ids ----------------------------------------------------------------------


@pytest.mark.parametrize(("data", "digest"), [(b"", 0xEF46DB3751D8E999), (b"a", 0xD24EC4F1A98C6E5B), (b"abc", 0x44BC2CF5AD770999), (b"Nobody inspects the spammish repetition", 0xFBCEA83C8A378BF1)])
def test_xxh64_in_pure_python(data, digest, monkeypatch) -> None:
    monkeypatch.setattr(taxdump, "_xxh64", None)  # the package is optional
    assert xxh64(data) == digest


def test_the_pure_implementation_agrees_with_the_package(monkeypatch) -> None:
    package = pytest.importorskip("xxhash")
    monkeypatch.setattr(taxdump, "_xxh64", None)
    for n in (0, 1, 3, 7, 8, 15, 31, 32, 33, 63, 64, 100, 257):
        data = bytes((i * 31 + n) % 256 for i in range(n))
        assert xxh64(data) == package.xxh64_intdigest(data)


def test_taxids_are_those_of_gtdb_taxdump() -> None:
    assert taxid_hash("species", "Escherichia coli") == 599451526  # gtdb-taxdump's README
    assert [taxid_hash("species", f"Escherichia {s}") for s in ("boydii", "sp005843885", "ruysiae")] == [112091539, 300575795, 1083756244]
    assert taxid_hash("no rank", "013185635") == 169219442  # a genome: its assembly number
    assert taxid_hash("species", "ESCHERICHIA COLI") == 599451526  # the name is lower-cased, the rank is not


def test_a_taxid_taken_by_another_name_or_the_same_name_under_another_parent_moves_on(monkeypatch) -> None:
    monkeypatch.setattr(taxdump, "taxid_hash", lambda rank, name: {"x": 5, "y": 5, "z": 7, "h": 200}.get(name, 100))
    ids = Assigner()
    assert ids.add([("genus", "g"), ("species", "x")]) == [100, 5]
    assert ids.add([("genus", "g"), ("species", "y")]) == [100, 6]  # the hash of y is taken by x
    assert ids.add([("genus", "g"), ("species", "x")]) == [100, 5]  # a record seen again gets what it got
    assert ids.collisions == 1
    assert ids.add([("genus", "h"), ("species", "z")]) == [200, 7]
    assert ids.add([("genus", "h"), ("species", "x")]) == [200, 8]  # the same name under another parent is another taxon (6 and 7 are taken)
    assert ids.collisions == 4 and ids.parent[100] == 1 and ids.parent[6] == 100 and ids.rank[6] == "species"


# -- writing: ids that are not numbers (GTDB) ------------------------------------------


def test_a_gtdb_taxonomy_as_a_taxdump(backend, tmp_path) -> None:
    gtdb = backend("gtdb:232")
    summary = gtdb.write_taxdump(tmp_path)
    genomes = sum(s.links for s in gtdb.link_sources.values())
    assert summary["ids"] == "hash" and summary["map"] == genomes
    nodes, names = {r[0]: r for r in dmp(tmp_path / "nodes.dmp")}, {r[0]: r[1] for r in dmp(tmp_path / "names.dmp")}
    assert nodes["1"][:3] == ["1", "1", "no rank"] and names["1"] == "root"
    coli = str(taxid_hash("species", "Escherichia coli"))
    assert names[coli] == "Escherichia coli" and nodes[coli][2] == "species" and names[nodes[coli][1]] == "Escherichia"
    bacteria = nodes[str(taxid_hash("superkingdom", "Bacteria"))]  # the domain is written as TaxonKit writes it
    assert bacteria[1:3] == ["1", "superkingdom"]
    # a genome is a no-rank node under its species, named by its assembly number, with TaxonKit's constants; the map has its taxid, as gtdb-taxdump's
    genome = str(taxid_hash("no rank", "000005845"))
    assert f"{genome}\t|\t{coli}\t|\tno rank\t|\tXX\t|\t0\t|\t1\t|\t11\t|\t1\t|\t0\t|\t1\t|\t1\t|\t0\t|\t\t|" in (tmp_path / "nodes.dmp").read_text().splitlines()
    assert names[genome] == "000005845" and mapping(tmp_path / "taxid.map")["GCF_000005845.2"] == genome
    assert len(nodes) == gtdb.stats()["nodes"] + genomes  # the synthetic root is the root 1


def test_genome_nodes_are_optional_and_the_map_then_has_the_species(backend, tmp_path) -> None:
    backend("gtdb:232").write_taxdump(tmp_path, genome_nodes=False)
    assert mapping(tmp_path / "taxid.map")["GCF_000005845.2"] == str(taxid_hash("species", "Escherichia coli"))
    assert not any(row[2] == "no rank" for row in dmp(tmp_path / "nodes.dmp")[1:])


def test_a_hashed_taxdump_read_back_has_the_genomes_as_nodes(backend, tmp_path) -> None:
    gtdb = backend("gtdb:232")
    gtdb.write_taxdump(tmp_path)
    back = omnitax.load("taxdump", "t", files=[tmp_path])
    for accession in ("GCF_000005845.2", "GCA_000000001.1"):
        was, now = gtdb.link(accession), back.link(accession)
        assert now.source == "taxid.map" and now.taxon.name == accession[4:-2] and now.taxon.rank == "no rank"
        assert now.taxon.parent.name == was.taxon.name  # the species it was linked to
        assert [t.name for t in now.taxon.lineage()][1:-1] == [t.name for t in was.taxon.lineage()][1:]  # below the root 1
    assert back["1"].name == "root" and back.stats()["nodes"] == gtdb.stats()["nodes"] + sum(s.links for s in gtdb.link_sources.values())


# -- writing: numbers stay (NCBI) -----------------------------------------------------


def test_ncbi_ids_stay_and_the_dump_reads_back_the_same(backend, tmp_path) -> None:
    ncbi = backend("ncbi:linked")
    summary = ncbi.write_taxdump(tmp_path)
    assert summary["ids"] == "keep" and summary["merged"] and summary["deleted"]
    back = omnitax.load("taxdump", "t", files=[tmp_path])

    def tree(taxonomy):
        return sorted((r.id, r.parent, r.rank, r.name, tuple(sorted(r.attrs.items()))) for r in taxonomy.store.rows().nodes)

    assert tree(back) == tree(ncbi)  # the tree, the names, the attributes of the nodes (divisions, genetic codes, informal species)
    assert sorted(back.store.rows().names) == sorted(ncbi.store.rows().names)  # synonyms, common names, unique names
    assert sorted(back.store.rows().aliases, key=str) == sorted(ncbi.store.rows().aliases, key=str)  # merged.dmp and delnodes.dmp
    assert back["12"].id == "562" and back.get("777") is None
    assert sorted((g.key, g.node) for g in back.store.rows().links) == sorted((g.key, g.node) for g in ncbi.store.rows().links)  # taxid.map: the genome links
    assert back.link("GCF_000005845.2").taxon.id == ncbi.link("GCF_000005845.2").taxon.id


def test_ids_are_kept_or_hashed_as_asked(backend, tmp_path) -> None:
    ncbi = backend("ncbi:current")
    assert ncbi.write_taxdump(tmp_path / "hash", ids="hash")["ids"] == "hash"  # a numeric taxonomy can be hashed too
    names = {r[0]: r[1] for r in dmp(tmp_path / "hash" / "names.dmp") if r[3] == "scientific name"}
    assert names[str(taxid_hash("species", "Escherichia coli"))] == "Escherichia coli" and "562" not in names
    kept = ncbi.write_taxdump(tmp_path / "keep", ids="keep")
    others = lambda where: sorted(r[1:] for r in dmp(tmp_path / where / "names.dmp") if r[3] != "scientific name")  # noqa: E731
    assert others("hash") == others("keep") != [] and kept["names"] == ncbi.write_taxdump(tmp_path / "again", ids="hash")["names"]  # the synonyms and the like are written either way
    with pytest.raises(ValueError, match="ids are not numbers"):
        backend("gtdb:232").write_taxdump(tmp_path / "x", ids="keep")
    with pytest.raises(ValueError, match="need ids='hash'"):
        ncbi.write_taxdump(tmp_path / "y", ids="keep", genome_nodes=True)
    with pytest.raises(ValueError, match="auto, keep or hash"):
        ncbi.write_taxdump(tmp_path / "z", ids="no")


def test_a_taxdump_read_and_hashed_again_has_the_ids_it_had(tmp_path) -> None:
    """The recipe on a dump made by the recipe gives its ids (on ICTV's real dump too: 20 850 of 20 850 nodes)."""
    tree = omnitax.Taxonomy.build(
        Rows([Rec("a", None, "realm", "Riboviria"), Rec("b", "a", "kingdom", "Orthornavirae"), Rec("c", "b", "genus", "Alphavirus"), Rec("d", "c", "species", "Alphavirus one"), Rec("e", "b", "genus", "Betavirus"), Rec("f", "e", "species", "Alphavirus one")]),
        "custom",
        "t",
    )
    tree.write_taxdump(tmp_path / "one")
    back = omnitax.load("taxdump", "t", files=[tmp_path / "one"])
    back.write_taxdump(tmp_path / "two", ids="hash")
    for name in ("nodes.dmp", "names.dmp"):
        assert (tmp_path / "one" / name).read_text() == (tmp_path / "two" / name).read_text()
    same = [r.id for r in back.store.rows().nodes if r.name == "Alphavirus one"]
    assert len(same) == 2 and len(set(same)) == 2 and back.stats()["nodes"] == 7  # one name under two parents: two taxa, and the root 1


def test_aliases_with_numbers_become_merged_and_deleted(tmp_path) -> None:
    tree = omnitax.Taxonomy.build(Rows([Rec("a", None, "domain", "A"), Rec("b", "a", "species", "B")], aliases=[("5", "b"), ("6", None), ("old", "b")]), "custom", "t")
    summary = tree.write_taxdump(tmp_path)
    assert summary["merged"] == 1 and summary["deleted"] == 1  # "old" has no number to write
    assert (tmp_path / "merged.dmp").read_text().splitlines() == [f"5\t|\t{taxid_hash('species', 'B')}\t|"] and (tmp_path / "delnodes.dmp").read_text().splitlines() == ["6\t|"]


# -- reading -----------------------------------------------------------------------


def test_a_dump_needs_only_nodes_and_names_and_a_map_of_several_taxids_makes_more_sources(tmp_path) -> None:
    (tmp_path / "nodes.dmp").write_text("1\t|\t1\t|\tno rank\t|\n10\t|\t1\t|\tgenus\t|\n11\t|\t10\t|\tspecies\t|\n")
    (tmp_path / "names.dmp").write_text("1\t|\troot\t|\t\t|\tscientific name\t|\n10\t|\tG\t|\t\t|\tscientific name\t|\n11\t|\tG s\t|\t\t|\tscientific name\t|\n")
    (tmp_path / "taxid.map").write_text("GCF_1.1\t11\nGCF_2.1\t10,11\n")
    tax = omnitax.load("taxdump", "t", files=[tmp_path])
    assert tax["11"].name == "G s" and tax.link("GCF_1.1").taxon.id == "11"
    assert list(tax.link_sources) == ["taxid.map", "taxid.map/2"] and tax.link("GCF_2.1") is None  # the sources disagree
    assert tax.link("GCF_2.1", sources="taxid.map").taxon.id == "10" and tax.link("GCF_2.1", sources="taxid.map/2").taxon.id == "11"
    assert omnitax.load("taxdump", "t", files=[tmp_path / "nodes.dmp", tmp_path / "names.dmp"]).link_sources == {}


# -- the command ------------------------------------------------------------------------


def test_the_command(ncbi_file, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("OMNITAX_DB", str(ncbi_file))
    assert cli.main(["export-taxdump", str(tmp_path / "g"), "-t", "gtdb:232", "--no-genome-nodes", "--rank", "domain=kingdom"]) == 0
    assert any(row[2] == "kingdom" for row in dmp(tmp_path / "g" / "nodes.dmp")) and "taxdump of" in capsys.readouterr().err
    assert cli.main(["export-taxdump", str(tmp_path / "n"), "-t", "ncbi:linked", "--source", "gtdb:232"]) == 0 and (tmp_path / "n" / "taxid.map").exists()
    assert cli.main(["export-taxdump", str(tmp_path / "e"), "-t", "ncbi:current", "--rank", "nope"]) == 1


# -- a root that is not 1 while a node 1 exists ---------------------------------------


def _zero_one(tmp_path: Path) -> omnitax.Taxonomy:
    table = tmp_path / "n.tsv"
    table.write_text("0\t\tno rank\ttop\n1\t0\tgenus\tOne\n2\t1\tspecies\tTwo\n")
    return omnitax.load("custom", files=[table])


def test_a_node_1_below_another_root_makes_no_cycle(tmp_path, caplog) -> None:
    tax = _zero_one(tmp_path)
    with caplog.at_level("WARNING", logger="omnitax"):
        summary = tax.write_taxdump(tmp_path / "dump")  # auto: the ids are made as TaxonKit does, as 1 is taken
    assert summary["ids"] == "hash" and "not the root" in caplog.text
    back = omnitax.load("taxdump", files=[tmp_path / "dump"])
    assert [t.name for t in back[next(t.id for t in back.search("Two", match="exact"))].lineage()] == ["root", "top", "One", "Two"]
    with pytest.raises(ValueError, match="ids='keep' cannot be"):
        tax.write_taxdump(tmp_path / "keep", ids="keep")


def test_a_node_1_that_is_a_root_keeps_the_ids(tmp_path) -> None:
    table = tmp_path / "n.tsv"
    table.write_text("1\t\tno rank\ttop\n2\t1\tgenus\tOne\n3\t\tno rank\tOther top\n")
    summary = omnitax.load("custom", files=[table]).write_taxdump(tmp_path / "dump")
    assert summary["ids"] == "keep"
    assert {row[0]: row[1] for row in dmp(tmp_path / "dump" / "nodes.dmp")} == {"1": "1", "2": "1", "3": "1"}
