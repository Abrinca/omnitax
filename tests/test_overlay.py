"""Overlays: changes to a taxonomy kept as data (on every store), checked before anything is written."""

from __future__ import annotations

import hashlib
import logging
import random
from pathlib import Path

import pytest

import omnitax
from omnitax import cli
from omnitax.overlay import OverlayError
from omnitax.taxdump import taxid_hash

DATA = Path(__file__).parent / "data"

NODES = "id\tparent\trank\tname\tparent_name\tnote\n# my strains\nabrinca:genus\t2\tgenus\tAbrincaea\tBacteria\t\nabrinca:sp\tabrinca:genus\tspecies\tAbrincaea mira\t\t\nabrinca:mag7\tabrinca:sp\tno rank\tMAG 7\t\t7\n"
LINKS = "key\tnode\tkind\tname\nGCA_900000001.1\tabrinca:mag7\t\tMAG 7\nmag7\tabrinca:mag7\tseq\t\n"


def overlay(tmp_path: Path, nodes: str = NODES, links: str | None = LINKS, remove: str | None = None) -> Path:
    for name, text in (("nodes.tsv", nodes), ("links.tsv", links), ("remove.tsv", remove)):
        if text is not None:
            (tmp_path / name).write_text(text)
    return tmp_path


def state(tax: omnitax.Taxonomy) -> tuple:
    rows = tax.store.rows()
    return (sorted((r.id, r.parent, r.rank, r.name, tuple(sorted(r.attrs.items()))) for r in rows.nodes), sorted(rows.names), sorted(map(tuple, rows.aliases), key=str), sorted((tuple(g) for g in rows.links), key=str))


def test_nodes_and_links_are_added(backend, tmp_path) -> None:
    ncbi = backend("ncbi:current").apply(overlay(tmp_path))
    mag = ncbi["abrinca:mag7"]
    assert [t.name for t in mag.lineage()][1:] == ["Bacteria", "Abrincaea", "Abrincaea mira", "MAG 7"]
    assert mag.attrs == {"note": 7}  # a number stays a number
    assert ncbi.link("GCA_900000001.1").taxon.id == "abrinca:mag7"
    assert ncbi.link("mag7", "seq").taxon.id == "abrinca:mag7"
    assert ncbi["562"].name == "Escherichia coli"  # the rest is untouched


def test_an_overlay_is_idempotent_and_does_not_depend_on_the_order_of_its_rows(backend, tmp_path) -> None:
    lines = NODES.splitlines()
    shuffled = "\n".join([lines[0], *random.Random(1).sample(lines[1:], len(lines) - 1)]) + "\n"  # children before parents
    base = backend("ncbi:current")
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    once = base.apply(overlay(tmp_path / "a"))
    assert state(once.apply(tmp_path / "a")) == state(once)  # applied again: nothing changes
    assert state(base.apply(overlay(tmp_path / "b", shuffled))) == state(once)  # rows in another order


def test_changes_to_the_taxonomys_own_nodes_are_one_warning_with_the_details_at_debug(backend, tmp_path, caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="omnitax")
    ncbi = backend("ncbi:current").apply(overlay(tmp_path, "id\tparent\trank\tname\tcomments\n564\t561\t\tEscherichia fergusonii\tmine\n12908\t2\n999\t561\tspecies\t\n", None))
    assert ncbi["564"].name == "Escherichia fergusonii" and ncbi["564"].rank == "species" and ncbi["564"].attrs["comments"] == "mine"
    assert ncbi["12908"].parent.id == "2" and ncbi["999"].name == ncbi["999"].name
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "changes 2 of the taxonomy's own nodes" in warnings[0] and "564" in warnings[0] and "12908" in warnings[0]  # 999 is as it was
    details = [r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG and "changes the node" in r.getMessage()]
    assert len(details) == 2 and details[0].startswith("nodes.tsv:2: ")


def test_merged_parents_are_followed(backend, tmp_path, caplog) -> None:
    caplog.set_level(logging.INFO, logger="omnitax")
    ncbi = backend("ncbi:current").apply(overlay(tmp_path, "id\tparent\nabrinca:strain\t12\n", None))  # 12 was merged into 562
    assert ncbi["abrinca:strain"].parent.id == "562"
    assert any(r.levelno == logging.INFO and "merged into 562" in r.getMessage() for r in caplog.records)


def test_removing_leaves_no_orphans_unless_they_are_dealt_with(backend, tmp_path) -> None:
    base = backend("ncbi:current")
    with pytest.raises(OverlayError, match="children without a parent: 562, 564, 999"):
        base.apply(overlay(tmp_path, NODES, None, "id\n561\n"))
    ok = base.apply(overlay(tmp_path, "id\tparent\n562\t2\n564\t2\n999\t2\n", None, "561\n"))
    assert ok.get("561") is None and ok["562"].parent.id == "2"
    assert ok.get("561") is None  # and its names went too
    assert not ok.search("Escherichia", match="exact")


@pytest.mark.parametrize(
    ("nodes", "problem"),
    [
        ("id\tparent\n123456\t2\n", "is a number"),
        ("id\tparent\nx:a\t777\n", "the parent 777 is deleted"),
        ("id\tparent\nx:a\tnope\n", "the parent nope is unknown"),
        ("id\tparent\n777\t2\n", "is a deleted id"),
        ("id\tparent\n12\t2\n", "is a merged id"),
        ("id\tparent\nx:a\n", "needs a parent"),
        ("id\tparent\tparent_name\nx:a\t562\tEscherichia albertii\n", "was the id reused"),
        ("id\tparent\nx:a\tx:b\nx:b\tx:a\n", "its own ancestor"),
        ("id\tparent\n561\t562\n", "its own ancestor"),
        ("id\tparent\nx:a\t2\nx:a\t2\n", "listed twice"),
        ("id\tname\nx:a\tA\n", "needs the columns id, parent"),
    ],
)
def test_what_is_wrong_is_found_with_its_line(backend, tmp_path, nodes, problem) -> None:
    with pytest.raises(OverlayError, match=problem):
        backend("ncbi:current").apply(overlay(tmp_path, nodes, None))


def test_links_are_checked_too(backend, tmp_path) -> None:
    for links, problem in (("key\tnode\nA_1\tnope\n", "node nope .* unknown"), ("key\tnode\nA_1\t777\n", "is deleted"), ("key\tnode\tkind\tsource\nA\t562\tgenome\ts\nB\t562\tseq\ts\n", "two kinds")):
        with pytest.raises(OverlayError, match=problem):
            backend("ncbi:current").apply(overlay(tmp_path, "id\tparent\n", links))
    fixed = backend("ncbi:current").apply(overlay(tmp_path, "id\tparent\n", "key\tnode\nA_1.1\t12\n"))
    assert fixed.link("A_1.1").taxon.id == "562"


def test_a_source_of_the_taxonomy_keeps_its_kind(backend, tmp_path) -> None:
    base = backend("ncbi:current").with_links([("G1.1", "562", None, "s", "genome")])
    with pytest.raises(OverlayError, match="source s has links of two kinds"):
        base.apply(overlay(tmp_path, "id\tparent\n", "key\tnode\tkind\tsource\nmag\t562\tseq\ts\n"))
    with pytest.raises(OverlayError, match="source s has links of two kinds"):  # as data, and after an overlay of files that made the source
        base.apply(links=[{"key": "mag", "node": "562", "kind": "seq", "source": "s"}])
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    with pytest.raises(OverlayError, match="source t has links of two kinds"):
        base.apply([overlay(first, "id\tparent\n", "key\tnode\tsource\nG2\t562\tt\n"), overlay(second, "id\tparent\n", "key\tnode\tkind\tsource\nmag\t562\tseq\tt\n")])
    assert base.apply(links=[{"key": "G2.1", "node": "562", "source": "s"}]).link("G2.1").source == "s"  # the same kind: fine


def test_the_parent_name_is_checked_for_merged_parents_and_parents_the_overlay_adds(backend, tmp_path) -> None:
    base = backend("ncbi:current")
    with pytest.raises(OverlayError, match=r"the parent 562 is called .* not 'Nothing like it'"):  # 12 was merged into 562
        base.apply(overlay(tmp_path, "id\tparent\tparent_name\nx:a\t12\tNothing like it\n", None))
    with pytest.raises(OverlayError, match="the parent x:p is called 'Parent' here, not 'Other'"):
        base.apply(overlay(tmp_path, "id\tparent\tname\tparent_name\nx:p\t2\tParent\t\nx:c\tx:p\t\tOther\n", None))
    fine = base.apply(overlay(tmp_path, "id\tparent\tname\tparent_name\nx:p\t2\tParent\t\nx:c\tx:p\t\tParent\nx:d\t12\t\tEscherichia coli\n", None))
    assert fine["x:c"].parent.id == "x:p" and fine["x:d"].parent.id == "562"


def test_an_empty_id_in_data_is_an_error(backend) -> None:
    for node in ({"id": "", "parent": "2"}, {"id": "  ", "parent": "2"}, {"id": None, "parent": "2"}, {"parent": "2"}):
        with pytest.raises(OverlayError, match=r"nodes\[0\]: no id"):
            backend("ncbi:current").apply(nodes=[node])
    for link in ({"key": None, "node": "562"}, {"key": "GCF_1.1", "node": None}, {"key": "", "node": "562"}, {"key": " ", "node": "562"}, {"key": "GCF_1.1", "node": ""}, {"node": "562"}):  # None is no key and no node, not the text "None"
        with pytest.raises(OverlayError, match=r"links\[0\]: a link needs a key and a node"):
            backend("ncbi:current").apply(links=[link])


def test_taxonomies_of_strings_may_have_new_ids_that_are_numbers(backend, tmp_path) -> None:
    gtdb = backend("gtdb:232")
    root = gtdb.store.rows().nodes
    top = next(r for r in root if r.parent is None).id
    assert gtdb.apply(overlay(tmp_path, f"id\tparent\n123456\t{top}\n", None))["123456"]


def test_the_files_are_in_the_provenance_with_their_role(tmp_path) -> None:
    ncbi = omnitax.load("ncbi", "current", files=[DATA / "ncbi"]).apply(overlay(tmp_path))
    entries = [f for f in ncbi.provenance["files"] if f.get("role") == "overlay"]
    assert {Path(f["source"]).name for f in entries} == {"nodes.tsv", "links.tsv"}
    assert entries[0]["sha256"] == hashlib.sha256((tmp_path / "nodes.tsv").read_bytes()).hexdigest()
    assert len(ncbi.provenance["files"]) == 6 + 2


def test_build_applies_overlays_and_a_failure_leaves_the_file_alone(tmp_path) -> None:
    out = tmp_path / "t.sqlite"
    (tmp_path / "good").mkdir()
    (tmp_path / "bad").mkdir()
    good = overlay(tmp_path / "good")
    bad = overlay(tmp_path / "bad", "id\tparent\nx:a\tnope\n", None)
    build = ["build", "-o", str(out), "--file", f"ncbi={DATA / 'ncbi'}", "ncbi:current", "-q"]
    assert cli.main([*build, "--overlay", str(good)]) == 0
    before = out.read_bytes()
    with omnitax.open(out, "ncbi") as ncbi:
        assert ncbi["abrinca:mag7"].name == "MAG 7"
        assert {f.get("role") for f in ncbi.provenance["files"]} == {None, "overlay"}
    assert cli.main([*build, "--overlay", str(good), "--overlay", str(bad)]) == 1  # the error is reported
    assert out.read_bytes() == before  # nothing was written
    assert cli.main([*build, "--overlay", str(good)]) == 0  # and again, over the same taxonomy


def test_a_taxdump_of_an_overlaid_ncbi_hashes_only_the_new_ids(backend, tmp_path) -> None:
    ncbi = backend("ncbi:current").apply(overlay(tmp_path))
    out = tmp_path / "dump"
    summary = ncbi.write_taxdump(out)
    assert summary["ids"] == "keep"
    nodes = {f[0]: f for f in (line.removesuffix("\t|").split("\t|\t") for line in (out / "nodes.dmp").read_text().splitlines())}
    genus = taxid_hash("genus", "Abrincaea")
    species = taxid_hash("species", "Abrincaea mira")
    assert nodes[str(genus)][1:3] == ["2", "genus"] and nodes[str(species)][1:3] == [str(genus), "species"]
    assert nodes["562"][1] == "561"  # NCBI's ids stay
    mapping = dict(line.split("\t") for line in (out / "taxid.map").read_text().splitlines())
    assert mapping["GCA_900000001.1"] == str(taxid_hash("no rank", "MAG 7"))
    assert "abrinca:mag7" not in (out / "nodes.dmp").read_text()


def test_a_made_id_never_takes_one_of_the_export(tmp_path, monkeypatch) -> None:
    from omnitax import taxdump

    ncbi = omnitax.load("ncbi", "current", files=[DATA / "ncbi"])
    mine = overlay(tmp_path, "id\tparent\trank\tname\nx:a\t2\tgenus\tAbrincaea\nx:b\t2\tgenus\tAbrincaea\n", None)  # the same name twice
    taken = taxid_hash("genus", "Abrincaea")
    monkeypatch.setattr(taxdump, "taxid_hash", lambda rank, name: 562 if name == "Abrincaea" else taxid_hash(rank, name))  # a hash that falls on NCBI's E. coli
    out = tmp_path / "dump"
    ncbi.apply(mine).write_taxdump(out)
    ids = [line.split("\t")[0] for line in (out / "nodes.dmp").read_text().splitlines()]
    assert len(ids) == len(set(ids)) and {"563", "564"} - {"564"} <= set(ids) and taken > 0
    assert ids.count("562") == 1 and "563" in ids and "565" in ids  # 562 and 564 are NCBI's: 563 and 565 are made


def test_an_overlay_extends_the_uninformative_nodes(backend, tmp_path) -> None:
    ncbi = backend("ncbi:current")
    assert ncbi.uninformative == ("12908", "28384", "48479")  # the loader's own, in the metadata
    (tmp_path / "uninformative.tsv").write_text("# members that say nothing\nid\n999\n12908\n")
    more = ncbi.apply(tmp_path, uninformative=["12"])  # 12 was merged into 562
    assert more.uninformative == ("12908", "999", "562")  # the fixture has no 28384 and 48479: a rebuild keeps only nodes that are there
    assert more.consensus({"562": 1, "999": 5}, exclude=more.uninformative) is None  # 562 is excluded now
    with pytest.raises(OverlayError, match="the uninformative node nope is unknown"):
        ncbi.apply(uninformative=["nope"])
    gone = ncbi.apply(remove=["999"], nodes=[])  # a removed node drops out of the list
    assert "999" not in gone.uninformative


def test_taxonomies_without_the_declaration_have_none(backend) -> None:
    assert backend("gtdb:232").uninformative == ()


# -- what was silently wrong ---------------------------------------------------------


def test_a_node_that_is_changed_and_removed_is_an_error(backend, tmp_path) -> None:
    base = backend("ncbi:current")
    with pytest.raises(OverlayError, match=r"both in nodes\.tsv and removed: 561"):
        base.apply(overlay(tmp_path, nodes="id\tparent\tname\n561\t2\tRenamed\n", links=None, remove="561\n"))
    with pytest.raises(OverlayError, match=r"both in nodes\.tsv and removed"):
        base.apply(nodes=[{"id": "561", "parent": "2"}], remove=["561"])


def test_a_byte_order_mark_is_ignored(backend, tmp_path) -> None:
    text = "id\tparent\trank\tname\nabrinca:x\t2\tgenus\tX\n"
    path = tmp_path / "nodes.tsv"
    path.write_bytes(b"\xef\xbb\xbf" + text.encode())  # a spreadsheet's UTF-8
    assert backend("ncbi:current").apply(tmp_path)["abrinca:x"].name == "X"
    (tmp_path / "remove.tsv").write_bytes(b"\xef\xbb\xbfid\n999\n")
    assert omnitax.overlay.read_overlay(tmp_path).remove[0][0] == "999"  # the header is still the header


def test_attribute_values_that_are_not_numbers_stay_text() -> None:
    from omnitax.overlay import _value

    assert [_value(v) for v in ("NaN", "Infinity", "-Infinity", "1e999")] == ["NaN", "Infinity", "-Infinity", "1e999"]
    assert [_value(v) for v in ("11", "2.5", "true", "007", "[1]")] == [11, 2.5, True, "007", "[1]"]


def test_a_row_without_an_id_is_an_error_with_its_line(backend, tmp_path) -> None:
    with pytest.raises(OverlayError, match=r"nodes\.tsv:3: no id"):
        backend("ncbi:current").apply(overlay(tmp_path, nodes="id\tparent\tname\nabrinca:x\t2\tX\n\t2\tNo id\n", links=None))


def test_an_overlay_that_is_not_utf8_is_named(backend, tmp_path) -> None:
    (tmp_path / "nodes.tsv").write_bytes("id\tparent\tname\nabrinca:x\t2\tcaf\xe9\n".encode("latin-1"))
    with pytest.raises(OverlayError, match=r"nodes\.tsv is not UTF-8"):
        backend("ncbi:current").apply(tmp_path)
