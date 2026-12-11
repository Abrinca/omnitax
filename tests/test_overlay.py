"""Overlays: SQLite overlay files, JSON export/import (overlay only), live OverlayStore, and materialised apply()."""

from __future__ import annotations

import hashlib
import json
import logging
import random
from pathlib import Path

import pytest
from starlette.testclient import TestClient

import omnitax
from omnitax import cli
from omnitax.client import Client
from omnitax.overlay import (
    OverlayError,
    export_json,
    from_data,
    from_json,
    import_json,
    materialize,
    read_overlay,
    to_json,
    update_overlay,
    write_overlay,
)
from omnitax.remote import RemoteStore
from omnitax.server import Catalog, create_app
from omnitax.taxdump import taxid_hash

DATA = Path(__file__).parent / "data"

SAMPLE_NODES = [
    {"id": "abrinca:genus", "parent": "2", "rank": "genus", "name": "Abrincaea", "parent_name": "Bacteria"},
    {"id": "abrinca:sp", "parent": "abrinca:genus", "rank": "species", "name": "Abrincaea mira"},
    {"id": "abrinca:mag7", "parent": "abrinca:sp", "rank": "no rank", "name": "MAG 7", "attrs": {"note": 7}},
]
SAMPLE_LINKS = [
    {"key": "GCA_900000001.1", "node": "abrinca:mag7", "name": "MAG 7"},
    {"key": "mag7", "node": "abrinca:mag7", "kind": "seq"},
]


def make_overlay(
    path: Path,
    nodes: list[dict] = SAMPLE_NODES,
    links: list[dict] | None = SAMPLE_LINKS,
    remove: list[str] = (),
    uninformative: list[str] = (),
) -> Path:
    ov = from_data(nodes=nodes, links=links or (), remove=remove, uninformative=uninformative)
    return write_overlay(path, ov)


def state(tax: omnitax.Taxonomy) -> tuple:
    rows = tax.store.rows()
    return (
        sorted((r.id, r.parent, r.rank, r.name, tuple(sorted(r.attrs.items()))) for r in rows.nodes),
        sorted(rows.names),
        sorted(map(tuple, rows.aliases), key=str),
        sorted((tuple(g) for g in rows.links), key=str),
    )


def _ncbi_db(tmp_path: Path, name: str = "ncbi.sqlite", fuzzy: bool = True) -> Path:
    db_path = tmp_path / name
    omnitax.load("ncbi", "current", files=[DATA / "ncbi"], path=db_path, fuzzy=fuzzy).close()
    return db_path


# -- Materialised apply() over SQLite & JSON overlays ------------------------


def test_nodes_and_links_are_added(backend, tmp_path) -> None:
    ov_path = make_overlay(tmp_path / "ov.sqlite")
    ncbi = backend("ncbi:current").apply(ov_path)
    mag = ncbi["abrinca:mag7"]
    assert [t.name for t in mag.lineage()][1:] == ["Bacteria", "Abrincaea", "Abrincaea mira", "MAG 7"]
    assert mag.attrs == {"note": 7}
    assert ncbi.link("GCA_900000001.1").taxon.id == "abrinca:mag7"
    assert ncbi.link("mag7", "seq").taxon.id == "abrinca:mag7"
    assert ncbi["562"].name == "Escherichia coli"


def test_an_overlay_is_idempotent_and_does_not_depend_on_the_order_of_its_rows(backend, tmp_path) -> None:
    shuffled = random.Random(1).sample(SAMPLE_NODES, len(SAMPLE_NODES))
    base = backend("ncbi:current")
    ov_a = make_overlay(tmp_path / "a.sqlite", SAMPLE_NODES)
    ov_b = make_overlay(tmp_path / "b.sqlite", shuffled)
    once = base.apply(ov_a)
    assert state(once.apply(ov_a)) == state(once)
    assert state(base.apply(ov_b)) == state(once)


def test_changes_to_the_taxonomys_own_nodes_are_one_warning_with_the_details_at_debug(backend, tmp_path, caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="omnitax")
    ov_path = make_overlay(
        tmp_path / "ov.sqlite",
        [
            {"id": "564", "parent": "561", "name": "Escherichia fergusonii", "attrs": {"comments": "mine"}},
            {"id": "12908", "parent": "2"},
            {"id": "999", "parent": "561", "rank": "species"},
        ],
        None,
    )
    ncbi = backend("ncbi:current").apply(ov_path)
    assert ncbi["564"].name == "Escherichia fergusonii" and ncbi["564"].rank == "species" and ncbi["564"].attrs["comments"] == "mine"
    assert ncbi["12908"].parent.id == "2"
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "changes 2 of the taxonomy's own nodes" in warnings[0] and "564" in warnings[0] and "12908" in warnings[0]
    details = [r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG and "changes the node" in r.getMessage()]
    assert len(details) == 2


def test_merged_parents_are_followed(backend, tmp_path, caplog) -> None:
    caplog.set_level(logging.INFO, logger="omnitax")
    ov_path = make_overlay(tmp_path / "ov.sqlite", [{"id": "abrinca:strain", "parent": "12"}], None)
    ncbi = backend("ncbi:current").apply(ov_path)
    assert ncbi["abrinca:strain"].parent.id == "562"
    assert any(r.levelno == logging.INFO and "merged into 562" in r.getMessage() for r in caplog.records)


def test_removing_leaves_no_orphans_unless_they_are_dealt_with(backend, tmp_path) -> None:
    base = backend("ncbi:current")
    bad = make_overlay(tmp_path / "bad.sqlite", SAMPLE_NODES, None, remove=["561"])
    with pytest.raises(OverlayError, match="children without a parent: 562, 564, 999"):
        base.apply(bad)
    good = make_overlay(
        tmp_path / "good.sqlite",
        [{"id": "562", "parent": "2"}, {"id": "564", "parent": "2"}, {"id": "999", "parent": "2"}],
        None,
        remove=["561"],
    )
    ok = base.apply(good)
    assert ok.get("561") is None and ok["562"].parent.id == "2"
    assert not ok.search("Escherichia", match="exact")


@pytest.mark.parametrize(
    ("nodes", "problem"),
    [
        ([{"id": "123456", "parent": "2"}], "is a number"),
        ([{"id": "x:a", "parent": "777"}], "the parent 777 is deleted"),
        ([{"id": "x:a", "parent": "nope"}], "the parent nope is unknown"),
        ([{"id": "777", "parent": "2"}], "is a deleted id"),
        ([{"id": "12", "parent": "2"}], "is a merged id"),
        ([{"id": "x:a"}], "needs a parent"),
        ([{"id": "x:a", "parent": "562", "parent_name": "Escherichia albertii"}], "was the id reused"),
        ([{"id": "x:a", "parent": "x:b"}, {"id": "x:b", "parent": "x:a"}], "its own ancestor"),
        ([{"id": "561", "parent": "562"}], "its own ancestor"),
        ([{"id": "x:a", "parent": "2"}, {"id": "x:a", "parent": "2"}], "listed twice"),
    ],
)
def test_what_is_wrong_is_found(backend, nodes, problem) -> None:
    with pytest.raises(OverlayError, match=problem):
        backend("ncbi:current").apply(nodes=nodes)


def test_links_are_checked_too(backend) -> None:
    for links, problem in (
        ([{"key": "A_1", "node": "nope"}], "node nope .* unknown"),
        ([{"key": "A_1", "node": "777"}], "is deleted"),
        ([{"key": "A", "node": "562", "kind": "genome", "source": "s"}, {"key": "B", "node": "562", "kind": "seq", "source": "s"}], "two kinds"),
    ):
        with pytest.raises(OverlayError, match=problem):
            backend("ncbi:current").apply(links=links)
    fixed = backend("ncbi:current").apply(links=[{"key": "A_1.1", "node": "12"}])
    assert fixed.link("A_1.1").taxon.id == "562"


def test_a_source_of_the_taxonomy_keeps_its_kind(backend, tmp_path) -> None:
    base = backend("ncbi:current").with_links([("G1.1", "562", None, "s", "genome")])
    ov1 = make_overlay(tmp_path / "ov1.sqlite", [], [{"key": "mag", "node": "562", "kind": "seq", "source": "s"}])
    with pytest.raises(OverlayError, match="source s has links of two kinds"):
        base.apply(ov1)
    with pytest.raises(OverlayError, match="source s has links of two kinds"):
        base.apply(links=[{"key": "mag", "node": "562", "kind": "seq", "source": "s"}])
    ov_a = make_overlay(tmp_path / "a.sqlite", [], [{"key": "G2", "node": "562", "source": "t"}])
    ov_b = make_overlay(tmp_path / "b.sqlite", [], [{"key": "mag", "node": "562", "kind": "seq", "source": "t"}])
    with pytest.raises(OverlayError, match="source t has links of two kinds"):
        base.apply([ov_a, ov_b])
    assert base.apply(links=[{"key": "G2.1", "node": "562", "source": "s"}]).link("G2.1").source == "s"


def test_the_parent_name_is_checked_for_merged_parents_and_parents_the_overlay_adds(backend) -> None:
    base = backend("ncbi:current")
    with pytest.raises(OverlayError, match=r"the parent 562 is called .* not 'Nothing like it'"):
        base.apply(nodes=[{"id": "x:a", "parent": "12", "parent_name": "Nothing like it"}])
    with pytest.raises(OverlayError, match="the parent x:p is called 'Parent' here, not 'Other'"):
        base.apply(nodes=[{"id": "x:p", "parent": "2", "name": "Parent"}, {"id": "x:c", "parent": "x:p", "parent_name": "Other"}])
    fine = base.apply(
        nodes=[
            {"id": "x:p", "parent": "2", "name": "Parent"},
            {"id": "x:c", "parent": "x:p", "parent_name": "Parent"},
            {"id": "x:d", "parent": "12", "parent_name": "Escherichia coli"},
        ]
    )
    assert fine["x:c"].parent.id == "x:p" and fine["x:d"].parent.id == "562"


def test_an_empty_id_in_data_is_an_error(backend) -> None:
    for node in ({"id": "", "parent": "2"}, {"id": "  ", "parent": "2"}, {"id": None, "parent": "2"}, {"parent": "2"}):
        with pytest.raises(OverlayError, match=r"nodes\[0\]: no id"):
            backend("ncbi:current").apply(nodes=[node])
    for link in (
        {"key": None, "node": "562"},
        {"key": "GCF_1.1", "node": None},
        {"key": "", "node": "562"},
        {"key": " ", "node": "562"},
        {"key": "GCF_1.1", "node": ""},
        {"node": "562"},
    ):
        with pytest.raises(OverlayError, match=r"links\[0\]: a link needs a key and a node"):
            backend("ncbi:current").apply(links=[link])


def test_taxonomies_of_strings_may_have_new_ids_that_are_numbers(backend) -> None:
    gtdb = backend("gtdb:232")
    top = next(r for r in gtdb.store.rows().nodes if r.parent is None).id
    assert gtdb.apply(nodes=[{"id": "123456", "parent": top}])["123456"]


def test_the_files_are_in_the_provenance_with_their_role(tmp_path) -> None:
    ov_path = make_overlay(tmp_path / "ov.sqlite")
    ncbi = omnitax.load("ncbi", "current", files=[DATA / "ncbi"]).apply(ov_path)
    entries = [f for f in ncbi.provenance["files"] if f.get("role") == "overlay"]
    assert len(entries) == 1 and Path(entries[0]["source"]).name == "ov.sqlite"
    assert entries[0]["sha256"] == hashlib.sha256(ov_path.read_bytes()).hexdigest()
    assert len(ncbi.provenance["files"]) == 6 + 1


def test_build_applies_overlays_and_a_failure_leaves_the_file_alone(tmp_path) -> None:
    out = tmp_path / "t.sqlite"
    good = make_overlay(tmp_path / "good.sqlite")
    bad = make_overlay(tmp_path / "bad.sqlite", [{"id": "x:a", "parent": "nope"}], None)
    build = ["build", "-o", str(out), "--file", f"ncbi={DATA / 'ncbi'}", "ncbi:current", "-q"]
    assert cli.main([*build, "--overlay", str(good)]) == 0
    before = out.read_bytes()
    with omnitax.open(out, "ncbi") as ncbi:
        assert ncbi["abrinca:mag7"].name == "MAG 7"
        assert {f.get("role") for f in ncbi.provenance["files"]} == {None, "overlay"}
    assert cli.main([*build, "--overlay", str(good), "--overlay", str(bad)]) == 1
    assert out.read_bytes() == before
    assert cli.main([*build, "--overlay", str(good)]) == 0


def test_a_taxdump_of_an_overlaid_ncbi_hashes_only_the_new_ids(backend, tmp_path) -> None:
    ov_path = make_overlay(tmp_path / "ov.sqlite")
    ncbi = backend("ncbi:current").apply(ov_path)
    out = tmp_path / "dump"
    summary = ncbi.write_taxdump(out)
    assert summary["ids"] == "keep"
    nodes = {f[0]: f for f in (line.removesuffix("\t|").split("\t|\t") for line in (out / "nodes.dmp").read_text().splitlines())}
    genus = taxid_hash("genus", "Abrincaea")
    species = taxid_hash("species", "Abrincaea mira")
    assert nodes[str(genus)][1:3] == ["2", "genus"] and nodes[str(species)][1:3] == [str(genus), "species"]
    assert nodes["562"][1] == "561"
    mapping = dict(line.split("\t") for line in (out / "taxid.map").read_text().splitlines())
    assert mapping["GCA_900000001.1"] == str(taxid_hash("no rank", "MAG 7"))
    assert "abrinca:mag7" not in (out / "nodes.dmp").read_text()


def test_a_made_id_never_takes_one_of_the_export(tmp_path, monkeypatch) -> None:
    from omnitax import taxdump

    ncbi = omnitax.load("ncbi", "current", files=[DATA / "ncbi"])
    ov_path = make_overlay(
        tmp_path / "ov.sqlite",
        [{"id": "x:a", "parent": "2", "rank": "genus", "name": "Abrincaea"}, {"id": "x:b", "parent": "2", "rank": "genus", "name": "Abrincaea"}],
        None,
    )
    taken = taxid_hash("genus", "Abrincaea")
    monkeypatch.setattr(taxdump, "taxid_hash", lambda rank, name: 562 if name == "Abrincaea" else taxid_hash(rank, name))
    out = tmp_path / "dump"
    ncbi.apply(ov_path).write_taxdump(out)
    ids = [line.split("\t")[0] for line in (out / "nodes.dmp").read_text().splitlines()]
    assert len(ids) == len(set(ids)) and taken > 0
    assert ids.count("562") == 1 and "563" in ids and "565" in ids


def test_an_overlay_extends_the_uninformative_nodes(backend, tmp_path) -> None:
    ncbi = backend("ncbi:current")
    assert ncbi.uninformative == ("12908", "28384", "48479")
    ov_path = make_overlay(tmp_path / "ov.sqlite", [], None, uninformative=["999", "12908"])
    more = ncbi.apply(ov_path, uninformative=["12"])
    assert more.uninformative == ("12908", "999", "562")
    assert more.consensus({"562": 1, "999": 5}, exclude=more.uninformative) is None
    with pytest.raises(OverlayError, match="the uninformative node nope is unknown"):
        ncbi.apply(uninformative=["nope"])
    gone = ncbi.apply(remove=["999"], nodes=[])
    assert "999" not in gone.uninformative


def test_taxonomies_without_the_declaration_have_none(backend) -> None:
    assert backend("gtdb:232").uninformative == ()


def test_a_node_that_is_changed_and_removed_is_an_error(backend) -> None:
    base = backend("ncbi:current")
    with pytest.raises(OverlayError, match=r"both in nodes and removed: 561"):
        base.apply(nodes=[{"id": "561", "parent": "2"}], remove=["561"])


# -- JSON export and import (only the overlay is exported) -------------------


def test_json_export_import_round_trip_and_only_overlay_exported(tmp_path) -> None:
    base_db = _ncbi_db(tmp_path)
    ov_db = make_overlay(
        tmp_path / "coll.sqlite",
        nodes=[
            *SAMPLE_NODES,
            {"id": "564", "name": "Escherichia fergusonii"},  # parent omitted (parent_set=0)
            {"id": "abrinca:root", "parent": None, "rank": "no rank", "name": "Custom Root"},  # explicit root (parent=None)
        ],
        links=SAMPLE_LINKS,
        remove=["999"],
        uninformative=["12908"],
    )
    json_path = tmp_path / "coll.json"
    text = export_json(ov_db, json_path)
    data = json.loads(text)
    assert set(data) == {"nodes", "links", "remove", "uninformative"}
    # Only overlay nodes are in JSON — never NCBI's base nodes (like 1, 2, 561, 562)
    node_ids = {n["id"] for n in data["nodes"]}
    assert node_ids == {"abrinca:genus", "abrinca:sp", "abrinca:mag7", "564", "abrinca:root"}
    assert "562" not in node_ids and "2" not in node_ids
    # parent omitted vs parent null preserved cleanly
    by_id = {n["id"]: n for n in data["nodes"]}
    assert "parent" not in by_id["564"]
    assert "parent" in by_id["abrinca:root"] and by_id["abrinca:root"]["parent"] is None
    assert by_id["abrinca:mag7"]["attrs"] == {"note": 7}

    # Import JSON back into a new overlay SQLite file, validating against base
    ov_db2 = tmp_path / "coll2.sqlite"
    with omnitax.open(base_db, "ncbi") as base:
        import_json(json_path, ov_db2, base=base)
    assert to_json(read_overlay(ov_db2)) == text

    # Exporting from an overlaid Taxonomy exports ONLY the overlay; a plain Taxonomy is refused
    with omnitax.open(base_db, "ncbi", overlay=ov_db) as overlaid:
        assert export_json(overlaid) == text
    with omnitax.open(base_db, "ncbi") as plain, pytest.raises(OverlayError, match="only an overlay"):
        export_json(plain)


def test_json_validation_and_tsv_is_rejected(tmp_path) -> None:
    # Old TSV directory is rejected
    tsv_dir = tmp_path / "old_tsv"
    tsv_dir.mkdir()
    (tsv_dir / "nodes.tsv").write_text("id\tparent\nabrinca:x\t2\n")
    with pytest.raises(OverlayError, match="not an overlay file"):
        read_overlay(tsv_dir)
    with pytest.raises(OverlayError, match="not valid JSON"):
        read_overlay(tsv_dir / "nodes.tsv")

    # Non-UTF-8 JSON file is rejected
    bad_utf8 = tmp_path / "bad.json"
    bad_utf8.write_bytes(b'{"nodes":[{"id":"x","parent":"2","name":"caf\xe9"}]}')
    with pytest.raises(OverlayError, match="not UTF-8"):
        read_overlay(bad_utf8)

    # UTF-8 BOM in JSON is accepted
    bom = tmp_path / "bom.json"
    bom.write_bytes(b'\xef\xbb\xbf{"nodes":[{"id":"abrinca:x","parent":"2","name":"X"}]}')
    assert read_overlay(bom).nodes[0].id == "abrinca:x"

    # Unknown top-level / node fields are caught
    with pytest.raises(OverlayError, match="unknown top-level"):
        from_json('{"removed": ["999"]}')
    with pytest.raises(OverlayError, match="unknown node field"):
        from_json('{"nodes": [{"id": "x:a", "parents": "2"}]}')


def test_incremental_update_overlay_and_hot_reload(tmp_path) -> None:
    base_db = _ncbi_db(tmp_path)
    ov_db = tmp_path / "coll.sqlite"

    with omnitax.open(base_db, "ncbi") as base:
        update_overlay(
            ov_db,
            nodes=[{"id": "dsmz:sp1", "parent": "561", "rank": "species", "name": "Escherichia nova", "parent_name": "Escherichia"}],
            links=[{"key": "GCA_800000001.1", "node": "dsmz:sp1"}],
            base=base,
        )

    # Mount live — pure base_db is untouched
    base_bytes = base_db.read_bytes()
    with omnitax.open(base_db, "ncbi", overlay=ov_db) as live:
        assert live["dsmz:sp1"].name == "Escherichia nova"
        assert live.link("GCA_800000001.1").taxon.id == "dsmz:sp1"

        # Add a second pending species and drop the first (e.g. accepted by NCBI) — hot-reloads without reopening!
        with omnitax.open(base_db, "ncbi") as base:
            update_overlay(
                ov_db,
                nodes=[{"id": "dsmz:sp2", "parent": "561", "rank": "species", "name": "Escherichia altera"}],
                drop_nodes=["dsmz:sp1"],
                drop_links=["GCA_800000001.1"],
                base=base,
            )

        assert live.get("dsmz:sp1") is None
        assert live["dsmz:sp2"].name == "Escherichia altera"
        assert live.link("GCA_800000001.1") is None

        # A bad update fails validation and leaves the overlay SQLite untouched
        ov_before = ov_db.read_bytes()
        with omnitax.open(base_db, "ncbi") as base, pytest.raises(OverlayError, match="unknown"):
            update_overlay(ov_db, nodes=[{"id": "dsmz:bad", "parent": "does_not_exist"}], base=base)
        assert ov_db.read_bytes() == ov_before
        assert live["dsmz:sp2"].name == "Escherichia altera"

    assert base_db.read_bytes() == base_bytes  # pure base DB was never touched


# -- Live OverlayStore equivalence against materialised apply() --------------


def _assert_stores_equivalent(live: omnitax.Taxonomy, mat: omnitax.Taxonomy, queries: dict) -> None:
    """Assert that every Store primitive returns identical results on ``live`` (OverlayStore) and ``mat`` (materialised SqliteStore)."""
    assert state(live) == state(mat)
    assert dict(live.store.ranks) == dict(mat.store.ranks)
    assert dict(live.store.name_classes) == dict(mat.store.name_classes)
    assert {k: (v.kind, v.links) for k, v in live.link_sources.items()} == {k: (v.kind, v.links) for k, v in mat.link_sources.items()}
    assert live.uninformative == mat.uninformative
    assert [r.id for r in live.roots()] == [r.id for r in mat.roots()]

    ids = queries["ids"]
    assert live.store.nodes(ids) == mat.store.nodes(ids)
    assert live.store.aliases(ids) == mat.store.aliases(ids)
    assert live.store.ancestors(ids) == mat.store.ancestors(ids)
    assert live.store.ancestors(ids, attrs=False) == mat.store.ancestors(ids, attrs=False)
    for pid in ids:
        l_kids = sorted(live.store.children([pid]).get(pid, []), key=lambda r: r.id)
        m_kids = sorted(mat.store.children([pid]).get(pid, []), key=lambda r: r.id)
        assert l_kids == m_kids
    assert live.store.names(ids) == mat.store.names(ids)

    for rank in live.store.ranks:
        assert sorted(live.store.of_rank(rank), key=lambda r: r.id) == sorted(mat.store.of_rank(rank), key=lambda r: r.id)

    for sub_id in queries["subtrees"]:
        l_sub = list(live.store.subtree(sub_id))
        m_sub = list(mat.store.subtree(sub_id))
        assert {r.id: (r, leaf) for r, leaf in l_sub} == {r.id: (r, leaf) for r, leaf in m_sub}
        # Verify pre-order: every node's parent (if inside subtree) appeared before it
        seen: set[str] = set()
        in_sub = {r.id for r, _ in l_sub}
        for rec, _ in l_sub:
            if rec.parent in in_sub:
                assert rec.parent in seen, f"pre-order violated for {rec.id} (parent {rec.parent})"
            seen.add(rec.id)
        assert sorted(live.store.links_under(sub_id)) == sorted(mat.store.links_under(sub_id))

    for kind, bases in queries["links"]:
        assert live.store.links(kind, bases) == mat.store.links(kind, bases)
        assert live.store.links(kind, bases, attrs=False) == mat.store.links(kind, bases, attrs=False)

    assert live.store.by_name(queries["by_name"]) == mat.store.by_name(queries["by_name"])
    for within in queries.get("by_name_within", ()):
        assert live.store.by_name(queries["by_name"], within) == mat.store.by_name(queries["by_name"], within), f"mismatch for by_name(within={within!r})"

    for text, rank, match, limit, classes, within in queries["searches"]:
        l_hits = live.store.search(text, rank, match, limit, classes, within)
        m_hits = mat.store.search(text, rank, match, limit, classes, within)
        assert l_hits == m_hits, f"mismatch for search({text!r}, rank={rank!r}, match={match!r}, limit={limit}, classes={classes!r}, within={within!r})"


def test_live_overlay_matches_materialised_on_complex_edits_and_nested_moves(tmp_path) -> None:
    """Adversarial overlay: additions, renames, rank changes, removals, link replacements, AND nested reparentings."""
    base_db = tmp_path / "base.sqlite"
    # Build an NCBI fixture with extra links so we test link replacement & removal too
    base_tax = omnitax.load("ncbi", "current", files=[DATA / "ncbi"]).with_links(
        [
            ("GCF_000005845.2", "562", "E. coli K12", "ncbi-assemblies", "genome"),
            ("GCF_000009999.1", "999", "Removed sp", "ncbi-assemblies", "genome"),
            ("GCF_000005640.1", "564", "E. fergusonii", "ncbi-assemblies", "genome"),
        ]
    )
    base_tax.save(str(base_db), fuzzy=True)
    base_tax.close()

    # Complex overlay:
    # - Add new genus abrinca:genus under Bacteria (2), species abrinca:sp under it, strain abrinca:mag7 under that
    # - Reparent 561 (Escherichia) under abrinca:genus (moving whole Escherichia clade!)
    # - Nested move: move 562 (E. coli, inside 561) BACK directly under Bacteria (2)!
    # - Rename 564 and change its rank from species -> subspecies (testing rank_changed & synonym preservation!)
    # - Remove 999 (child of 561) and replace link GCF_000005845.2 on source ncbi-assemblies -> abrinca:mag7
    # - Add new genome and seq links
    ov_db = make_overlay(
        tmp_path / "complex.sqlite",
        nodes=[
            {"id": "abrinca:genus", "parent": "2", "rank": "genus", "name": "Abrincaea", "parent_name": "Bacteria"},
            {"id": "abrinca:sp", "parent": "abrinca:genus", "rank": "species", "name": "Abrincaea mira"},
            {"id": "abrinca:mag7", "parent": "abrinca:sp", "rank": "strain", "name": "Abrincaea mira MAG 7", "attrs": {"note": 7}},
            {"id": "abrinca:noname", "parent": "abrinca:sp"},  # fallback name = id
            {"id": "561", "parent": "abrinca:genus"},
            {"id": "562", "parent": "2"},
            {"id": "564", "rank": "subspecies", "name": "Escherichia nova", "attrs": {"edited": True}},
        ],
        links=[
            {"key": "GCF_000005845.2", "node": "abrinca:mag7", "source": "ncbi-assemblies", "name": "Reassigned"},
            {"key": "GCA_900000001.1", "node": "abrinca:mag7", "name": "MAG 7"},
            {"key": "seq_mag7", "node": "abrinca:mag7", "kind": "seq"},
        ],
        remove=["999"],
        uninformative=["564"],
    )

    with omnitax.open(base_db, "ncbi") as pure:
        mat = pure.apply(ov_db)
        mat_path = tmp_path / "mat.sqlite"
        mat.save(str(mat_path), fuzzy=True)
        mat.close()

    with omnitax.open(base_db, "ncbi", overlay=ov_db) as live, omnitax.open(mat_path, "ncbi") as mat_ro:
        _assert_stores_equivalent(
            live,
            mat_ro,
            {
                "ids": ["1", "2", "12", "561", "562", "564", "777", "999", "12908", "abrinca:genus", "abrinca:sp", "abrinca:mag7", "abrinca:noname", "nope"],
                "subtrees": ["1", "2", "12", "561", "562", "564", "999", "abrinca:genus", "abrinca:sp", "abrinca:mag7"],
                "links": [
                    ("genome", ["GCF_000005845", "GCF_000009999", "GCF_000005640", "GCA_900000001", "GCA_900000001"]),
                    ("seq", ["SEQ_MAG7"]),
                ],
                "by_name": ["Escherichia coli", "Escherichia fergusonii", "Escherichia nova", "Abrincaea mira", "abrinca:noname", "nope"],
                "by_name_within": ["2", "561", "abrinca:genus", ["561", "562"], ["abrinca:sp", "562"], ["12", "abrinca:sp"], []],
                "searches": [
                    ("escherichia", None, "exact", 10, None, None),
                    ("escherichia", None, "prefix", 10, None, None),
                    ("escherichia", "species", "prefix", 10, None, None),
                    ("escherichia", "subspecies", "prefix", 10, None, None),
                    ("abrincaea", None, "prefix", 10, None, None),
                    ("abrincaea", "strain", "prefix", 10, None, None),
                    ("mira", None, "prefix", 10, None, None),
                    ("a. mira", None, "prefix", 10, None, None),
                    ("e. nova", None, "prefix", 10, None, None),
                    ("rincae", None, "substring", 10, None, None),
                    ("escher", None, "substring", 10, None, "abrinca:genus"),
                    ("escherichia", None, "prefix", 10, None, "561"),  # 562 moved OUT of 561!
                    ("escherichia", None, "prefix", 10, None, ["561", "12"]),  # 561 + merged alias 12->562 reunited!
                    ("e", None, "prefix", 20, None, ["abrinca:sp", "561"]),  # added clade + reparented base clade (without moved-out 562)
                    ("escherichia", None, "prefix", 10, None, "2"),  # 562 moved directly under 2, 561 under abrinca:genus under 2
                    ("escherichia", None, "prefix", 10, ["synonym"], None),
                    ("abrinca:noname", None, "exact", 10, None, None),
                ],
            },
        )
        # Fuzzy search finds overlay typos too, including across multi-branch within
        fuzzy_hits = live.search("Abrincea mira", match="fuzzy")
        assert any(h.id == "abrinca:sp" for h in fuzzy_hits)
        assert [h.id for h in live.search("Abrincea mira", match="fuzzy", within=["562", "abrinca:sp"])] == [h.id for h in mat_ro.search("Abrincea mira", match="fuzzy", within=["562", "abrinca:sp"])]
        assert live.search("Abrincea mira", match="fuzzy", within=["562", "561"]) == []
        with pytest.raises(ValueError, match="no node '999' to search within"):
            live.store.search("e", None, "prefix", 10, None, ["562", "999"])  # 999 was removed by the overlay
        with pytest.raises(ValueError, match="no node '999' to search within"):
            live.store.by_name(["Escherichia coli"], ["562", "999"])

        # Materialising the live overlaid taxonomy with save() produces an identical flat DB
        flat_path = tmp_path / "flat.sqlite"
        live.save(str(flat_path), fuzzy=True)
        with omnitax.open(flat_path, "ncbi") as flat:
            assert state(flat) == state(mat_ro)


def test_overlay_fuzzy_within_falls_back_when_and_match_is_outside_scope(tmp_path) -> None:
    """An out-of-scope overlay node matching all words (``AND``) must not prevent ``OR`` fallback for in-scope overlay nodes."""
    from omnitax.dbwrite import write_taxonomy
    from omnitax.overlay import from_data, materialize, write_overlay
    from omnitax.store import Rec, Rows

    base_p, ov_p, mat_p = tmp_path / "base.sqlite", tmp_path / "ov.sqlite", tmp_path / "mat.sqlite"
    write_taxonomy(base_p, Rows([Rec("1", None, "no rank", "root"), Rec("A", "1", "genus", "Alpha"), Rec("B", "1", "genus", "Beta")]), "custom", "t", fuzzy=True)
    write_overlay(ov_p, from_data(nodes=[
        {"id": "ov:1", "parent": "A", "rank": "species", "name": "Abrincaea xy"},
        {"id": "ov:2", "parent": "B", "rank": "species", "name": "Abrincaea"},
    ]))
    materialize(base_p, ov_p, mat_p, fuzzy=True)
    with omnitax.open(base_p, overlay=ov_p) as live, omnitax.open(mat_p) as mat:
        assert [t.id for t in live.search("Abrincaea xy", match="fuzzy", within="B")] == [t.id for t in mat.search("Abrincaea xy", match="fuzzy", within="B")] == ["ov:2"]


def test_open_accepts_json_overlay_directly(tmp_path) -> None:
    base_db = _ncbi_db(tmp_path)
    json_path = tmp_path / "ov.json"
    json_path.write_text(json.dumps({"nodes": SAMPLE_NODES, "links": SAMPLE_LINKS}))
    with omnitax.open(base_db, "ncbi", overlay=json_path) as live:
        assert live["abrinca:mag7"].name == "MAG 7"
        assert live.link("GCA_900000001.1").taxon.id == "abrinca:mag7"
        # save() materialises without calling copy_to on OverlayStore
        flat = tmp_path / "flat.sqlite"
        live.save(str(flat))
    with omnitax.open(flat, "ncbi") as saved:
        assert saved["abrinca:mag7"].name == "MAG 7"


# -- Server + CLI integration ------------------------------------------------


def test_server_mounts_live_overlay_and_hot_reloads(tmp_path) -> None:
    base_db = _ncbi_db(tmp_path)
    ov_db = make_overlay(tmp_path / "coll.sqlite", SAMPLE_NODES, SAMPLE_LINKS)
    catalog = Catalog(base_db, overlays={"ncbi": ov_db})
    app = create_app(catalog)

    client = Client("http://testserver")
    client._client = TestClient(app)
    with client:
        remote = omnitax.Taxonomy(RemoteStore(client, "ncbi"))
        assert remote["abrinca:mag7"].name == "MAG 7"
        assert remote.link("GCA_900000001.1").taxon.id == "abrinca:mag7"
        assert any(h.id == "abrinca:sp" for h in remote.search("Abrincaea"))
        # /taxonomies reflects overlay counts & provenance
        listed = client.get("taxonomies")["taxonomies"][0]
        assert any(f.get("role") == "overlay" for f in listed["provenance"]["files"])

        # Atomically update the overlay SQLite while the server is running: next request sees the change!
        with omnitax.open(base_db, "ncbi") as base:
            update_overlay(ov_db, nodes=[{"id": "abrinca:mag8", "parent": "abrinca:sp", "name": "MAG 8"}], base=base)
        assert remote["abrinca:mag8"].name == "MAG 8"


def test_base_hot_swap_revalidates_live_overlay_and_translate_works(tmp_path) -> None:
    base_db = _ncbi_db(tmp_path)
    ov_db = make_overlay(tmp_path / "coll.sqlite", SAMPLE_NODES, SAMPLE_LINKS)
    with omnitax.open(base_db, "ncbi", overlay=ov_db) as live:
        assert live["abrinca:mag7"].name == "MAG 7"
        # Rebuild/replace the base SQLite file in place (same taxonomy) — live store follows the new inode
        omnitax.load("ncbi", "current", files=[DATA / "ncbi"], path=base_db, fuzzy=True).close()
        assert live["abrinca:mag7"].name == "MAG 7"
        # Translate from a custom tree sharing GCA_900000001.1 into the live overlaid NCBI
        other_db = tmp_path / "other.sqlite"
        other = omnitax.Taxonomy.build(
            omnitax.store.Rows(
                [omnitax.store.Rec("r", None, "domain", "Root"), omnitax.store.Rec("s1", "r", "species", "Sp 1")],
                links=[("GCA_900000001.1", "s1")],
            ),
            "custom",
            "1",
            path=other_db,
        )
        with other:
            assert other.translate("s1", live).id == "abrinca:mag7"
            assert live.translate("abrinca:genus", other).id == "s1"


def test_cli_overlay_export_import_check_and_query(tmp_path, capsys) -> None:
    base_db = _ncbi_db(tmp_path)
    ov_db = make_overlay(tmp_path / "coll.sqlite", SAMPLE_NODES, SAMPLE_LINKS)
    exported = tmp_path / "coll.json"
    reimported = tmp_path / "coll2.sqlite"

    # export to file and to stdout
    assert cli.main(["overlay", "export", str(ov_db), "-o", str(exported)]) == 0
    assert cli.main(["overlay", "export", str(ov_db)]) == 0
    stdout_json = capsys.readouterr().out
    assert json.loads(stdout_json) == json.loads(exported.read_text())

    # import with base validation
    assert cli.main(["overlay", "import", str(exported), "-o", str(reimported), "--db", str(base_db), "-t", "ncbi"]) == 0
    # check against base
    assert cli.main(["overlay", "check", str(reimported), "--db", str(base_db), "-t", "ncbi"]) == 0

    # query live with --overlay on --db (pure base_db untouched!)
    assert cli.main(["lookup", "--db", str(base_db), "-t", "ncbi", "--overlay", str(reimported), "abrinca:mag7"]) == 0
    out = capsys.readouterr().out
    assert "abrinca:mag7\tMAG 7" in out

    assert cli.main(["search", "--db", str(base_db), "-t", "ncbi", "--overlay", str(reimported), "Abrincaea"]) == 0
    out = capsys.readouterr().out
    assert "Abrincaea mira" in out


def test_materialize_clones_multi_taxonomy_db_and_hot_swaps(tmp_path) -> None:
    # Base DB with two taxonomies (ncbi + gtdb)
    base_db = _ncbi_db(tmp_path, "base.sqlite")
    omnitax.load("gtdb", "232", files=[DATA / "gtdb" / n for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv")], path=base_db).close()
    base_bytes = base_db.read_bytes()

    ov_db = make_overlay(tmp_path / "coll.sqlite", SAMPLE_NODES, SAMPLE_LINKS)
    served_db = tmp_path / "served.sqlite"

    # Bad overlay fails before creating served.sqlite
    bad_ov = make_overlay(tmp_path / "bad.sqlite", [{"id": "x:a", "parent": "nope"}], None)
    with pytest.raises(OverlayError, match="unknown"):
        materialize(base_db, bad_ov, served_db, "ncbi")
    assert not served_db.exists()

    # Materialize into served.sqlite: keeps gtdb:232 AND bakes overlay into ncbi; base_db untouched
    materialize(base_db, ov_db, served_db, "ncbi")
    assert base_db.read_bytes() == base_bytes
    assert {e["label"] for e in omnitax.taxonomies(served_db)} == {"ncbi:current", "gtdb:232"}

    # Open a live reader on served.sqlite, then update overlay and re-materialize -> hot-swaps transparently!
    with omnitax.open(served_db, "ncbi") as live_served:
        assert live_served["abrinca:mag7"].name == "MAG 7"
        assert live_served.get("abrinca:mag8") is None

        with omnitax.open(base_db, "ncbi") as pure:
            update_overlay(ov_db, nodes=[{"id": "abrinca:mag8", "parent": "abrinca:sp", "name": "MAG 8"}], base=pure)
        assert cli.main(["overlay", "materialize", str(ov_db), "--db", str(base_db), "-t", "ncbi", "-o", str(served_db), "-q"]) == 0

        # Same open reader follows the atomically swapped inode
        assert live_served["abrinca:mag8"].name == "MAG 8"
    assert {e["label"] for e in omnitax.taxonomies(served_db)} == {"ncbi:current", "gtdb:232"}

    # Also works when materialising directly over a single-taxonomy DB itself (in-place atomic hot-swap)
    single_db = _ncbi_db(tmp_path, "single.sqlite")
    with omnitax.open(single_db, "ncbi") as reader:
        assert reader.get("abrinca:mag7") is None
        materialize(single_db, ov_db, single_db, "ncbi")
        assert reader["abrinca:mag7"].name == "MAG 7"
        assert reader["abrinca:mag8"].name == "MAG 8"


# -- Reviewer edge cases -----------------------------------------------------


def test_server_overlay_link_attrs_names_count_and_503_on_bad_hot_swap(tmp_path) -> None:
    base_db = _ncbi_db(tmp_path)
    ov_db = make_overlay(
        tmp_path / "coll.sqlite",
        SAMPLE_NODES,
        [{"key": "GCA_900000001.1", "node": "abrinca:mag7", "name": "MAG 7", "attrs": {"level": "Complete", "size": 5_000_000}}],
    )
    # Typo in overlay taxonomy label fails fast
    with pytest.raises(KeyError, match="no taxonomy 'nbci'"):
        Catalog(base_db, overlays={"nbci": ov_db})

    catalog = Catalog(base_db, overlays={"ncbi": ov_db})
    client = Client("http://testserver")
    client._client = TestClient(create_app(catalog))
    with client:
        remote = omnitax.Taxonomy(RemoteStore(client, "ncbi"))
        linked = remote.link("GCA_900000001.1")
        assert linked is not None and linked.taxon.id == "abrinca:mag7"
        assert dict(linked.attrs or {}) == {"level": "Complete", "size": 5_000_000}
        # Streaming rows/links over HTTP serialises link attrs cleanly too
        all_links = list(remote.store.rows().links)
        assert any(g.key == "GCA_900000001.1" and g.attrs == {"level": "Complete", "size": 5_000_000} for g in all_links)
        # /taxonomies updates names count (base names + 3 overlay nodes)
        base_entry = omnitax.taxonomies(base_db)[0]
        listed = client.get("taxonomies")["taxonomies"][0]
        assert listed["names"] == base_entry["names"] + 3

        # Hot-swapping an invalid overlay returns 503 cleanly instead of 500
        write_overlay(ov_db, from_data(nodes=[{"id": "x:bad", "parent": "does_not_exist"}]))
        resp = client._client.post("/ncbi/nodes", json={"ids": ["562"]})
        assert resp.status_code == 503


def test_self_parenting_cycles_are_rejected_everywhere(tmp_path) -> None:
    base_db = _ncbi_db(tmp_path)
    for bad_node in ({"id": "x:a", "parent": "x:a"}, {"id": "562", "parent": "562"}, {"id": "1", "parent": "1"}):
        with omnitax.open(base_db, "ncbi") as base, pytest.raises(OverlayError, match="its own ancestor"):
            base.apply(nodes=[bad_node])
        ov_db = make_overlay(tmp_path / f"self_{bad_node['id'].replace(':', '_')}.sqlite", [bad_node], None)
        with pytest.raises(OverlayError, match="its own ancestor"):
            omnitax.open(base_db, "ncbi", overlay=ov_db)


def test_roots_ordering_and_became_leaf_match_materialised(tmp_path) -> None:
    base_db = _ncbi_db(tmp_path)
    # 561 has children 562, 564, 999 -> move all three away so 561 becomes a leaf!
    # Also add a new root "0:root" sorting before "1", and promote 12908 to a root.
    ov_db = make_overlay(
        tmp_path / "roots.sqlite",
        [
            {"id": "0:root", "parent": None, "rank": "no rank", "name": "Zero Root"},
            {"id": "12908", "parent": None},
            {"id": "562", "parent": "2"},
            {"id": "564", "parent": "2"},
            {"id": "999", "parent": "2"},
        ],
        None,
    )
    with omnitax.open(base_db, "ncbi") as pure:
        mat = pure.apply(ov_db)
        mat_path = tmp_path / "mat.sqlite"
        mat.save(str(mat_path), fuzzy=True)
        mat.close()
    with omnitax.open(base_db, "ncbi", overlay=ov_db) as live, omnitax.open(mat_path, "ncbi") as mat_ro:
        assert [r.id for r in live.roots()] == [r.id for r in mat_ro.roots()]
        assert next(r.id for r in live.roots()) == "0:root"
        assert list(live.store.subtree("561")) == list(mat_ro.store.subtree("561"))
        assert list(live.store.subtree("561")) == [(live["561"]._rec, True)]  # became leaf!


def test_search_edge_cases_match_materialised(tmp_path) -> None:
    from omnitax.store import Rec, Rows

    # Build a small rich taxonomy with synonyms, authorities, non-standard ranks, and colon-containing names
    base_db = tmp_path / "rich.sqlite"
    tax = omnitax.Taxonomy.build(
        Rows(
            [
                Rec("r", None, "domain", "Root"),
                Rec("n1", "r", "species", "Alpha beta"),
                Rec("n2", "r", "subspecies", "Beta a"),
                Rec("n3", "r", "species", "Beta zzz"),
                Rec("n4", "r", "species", "e:coli"),
                Rec("n5", "r", "species", "Escherichia coli"),
            ],
            names=[
                ("n1", "exact syn", "synonym"),
                ("n1", "Alpha beta Author, 1900", "authority"),
                ("n5", "Escherichia coli", "synonym"),  # synonym sharing same lc as original scientific name
            ],
        ),
        "custom",
        "1",
        path=base_db,
        fuzzy=True,
    )
    tax.close()

    ov_db = make_overlay(
        tmp_path / "ov.sqlite",
        [
            {"id": "n1", "rank": "genus", "name": "Other exact syn name"},  # renamed + rank_changed; synonym "exact syn" is tier 0!
            {"id": "n2", "rank": "species"},  # promoted from subspecies -> species!
            {"id": "n5", "name": "Renamed coli"},  # renamed, but synonym "Escherichia coli" survives!
            {"id": "ov:1", "parent": "r", "rank": "species", "name": "e:coli"},  # colon, no space
        ],
        None,
    )
    with omnitax.open(base_db, "custom") as pure:
        mat = pure.apply(ov_db)
        mat_path = tmp_path / "mat.sqlite"
        mat.save(str(mat_path), fuzzy=True)
        mat.close()

    with omnitax.open(base_db, "custom", overlay=ov_db) as live, omnitax.open(mat_path, "custom") as mat_ro:
        # 1. Renamed + rank_changed node: tier-0 synonym beats tier-3 scientific name
        assert live.store.search("exact syn", "genus", "prefix", 5, None, None) == mat_ro.store.search("exact syn", "genus", "prefix", 5, None, None)
        assert live.store.search("exact syn", "genus", "prefix", 5, None, None)[0].name_class == "synonym"
        # 2. Promoted non-standard -> standard rank with rank=None, limit=1
        assert live.store.search("beta", None, "prefix", 1, None, None) == mat_ro.store.search("beta", None, "prefix", 1, None, None)
        assert live.store.search("beta", None, "prefix", 1, None, None)[0].rec.id == "n2"
        # 3. Abbreviated "e. coli" must NOT match "e:coli"
        assert live.store.search("e. coli", None, "prefix", 10, None, None) == mat_ro.store.search("e. coli", None, "prefix", 10, None, None)
        assert not any(h.name == "e:coli" for h in live.store.search("e. coli", None, "prefix", 10, None, None))
        # 4. by_name finds surviving synonym on renamed node n5
        assert live.store.by_name(["Escherichia coli"]) == mat_ro.store.by_name(["Escherichia coli"])
        assert live.store.by_name(["Escherichia coli"])["Escherichia coli"][0].name_class == "synonym"
        # 5. Authority search matches materialised
        assert live.store.search("Alpha beta Author, 1900", None, "exact", 10, ["authority"], None) == mat_ro.store.search("Alpha beta Author, 1900", None, "exact", 10, ["authority"], None)
        # 6. FTS5 special characters / keywords do not crash
        for tricky in ("AND", "NOT", "foo:bar", "a*", "..."):
            assert live.store.search(tricky, None, "prefix", 5, None, None) == mat_ro.store.search(tricky, None, "prefix", 5, None, None)

    # 7. base.fuzzy=False refuses match="fuzzy" on live overlay too
    no_fuzzy_db = _ncbi_db(tmp_path, "nofuzzy.sqlite", fuzzy=False)
    ov_nf = make_overlay(tmp_path / "ov_nf.sqlite", SAMPLE_NODES, None)
    with omnitax.open(no_fuzzy_db, "ncbi", overlay=ov_nf) as nf:
        with pytest.raises(ValueError, match="no fuzzy-search index"):
            nf.search("Abrincaea", match="fuzzy")
        assert nf.search("Abrincaea", match="substring")  # behaves as prefix


def test_json_strict_types_normalised_drop_links_and_provenance(tmp_path, capsys) -> None:
    base_db = _ncbi_db(tmp_path)

    # Strict JSON type validation
    for bad in (
        '{"nodes": [{"id": true, "parent": "2"}]}',
        '{"nodes": [{"id": [1, 2], "parent": "2"}]}',
        '{"nodes": [{"id": "x:a", "parent": true}]}',
        '{"nodes": [{"id": "x:a", "parent": "2", "rank": false}]}',
        '{"nodes": [{"id": "x:a", "parent": "2", "name": 0}]}',
        '{"links": [{"key": true, "node": "562"}]}',
        '{"links": [{"key": "GCA_1.1", "node": ["562"]}]}',
    ):
        with pytest.raises(OverlayError):
            from_json(bad)

    # update_overlay drop_links normalises unnormalised keys (case / RS_ prefix)
    ov_db = make_overlay(
        tmp_path / "norm.sqlite",
        SAMPLE_NODES,
        [
            {"key": "RS_GCF_000005845.2", "node": "abrinca:mag7"},
            {"key": "mag7", "node": "abrinca:mag7", "kind": "seq"},
        ],
    )
    updated = update_overlay(ov_db, drop_links=["rs_gcf_000005845.2", "mag7"])
    assert updated.links == ()

    # JSON overlay provenance records the JSON file (never a temp SQLite path), and in-memory Overlay records none
    json_path = tmp_path / "coll.json"
    json_path.write_text(json.dumps({"nodes": SAMPLE_NODES}))
    with omnitax.open(base_db, "ncbi", overlay=json_path) as live_json:
        ov_entries = [f for f in live_json.provenance["files"] if f.get("role") == "overlay"]
        assert len(ov_entries) == 1 and Path(ov_entries[0]["source"]) == json_path.resolve()
        assert ov_entries[0]["sha256"] == hashlib.sha256(json_path.read_bytes()).hexdigest()
    with omnitax.open(base_db, "ncbi", overlay=from_data(nodes=SAMPLE_NODES)) as live_mem:
        assert not [f for f in live_mem.provenance["files"] if f.get("role") == "overlay"]

    # Live Taxonomy.provenance updates after overlay hot-reload
    ov_live = make_overlay(tmp_path / "live_prov.sqlite", SAMPLE_NODES, None)
    with omnitax.open(base_db, "ncbi", overlay=ov_live) as live:
        sha1 = next(f["sha256"] for f in live.provenance["files"] if f.get("role") == "overlay")
        update_overlay(ov_live, nodes=[{"id": "abrinca:mag8", "parent": "abrinca:sp", "name": "MAG 8"}])
        sha2 = next(f["sha256"] for f in live.provenance["files"] if f.get("role") == "overlay")
        assert sha1 != sha2

    # materialize() accepts 0-byte output file and refuses non-omnitax file
    empty_out = tmp_path / "empty.sqlite"
    empty_out.write_bytes(b"")
    materialize(base_db, json_path, empty_out, "ncbi")
    with omnitax.open(empty_out, "ncbi") as mat_empty:
        assert mat_empty["abrinca:mag7"].name == "MAG 7"
        ov_entries = [f for f in mat_empty.provenance["files"] if f.get("role") == "overlay"]
        assert len(ov_entries) == 1 and Path(ov_entries[0]["source"]) == json_path.resolve()

    junk = tmp_path / "junk.txt"
    junk.write_text("not a database")
    with pytest.raises(omnitax.LayoutError):
        materialize(base_db, ov_live, junk, "ncbi")
    with pytest.raises(omnitax.LayoutError):
        export_json(base_db)

    # CLI list --db --overlay shows live overlaid counts, and duplicate serve --overlay fails
    assert cli.main(["list", "--db", str(base_db), "-t", "ncbi", "--overlay", str(ov_live), "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)[0]
    assert listed["nodes"] == omnitax.taxonomies(base_db)[0]["nodes"] + 4
    assert cli.main(["serve", str(base_db), "--overlay", f"ncbi={ov_live}", "--overlay", f"ncbi={ov_live}"]) == 1


def test_sequential_materialize_rank_demotion_multiversion_catalog_and_merged_removed(tmp_path) -> None:
    from omnitax.store import Rec, Rows

    # 1. Sequential materialize() onto two taxonomies in served.sqlite preserves both overlays
    multi_base = tmp_path / "multi_base.sqlite"
    omnitax.Taxonomy.build(Rows([Rec("1", None, "no rank", "root"), Rec("2", "1", "domain", "Bacteria")]), "ncbi", "1", path=multi_base).close()
    omnitax.Taxonomy.build(Rows([Rec("root", None, "root", "root"), Rec("d__Bacteria", "root", "domain", "d__Bacteria")]), "gtdb", "232", path=multi_base).close()
    ncbi_ov = make_overlay(tmp_path / "ncbi_ov.sqlite", [{"id": "my:1", "parent": "2", "rank": "species", "name": "My ncbi sp"}], None)
    gtdb_ov = make_overlay(tmp_path / "gtdb_ov.sqlite", [{"id": "s__My_gtdb", "parent": "d__Bacteria", "rank": "species", "name": "s__My_gtdb"}], None)
    served = tmp_path / "served.sqlite"
    materialize(multi_base, ncbi_ov, served, "ncbi")
    materialize(multi_base, gtdb_ov, served, "gtdb")
    with omnitax.open(served, "ncbi") as n, omnitax.open(served, "gtdb") as g:
        assert n["my:1"].name == "My ncbi sp"
        assert g["s__My_gtdb"].name == "s__My_gtdb"

    # 2. Rank demotion (species -> subspecies) with rank=None, limit=1 matches materialised search
    dem_db = tmp_path / "dem.sqlite"
    omnitax.Taxonomy.build(
        Rows([Rec("r", None, "domain", "Root"), Rec("n1", "r", "species", "Beta aaa"), Rec("n2", "r", "species", "Beta zzz")]),
        "custom",
        "1",
        path=dem_db,
        fuzzy=True,
    ).close()
    dem_ov = make_overlay(tmp_path / "dem_ov.sqlite", [{"id": "n1", "rank": "subspecies"}], None)
    with omnitax.open(dem_db, "custom") as pure:
        mat = pure.apply(dem_ov)
        with omnitax.open(dem_db, "custom", overlay=dem_ov) as live:
            assert [h.rec.id for h in live.store.search("beta", None, "prefix", 1, None, None)] == ["n2"]
            assert live.store.search("beta", None, "prefix", 1, None, None) == mat.store.search("beta", None, "prefix", 1, None, None)
            assert live.store.search("beta", None, "prefix", 2, None, None) == mat.store.search("beta", None, "prefix", 2, None, None)
        mat.close()

    # 3. Catalog with two versions of a taxonomy binds bare kind only to the newest version, and rejects JSON overlay files
    ver_db = tmp_path / "versions.sqlite"
    omnitax.Taxonomy.build(Rows([Rec("r", None, "domain", "Root")]), "custom", "1", path=ver_db).close()
    omnitax.Taxonomy.build(Rows([Rec("r", None, "domain", "Root"), Rec("p2", "r", "genus", "P2")]), "custom", "2", path=ver_db).close()
    ver_ov = make_overlay(tmp_path / "ver_ov.sqlite", [{"id": "x:1", "parent": "p2", "rank": "species", "name": "S"}], None)
    cat = Catalog(ver_db, overlays={"custom": ver_ov})
    assert "x:1" in cat.store("custom").nodes(["x:1"])
    assert "x:1" not in cat.store("custom:1").nodes(["x:1"])
    with pytest.raises(ValueError, match="targets 'custom:2' twice"):
        Catalog(ver_db, overlays={"custom": ver_ov, "custom:2": ver_ov})
    json_ov = tmp_path / "ver_ov.json"
    json_ov.write_text('{"nodes": []}')
    with pytest.raises(OverlayError, match="not an overlay SQLite file"):
        Catalog(ver_db, overlays={"custom": json_ov})

    # 4. Merged-into-removed references report "removed" identically in apply() and live open()
    m_db = tmp_path / "merged.sqlite"
    omnitax.Taxonomy.build(
        Rows([Rec("1", None, "no rank", "root"), Rec("562", "1", "species", "E. coli")], aliases=[("12", "562")]),
        "ncbi",
        "1",
        path=m_db,
    ).close()
    for bad_ov, expected in (
        (make_overlay(tmp_path / "m_parent.sqlite", [{"id": "x:1", "parent": "12"}], None, remove=["562"]), "the parent 12 is removed by the overlay"),
        (make_overlay(tmp_path / "m_link.sqlite", [], [{"key": "GCA_1.1", "node": "12"}], remove=["562"]), "the node 12 of the link GCA_1.1 is removed"),
        (make_overlay(tmp_path / "m_uninf.sqlite", [], None, remove=["562"], uninformative=["12"]), "the uninformative node 12 is removed"),
    ):
        with omnitax.open(m_db, "ncbi") as base, pytest.raises(OverlayError, match=expected):
            base.apply(bad_ov)
        with pytest.raises(OverlayError, match=expected):
            omnitax.open(m_db, "ncbi", overlay=bad_ov)
