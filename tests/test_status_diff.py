"""The status of an id (current, merged, deleted, not found) and ``diff`` of two versions, on a file and on a server: synthetic cases for each change,
the real NCBI subset (merged and deleted ids) and the real GTDB releases 226 and 232."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
from conftest import client_for_app

import omnitax
from omnitax import Taxonomy, cli
from omnitax.client import ClientError, NotFound
from omnitax.diff import COLUMNS, diff
from omnitax.remote import RemoteStore
from omnitax.server import create_app
from omnitax.store import Rec, Rows

REAL = Path(__file__).parent / "data" / "real"


def on_backend(backend: str, path: Path):
    """``(open, opened)``: ``open(label)`` gives that taxonomy of the file ``path`` on a backend; ``opened`` has what to close."""
    app = create_app(path) if backend == "remote" else None
    opened: list[Taxonomy] = []

    def get(label: str) -> Taxonomy:
        tax = omnitax.open(path, label) if app is None else Taxonomy(RemoteStore(client_for_app(app), label))
        opened.append(tax)
        return tax

    return get, opened


def node(id: str, parent: str | None, rank: str = "species", name: str | None = None) -> Rec:
    return Rec(id, parent, rank, name or id)


def synthetic_file(path: Path) -> Path:
    """Two versions of a small taxonomy with one of each change; the id of a node says what happens to it."""
    old = [
        node("R", None, "domain"), node("A", "R", "family"), node("B", "A", "genus", "Bee"), node("C", "A", "genus", "Cee"), node("D", "A", "genus"),
        node("keep", "B"), node("renamed", "B", name="Old name"), node("rank", "B"), node("moved", "B"), node("parent-merged", "C"),
        node("gone", "C"), node("merged", "C"), node("gone-too", "C"), node("P", "A", "genus", "Parent"), node("kid", "P"), node("shared", "D"),
    ]
    new = [
        node("R", None, "domain"), node("A", "R", "family"), node("B", "A", "genus", "Bee"), node("C", "A", "genus", "Cee"), node("D", "A", "genus"),
        node("keep", "B"), node("renamed", "B", name="New name"), node("rank", "B", "subspecies"), node("moved", "C"), node("parent-merged", "C"),
        node("target", "C"), node("P2", "A", "genus", "Parent"), node("kid", "P2"), node("shared", "D"),
        node("fresh", "D"),  # new: neither a node nor an alias before
        node("reborn", "D", name="A live taxon again"),  # an alias in OLD (merged into "keep"), a node in NEW
        node("risen", "D", name="Back from deletion"),  # deleted in OLD, a node in NEW
    ]
    old_aliases = [("reborn", "keep"), ("risen", None)]
    new_aliases = [("merged", "target"), ("gone-too", None), ("P", "P2"), ("shared", "keep")]  # "shared" is a node in NEW too: the node wins
    Taxonomy.build(Rows(old, aliases=old_aliases), "chg", "1", path=path).close()
    Taxonomy.build(Rows(new, aliases=new_aliases), "chg", "2", path=path).close()
    return path


@pytest.fixture(scope="module", params=["sqlite", "remote"])
def versions(request, tmp_path_factory):
    path = synthetic_file(tmp_path_factory.mktemp("chg") / "chg.sqlite")
    get, opened = on_backend(request.param, path)
    yield get("chg:1"), get("chg:2"), path
    for tax in opened:
        tax.close()


def seen(changes) -> dict[tuple[str, str], tuple]:
    return {(c.change, c.id): (c.old and c.old.name, c.new and c.new.name, c.into) for c in changes}


def test_every_change_of_two_versions(versions) -> None:
    old, new, _ = versions
    found = seen(old.diff(new))
    assert found == {
        ("new", "fresh"): (None, "fresh", None),
        ("new", "target"): (None, "target", None),
        ("new", "P2"): (None, "Parent", None),
        ("deleted", "gone"): ("gone", None, None),
        ("deleted", "gone-too"): ("gone-too", None, None),  # an alias to nothing in NEW
        ("merged", "merged"): ("merged", "target", "target"),
        ("merged", "P"): ("Parent", "Parent", "P2"),
        ("renamed", "renamed"): ("Old name", "New name", None),
        ("rank", "rank"): ("rank", "rank", None),
        ("parent", "moved"): ("moved", "moved", None),
        ("reused_merged", "reborn"): ("keep", "A live taxon again", "keep"),  # what it meant in OLD: the node it was merged into
        ("reused_deleted", "risen"): (None, "Back from deletion", None),
    }
    # no change for "parent-merged" (its parent is the same), "kid" (its old parent P was merged into its new parent P2) and "shared" (a node in both: the alias is ignored)


def test_the_table_and_the_summary(versions, capsys) -> None:
    old, new, path = versions
    rows = {c.id: c.row() for c in old.diff(new)}
    assert rows["renamed"] == ["renamed", "renamed", "Old name", "New name", "species", "species", "B", "B", ""]
    assert rows["reborn"] == ["reused_merged", "reborn", "keep", "A live taxon again", "species", "species", "B", "D", "keep"]  # the old rank and parent are those of "keep" (OLD)
    assert rows["risen"] == ["reused_deleted", "risen", "", "Back from deletion", "", "species", "", "D", ""]
    argv = ["diff", "--db", str(path), "-t", "chg:1", "chg:2"]
    assert cli.main(argv) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split("\t") == list(COLUMNS) and len(lines) == 13 and Counter(line.split("\t")[0] for line in lines[1:])["new"] == 3
    assert cli.main([*argv, "--summary"]) == 0
    assert dict(line.split("\t") for line in capsys.readouterr().out.splitlines()[1:]) == {
        "new": "3", "deleted": "2", "merged": "2", "renamed": "1", "rank": "1", "parent": "1", "reused_merged": "1", "reused_deleted": "1"}


def test_a_version_against_itself_is_empty_and_batches_do_not_matter(versions) -> None:
    old, new, _ = versions
    assert list(old.diff(old)) == [] and list(new.diff(new)) == []
    assert sorted(diff(old, new, batch=1)) == sorted(old.diff(new))  # one id at a time asks the other version more often, and finds the same


def test_status_of_ids(versions) -> None:
    old, new, _ = versions
    answers = new.status(["keep", "merged", "gone-too", "never", "shared", "P", 1])
    assert [(s.id, s.status, s.taxon and s.taxon.id) for s in answers] == [
        ("keep", "current", "keep"), ("merged", "merged", "target"), ("gone-too", "deleted", None), ("never", "not found", None), ("shared", "current", "shared"), ("P", "merged", "P2"), ("1", "not found", None)]
    assert new.status([]) == [] and [s.status for s in old.status(["risen", "risen", "reborn"])] == ["deleted", "deleted", "merged"]
    assert old.get("risen") is None and old.get("reborn").id == "keep"  # the existing lookups are as they were


def test_two_files(versions, tmp_path, capsys) -> None:
    _, _, path = versions
    other = tmp_path / "other.sqlite"
    omnitax.open(path, "chg:2").save(str(other))
    assert cli.main(["diff", "--db", str(path), "-t", "chg:1", "chg:2", "--new-db", str(other), "--summary"]) == 0
    assert "reused_merged\t1" in capsys.readouterr().out.splitlines()


def test_diff_needs_the_nodes_in_the_order_of_their_ids() -> None:
    class Unordered:
        def __init__(self, ids):
            self.kind = "x"
            self.store = type("Store", (), {"rows": lambda _: Rows([node(i, None) for i in ids]), "aliases": lambda _, ids: {}})()

    with pytest.raises(ValueError, match="order of their ids"):
        list(diff(Unordered(["b", "a"]), Unordered(["a", "b"])))


# -- the real data -----------------------------------------------------------------


@pytest.fixture(scope="module")
def real_ncbi_file(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("real") / "ncbi.sqlite"
    omnitax.load("ncbi", files=[REAL / "ncbi" / "new_taxdump.tar.gz"]).save(str(path))
    return path


@pytest.fixture(scope="module", params=["sqlite", "remote"])
def real_ncbi(request, real_ncbi_file):
    get, opened = on_backend(request.param, real_ncbi_file)
    yield get("ncbi")
    for tax in opened:
        tax.close()


@pytest.fixture(scope="module", params=["sqlite", "remote"])
def real_gtdb(request, tmp_path_factory):
    path = tmp_path_factory.mktemp("real") / "gtdb.sqlite"
    for release in (226, 232):
        files = [REAL / "gtdb" / f"r{release}" / f"{p}_taxonomy_r{release}.tsv.gz" for p in ("ar53", "bac120")]
        omnitax.load("gtdb", str(release), files=files).save(str(path))
    get, opened = on_backend(request.param, path)
    yield get("gtdb:226"), get("gtdb:232")
    for tax in opened:
        tax.close()


def test_status_on_the_real_ncbi_subset(real_ncbi) -> None:
    aliases = dict(real_ncbi.store.rows().aliases)
    merged = sorted(i for i, new in aliases.items() if new)
    deleted = sorted(i for i, new in aliases.items() if new is None)
    assert len(merged) > 40 and len(deleted) > 20  # the subset keeps the merged and deleted ids of its nodes
    answers = real_ncbi.status(["562", "nope", *merged, *deleted])
    assert [a.status for a in answers] == ["current", "not found", *["merged"] * len(merged), *["deleted"] * len(deleted)]
    assert answers[0].taxon.name == "Escherichia coli"
    for answer in answers[2 : 2 + len(merged)]:
        assert answer.taxon is not None and answer.taxon.id != answer.id and answer.taxon == real_ncbi.get(answer.id)  # the taxon is what get() gives
    assert all(a.taxon is None for a in answers[2 + len(merged) :]) and real_ncbi.get(deleted[0]) is None  # get() cannot tell a deleted id from an unknown one
    assert real_ncbi.status(["13137"])[0] == ("13137", "merged", real_ncbi["28248"])


def test_lookup_and_lineage_say_when_the_answer_is_for_a_merged_id(real_ncbi_file, capsys) -> None:
    where = ["--db", str(real_ncbi_file)]
    assert cli.main(["lookup", *where, "13137", "562"]) == 0
    captured = capsys.readouterr()
    assert captured.err == "omnitax: merged: 13137 is now 28248\n"
    assert [line.split("\t")[0] for line in captured.out.splitlines()] == ["id", "28248", "562"]  # the table is as it was
    assert cli.main(["lineage", *where, "13137"]) == 0
    captured = capsys.readouterr()
    assert captured.err == "omnitax: merged: 13137 is now 28248\n" and captured.out.splitlines()[1].startswith("13137\t")


def test_annotate_counts_the_merged_and_the_deleted_ids(real_ncbi_file, tmp_path, capsys) -> None:
    table = tmp_path / "ids.tsv"
    table.write_text("taxid\n562\n13137\n1028655\nnope\n")
    assert cli.main(["annotate", str(table), "--db", str(real_ncbi_file), "--add", "id,status", "--sep", "\\t"]) == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines() == ["taxid\tid\tstatus", "562\t562\tcurrent", "13137\t28248\tmerged", "1028655\t\tdeleted", "nope\t\tnot found"]
    assert "annotate: 4 rows, 2 resolved (1 merged), 1 deleted, 1 ids not found, 0 ambiguous (left empty)" in captured.err


def test_the_changes_between_gtdb_226_and_232(real_gtdb) -> None:
    old, new = real_gtdb
    changes = list(old.diff(new))
    assert Counter(c.change for c in changes) == {"new": 363, "deleted": 2, "parent": 3}  # of the subsets; GTDB names its nodes by their names: no renames, and lists no merged ids
    assert {c.id for c in changes if c.change == "deleted"} == {"f__Sedimenticolaceae", "s__Ruminococcoides intestinalis"}
    assert sorted((c.id, c.old.parent, c.new.parent) for c in changes if c.change == "parent") == [  # a family that was dissolved: its genera went to another one
        ("g__Sedimenticola", "f__Sedimenticolaceae", "f__Chromatiaceae"), ("g__Sedimenticola_A", "f__Sedimenticolaceae", "f__Chromatiaceae"), ("g__Thiolapillus", "f__Sedimenticolaceae", "f__Chromatiaceae")]
    assert Counter(c.change for c in new.diff(old)) == {"deleted": 363, "new": 2, "parent": 3}  # and the other way round


def test_a_version_against_itself_on_the_real_ncbi_subset(real_ncbi) -> None:
    assert list(real_ncbi.diff(real_ncbi)) == []


class OldServer:
    """A server of 0.1.0 as a client sees it: no ``aliases`` route (404, with whatever body a proxy in front may give); everything else as it is."""

    def __init__(self, tax: Taxonomy, body: str = "Not Found") -> None:
        self.client, self.asked, self.body = tax.store.client, [], body
        self.post = self.client.post
        self.client.post = self

    def __call__(self, path, payload):
        if path.endswith("/aliases"):
            self.asked.append(path)
            raise NotFound(f"server error (404): {self.body}", 404)
        return self.post(path, payload)


@pytest.fixture
def remote_gtdb(tmp_path):
    """GTDB 226 and 232 in one file, on a server, opened anew for each test (a test may close it, and breaks the client)."""
    path = tmp_path / "gtdb.sqlite"
    for release in (226, 232):
        files = [REAL / "gtdb" / f"r{release}" / f"{p}_taxonomy_r{release}.tsv.gz" for p in ("ar53", "bac120")]
        omnitax.load("gtdb", str(release), files=files).save(str(path))
    get, opened = on_backend("remote", path)
    yield get, path
    for tax in opened:
        tax.close()


@pytest.mark.parametrize("body", ["Not Found", "<html>404 from a proxy</html>"])
def test_a_server_of_0_1_0_cannot_say_what_is_deleted(remote_gtdb, caplog, body) -> None:
    """A server without the ``aliases`` route (0.1.0) answers 404: only what asks for the status fails, and says what to do (whatever the body of the
    404); everything that worked before works as it did, and the route is asked for once."""
    import logging

    from omnitax.annotate import annotate
    from omnitax.remote import OlderServer

    get, _ = remote_gtdb
    old = get("gtdb:226")
    server = OldServer(old, body)
    rows = [["g__Sedimenticola"], ["gone"], [""]]
    with pytest.raises(OlderServer, match=r"older than omnitax 0\.1\.1"):
        old.status(["gone"])
    with pytest.raises(ClientError, match=r"older than omnitax 0\.1\.1"):  # an OlderServer is a ClientError, and an omnitax.Unsupported
        list(annotate(old, rows, add=("id", "status")))
    with pytest.raises(omnitax.Unsupported):
        old.store.aliases(["x"])
    assert len(server.asked) == 1  # found out once, then remembered
    with caplog.at_level(logging.INFO, logger="omnitax"):
        assert list(annotate(old, rows, add=("id",))) == [["g__Sedimenticola", "g__Sedimenticola"], ["gone", ""], ["", ""]]
    assert "annotate: 3 rows, 1 empty, 1 resolved, 1 ids not found, 0 ambiguous (left empty)" in caplog.text  # the wording of 0.1.0
    assert old.get("gone") is None and old.get("g__Sedimenticola") is not None and len(server.asked) == 1


def test_a_taxonomy_that_is_gone_is_no_old_server(remote_gtdb) -> None:
    """A 404 on ``aliases`` is a missing route only when the taxonomy answers elsewhere on the same server."""
    get, _ = remote_gtdb
    old = get("gtdb:226")
    post = old.store.client.post

    def gone(path, payload):
        raise NotFound("server error (404): no taxonomy 'gtdb:226'", 404)

    old.store.client.post = gone
    with pytest.raises(NotFound, match="no taxonomy"):
        old.status(["x"])
    assert not old.store._no_aliases
    old.store.client.post = post


def test_commands_against_a_server_of_0_1_0_fail_before_they_write(remote_gtdb, monkeypatch, tmp_path, capsys) -> None:
    get, path = remote_gtdb
    table = tmp_path / "ids.tsv"
    table.write_text("id\ng__Sedimenticola\n")
    old = get("gtdb:226")
    OldServer(old)
    monkeypatch.setattr(cli, "_connect", lambda args, taxonomy=None: old if taxonomy is None else get(taxonomy))
    assert cli.main(["diff", "-t", "gtdb:226", "gtdb:232"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "older than omnitax 0.1.1" in captured.err  # not a header and some lines first
    assert cli.main(["annotate", str(table), "--add", "status"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "older than omnitax 0.1.1" in captured.err
    # the old side on a server of 0.1.0 with the new side in a file
    monkeypatch.undo()
    new_file = tmp_path / "new.sqlite"
    omnitax.open(path, "gtdb:232").save(str(new_file))
    monkeypatch.setattr(cli, "_connect", lambda args, taxonomy=None: old)
    assert cli.main(["diff", "-t", "gtdb:226", "gtdb:232", "--new-db", str(new_file)]) == 1
    assert capsys.readouterr().out == ""


def test_diff_refuses_taxonomies_of_different_kinds(versions, tmp_path, capsys) -> None:
    old, _, path = versions
    other = Taxonomy.build(Rows([node("R", None, "domain")]), "other", "1", path=tmp_path / "other.sqlite")
    with pytest.raises(ValueError, match="kind 'chg' with one of kind 'other'"):
        old.diff(other)  # at once: not when the first change is asked for
    assert cli.main(["diff", "--db", str(path), "-t", "chg:1", "other:1", "--new-db", str(tmp_path / "other.sqlite")]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "kind 'chg'" in captured.err
    other.close()


def test_what_the_docs_name_is_exported() -> None:
    assert omnitax.Status is omnitax.core.Status and omnitax.Change is omnitax.diff.Change and issubclass(omnitax.Unsupported, RuntimeError)
