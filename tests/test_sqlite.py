"""The SQLite file: several taxonomies in one, replacing, failed writes, layouts, threads."""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from contextlib import closing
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
    with closing(sqlite3.connect(path)) as db:  # nothing of the old copy is left behind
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
    with closing(sqlite3.connect(old)) as db:
        db.execute("CREATE TABLE info (key TEXT, value TEXT)")
    for path in (junk, old):
        with pytest.raises(ValueError, match="not an omnitax file"):
            omnitax.open(path)
    with pytest.raises(ValueError, match="not an omnitax file"):
        omnitax.load("custom", files=[DATA / "custom.tsv"]).save(old)
    with pytest.raises(FileNotFoundError, match="not found"):
        omnitax.open(tmp_path / "missing.sqlite")


def test_every_foreign_key_holds_and_the_names_are_in_the_order_of_their_rank(ncbi_file: Path) -> None:
    with closing(sqlite3.connect(ncbi_file)) as db:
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
    with closing(sqlite3.connect(tmp_path / "t.sqlite")) as db:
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


# -- a store follows its file ----------------------------------------------------


def files(directory: Path) -> list[str]:
    """What is in a directory, but for the ``-wal`` and ``-shm`` files that a reader of a file leaves beside it."""
    return sorted(p.name for p in directory.iterdir() if not p.name.endswith(("-wal", "-shm")))


def named(*names: str):
    from omnitax.store import Rec, Rows

    return Rows([Rec("1", None, "no rank", "root"), *(Rec(str(i + 2), "1", "species", n) for i, n in enumerate(names))])


def test_a_store_follows_its_file_and_never_answers_from_another_taxonomy(tmp_path: Path) -> None:
    from omnitax.sqlite import SqliteStore

    path, other = tmp_path / "a.sqlite", tmp_path / "b.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    store, tax = SqliteStore(path), omnitax.open(path)
    assert store.nodes(["2"])["2"].name == "Alpha" and [h.rec.id for h in store.search("al", None, "prefix", 5, None, None)] == ["2"]
    write_taxonomy(path, named("Beta", "Gamma"), "custom", "t")  # the same label written again: the taxonomy has another row id
    assert store.nodes(["3"])["3"].name == "Gamma" and store.ranks == {"species": 2, "no rank": 1}
    assert [h.rec.id for h in store.search("gam", None, "prefix", 5, None, None)] == ["3"] and tax.get("3").name == "Gamma" and [t.id for t in tax.search("gam")] == ["3"]
    write_taxonomy(other, named("Delta"), "custom", "t")  # another file with a taxonomy of the same label (and the same row id) renamed over it
    other.replace(path)
    assert store.nodes(["2", "3"]).keys() == {"2"} and store.nodes(["2"])["2"].name == "Delta" and store.ranks == {"species": 1, "no rank": 1}
    assert [h.name for h in store.search("d", None, "prefix", 5, None, None)] == ["Delta"] and tax.get("3") is None
    write_taxonomy(other, named("Epsilon"), "gtdb", "x")  # a file that has not the taxonomy at all
    other.replace(path)
    for call in (lambda: store.nodes(["2"]), lambda: store.ranks, lambda: list(store.subtree("1")), lambda: tax.get("2")):
        with pytest.raises(KeyError, match="no taxonomy 'custom:t'"):
            call()
    write_taxonomy(path, named("Zeta"), "custom", "t")  # and when it is back, the store is fine again
    assert store.nodes(["2"])["2"].name == "Zeta"
    path.unlink()
    with pytest.raises(FileNotFoundError, match="not found"):
        store.nodes(["2"])


def test_a_stream_keeps_the_file_it_started_on_and_may_be_stepped_by_any_thread(tmp_path: Path) -> None:
    from omnitax.sqlite import SqliteStore

    path, other = tmp_path / "a.sqlite", tmp_path / "b.sqlite"
    write_taxonomy(path, named(*(f"Name {i}" for i in range(3000))), "custom", "t")
    store = SqliteStore(path)
    nodes, names = store.rows().nodes, store.subtree("1")
    first = [next(nodes) for _ in range(10)] + [next(names) for _ in range(10)]
    write_taxonomy(other, named("Only"), "custom", "t")
    other.replace(path)  # the file is replaced in the middle of the streams
    results: list = []
    for stream in (nodes, names):  # each finished on a thread of its own
        thread = threading.Thread(target=lambda stream=stream: results.append(len(list(stream))))
        thread.start()
        thread.join()
    assert results == [3001 - 10, 3001 - 10] and len(first) == 20  # all of the old taxonomy: a stream owns a connection to the file it began on
    assert len(list(store.rows().nodes)) == 2 and store.nodes(["2"])["2"].name == "Only"  # new calls read the new file


def test_the_cache_of_records_is_safe_when_it_is_emptied_by_another_thread(tmp_path: Path, monkeypatch) -> None:
    from omnitax.sqlite import SqliteStore

    write_taxonomy(tmp_path / "t.sqlite", named(*(f"N {i}" for i in range(60))), "custom", "t")
    monkeypatch.setattr("omnitax.sqlite.CACHED_NODES", 3)  # emptied all the time
    store, failures = SqliteStore(tmp_path / "t.sqlite"), []

    def work() -> None:
        try:
            for round in range(150):
                ids = [str(i) for i in range(1 + round % 7, 40, 3)]
                assert store.nodes(ids).keys() == set(ids)
        except BaseException as error:
            failures.append(error)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert failures == []


# -- readers and the writer ------------------------------------------------------


def test_files_are_wal_files_and_leave_nothing_beside_them_when_nobody_has_them_open(tmp_path: Path) -> None:
    path = tmp_path / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    assert [p.name for p in tmp_path.iterdir()] == ["t.sqlite"]  # a new file is complete in itself
    write_taxonomy(path, named("Beta"), "custom", "u")  # written into
    write_taxonomy(path, named("Beta"), "custom", "u")  # replaced (and vacuumed)
    assert [p.name for p in tmp_path.iterdir()] == ["t.sqlite"]
    tax = omnitax.open(path, "custom:t")
    tax.save(tmp_path / "copy.sqlite")  # a copy is one as well
    tax.close()
    for file in (path, tmp_path / "copy.sqlite"):
        db = sqlite3.connect(file)
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        db.close()


def test_readers_leave_no_side_files_when_the_last_of_them_closes(tmp_path: Path) -> None:
    path = tmp_path / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    assert omnitax.taxonomies(path)[0]["nodes"] == 2 and [p.name for p in tmp_path.iterdir()] == ["t.sqlite"]
    first, second = omnitax.open(path), omnitax.open(path)
    assert first.get("2").name == "Alpha" and second.get("2").name == "Alpha" and len(list(first.of_rank("no rank"))) >= 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["t.sqlite", "t.sqlite-shm", "t.sqlite-wal"]  # in use: the readers need them
    first.close()
    assert second.get("2").name == "Alpha"  # one closes, the other reads on
    second.close()
    assert [p.name for p in tmp_path.iterdir()] == ["t.sqlite"]
    omnitax.open(path).save(tmp_path / "copy.sqlite")  # a copy is made through a reader too (dropped: its finalizer closes it)
    import gc

    gc.collect()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["copy.sqlite", "t.sqlite"]


def test_a_reader_cannot_write(tmp_path: Path) -> None:
    from omnitax.sqlite import _open

    path = tmp_path / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    db = _open(path)  # opened read-write to be able to clean up, but it is a reader
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        db.execute("DELETE FROM node")
    db.close()
    assert omnitax.taxonomies(path)[0]["nodes"] == 2


def test_two_processes_read_one_file_and_a_build_goes_on_meanwhile(tmp_path: Path) -> None:
    import subprocess
    import sys

    path = tmp_path / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    code = "import sys, omnitax; t = omnitax.open(sys.argv[1]); print(len(t.get('2').name), flush=True); sys.stdin.readline(); print(t.get('2').name)"
    holders = [subprocess.Popen([sys.executable, "-c", code, str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(2)]
    try:
        for holder in holders:
            assert holder.stdout.readline().strip() == "5"  # both have the file open
        write_taxonomy(path, named("Beta"), "custom", "u")  # a writer meanwhile
        tax = omnitax.open(path, "custom:t")
        assert tax.get("2").name == "Alpha"
        tax.close()
        assert sorted(p.name for p in tmp_path.iterdir()) == ["t.sqlite", "t.sqlite-shm", "t.sqlite-wal"]  # the other processes still read: the files stay
        out, _ = holders[0].communicate("\n", timeout=60)
        assert out.strip() == "Alpha" and holders[0].returncode == 0
        out, _ = holders[1].communicate("\n", timeout=60)
        assert out.strip() == "Alpha" and holders[1].returncode == 0
    finally:
        for holder in holders:
            holder.kill()
    assert [p.name for p in tmp_path.iterdir()] == ["t.sqlite"]  # the last to close removed them
    assert [e["label"] for e in omnitax.taxonomies(path)] == ["custom:t", "custom:u"]


def test_a_half_read_export_does_not_stop_a_write_and_a_write_does_not_stop_reads(tmp_path: Path, monkeypatch) -> None:
    from omnitax.sqlite import SqliteStore

    path = tmp_path / "t.sqlite"
    write_taxonomy(path, named(*(f"N {i}" for i in range(5000))), "custom", "t")
    store = SqliteStore(path)
    stream = iter(store.rows().nodes)
    next(stream)  # the export is half read: its connection has the file open
    done: list = []
    writer = threading.Thread(target=lambda: (write_taxonomy(path, named("x"), "custom", "u"), done.append(1)))
    writer.start()
    writer.join(60)  # (a safety net: a rollback journal makes the writer wait for the reader for a minute and fail)
    assert done == [1] and len(list(stream)) == 5001 - 1
    lock = sqlite3.connect(path, isolation_level=None)
    lock.execute("BEGIN IMMEDIATE")  # a writer in the middle of a long transaction
    try:
        assert store.nodes(["2"])["2"].name == "N 0" and len(list(store.subtree("1"))) == 5001  # readers read
        monkeypatch.setattr("omnitax.dbwrite.BUSY_SECONDS", 0.2)
        with pytest.raises(RuntimeError, match="being written by another process"):  # a second writer says so after its wait
            write_taxonomy(path, named("y"), "custom", "w")
    finally:
        lock.execute("ROLLBACK")
        lock.close()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_a_file_on_a_medium_that_cannot_be_written_is_read(tmp_path: Path) -> None:
    path = tmp_path / "ro" / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    os.chmod(path, 0o444)
    os.chmod(path.parent, 0o555)  # no -shm file can be made beside it
    try:
        tax = omnitax.open(path)
        assert tax.get("2").name == "Alpha" and [t.id for t in tax.search("al")] == ["2"] and omnitax.taxonomies(path)[0]["nodes"] == 2
        tax.close()
    finally:
        os.chmod(path.parent, 0o755)


def test_a_failed_vacuum_is_logged_and_the_taxonomy_is_written(tmp_path: Path, monkeypatch, caplog) -> None:
    path = tmp_path / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    monkeypatch.setattr("omnitax.dbwrite.VACUUM", f"VACUUM INTO '{tmp_path / 'missing' / 'x.sqlite'}'")  # fails: the directory is not there
    with caplog.at_level(logging.WARNING, logger="omnitax"):
        entry = write_taxonomy(path, named("Beta"), "custom", "t")  # a replacement: vacuumed afterwards
    assert entry["nodes"] == 2 and omnitax.open(path)["2"].name == "Beta"
    assert any("could not be vacuumed" in r.getMessage() and "the taxonomy is written" in r.getMessage() for r in caplog.records)


def test_a_new_file_is_flushed_before_and_after_the_rename_and_has_a_name_of_its_own(tmp_path: Path, monkeypatch) -> None:
    from omnitax.dbwrite import scratch_name

    assert scratch_name(tmp_path / "t.sqlite") != scratch_name(tmp_path / "t.sqlite") and scratch_name(tmp_path / "t.sqlite").name.endswith(".part")
    synced: list[int] = []
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(os.fstat(fd).st_mode))
    write_taxonomy(tmp_path / "t.sqlite", named("Alpha"), "custom", "t")
    import stat

    assert [stat.S_ISREG(m) for m in synced] == [True, False]  # the file, then the directory it is renamed into


def test_two_first_builds_of_one_path_lose_nothing_without_a_word(tmp_path: Path) -> None:
    path, outcomes = tmp_path / "t.sqlite", {}
    barrier = threading.Barrier(2)

    def build(version: str) -> None:
        def rows():
            barrier.wait(10)  # both are in the middle of writing their own aside
            return named(*(f"N {i}" for i in range(500)))

        try:
            outcomes[version] = write_taxonomy(path, rows(), "custom", version)["label"]
        except BaseException as error:
            outcomes[version] = error

    threads = [threading.Thread(target=build, args=(v,)) for v in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert files(tmp_path) == ["t.sqlite"]  # no part is left
    present = {e["label"] for e in omnitax.taxonomies(path)}
    failed = [v for v, outcome in outcomes.items() if isinstance(outcome, BaseException)]
    assert len(failed) == 1 and isinstance(outcomes[failed[0]], FileExistsError) and "made by another build" in str(outcomes[failed[0]])  # the second to arrive says so
    assert present == {f"custom:{v}" for v in outcomes if v not in failed}  # and the other one is there


def test_a_copy_does_not_replace_a_file_that_appeared_and_save_writes_into_it(tmp_path: Path, monkeypatch) -> None:
    from omnitax.sqlite import SqliteStore

    source = omnitax.Taxonomy.build(named("Alpha"), "custom", "t")
    target = tmp_path / "t.sqlite"
    write_taxonomy(target, named("Other"), "custom", "o")  # made by another build
    with pytest.raises(FileExistsError, match="made by another build"):
        source.store.copy_to(target)  # type: ignore[attr-defined]
    assert [e["label"] for e in omnitax.taxonomies(target)] == ["custom:o"] and files(tmp_path) == ["t.sqlite"]
    target.unlink()
    real = SqliteStore.copy_to

    def race(self, path, fuzzy=False):  # the other build finishes between save's look at the path and the copy
        write_taxonomy(path, named("Other"), "custom", "o")
        return real(self, path, fuzzy)

    monkeypatch.setattr(SqliteStore, "copy_to", race)
    source.save(target)
    assert [e["label"] for e in omnitax.taxonomies(target)] == ["custom:o", "custom:t"] and omnitax.open(target, "custom:t")["2"].name == "Alpha"


def test_a_failed_copy_leaves_no_part(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t", fuzzy=False)
    monkeypatch.setattr("omnitax.dbwrite.trigram_index", lambda *a: (_ for _ in ()).throw(RuntimeError("broke")))
    with pytest.raises(RuntimeError, match="broke"):
        omnitax.open(path).store.copy_to(tmp_path / "copy.sqlite", fuzzy=True)  # type: ignore[attr-defined]
    assert files(tmp_path) == ["t.sqlite"]


def test_an_unclosed_store_closes_its_connections_when_it_is_dropped(tmp_path: Path) -> None:
    import gc
    import warnings

    write_taxonomy(tmp_path / "t.sqlite", named("Alpha"), "custom", "t")

    def use() -> None:
        tax = omnitax.open(tmp_path / "t.sqlite")
        threads = [threading.Thread(target=lambda: tax.get("2")) for _ in range(3)]  # connections made on threads that end
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert tax.get("2") and list(tax.of_rank("species"))[:0] == []

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        use()
        gc.collect()
    assert [str(w.message) for w in caught if issubclass(w.category, ResourceWarning)] == []


# -- the tree is checked when it is written --------------------------------------


def tree(*edges: tuple[str, str | None]):
    from omnitax.store import Rec, Rows

    return Rows([Rec(i, p, "no rank", i) for i, p in edges])


def test_a_cycle_is_an_error_that_names_its_nodes_and_the_file_stays_as_it_was(tmp_path: Path) -> None:
    path = tmp_path / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    cyclic = lambda: tree(("r", None), ("a", "b"), ("b", "c"), ("c", "a"), ("below", "a"), ("x", "y"), ("y", "x"), ("ok", "r"))  # noqa: E731
    with pytest.raises(ValueError, match=r"the tree has a cycle.*6 nodes.*'a' -> 'b' -> 'c' -> 'a'.*'x' -> 'y' -> 'x'"):
        write_taxonomy(path, cyclic(), "custom", "t")  # replacing
    with pytest.raises(ValueError, match="cycle"):
        write_taxonomy(path, cyclic(), "custom", "other")  # adding
    assert [e["label"] for e in omnitax.taxonomies(path)] == ["custom:t"] and omnitax.open(path)["2"].name == "Alpha"  # as it was
    with pytest.raises(ValueError, match="cycle"):
        write_taxonomy(tmp_path / "new.sqlite", cyclic(), "custom", "t")
    assert files(tmp_path) == ["t.sqlite"]
    with pytest.raises(ValueError, match="cycle"):
        omnitax.Taxonomy.build(tree(("a", "b"), ("b", "a")))
    write_taxonomy(tmp_path / "ok.sqlite", tree(("r", "r"), ("a", "r")), "custom", "t")  # a node that is its own parent is a root


def test_a_node_listed_twice_is_an_error_unless_it_is_the_same_row(tmp_path: Path, monkeypatch) -> None:
    from omnitax.store import Rec, Rows

    path = tmp_path / "t.sqlite"
    same = Rows([Rec("r", None, "no rank", "root"), Rec("a", "r", "genus", "Alpha", {"k": 1}), Rec("a", "r", "genus", "Alpha", {"k": 1}), Rec("b", "a", "species", "Beta"), Rec("a", "r", "genus", "Alpha", {"k": 1})])
    entry = write_taxonomy(path, same, "custom", "t")  # lineage tables list their ancestors again and again
    assert entry["nodes"] == 3 and entry["names"] == 3 and omnitax.open(path)["a"].attrs == {"k": 1}
    for other in (Rec("a", "b", "genus", "Alpha"), Rec("a", "r", "family", "Alpha"), Rec("a", "r", "genus", "Gamma"), Rec("a", "r", "genus", "Alpha", {"k": 2})):  # another parent, rank, name, attributes
        with pytest.raises(ValueError, match=r"node ids that appear twice with another parent, rank, name or attributes: 'a' "):
            write_taxonomy(tmp_path / "x.sqlite", Rows([Rec("r", None, "no rank", "root"), Rec("a", "r", "genus", "Alpha", {"k": 1}), other]), "custom", "t")
    monkeypatch.setattr("omnitax.dbwrite.BATCH", 10)  # repeats in other batches
    nodes = [Rec("r", None, "no rank", "root"), *(Rec(f"n{i}", "r", "species", f"N {i}") for i in range(30))]
    assert write_taxonomy(tmp_path / "y.sqlite", Rows([*nodes, Rec("n3", "r", "species", "N 3")]), "custom", "t")["nodes"] == 31  # the same row in another batch: fine
    with pytest.raises(ValueError, match="'n4'"):
        write_taxonomy(tmp_path / "z.sqlite", Rows([*nodes, Rec("n4", "r", "genus", "N 4")]), "custom", "t")  # the same id in another batch, another rank
    assert files(tmp_path) == ["t.sqlite", "y.sqlite"]


def test_parents_that_are_no_nodes_are_roots_and_a_warning_says_so(tmp_path: Path, caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="omnitax"):
        write_taxonomy(tmp_path / "t.sqlite", tree(("r", None), *((f"n{i}", f"nowhere{i}") for i in range(8)), ("ok", "r")), "custom", "t")
    (warning,) = [r.getMessage() for r in caplog.records if "no node" in r.getMessage()]
    assert warning.startswith("8 nodes have a parent that is no node and are roots: 'n0' (parent 'nowhere0'), 'n1'") and "'n5'" not in warning  # a few examples
    assert omnitax.open(tmp_path / "t.sqlite")["n3"].parent is None


def test_the_layout_number_ignores_comments_and_whitespace() -> None:
    from omnitax.schema import LAYOUT, SCHEMA, TRIGRAM_INDEX, WORD_INDEX, fingerprint

    ddl = SCHEMA + WORD_INDEX + TRIGRAM_INDEX
    assert fingerprint(ddl) == LAYOUT
    assert fingerprint(ddl.replace("-- ", "-- (changed) ").replace("(", "( ").replace("\n", "\n\n")) == LAYOUT  # comments and whitespace
    assert fingerprint(ddl.replace("lft INTEGER", "lft2 INTEGER")) != LAYOUT and fingerprint(ddl.replace("NOT NULL", "", 1)) != LAYOUT  # what the DDL says


def test_the_ddl_of_the_docs_is_the_one_of_the_schema() -> None:
    import re

    from omnitax.schema import INDEXES, TABLES

    def normal(ddl: str) -> str:
        ddl = re.sub(r"--[^\n]*", "", ddl)
        ddl = re.sub(r"IF NOT EXISTS ", "", ddl)
        ddl = ddl.replace("DEFERRABLE INITIALLY DEFERRED", "")  # said once in the text: every foreign key is
        return re.sub(r"\s+", "", ddl)

    doc = (Path(__file__).parent.parent / "docs" / "reference" / "database.md").read_text()
    (block,) = re.findall(r"```sql\n(.*?)```", doc, re.S)
    assert normal(block) == normal(TABLES + "".join(INDEXES.values()))


def test_a_path_may_hold_characters_that_a_uri_gives_a_meaning(tmp_path: Path) -> None:
    path = tmp_path / "odd ?#%41 name" / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    tax = omnitax.open(path)
    assert tax.get("2").name == "Alpha" and omnitax.taxonomies(path)[0]["label"] == "custom:t"
    tax.close()


# -- a write into the file is not another file ---------------------------------


def test_a_write_into_the_file_is_not_another_file_and_a_connection_opened_after_it_is_fine(tmp_path: Path) -> None:
    from omnitax.sqlite import SqliteStore

    path = tmp_path / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    store = SqliteStore(path)
    view = store._view()
    view.close()  # no idle connection: the next one is opened
    os.utime(path, ns=(1, 1))  # (what any write of another taxonomy does to the file's times)
    with view.conn() as db:
        assert db.execute("SELECT count(*) FROM node").fetchone()[0] == 2
    write_taxonomy(path, named("Beta"), "custom", "u")
    assert store._view() is view and store.nodes(["2"])["2"].name == "Alpha"  # the same view: the taxonomy was not touched


def test_readers_go_on_while_other_taxonomies_are_written_into_their_file(tmp_path: Path) -> None:
    from omnitax.sqlite import SqliteStore

    path, failures, stop = tmp_path / "t.sqlite", [], threading.Event()
    write_taxonomy(path, named(*(f"N {i}" for i in range(2000))), "custom", "a", fuzzy=False)
    store = SqliteStore(path, "custom:a")

    def read() -> None:
        while not stop.is_set():
            try:
                assert store.nodes(["5"])["5"].name == "N 3" and len(list(store.of_rank("no rank"))) == 1
            except BaseException as error:
                failures.append(error)

    readers = [threading.Thread(target=read) for _ in range(4)]
    for t in readers:
        t.start()
    for i in range(4):
        write_taxonomy(path, named(*(f"N {j}" for j in range(2000))), "custom", f"b{i}", fuzzy=False)
    stop.set()
    for t in readers:
        t.join()
    assert failures == []


def test_a_file_that_is_another_one_by_the_time_a_call_or_a_stream_starts_is_read_again(tmp_path: Path, monkeypatch) -> None:
    from omnitax.sqlite import FileChanged, SqliteStore, _View

    path = tmp_path / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    store = SqliteStore(path)
    real, left = _View.conn, [0]

    def conn(self, check=True):  # the first connection that is asked for finds another file
        if left[0]:
            left[0] -= 1
            raise FileChanged("replaced")
        return real(self, check)

    monkeypatch.setattr(_View, "conn", conn)
    left[0] = 1
    assert store.nodes(["2"])["2"].name == "Alpha"  # a call: once more
    left[0] = 1
    assert [r.id for r, _ in store.subtree("1")] == ["1", "2"]  # a stream before its first item: once more
    store._v = None
    left[0] = 1
    assert store.nodes(["2"])  # a new view: once more
    left[0] = 99
    with pytest.raises(FileChanged):  # again and again is an error
        store.nodes(["2"])


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_an_error_that_is_not_a_foreign_file_is_said_as_it_is(tmp_path: Path) -> None:
    path = tmp_path / "ro" / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    (path.parent / "t.sqlite-wal").write_bytes(b"")  # what a reader that could not clean up leaves (a copy of the file may have it): an empty -wal and no -shm
    for f in path.parent.iterdir():
        os.chmod(f, 0o444)
    os.chmod(path.parent, 0o555)  # an empty -wal and no -shm, and nowhere to make one
    try:
        with pytest.raises(sqlite3.OperationalError, match=r"t\.sqlite: ") as raised:
            omnitax.taxonomies(path)
        assert not isinstance(raised.value, ValueError)  # not "not an omnitax file"
    finally:
        os.chmod(path.parent, 0o755)


def test_replacing_a_taxonomy_says_that_the_file_stays_as_it_was_if_the_write_fails(tmp_path: Path, caplog) -> None:
    write_taxonomy(tmp_path / "t.sqlite", named("Alpha"), "custom", "t")
    with caplog.at_level(logging.INFO, logger="omnitax"):
        write_taxonomy(tmp_path / "t.sqlite", named("Beta"), "custom", "t")
    assert any(r.getMessage() == "replacing custom:t (the file stays as it was if the write fails)" for r in caplog.records)


def test_a_taxonomy_replaced_after_the_view_was_checked_is_read_again(tmp_path: Path, monkeypatch) -> None:
    from omnitax.sqlite import FileChanged, SqliteStore

    path = tmp_path / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    store = SqliteStore(path)
    stale = store._view()
    write_taxonomy(path, named("Beta"), "custom", "t")  # the index tables of the view's taxonomy (ft1, ...) are gone
    with pytest.raises(FileChanged), stale.conn() as db:
        stale.search(db, "alpha", None, "prefix", 5, None, None)
    real, views = SqliteStore._view, [stale]
    monkeypatch.setattr(SqliteStore, "_view", lambda self: views.pop() if views else real(self))  # the replacement comes between the check and the query
    assert [h.name for h in store.search("beta", None, "prefix", 5, None, None)] == ["Beta"]


def test_a_read_sees_one_snapshot_so_a_replacement_in_the_middle_is_never_an_empty_answer(tmp_path: Path) -> None:
    from omnitax.sqlite import SqliteStore

    path = tmp_path / "t.sqlite"
    write_taxonomy(path, named("Alpha"), "custom", "t")
    store = SqliteStore(path)
    stale = store._view()
    with stale.conn() as db:  # the call has begun: its snapshot is the file with Alpha
        write_taxonomy(path, named("Beta"), "custom", "t")  # committed by a writer meanwhile
        assert [h.name for h in stale.search(db, "alpha", None, "prefix", 5, None, None)] == ["Alpha"]  # still the old file, all of it (not no rows of the old row id)
    assert [h.name for h in store.search("beta", None, "prefix", 5, None, None)] == ["Beta"]
