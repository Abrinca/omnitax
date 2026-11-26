"""The SQLite file: several taxonomies in one, replacing, failed writes, layouts, threads."""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path

import pytest
from conftest import DATA, gtdb_links, load_gtdb
from reference_search import node_key, pref

import omnitax
from omnitax import Taxonomy
from omnitax.dbwrite import write_taxonomy


def test_save_and_open_several_taxonomies(ncbi_file: Path) -> None:
    labels = [e["label"] for e in omnitax.taxonomies(ncbi_file)]
    assert labels == ["abdst:t", "absrc:t", "custom:unit", "custom:t", "dst:t", "gen:t", "gen2:t", "gtdb:mt", "gtdb:v1", "gtdb:v2", "gtdb:232", "multi:t", "names:t", "ncbi:mt", "ncbi:current", "ncbi:linked", "ott:t", "plain:t", "slv:t", "slvn:t", "src:t", "tgt:t"]
    entry = next(e for e in omnitax.taxonomies(ncbi_file) if e["label"] == "ncbi:current")
    assert entry["nodes"] == 13 and entry["aliases"] == 2 and entry["fuzzy"] is True
    assert omnitax.open(ncbi_file, "gtdb")["g__Escherichia"].name == "Escherichia"  # a bare kind
    assert omnitax.open(ncbi_file, "ncbi:current").version == "current"
    assert omnitax.open(ncbi_file, "ncbi").version == "linked"  # no numbers to compare: the one added last


def test_bare_kind_picks_the_newest_version(tmp_path: Path) -> None:
    path = tmp_path / "t.sqlite"
    for version in ("214.1", "220", "95"):
        Taxonomy.build(omnitax.load("custom", files=[DATA / "custom.tsv"]).store.rows(), "gtdb", version).save(path)
    assert omnitax.open(path, "gtdb").version == "220"
    with pytest.raises(KeyError, match="several taxonomies"):
        omnitax.open(path)
    with pytest.raises(KeyError, match="no taxonomy 'silva'"):
        omnitax.open(path, "silva")


def test_saving_again_replaces_that_taxonomy_only(tmp_path: Path) -> None:
    path = tmp_path / "t.sqlite"
    custom = omnitax.load("custom", "t", files=[DATA / "custom.tsv"])
    custom.save(path)
    load_gtdb().save(path)
    custom.apply(nodes=[{"id": "new", "parent": "A"}]).save(path)
    assert [e["label"] for e in omnitax.taxonomies(path)] == ["custom:t", "gtdb:232"]
    assert "new" in omnitax.open(path, "custom:t") and "s__Escherichia coli" in omnitax.open(path, "gtdb:232")
    with sqlite3.connect(path) as db:  # nothing of the old copy is left behind
        assert db.execute("SELECT count(*) FROM node WHERE taxonomy NOT IN (SELECT id FROM taxonomy)").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM name WHERE taxonomy NOT IN (SELECT id FROM taxonomy)").fetchone()[0] == 0


def test_replacing_vacuums_the_file(tmp_path: Path) -> None:
    path = tmp_path / "t.sqlite"
    big = omnitax.load("ncbi", files=[DATA / "ncbi"])
    big = big.apply(nodes=[{"id": f"n{i}", "parent": "562", "name": f"node number {i}"} for i in range(500)])  # one rebuild
    big.save(path)
    grown = path.stat().st_size
    omnitax.load("ncbi", files=[DATA / "ncbi"]).save(path)  # same kind:version, far smaller
    assert path.stat().st_size < grown * 0.6
    assert "n1" not in omnitax.open(path) and "562" in omnitax.open(path)


def test_a_failed_write_leaves_the_file_as_it_was(tmp_path: Path) -> None:
    path = tmp_path / "t.sqlite"
    custom = omnitax.load("custom", "t", files=[DATA / "custom.tsv"])
    custom.save(path)

    def broken():
        yield from custom.store.rows().nodes
        raise RuntimeError("the source broke")

    rows = lambda: custom.store.rows()._replace(nodes=broken())  # noqa: E731
    from omnitax.dbwrite import write_taxonomy

    with pytest.raises(RuntimeError, match="broke"):
        write_taxonomy(path, rows(), "custom", "t")  # replacing
    assert len(omnitax.open(path, "custom:t").stats()["ranks"]) == 3 and omnitax.open(path, "custom:t")["a1"].name == "Alpha one"
    with pytest.raises(RuntimeError, match="broke"):
        write_taxonomy(path, rows(), "custom", "other")  # adding
    assert [e["label"] for e in omnitax.taxonomies(path)] == ["custom:t"]
    fresh = tmp_path / "fresh.sqlite"
    with pytest.raises(RuntimeError, match="broke"):
        write_taxonomy(fresh, rows(), "custom", "t")  # a new file leaves nothing
    assert list(tmp_path.glob("fresh*")) == []


def test_other_files_are_refused(tmp_path: Path) -> None:
    junk = tmp_path / "junk.sqlite"
    junk.write_bytes(b"not a database at all")
    old = tmp_path / "old.sqlite"
    with sqlite3.connect(old) as db:
        db.execute("CREATE TABLE info (key TEXT, value TEXT)")
    for path in (junk, old):
        with pytest.raises(ValueError, match="not an omnitax file"):
            omnitax.open(path)
    with pytest.raises(ValueError, match="not an omnitax file"):
        omnitax.load("custom", files=[DATA / "custom.tsv"]).save(old)
    with pytest.raises(FileNotFoundError, match="not found"):
        omnitax.open(tmp_path / "missing.sqlite")


def test_every_foreign_key_holds_and_the_names_are_in_the_order_of_their_rank(ncbi_file: Path) -> None:
    with sqlite3.connect(ncbi_file) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []  # the keys are declared (and checked at every write of the tests)
        for (tid,) in db.execute("SELECT id FROM taxonomy").fetchall():
            names = db.execute("SELECT m.id, m.lc, c.name, m.rank, m.node FROM name m JOIN name_class c ON c.id = m.class WHERE m.taxonomy = ? ORDER BY m.id", (tid,)).fetchall()
            keys = [(pref(lc, cls, rank), lc, node_key(node)) for _, lc, cls, rank, node in names]
            assert keys == sorted(keys), "the ids of the names of a taxonomy are their ranking order (name_pref, lc, node_key)"
            first, last = db.execute("SELECT name_from, name_to FROM taxonomy WHERE id = ?", (tid,)).fetchone()
            assert (names[0][0], names[-1][0]) == (first, last) if names else first is None
            own = db.execute("SELECT count(*) FROM node n JOIN name m ON m.id = n.name JOIN name_class c ON c.id = m.class WHERE n.taxonomy = ? AND (c.name != 'name' OR m.node != n.id)", (tid,)).fetchone()[0]
            assert own == 0  # a node's name is its own name row


def test_attribute_sets_are_shared_by_nodes_and_links(tmp_path: Path) -> None:
    from omnitax.store import Link, Rec, Rows

    same = {"level": "Complete Genome"}
    rows = Rows([Rec("1", None, "no rank", "r", same), Rec("2", "1", "species", "s", {"level": "Scaffold"})], links=[Link("GCF_1.1", "2", None, "a", "genome", dict(same)), Link("GCF_2.1", "2", None, "a", "genome", dict(same)), Link("GCF_3.1", "1")])
    write_taxonomy(tmp_path / "t.sqlite", rows, "custom", "t")
    with sqlite3.connect(tmp_path / "t.sqlite") as db:
        assert db.execute("SELECT count(*) FROM attrs").fetchone()[0] == 2  # two sets, the node's and the two links' one
        assert db.execute("SELECT count(DISTINCT attrs) FROM link WHERE attrs IS NOT NULL").fetchone()[0] == 1 and db.execute("SELECT count(*) FROM link WHERE attrs IS NULL").fetchone()[0] == 1
    assert omnitax.open(tmp_path / "t.sqlite").link("GCF_1.1").attrs == same


def test_no_fuzzy_index(tmp_path: Path) -> None:
    path = tmp_path / "t.sqlite"
    omnitax.load("ncbi", files=[DATA / "ncbi"]).save(path, fuzzy=False)
    tax = omnitax.open(path)
    assert tax.search("escherichia")[0].id == "561"
    assert [t.id for t in tax.search("coli")] == ["562", "83333"] and [t.id for t in tax.search("e. coli")] == ["562", "83333"]  # the word index stays
    assert tax.search("coli", match="substring") == tax.search("coli")  # substring and fuzzy need the trigram index
    with pytest.raises(ValueError, match="no fuzzy-search index"):
        tax.search("escherichia colli", match="fuzzy")


def test_provenance_is_kept_with_the_taxonomy(tmp_path: Path) -> None:
    path = tmp_path / "t.sqlite"
    ncbi = omnitax.load("ncbi", files=[DATA / "ncbi"])
    files = ncbi.provenance["files"]
    assert [f["source"] for f in files] == [str(p.resolve()) for p in sorted((DATA / "ncbi").iterdir())] and all(len(f["sha256"]) == 64 and f["size"] > 0 for f in files)
    ncbi.save(path)
    saved = omnitax.open(path)
    assert saved.provenance == {"omnitax": omnitax.__version__, "files": files}
    assert omnitax.taxonomies(path)[0]["provenance"] == saved.provenance
    assert saved.subset(["562"]).provenance == saved.provenance  # copies say where they came from


def test_reads_are_thread_safe_and_see_a_replaced_file(tmp_path: Path) -> None:
    path = tmp_path / "t.sqlite"
    omnitax.load("ncbi", files=[DATA / "ncbi"]).save(path)
    tax = omnitax.open(path)
    answers: list[str] = []
    threads = [threading.Thread(target=lambda: answers.append(tax["562"].lineage()[-1].name)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert answers == ["Escherichia coli"] * 8
    assert tax.get("my") is None
    tax.apply(nodes=[{"id": "my", "parent": 1}]).save(tmp_path / "other.sqlite")  # replace the file by renaming another over it
    (tmp_path / "other.sqlite").replace(path)
    assert omnitax.open(path).get("my") is not None


def test_genomes_resolve_merged_and_drop_unknown_taxids(tmp_path: Path) -> None:
    path = tmp_path / "t.sqlite"
    ncbi = omnitax.load("ncbi", files=[DATA / "ncbi"], assemblies=[("GCF_1.1", "12"), ("GCF_2.1", "777"), ("GCF_3.1", "nope"), ("GCF_4.1", "562")])
    ncbi.save(path)
    saved = omnitax.open(path)
    assert [saved.link(f"GCF_{i}").taxon.id if saved.link(f"GCF_{i}") else None for i in (1, 2, 3, 4)] == ["562", None, None, "562"]
    assert omnitax.taxonomies(path)[0]["links"] == 2 and gtdb_links()


def test_building_logs_the_sources_and_warns_about_disagreements(tmp_path: Path, caplog) -> None:
    ncbi = omnitax.load("ncbi", files=[DATA / "ncbi"])
    rows = ncbi.store.rows()._replace(links=[("GCF_1.1", "562", None, "a"), ("GCF_2.1", "561", None, "a"), ("GCF_1.1", "564", None, "b"), ("GCF_2.1", "561", None, "b")])
    with caplog.at_level(logging.DEBUG, logger="omnitax"):
        entry = write_taxonomy(tmp_path / "t.sqlite", rows, "ncbi", "x")
    assert {k: g["links"] for k, g in entry["link_sources"].items()} == {"a": 2, "b": 2} and entry["links"] == 4 and entry["link_sources"]["a"]["kind"] == "genome"
    messages = [(r.levelname, r.getMessage()) for r in caplog.records]
    assert ("INFO", "links from a: 2") in messages and ("INFO", "links from b: 2") in messages
    assert ("WARNING", "the sources disagree on the node of 1 links (the first source wins in translations)") in messages
    assert ("DEBUG", "disagreement: GCF_1.1 a=562, b=564") in messages


def test_empty_taxonomy_built_and_in_a_file(tmp_path: Path) -> None:
    """multitax's test_empty: a taxonomy without nodes answers every question with nothing."""
    from omnitax.store import Rows

    empty = omnitax.Taxonomy.build(Rows([]), "custom", "empty", fuzzy=True)
    empty.save(tmp_path / "empty.sqlite")
    stored = omnitax.open(tmp_path / "empty.sqlite", "custom:empty")
    for tax in (empty, stored):
        assert tax.stats()["nodes"] == 0 and tax.stats()["leaves"] == 0 and tax.get("1") is None and "1" not in tax
        assert tax.search("a") == [] and tax.search("abc", match="fuzzy") == [] and list(tax.of_rank("species")) == []
        assert tax.lca(["a"]) is None and tax.consensus({"a": 1}, details=True).total == 0 and tax.subset(["a"]).stats()["nodes"] == 0
        assert tax.link("GCF_000005845.2") is None and dict(tax.meta) == {}
    assert [e["nodes"] for e in omnitax.taxonomies(tmp_path / "empty.sqlite")] == [0]
