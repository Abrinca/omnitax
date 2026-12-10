"""Taxonomies built into files: the temporary ones are owned and cleaned up, ``path=`` keeps them, ``apply`` takes Python data."""

from __future__ import annotations

import gc
import threading
from pathlib import Path

import pytest

import omnitax
from omnitax import Taxonomy
from omnitax.overlay import OverlayError
from omnitax.store import Rec, Rows

DATA = Path(__file__).parent / "data"


def tree(**options) -> Taxonomy:
    return Taxonomy.build(Rows([Rec("1", None, "domain", "Root"), Rec("2", "1", "species", "Two")], links=[("GCF_1.1", "2")]), "custom", "t", **options)


def test_a_built_taxonomy_lives_in_a_temporary_file_that_close_removes(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("OMNITAX_TMPDIR", str(tmp_path))
    tax = tree()
    (directory,) = tmp_path.iterdir()  # a private directory of its own
    assert Path(tax.store.path).parent == directory and tax["2"].name == "Two" and tax.store.fuzzy is False
    tax.close()
    assert not directory.exists()
    tax.close()  # again: nothing to do


def test_a_temporary_file_goes_with_its_taxonomy(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("OMNITAX_TMPDIR", str(tmp_path))
    tax = tree()
    taxon = tax["2"]
    del tax
    gc.collect()
    assert list(tmp_path.iterdir()) and taxon.lineage()[0].name == "Root"  # a taxon keeps its taxonomy, and so the file, alive
    del taxon
    gc.collect()
    assert not list(tmp_path.iterdir())


def test_a_failed_build_leaves_nothing(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("OMNITAX_TMPDIR", str(tmp_path))
    with pytest.raises(ValueError, match="two kinds"):
        Taxonomy.build(Rows([Rec("1", None, "no rank", "r")], links=[("a", "1", None, "s"), ("b", "1", None, "s", "seq", None)]))
    assert not list(tmp_path.iterdir())


def test_threads_read_a_temporary_taxonomy_until_it_is_closed(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("OMNITAX_TMPDIR", str(tmp_path))
    tax = tree()
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(tax["2"].lineage()[0].name)) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    tax.close()
    assert answers == ["Root"] * 4 and not list(tmp_path.iterdir())


def test_path_keeps_the_file_and_replaces_the_taxonomy_in_it(tmp_path) -> None:
    out = tmp_path / "t.sqlite"
    first = tree(path=out)
    assert first.store.fuzzy is True  # a file gets the fuzzy index unless told otherwise
    first.close()
    other = Taxonomy.build(Rows([Rec("9", None, "domain", "Nine")]), "custom", "t", path=out, fuzzy=False)
    other.close()
    assert [(e["label"], e["nodes"], e["fuzzy"]) for e in omnitax.taxonomies(out)] == [("custom:t", 1, False)]
    assert omnitax.open(out)["9"].name == "Nine"


def test_save_copies_the_file_of_a_taxonomy_that_is_alone_in_it(tmp_path) -> None:
    ncbi = omnitax.load("ncbi", files=[DATA / "ncbi"], fuzzy=True)
    ncbi.save(tmp_path / "copy.sqlite")  # the same fuzzy: the pages are copied
    copy = omnitax.open(tmp_path / "copy.sqlite")
    assert copy["562"].name == "Escherichia coli" and copy.search("escherchia", match="fuzzy")[0].id == "561" and copy.store.provenance == ncbi.store.provenance
    ncbi.save(tmp_path / "copy.sqlite")  # now the file exists: the taxonomy is replaced in it, by a rebuild
    assert [e["label"] for e in omnitax.taxonomies(tmp_path / "copy.sqlite")] == ["ncbi"]
    ncbi.save(tmp_path / "plain.sqlite", fuzzy=False)  # another fuzzy: a rebuild
    assert omnitax.taxonomies(tmp_path / "plain.sqlite")[0]["fuzzy"] is False


# -- apply with Python data ---------------------------------------------------------


def test_apply_takes_nodes_links_and_removals_as_data_in_one_rebuild(backend) -> None:
    ncbi = backend("ncbi:current").apply(
        nodes=[{"id": "x:g", "parent": 561, "rank": "genus", "name": "Xg", "note": 3}, {"id": "x:s", "parent": "x:g", "rank": "species", "name": "Xg mira"}, {"id": "564", "name": "Escherichia fergusonii"}],
        links=[{"key": "GCA_900000001.1", "node": "x:s", "name": "MAG", "completeness": 99.5}],
        remove=[999],
    )
    assert [t.name for t in ncbi["x:s"].lineage()][-3:] == ["Escherichia", "Xg", "Xg mira"] and ncbi["x:g"].attrs == {"note": 3}
    assert ncbi["564"].name == "Escherichia fergusonii" and ncbi.get("999") is None
    assert ncbi.link("GCA_900000001.1").attrs == {"completeness": 99.5}


def test_apply_data_is_checked_like_files(backend) -> None:
    ncbi = backend("ncbi:current")
    with pytest.raises(OverlayError, match=r"nodes\[0\]: the parent nope is unknown"):
        ncbi.apply(nodes=[{"id": "x:a", "parent": "nope"}])
    with pytest.raises(OverlayError, match="nodes\\[0\\]: no id"):
        ncbi.apply(nodes=[{"parent": "2"}])
    with pytest.raises(OverlayError, match="needs a parent"):
        ncbi.apply(nodes=[{"id": "x:a"}])
    with pytest.raises(OverlayError, match="a link needs a key and a node"):
        ncbi.apply(links=[{"key": "A_1"}])


def test_apply_a_file_and_data_together(tmp_path) -> None:
    ov = tmp_path / "ov.json"
    ov.write_text('{"nodes": [{"id": "x:a", "parent": "2"}]}\n')
    ncbi = omnitax.load("ncbi", files=[DATA / "ncbi"]).apply(ov, nodes=[{"id": "x:b", "parent": "x:a"}])
    assert [t.id for t in ncbi["x:b"].lineage()][-3:] == ["2", "x:a", "x:b"]


def test_reparenting_and_roots_are_rows_of_the_apply(backend) -> None:
    ncbi = backend("ncbi:current")
    added = ncbi.apply(nodes=[{"id": "mine", "parent": 562, "name": "Mine", "rank": "strain", "color": "red"}])
    assert added["mine"].parent.id == "562" and added["mine"].attrs == {"color": "red"} and ncbi.get("mine") is None
    assert added.apply(nodes=[{"id": "top", "parent": None}])["top"].parent is None  # None: a root
    removed = ncbi.apply(nodes=[{"id": "83333", "parent": 561}], remove=[562])  # the child moves up by a row of its own
    assert removed["83333"].parent.id == "561" and removed.get("562") is None and removed.get("12") is None  # the merged ids of a removed node are deleted with it


def test_removing_a_node_with_many_children_is_one_warning(backend, caplog) -> None:
    import logging

    caplog.set_level(logging.WARNING, logger="omnitax")
    ncbi = backend("ncbi:current")
    ncbi.apply(nodes=[{"id": t.id, "parent": "2"} for t in ncbi["561"].children], remove=[561])  # its three children move up
    assert [r.getMessage()[:40] for r in caplog.records if r.levelno == logging.WARNING] == ["the overlay changes 3 of the taxonomy's "]


def test_a_temporary_taxonomy_without_the_fuzzy_index_gets_it_in_the_copy(tmp_path, monkeypatch) -> None:
    from omnitax import dbwrite

    ncbi = omnitax.load("ncbi", files=[DATA / "ncbi"])  # no fuzzy index
    assert ncbi.store.fuzzy is False
    monkeypatch.setattr(dbwrite, "write_taxonomy", lambda *a, **k: pytest.fail("a rebuild"))  # the copy must not rebuild
    ncbi.save(tmp_path / "copy.sqlite")  # fuzzy=True is the default
    copy = omnitax.open(tmp_path / "copy.sqlite")
    assert copy.store.fuzzy is True and omnitax.taxonomies(tmp_path / "copy.sqlite")[0]["fuzzy"] is True
    assert [t.id for t in copy.search("escherchia", match="fuzzy")][:1] == ["561"] and [t.id for t in copy.search("scherichia c", match="substring")][:1] == ["562"]
    assert ncbi.store.fuzzy is False  # the original is as it was
